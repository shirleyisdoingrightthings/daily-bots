"""Inline HTML/Markdown rich_text parser, CJK spacing, and Notion block constructors."""

from __future__ import annotations

import calendar
import html
import re
from urllib.parse import urlparse

from _notion import TEXT_LIMIT, na_attr

INLINE_RE = re.compile(
    r"(?P<code>`[^`\n]+`)"
    r"|(?P<bold_link>\*\*\[[^\]\n]+\]\((?:\([^()\s]*\)|[^()\s])+\)\*\*)"
    r"|(?P<html_link><a\s+[^>]*?href=[\"'](?P<href>[^\"']+)[\"'][^>]*>(?P<anchor>.*?)</a>)"
    r"|(?P<link>\[[^\]\n]+\]\((?:\([^()\s]*\)|[^()\s])+\))"
    r"|(?P<bold>\*\*.+?\*\*)"
    r"|(?P<html_bold></?(?:b|strong)>)"
    r"|(?P<html_italic></?(?:i|em)>)",
    re.IGNORECASE,
)

_RESIDUAL_TAG_RE = re.compile(r"</?(?:b|strong|i|em|code|a)(?:\s+[^<>]*)?>", re.I)
_KNOWN_HTML_TAG_RE = re.compile(
    r"</?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|br|span|div|p|table|tr|td|th|colgroup|col|blockquote|tg-spoiler)(?:\s+[^<>]*)?>",
    re.I,
)


def _valid_http_url(url: str) -> str | None:
    """校验严格合法的 http/https URL（禁止空白字符与空主机名，防止触发 Notion HTTP 400）。"""
    u = (url or "").strip()
    if not u or re.search(r"\s", u):
        return None
    try:
        parsed = urlparse(u)
        if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
            return u
    except Exception:
        return None
    return None


def add_cjk_spacing(text: str) -> str:
    """在中文汉字与数字/英文字母/Ticker/半角括号之间自动补齐 1 个半角空格（不破坏 URL、HTML 标签与 #标签）。"""
    if not text:
        return text
    parts = re.split(r"(<[^>]+>|https?://[^\s<>\"'）)]+|#[A-Za-z0-9\u4e00-\u9fff_-]+)", text)
    out = []
    for idx, seg in enumerate(parts):
        if idx % 2 == 1 or not seg:
            out.append(seg)
            continue
        seg = re.sub(r"([\u4e00-\u9fff])([A-Za-z0-9$%★]|(?<![A-Za-z0-9])[+-]\d)", r"\1 \2", seg)
        seg = re.sub(r"([A-Za-z0-9%])([\u4e00-\u9fff])", r"\1 \2", seg)
        seg = re.sub(r"([\u4e00-\u9fff])\(([A-Za-z0-9+\-$%])", r"\1 (\2", seg)
        seg = re.sub(r"([A-Za-z0-9%])\)([\u4e00-\u9fff])", r"\1) \2", seg)
        seg = re.sub(r"([A-Za-z0-9])\(([+-]\d)", r"\1 (\2", seg)
        seg = re.sub(r"(?<=[^\s]) {2,}", " ", seg)
        out.append(seg)
    return "".join(out)


def _clean_text(s: str) -> str:
    s = re.sub(r"&amp;(?:amp;)+", "&amp;", s or "")
    s = re.sub(r"(\d+)\\\.", r"\1.", s)
    return html.unescape(_RESIDUAL_TAG_RE.sub("", s))


def _text_items(
    content: str,
    *,
    bold: bool = False,
    italic: bool = False,
    code: bool = False,
    color: str | None = None,
    link: str | None = None,
) -> list:
    if not content:
        return []
    if not code:
        content = add_cjk_spacing(content)
    limit = na_attr("TEXT_LIMIT", TEXT_LIMIT)
    items = []
    chunks = [content[i : i + limit] for i in range(0, len(content), limit)]
    for chunk in chunks:
        item = {"type": "text", "text": {"content": chunk}}
        if link:
            item["text"]["link"] = {"url": link}
        annotations = {}
        if bold:
            annotations["bold"] = True
        if italic:
            annotations["italic"] = True
        if code:
            annotations["code"] = True
        if color and color != "default":
            annotations["color"] = color
        if annotations:
            item["annotations"] = annotations
        items.append(item)
    return items


