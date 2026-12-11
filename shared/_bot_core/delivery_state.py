"""Serialize delivery and checkpoint individual Feishu cards across retries."""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from functools import wraps
from pathlib import Path

from _bot_core.runtime import _file_lock, atomic_json_write

_state_path: ContextVar[Path | None] = ContextVar("delivery_state_path", default=None)
_part: ContextVar[str] = ContextVar("delivery_part", default="report")


def serialize_delivery(log_path):
    """Hold a cross-process lock from the already-sent check through final logging."""
    def decorate(send):
        @wraps(send)
        def locked(*args, **kwargs):
            path = Path(log_path(*args, **kwargs)).with_name("delivery_state.json")
            with _file_lock(path):
                token = _state_path.set(path)
                try:
                    return send(*args, **kwargs)
                finally:
                    _state_path.reset(token)
        return locked
    return decorate


@contextmanager
def delivery_part(name: str):
    token = _part.set(name)
    try:
        yield
    finally:
        _part.reset(token)


def send_cards(webhook, pages, secret, send_card, pause, rejected):
    """Record intent before POST and confirmation before advancing to the next card."""
    path = _state_path.get()
    if path is None:
        for index, page in enumerate(pages):
            if index:
                pause()
            send_card(webhook, page, secret=secret)
        return

    today = date.today().isoformat()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = {}
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"投递状态文件 {path.name} 已损坏，请核对飞书群内记录后清理该文件再恢复: {exc}") from None
    if state.get("date") != today:
        state = {"date": today, "parts": {}}
    fingerprint = hashlib.sha256(json.dumps([webhook, pages], ensure_ascii=False).encode("utf-8")).hexdigest()
    slot = _part.get()
    parts = state["parts"]
    previous = parts.get(slot)
    if previous and previous["in_flight"]:
        card_number = previous["confirmed"] + 1
        action = os.getenv("FEISHU_UNCERTAIN_ACTION", "")
        choices = {f"{slot}:{card_number}:confirmed", f"{slot}:{card_number}:retry"}
        if previous["fingerprint"] != fingerprint or action not in choices:
            raise ValueError(f"飞书卡片送达结果未知（{slot} 第 {card_number} 张），请核对群内记录后恢复")
        if action.endswith(":confirmed"):
            previous["confirmed"] = card_number
        previous["in_flight"] = False
        atomic_json_write(path, state)
    if previous and previous["fingerprint"] != fingerprint:
        fully_sent = previous["confirmed"] == previous["total"]
        if previous["confirmed"] and not (fully_sent and os.getenv("FORCE_RUN") == "1"):
            raise ValueError(f"飞书已确认部分或全部卡片且稿件已变化（{slot}），请恢复原稿")
    if not previous or previous["fingerprint"] != fingerprint:
        parts[slot] = {"fingerprint": fingerprint, "confirmed": 0, "total": len(pages), "in_flight": False}
    progress = parts[slot]
    for index in range(progress["confirmed"], len(pages)):
        if index:
            pause()
        progress["in_flight"] = True
        atomic_json_write(path, state)
        try:
            send_card(webhook, pages[index], secret=secret)
        except rejected:
            progress["in_flight"] = False
            atomic_json_write(path, state)
            raise
        progress.update(confirmed=index + 1, in_flight=False)
        atomic_json_write(path, state)
