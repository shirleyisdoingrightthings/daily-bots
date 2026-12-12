"""HTML sanitization, HTML-to-Lark-Markdown conversion, pagination, and Feishu delivery."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import time
from html.parser import HTMLParser

import requests

from report_prefixes import (
    MARKET_METRIC_LABELS,
    SOURCE_LINK_PREFIXES,
    STORY_METADATA_PREFIXES,
    strip_heading_instructions,
)
from _bot_core import bu_attr
from _bot_core.delivery_state import send_cards
from _bot_core.runtime import redact_secrets, with_retry
from _bot_core.web_urls import http_url_parts

_ALLOWED_TAGS = r"(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|tg-spoiler|blockquote)"
_TAG_RE = re.compile(rf"<(/?)\s*({_ALLOWED_TAGS})(?:\s+[^<>]*?)?>", re.IGNORECASE)
_SENTINEL_RE = re.compile("\x00(\\d+)\x00")
_UNESCAPED_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")


class _AnchorHref(HTMLParser):
    """Read only the href attribute using HTML's quoting and entity rules."""

    href = ""

    def handle_starttag(self, tag, attrs):
        hrefs = [value for name, value in attrs if name == "href"]
        if tag == "a" and len(hrefs) == 1:
            self.href = hrefs[0] or ""