def rich_text(
    text: str,
    *,
    default_bold: bool = False,
    default_italic: bool = False,
    default_color: str | None = None,
) -> list:
    """把行内 Markdown 与受控 HTML 转换为 Notion rich_text"""
    parts = []
    pos = 0
    bold_depth = italic_depth = 0
    for m in INLINE_RE.finditer(text):
        bold = default_bold or bold_depth > 0
        italic = default_italic or italic_depth > 0
        if m.start() > pos:
            parts += _text_items(
                _clean_text(text[pos : m.start()]),
                bold=bold,
                italic=italic,
                color=default_color,
            )
        kind = m.lastgroup
        raw = m.group()
        if kind == "code":
            parts += _text_items(
                html.unescape(raw[1:-1]),
                bold=bold,
                italic=italic,
                code=True,
                color=default_color,
            )
        elif kind == "bold_link":
            match = re.match(r"\*\*\[([^\]\n]+)\]\(((?:\([^()\s]*\)|[^()\s])+)\)\*\*", raw)
            if match:
                label, url = match.groups()
                valid_url = _valid_http_url(url)
                parts += _text_items(html.unescape(label), bold=True, italic=italic, color=default_color, link=valid_url)
        elif kind == "bold":
            inner = raw[2:-2]
            if re.search(r"<a\s|<(?:i|em)\b|`[^`\n]+`|\[[^\]\n]+\]\((?:\([^()\s]*\)|[^()\s])+\)", inner, re.I):
                parts += rich_text(inner, default_bold=True, default_italic=italic, default_color=default_color)
            else:
                parts += _text_items(_clean_text(inner), bold=True, italic=italic, color=default_color)
        elif kind == "html_bold":
            bold_depth = max(0, bold_depth - 1) if raw.startswith("</") else bold_depth + 1
        elif kind == "html_italic":
            italic_depth = max(0, italic_depth - 1) if raw.startswith("</") else italic_depth + 1
        elif kind == "link":
            match = re.match(r"\[([^\]\n]+)\]\(((?:\([^()\s]*\)|[^()\s])+)\)", raw)
            if match:
                label, url = match.groups()
                valid_url = _valid_http_url(url)
                parts += _text_items(html.unescape(label), bold=bold, italic=italic, color=default_color, link=valid_url)
        elif kind == "html_link":
            href = html.unescape(m.group("href")).strip()
            anchor = m.group("anchor")
            is_bold = bold or bool(re.search(r"<\s*(?:b|strong)\b", anchor, re.I))
            is_italic = italic or bool(re.search(r"<\s*(?:i|em)\b", anchor, re.I))
            clean_anchor = html.unescape(_KNOWN_HTML_TAG_RE.sub("", anchor)).strip()
            valid_href = _valid_http_url(href)
            parts += _text_items(clean_anchor or href, bold=is_bold, italic=is_italic, color=default_color, link=valid_href)
        pos = m.end()
    if pos < len(text):
        parts += _text_items(_clean_text(text[pos:]), bold=default_bold or bold_depth > 0,
                             italic=default_italic or italic_depth > 0, color=default_color)
    return parts or _text_items(_clean_text(text), bold=default_bold, italic=default_italic, color=default_color)


def _strip_tags_plain(s: str) -> str:
    """将受控 HTML / Markdown 链接剥离为可读纯文本（保留正文中的 `< 3850 ... > 35%` 数学比较符）"""
    s = re.sub(r"<a\s+[^>]*?href=[\"'][^\"']+[\"'][^>]*>(.*?)</a>", r"\1", s or "", flags=re.I | re.S)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = _KNOWN_HTML_TAG_RE.sub("", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"(\d+)\\\.", r"\1.", s)
    return html.unescape(s).strip()


