"""Validate the raw-fetch payload before using it to render a daily report."""

from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Callable

from _bot_core.runtime import bot_timestamp


RAW_CACHE_TTL_SEC = 2 * 3600


def validate_raw_cache(
    payload: object,
    date_str: str,
    fields: dict[str, type],
    *,
    identity: dict[str, str] | None = None,
    now: datetime | None = None,
    legacy_builder_date: Callable[[str], datetime | None] | None = None,
) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "缓存格式非法"
    if payload.get("date_str") != date_str:
        return False, f"日期不匹配({payload.get('date_str')} != {date_str})"
    for key, expected in (identity or {}).items():
        if payload.get(key) != expected:
            return False, f"{key}不匹配({payload.get(key)} != {expected})"
    if any(not isinstance(payload.get(key), kind) for key, kind in fields.items()):
        return False, f"缺少 {'/'.join(fields)} 字段"

    ts = payload.get("fetched_at_ts")
    if not isinstance(ts, (int, float)):
        raw = payload.get("fetched_at")
        if not raw and legacy_builder_date:
            raw = payload["stats"].get("fetched_at")
        if not isinstance(raw, str) or not raw.strip():
            return False, "缺少 fetched_at 时间戳"
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            dt = legacy_builder_date(raw.strip()) if legacy_builder_date else None
        if dt is None:
            return False, "fetched_at 无法解析"
        # Naive timestamps in caches belong to BOT_TZ; aware timestamps carry their offset.
        try:
            ts = bot_timestamp(dt)
        except (OverflowError, OSError, ValueError):
            return False, "fetched_at 无法解析"

    try:
        now_ts = time.time() if now is None else bot_timestamp(now)
        age = now_ts - ts
    except OverflowError:
        return False, "fetched_at 无法解析"
    if not math.isfinite(age):
        return False, "fetched_at 无法解析"
    if age >= RAW_CACHE_TTL_SEC:
        return False, f"缓存已过期({int(age)}s >= {RAW_CACHE_TTL_SEC}s)"
    return True, ""