def sanitize_html(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\x00", "")

    stash: list[str] = []

    anchors = []

    def _hold(m: re.Match) -> str:
        closing, tag = m.group(1), m.group(2).lower()
        canonical = f"<{closing}{tag}>"
        if tag == "a":
            if closing:
                if not anchors or not anchors.pop():
                    return ""
            else:
                parser = _AnchorHref()
                parser.feed(m.group(0))
                try:
                    http_url_parts(parser.href)
                except ValueError:
                    anchors.append(False)
                    return ""
                anchors.append(True)
                canonical = f'<a href="{html.escape(parser.href, quote=True)}">'
        stash.append(canonical)
        return f"\x00{len(stash) - 1}\x00"

    tmp = _TAG_RE.sub(_hold, text)
    tmp = _UNESCAPED_AMP_RE.sub("&amp;", tmp).replace("<", "&lt;").replace(">", "&gt;")
    tmp = _SENTINEL_RE.sub(lambda m: stash[int(m.group(1))], tmp)
    return tmp


FEISHU_BODY_LIMIT = 20 * 1024
_FEISHU_ENVELOPE_BUDGET = 2048

FEISHU_WEBHOOK_ENV = "FEISHU_WEBHOOK"
_FEISHU_PAGE_GAP_S = 0.5

_A_RE = re.compile(r'<a\s+[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a\s*>', re.I | re.S)
_B_RE = re.compile(r'<\s*(b|strong)\s*>(.*?)</\s*\1\s*>', re.I | re.S)
_STRIP_TAGS_RE = re.compile(r"<[^>]+>")


def _md_plain(fragment: str) -> str:
    """去掉残留标签、还原实体，得到可直接进 markdown 的文本。"""
    return html.unescape(_STRIP_TAGS_RE.sub("", fragment))


def _md_wrap(inner: str, left: str, right: str) -> str:
    """用 markdown 标记包住文本，但把首尾空白留在标记外面。"""
    core = inner.strip()
    if not core:
        return inner
    lead = inner[:len(inner) - len(inner.lstrip())]
    trail = inner[len(inner.rstrip()):]
    return f"{lead}{left}{core}{right}{trail}"


# Match a whole link before the tags inside its label. Outer bold tags can
# enclose several links, ordinary text, or both.
_INLINE_TAG_RE = re.compile(_A_RE.pattern + r"|</?(?:b|strong)\s*>", re.I | re.S)


def _md_bold_runs(fragment: str) -> str:
    """Render bold text and links, coalescing adjacent bold runs without a gap."""
    chunks: list[tuple[str, bool]] = []
    bold_depth = 0

    def append(value: str, bold: bool) -> None:
        if not value:
            return
        if chunks and bold and chunks[-1][1] and not (chunks[-1][0][-1].isspace() or value[0].isspace()):
            chunks[-1] = (chunks[-1][0] + value, True)
        else:
            chunks.append((value, bold))

    pos = 0
    for m in _INLINE_TAG_RE.finditer(fragment):
        append(_md_plain(fragment[pos:m.start()]), bold_depth > 0)
        if m.group(1) is not None:
            href = html.unescape(m.group(1)).strip()
            inner = m.group(2)
            label = _md_plain(inner).strip()
            if label and href.lower().startswith(("http://", "https://")):
                safe_href = href.replace("(", "%28").replace(")", "%29").replace(" ", "%20")
                safe_label = label.replace("[", "\\[").replace("]", "\\]")
                label = f"[{safe_label}]({safe_href})"
            append(label, bold_depth > 0 or bool(_B_RE.search(inner)))
        elif m.group().startswith("</"):
            bold_depth = max(0, bold_depth - 1)
        else:
            bold_depth += 1
        pos = m.end()
    append(_md_plain(fragment[pos:]), bold_depth > 0)
    return "".join(_md_wrap(value, "**", "**") if bold else value for value, bold in chunks)


_LARK_SECTION_HEADERS = (
    "🔥 今日领涨", "🔥 领涨", "🔥 持续霸榜", "🔁 持续霸榜",
    "❄️ 今日领跌", "❄️ 领跌",
    "⚡ 焦点异动", "⚡ 短讯雷达", "🔧 工程快讯",
    "🔭 盘面核心叙事", "🔭 盘面核心定性", "🔭 盘前核心定性", "🔭 核心叙事",
    "🎯 决策仪表盘", "🎯 交易台风控", "🎯 早盘交易台风控", "🎯 早盘决策仪表盘",
    "🚦 状态定档", "🚦 早盘状态定档",
    "🍰 AI 自选股明细",
    "⚡ 30秒速览", "📋 30秒速览",
    "🚀 一、", "🚀 二、", "🔥 一、", "🔥 二、", "📰 一、", "📰 二、", "▍",
    "⚡ 开盘前瞻三大", "⚡ 盘外题材补充",
)
_LARK_HEADER_METRICS = tuple(
    f"{icon} {label}" for icon, labels in MARKET_METRIC_LABELS.items() for label in labels
)
_LARK_ITEM_INTERNAL_PREFIXES = (
    *STORY_METADATA_PREFIXES, "⭐",
    "它是干嘛的", "个人 Build", "个人 build",
    "这帖在聊啥", "评论区交锋", "评论区热议", "评论区在吵啥", "评论区亮点", "工程落地启发", "核心要点",
    "板块内领涨", "板块内涨幅", "板块内领跌", "板块内跌幅",
    "领涨原因", "领跌原因", "领涨 Top", "领跌 Top", "驱动催化", "催化分层",
    "信号灯状态", "信号灯与 Regime", "早盘信号灯",
    "⚖️", "📏", "👀", "🚨", "💡 分析师", "💡 策略师",
)
_LARK_BREAK_PREFIXES = (
    *SOURCE_LINK_PREFIXES, "长文：", "**素材**：", "📄 The Details",
)


def _strip_md_stars(s: str) -> str:
    return re.sub(r"\*{2,}", "", s).lstrip("# ").strip()


def html_to_lark_md(text: str) -> list:
    """把 <b>/<a href> 方言的稿件转成飞书卡片 markdown 的行列表（一行一个元素）。"""
    lines = []
    for line in (text or "").split("\n"):
        res_line = _md_bold_runs(line)
        res_line = re.sub(r"^(\d+\.)\s+", r"**\1** ", res_line)
        res_line = re.sub(r"^[·•●▪]\s*", "- ", res_line)

        clean_curr = _strip_md_stars(res_line)
        clean_bullet_curr = _strip_md_stars(res_line.lstrip("-•· \t"))
        curr_is_sec_header = any(clean_curr.startswith(h) for h in _LARK_SECTION_HEADERS)
        curr_is_metric = any(clean_curr.startswith(m) for m in _LARK_HEADER_METRICS)
        curr_is_internal = any(clean_bullet_curr.startswith(p) for p in _LARK_ITEM_INTERNAL_PREFIXES)

        prev_non_empty = ""
        for prev in reversed(lines):
            if prev.strip():
                prev_non_empty = prev.strip()
                break
        clean_prev = _strip_md_stars(prev_non_empty)
        prev_is_sec_header = any(clean_prev.startswith(h) for h in _LARK_SECTION_HEADERS)
        prev_is_metric = any(clean_prev.startswith(m) for m in _LARK_HEADER_METRICS)

        if not res_line:
            if lines and lines[-1].strip() and not prev_is_sec_header:
                lines.append("")
            continue

        if curr_is_sec_header:
            if res_line.startswith("**") and res_line.endswith("**") and res_line.count("**") == 2:
                res_line = f"**{strip_heading_instructions(res_line[2:-2])}**"
            else:
                res_line = strip_heading_instructions(res_line)
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(res_line)
            continue

        if prev_is_sec_header:
            if lines and not lines[-1].strip():
                lines.pop()
            lines.append(res_line)
            continue

        if curr_is_internal:
            if lines and not lines[-1].strip():
                lines.pop()
            lines.append(res_line)
            continue

        if curr_is_metric and prev_is_metric:
            if lines and not lines[-1].strip():
                lines.pop()
            lines.append(res_line)
            continue

        if re.match(r"^\*\*(?:[2-9]|\d{2,})\.", res_line):
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(res_line)
            continue

        if any(res_line.startswith(p) for p in _LARK_BREAK_PREFIXES) and lines and lines[-1].strip():
            lines.append("")

        lines.append(res_line)
    return lines


FEISHU_SECRET_ENV = "FEISHU_SECRET"


def _feishu_sign(secret: str, timestamp: str | None = None) -> tuple[str, str]:
    """按飞书自定义机器人加签规范生成 (timestamp, base64(HMAC-SHA256(f'{ts}\\n{secret}', b'')))。"""
    time_mod = bu_attr("time", time)
    ts = timestamp if timestamp is not None else str(int(time_mod.time()))
    string_to_sign = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return ts, base64.b64encode(digest).decode("utf-8")


def _card_payload(md: str, secret: str = "", timestamp: str | None = None) -> dict:
    payload: dict = {
        "msg_type": "interactive",
        "card": {
            "schema": "2.0",
            "config": {"update_multi": True},
            "body": {"elements": [{"tag": "markdown", "content": md}]},
        },
    }
    if secret:
        ts, sign = bu_attr("_feishu_sign", _feishu_sign)(secret, timestamp=timestamp)
        payload["timestamp"] = ts
        payload["sign"] = sign
    return payload


def _payload_bytes(md: str, secret: str = "") -> int:
    """整条请求体的实际字节数（启用加签时计入 timestamp + sign 字节开销）。"""
    return len(json.dumps(_card_payload(md, secret=secret), ensure_ascii=False).encode("utf-8"))


def _line_cost(line: str) -> int:
    """单行进 JSON 后的字节数。json.dumps 带的两个引号正好抵掉换行转义成 \\n 的开销。"""
    return len(json.dumps(line, ensure_ascii=False).encode("utf-8"))


def _greedy_pages(lines: list, budget: int) -> list:
    """按预算顺序塞行；切分点只落在行边界，保证单条新闻不会被腰斩。"""
    pages, current, size = [], [], 0
    for line in lines:
        cost = _line_cost(line)
        if current and size + cost > budget:
            pages.append(current)
            current, size = [line], cost
        else:
            current.append(line)
            size += cost
    if current:
        pages.append(current)
    return pages


def paginate_feishu(lines: list, max_bytes: int = 0, secret: str = "") -> list:
    """把 markdown 行切成若干条消息，返回每条的 markdown 正文。"""
    if not lines:
        return []
    if max_bytes <= 0:
        max_bytes = FEISHU_BODY_LIMIT - _FEISHU_ENVELOPE_BUDGET

    for _ in range(6):
        pages = _greedy_pages(lines, max_bytes)

        if len(pages) > 1:
            target = -(-sum(_line_cost(x) for x in lines) // len(pages))
            while target <= max_bytes:
                balanced = _greedy_pages(lines, target)
                if len(balanced) <= len(pages):
                    pages = balanced
                    break
                target = int(target * 1.05) + 1

        total = len(pages)
        out = ["\n".join(pg) for pg in pages] if total == 1 else \
              [f"**（{i}/{total}）**\n\n" + "\n".join(pg) for i, pg in enumerate(pages, 1)]

        if all(_payload_bytes(md, secret=secret) <= FEISHU_BODY_LIMIT for md in out):
            return out
        max_bytes = int(max_bytes * 0.9)

    raise ValueError("分页失败：单行内容超出飞书 20KB 请求体上限，无法再切分")


_FEISHU_SESSION = requests.Session()
_FEISHU_SESSION.trust_env = False
_FEISHU_SESSION.proxies = {}


class FeishuRejected(ValueError):
    """The service explicitly declined the card."""


class FeishuThrottled(requests.RequestException, FeishuRejected):
    """The service explicitly declined the card due to rate limiting."""


@with_retry(max_retries=3, base_delay=5, exceptions=(FeishuThrottled,))
def _feishu_send_card(webhook: str, md: str, secret: str = "") -> None:
    req_mod = bu_attr("requests", requests)
    sess = bu_attr("_FEISHU_SESSION", _FEISHU_SESSION)
    redact_fn = bu_attr("redact_secrets", redact_secrets)
    body = json.dumps(bu_attr("_card_payload", _card_payload)(md, secret=secret), ensure_ascii=False).encode("utf-8")
    try:
        resp = sess.post(
            webhook, data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=30, allow_redirects=False,
        )
    except req_mod.RequestException as exc:
        raise req_mod.RequestException(redact_fn(str(exc))) from None
    if not resp.ok or 300 <= resp.status_code < 400:
        msg = redact_fn(f"飞书 HTTP {resp.status_code}: {resp.text[:300]}")
        if resp.status_code == 429:
            raise FeishuThrottled(msg)
        if 400 <= resp.status_code < 500:
            raise FeishuRejected(msg)
        raise req_mod.RequestException(msg)
    try:
        data = resp.json()
    except Exception:
        raise req_mod.RequestException(redact_fn(f"飞书返回非 JSON：{resp.text[:300]}"))
    code = data.get("code", data.get("StatusCode")) if isinstance(data, dict) else None
    if type(code) not in (int, str):
        raise req_mod.RequestException("飞书回执缺少有效业务状态码，送达结果未知")
    if code not in (0, "0"):
        msg = redact_fn(data.get("msg") or data.get("StatusMessage") or resp.text[:300])
        if str(code) in ("11232", "9499"):
            raise FeishuThrottled(f"飞书限流 code={code}：{msg}")
        raise FeishuRejected(f"飞书返回错误 code={code}：{msg}")


def send_feishu(text: str, webhook: str = "", secret: str | None = None) -> int:
    """把一份（已 sanitize_html 的）稿件推送到飞书自定义机器人，返回实际发出的条数。"""
    if not (text or "").strip():
        return 0

    os_mod = bu_attr("os", os)
    time_mod = bu_attr("time", time)
    default_hook = os_mod.getenv(FEISHU_WEBHOOK_ENV, "")
    hook = webhook or default_hook
    if not hook.startswith("http"):
        raise ValueError(
            f"未配置飞书 webhook（环境变量 {FEISHU_WEBHOOK_ENV}）——"
            "请在飞书群「设置 → 群机器人 → 添加机器人 → 自定义机器人」里取得地址")

    if secret is not None:
        sign_secret = secret.strip()
    elif not default_hook or hook == default_hook:
        sign_secret = os_mod.getenv(FEISHU_SECRET_ENV, "").strip()
    else:
        sign_secret = ""

    pages = bu_attr("paginate_feishu", paginate_feishu)(
        bu_attr("html_to_lark_md", html_to_lark_md)(text),
        secret=sign_secret,
    )
    send_card_fn = bu_attr("_feishu_send_card", _feishu_send_card)
    send_cards(hook, pages, sign_secret, send_card_fn,
               lambda: time_mod.sleep(_FEISHU_PAGE_GAP_S), FeishuRejected)
    return len(pages)