def _join_clauses(clauses: list[str], max_chars: int = 1400) -> str:
    """完整分句拼接，严格避免截断在半句话中间"""
    cleaned = []
    for c in clauses:
        t = re.sub(r"\s+", " ", (c or "")).strip().rstrip("；;。")
        if t:
            cleaned.append(t)
    if not cleaned:
        return ""
    out_parts = []
    cur_len = 0
    for c in cleaned:
        add_len = len(c) + (1 if out_parts else 0)
        if out_parts and cur_len + add_len > max_chars:
            break
        out_parts.append(c)
        cur_len += add_len
    res = "；".join(out_parts)
    if len(res) > max_chars:
        cut = res[:max_chars]
        for sep in ("；", "。", "，", " "):
            idx = cut.rfind(sep)
            if idx >= max_chars // 2:
                cut = cut[:idx]
                break
        res = cut.rstrip("；，, ")
    return res + "。" if res and not res.endswith(("。", "！", "？")) else res


_CIRCLED_NUMS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"


def _circled(idx: int) -> str:
    return _CIRCLED_NUMS[idx] if 0 <= idx < len(_CIRCLED_NUMS) else f"{idx + 1}."


_MMDD_RE = re.compile(r"(?<![\d.\-])(\d{1,2})(?:-|(?:\s*月\s*))(\d{1,2})(?:\s*日)?(?![\d.％%\-])")
_DATE_PREFIX_RE = re.compile(r"^(?P<dt>(?:\d{1,2}-\d{1,2})|(?:\d{1,2}\s*月\s*\d{1,2}\s*日))\s*(?P<body>.+)$")


def _normalize_date_prefix(dt: str) -> str:
    m_cn = re.match(r"^(\d{1,2})\s*月\s*(\d{1,2})\s*日$", dt.strip())
    if m_cn:
        return f"{int(m_cn.group(1))} 月 {int(m_cn.group(2))} 日"
    return dt.strip()


def _event_dates(text: str):
    for month_str, day_str in _MMDD_RE.findall(text or ""):
        month, day = int(month_str), int(day_str)
        if 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2000, month)[1]:
            yield month, day


def _spans_new_year(text: str) -> bool:
    # These calendars describe the next few sessions. Widely separated month
    # numbers belong to opposite sides of January in the same forecast window.
    months = [month for month, _ in _event_dates(text)]
    return bool(months) and max(months) - min(months) > 6


def _earliest_mmdd(s: str, *, spans_new_year: bool | None = None) -> tuple[int, int]:
    if spans_new_year is None:
        spans_new_year = _spans_new_year(s)
    return min(((month + 12 if spans_new_year and month <= 6 else month, day)
                for month, day in _event_dates(s)), default=(99, 99))


def _sort_dated_events(items: list[str]) -> list[str]:
    """按短期事件日历排序，跨年时年末优先，同日盘前优先，无日期排后。"""
    spans_new_year = _spans_new_year(" | ".join(items))

    def _key(s: str) -> tuple:
        t_rank = 0 if "盘前" in s else (2 if "盘后" in s else 1)
        return (_earliest_mmdd(s, spans_new_year=spans_new_year), t_rank, s)
    return sorted(items, key=_key)


def _merge_same_day_events(items: list[str], *, inner_sep: str = "、", group_sep: str = "、") -> str:
    """将按日期排好序的事件合并同日重复日期前缀。"""
    ordered = _sort_dated_events(items)
    groups: list[tuple[str, list[str]]] = []
    for raw in ordered:
        txt = re.sub(r"([\u4e00-\u9fff])\s*\bCore\s+PCE(?:\s+Price\s+Index|\s+Prices)?\b", r"\1核心 PCE", raw.strip(), flags=re.I)
        txt = re.sub(r"\bCore\s+PCE(?:\s+Price\s+Index|\s+Prices)?\b", "核心 PCE", txt, flags=re.I)
        m = _DATE_PREFIX_RE.match(txt)
        if m:
            dt, body = _normalize_date_prefix(m.group("dt")), m.group("body").strip()
            if groups and groups[-1][0] == dt:
                groups[-1][1].append(body)
            else:
                groups.append((dt, [body]))
        else:
            groups.append(("", [txt]))
    rendered = []
    for dt, bodies in groups:
        if not dt:
            rendered.append(inner_sep.join(bodies))
        else:
            merged_bodies = []
            prev_sess = ""
            for b in bodies:
                ms = re.match(r"^(盘前|盘后)\s*(.+)$", b)
                if ms and ms.group(1) == prev_sess:
                    merged_bodies.append(ms.group(2).strip())
                else:
                    prev_sess = ms.group(1) if ms else ""
                    merged_bodies.append(b)
            sep_after_dt = "" if (dt.endswith("日") and merged_bodies and merged_bodies[0].startswith(("盘前", "盘后"))) else " "
            rendered.append(f"{dt}{sep_after_dt}{inner_sep.join(merged_bodies)}")
    return group_sep.join(rendered)


def _p_block(text: str, *, bold: bool = False, italic: bool = False, color: str | None = None) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": rich_text(text, default_bold=bold, default_italic=italic, default_color=color)},
    }


def _h_block(level: int, text: str) -> dict:
    htype = f"heading_{level}"
    return {"object": "block", "type": htype, htype: {"rich_text": rich_text(text)}}


def _bullet_block(text: str, *, bold: bool = False, color: str | None = None) -> dict:
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {"rich_text": rich_text(text, default_bold=bold, default_color=color)},
    }


def _num_block(text: str, *, color: str | None = None) -> dict:
    return {
        "object": "block",
        "type": "numbered_list_item",
        "numbered_list_item": {"rich_text": rich_text(text, default_color=color)},
    }


def _toggle_block(title_text: str, children: list[dict]) -> dict:
    return {
        "object": "block",
        "type": "toggle",
        "toggle": {
            "rich_text": rich_text(title_text, default_bold=True),
            "children": children,
        },
    }


def _toggle_heading_block(level: int, title_text: str, children: list[dict]) -> dict:
    htype = f"heading_{level}"
    return {
        "object": "block",
        "type": htype,
        htype: {
            "rich_text": rich_text(title_text),
            "is_toggleable": True,
            "children": children,
        },
    }


def _embed_block(url: str) -> dict:
    return {
        "object": "block",
        "type": "embed",
        "embed": {"url": url},
    }


def _table_block(rows: list[tuple[str, str]], headers: tuple[str, str] = ("指标维度", "核心数据与状态")) -> dict:
    def _row(col1: str, col2: str, *, bold_col1: bool = True, bold_all: bool = False) -> dict:
        return {
            "object": "block",
            "type": "table_row",
            "table_row": {
                "cells": [
                    rich_text(col1, default_bold=(bold_col1 or bold_all)),
                    rich_text(col2, default_bold=bold_all),
                ]
            },
        }

    children = [_row(headers[0], headers[1], bold_all=True)] + [_row(k, v) for k, v in rows]
    return {
        "object": "block",
        "type": "table",
        "table": {
            "table_width": 2,
            "has_column_header": True,
            "has_row_header": False,
            "children": children,
        },
    }


def _count_blocks_recursive(block: dict) -> int:
    btype = block.get("type", "")
    inner = block.get(btype) or {}
    children = inner.get("children") or []
    return 1 + sum(_count_blocks_recursive(c) for c in children)


def _chunk_blocks_by_count(blocks: list[dict], max_blocks: int = 80) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    cur_count = 0
    for b in blocks:
        b_count = _count_blocks_recursive(b)
        if cur and (cur_count + b_count > max_blocks or len(cur) >= max_blocks):
            chunks.append(cur)
            cur = []
            cur_count = 0
        cur.append(b)
        cur_count += b_count
    if cur:
        chunks.append(cur)
    return chunks
