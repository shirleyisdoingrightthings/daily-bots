"""Convert HTML/Markdown bot reports into structured Notion block trees."""

from __future__ import annotations

import html
import re
from pathlib import Path

from env_loader import read_env_value
from report_prefixes import strip_heading_instructions
from _notion import na_attr
from _notion.rich_text import (
    _bullet_block,
    _embed_block,
    _h_block,
    _num_block,
    _p_block,
    _strip_tags_plain,
    _table_block,
    _toggle_block,
    _toggle_heading_block,
)
from _notion.tables import (
    _bold_watchlist_tickers,
    _format_a_share_metric_cell,
    _format_us_metric_cell,
    _is_metadata_line,
    _is_star_line,
    _split_metric_row,
    _split_watchlist_row,
)

_H2_PREFIXES = ("🚀", "🔥", "❄️", "⚡", "🔭", "🎯", "🚦", "📰", "🔧", "一、", "二、", "三、", "四、")


def _is_standalone_headline_link(line: str) -> bool:
    """判断整行是否为独立的新闻标题链接（HTML <a> 或 Markdown [title](url)），用于区分正文句内引用"""
    s_no_hash = re.sub(r"^#{1,3}\s*", "", line.strip()).strip()
    return bool(
        re.match(
            r"^(?:<(?:b|strong)\b[^>]*>\s*)?<a\s+[^>]*href=[\"'][^\"']+[\"'][^>]*>.*?</a>(?:\s*</(?:b|strong)>)?$",
            s_no_hash,
            re.I,
        )
        or re.match(
            r"^(?:\*\*)?\[[^\]\n]+\]\((?:\([^()\s]*\)|[^()\s])+\)(?:\*\*)?$",
            s_no_hash,
        )
    )


def _is_news_headline_line(line: str) -> bool:
    """判断在 AI 产业日报 / 美股要闻 中该行是否为单条新闻标题行"""
    s = line.strip()
    if not s:
        return False
    s_no_hash = re.sub(r"^#{1,3}\s*", "", s).strip()
    plain = re.sub(r"^#{1,3}\s*", "", _strip_tags_plain(s)).strip()
    if not plain or len(plain) > 160:
        return False
    if plain.startswith(("⭐", "📄", "⚡", "📋", "📊", "🌅", "🇨🇳", "🐙", "🔥", "❄️", "🔭", "🎯", "🚦", "📎", "🚀", "📰", "🧭", "📐", "📈", "💰", "🌡", "🪙", "🇺🇸", "🌍", "·", "•", "-", "30秒速览")):
        return False
    if s.startswith("## "):
        return True
    if _is_standalone_headline_link(s):
        return True
    if s_no_hash.startswith(("<b>", "**")) and ("。" not in plain or len(plain) <= 45):
        return True
    return False


def _is_x_builder_topic_heading(line: str) -> bool:
    """判断在 X 热点 & AI Builder 中该行是否为分节标题（转为 heading_2）"""
    plain_clean = re.sub(r"^#{1,3}\s*", "", _strip_tags_plain(line)).strip()
    if not re.match(r"^\d+\.\s+\S", plain_clean) or len(plain_clean) > 100:
        return False
    if line.startswith(("# ", "## ", "### ")):
        return True
    line_no_a = re.sub(r"</?a\b[^>]*>", "", line, flags=re.I).strip()
    stripped_bold = re.sub(r"<\s*(?:b|strong)\b[^>]*>.*?</\s*(?:b|strong)\s*>", "", line_no_a, flags=re.I)
    stripped_bold = re.sub(r"\*\*[^*]+\*\*", "", stripped_bold).strip()
    return stripped_bold == ""


def _format_a_share_heading(plain_title: str) -> str:
    """将 A 股标题中的 2026年11月13日 统一规范为 2026-11-13"""
    def _repl(m):
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return re.sub(r"(\d{4})年(\d{1,2})月(\d{1,2})日", _repl, plain_title)


def _extract_numbered_body(line: str) -> str | None:
    """识别 1. / 1\\. 编号列表项，返回剥离编号后的富文本内容（保留内嵌 HTML 标签）"""
    m = re.match(r"^(\d{1,2})\\?\.\s+(.+)$", line)
    if m:
        return m.group(2).strip()
    m_b = re.match(r"^<(b|strong)>(\d{1,2})\\?\.\s+(.+)$", line, re.I)
    if m_b:
        return f"<{m_b.group(1)}>{m_b.group(3).strip()}"
    return None


def _is_h1_line(raw_l: str, p_no_b: str) -> bool:
    if raw_l.startswith("# "):
        return True
    return bool(
        re.match(
            r"^(?:🌅\s*|☀️\s*)?(?:📊\s*美股收盘|📋\s*(?:AI\s*产业日报|美股要闻)|🐙\s*GitHub|🔥\s*X\s*热点\s*&\s*AI\s*Builder|🛠️?\s*AI\s*Builder|🇨🇳\s*A\s*股(?:开盘前瞻|收盘复盘))",
            p_no_b,
        )
        and ((raw_l.startswith("<b>") and raw_l.endswith("</b>")) or raw_l.startswith(("📋", "📊", "🌅", "☀️", "🇨🇳")))
    )


def _maybe_append_embed_toggle(
    blocks: list[dict],
    h1_text: str,
    *,
    is_us: bool,
    in_us_news: bool,
    resolved_us_embed: str,
    inserted_us_embed: bool,
    is_a_share: bool,
    resolved_cn_embed: str,
    inserted_cn_embed: bool,
) -> tuple[bool, bool]:
    """Attach the collapsible real-time market embed right beneath matching H1 headers."""
    if is_us and not in_us_news and resolved_us_embed and not inserted_us_embed and "美股收盘" in h1_text:
        blocks.append(_toggle_block("📈 实时交互行情看板（点击展开）", [_embed_block(resolved_us_embed)]))
        inserted_us_embed = True
    elif is_a_share and resolved_cn_embed and not inserted_cn_embed and ("A股" in h1_text or "A 股" in h1_text):
        blocks.append(_toggle_block("📈 实时交互行情看板（点击展开）", [_embed_block(resolved_cn_embed)]))
        inserted_cn_embed = True
    return inserted_us_embed, inserted_cn_embed


def _try_consume_metric_table(
    lines: list[str],
    idx: int,
    *,
    is_us: bool,
    in_us_news: bool,
    is_a_share: bool,
) -> tuple[dict | None, int]:
    """Try merging consecutive top metric lines into a 2-column Notion table."""
    first_row = _split_metric_row(lines[idx].strip())
    if not first_row:
        return None, idx
    metric_rows = [first_row]
    j = idx + 1
    while j < len(lines):
        nxt = lines[j].strip()
        if not nxt:
            k = j + 1
            while k < len(lines) and not lines[k].strip():
                k += 1
            if k < len(lines) and _split_metric_row(lines[k].strip()):
                j = k
                continue
            break
        nxt_row = _split_metric_row(nxt)
        if not nxt_row:
            break
        metric_rows.append(nxt_row)
        j += 1
    if len(metric_rows) < 2:
        return None, idx
    if is_us and not in_us_news:
        metric_rows = [(k, _format_us_metric_cell(k, v)) for k, v in metric_rows]
    elif is_a_share:
        metric_rows = [(k, _format_a_share_metric_cell(k, v)) for k, v in metric_rows]
    return _table_block(metric_rows), j


def _try_consume_us_watchlist_table(lines: list[str], idx: int, line: str, plain_no_b: str) -> tuple[list[dict], int]:
    """Consume US AI watchlist heading and layer rows into a heading + 2-column table."""
    h2_txt = (
        plain_no_b
        if (line.startswith("<b>") and line.endswith("</b>") and line.count("<b>") == 1)
        else re.sub(r"^#{1,3}\s*", "", line).strip()
    )
    out = [_h_block(2, h2_txt)]
    wl_rows: list[tuple[str, str]] = []
    j = idx + 1
    while j < len(lines):
        nxt = lines[j].strip()
        if not nxt:
            k = j + 1
            while k < len(lines) and not lines[k].strip():
                k += 1
            if k < len(lines) and _split_watchlist_row(lines[k].strip()):
                j = k
                continue
            break
        w_row = _split_watchlist_row(nxt)
        if not w_row:
            break
        wl_rows.append(w_row)
        j += 1
    if len(wl_rows) >= 2:
        wl_rows = [(k, _bold_watchlist_tickers(v)) for k, v in wl_rows]
        out.append(_table_block(wl_rows, headers=("AI 自选股层级", "成分股收盘表现")))
        return out, j
    return out, idx + 1


def _try_consume_gh_toggle(lines: list[str], idx: int, plain_clean: str) -> tuple[list[dict], int]:
    """Consume a GitHub & HN recurring-repos section into a toggle heading_3 block."""
    toggle_children: list[dict] = []
    repo_count = 0
    j = idx + 1
    while j < len(lines):
        nxt = lines[j].strip()
        if not nxt:
            j += 1
            continue
        nxt_no_b = html.unescape(re.sub(r"</?(?:b|strong)>", "", nxt, flags=re.I)).strip()
        nxt_clean = re.sub(r"^#{1,3}\s*", "", nxt_no_b).strip()
        if nxt.startswith(("---", "━━━", "# ", "## ")) or any(
            nxt_clean.startswith(p) for p in ("🚀", "🔥", "📰", "⚡", "📊")
        ):
            break
        nxt_no_hash = re.sub(r"^#{1,3}\s*", "", nxt).strip()
        if re.match(r"^(?:<b>|\*\*)?\d+\.(?:</b>|\*\*)?\s*(?:<a\b|\[|<b\b|\*\*)", nxt_no_hash, re.I):
            repo_count += 1
            if len(nxt_clean) > 60 or "——" in nxt_clean:
                toggle_children.append(_bullet_block(nxt_no_hash))
            else:
                toggle_children.append(_h_block(3, nxt_no_hash))
        else:
            b_m = re.match(r"^(?:-\s+|[·•●▪]\s*)", nxt)
            if b_m:
                item_txt = nxt[b_m.end():].strip()
                item_plain = _strip_tags_plain(item_txt)
                if re.search(r"<a\b[^>]+href=", item_txt, re.I) or "github.com/" in item_txt or "（见 " in item_plain:
                    repo_count += 1
                toggle_children.append(_bullet_block(item_txt, color=("gray" if _is_metadata_line(item_plain) else None)))
            else:
                toggle_children.append(_p_block(nxt, color=("gray" if _is_metadata_line(nxt_clean) else None)))
        j += 1

    label_prefix = "🔁 持续霸榜熟面孔" if plain_clean.startswith("🔁") else "🔥 持续霸榜"
    toggle_title = f"{label_prefix}（共 {repo_count} 项，点击展开）" if repo_count else plain_clean
    out = [_toggle_heading_block(3, toggle_title, toggle_children[:60])]
    out.extend(toggle_children[60:])
    return out, j


def _handle_gh_line(lines: list[str], idx: int, line: str, plain_clean: str) -> tuple[dict | None, int]:
    """Handle GitHub & HN section headings, numbered H3 entries, and merged metadata lines."""
    if any(plain_clean.startswith(p) for p in ("🚀 一、", "🔥 一、", "🔥 二、", "📰 二、", "🚀 首次上榜")):
        return _h_block(2, plain_clean), idx + 1
    line_no_hash = re.sub(r"^#{1,3}\s*", "", line).strip()
    if re.match(r"^(?:<b>|\*\*)?\d+\.(?:</b>|\*\*)?\s*(?:<a\b|\[|<b\b|\*\*)", line_no_hash, re.I):
        return _h_block(3, line_no_hash), idx + 1
    if plain_clean.startswith("🏷️"):
        k = idx + 1
        while k < len(lines) and not lines[k].strip():
            k += 1
        if k < len(lines):
            nxt_raw = lines[k].strip()
            nxt_clean = _strip_tags_plain(nxt_raw).strip()
            if nxt_clean.startswith("🛠️"):
                return _p_block(f"{line}  ｜  {nxt_raw}", color="gray"), k + 1
    return None, idx


def _handle_ai_news_line(
    blocks: list[dict],
    line: str,
    plain_clean: str,
    *,
    in_details: bool,
    pending_star_line: str | None,
) -> tuple[bool, bool, str | None]:
    """Handle star lines, headline H2s, and `📄 The Details` lines for AI Daily / US News."""
    if _is_star_line(line):
        if pending_star_line:
            blocks.append(_p_block(pending_star_line, color="gray"))
        return True, False, line

    if (not in_details or line.startswith("## ") or _is_standalone_headline_link(line)) and _is_news_headline_line(line):
        title_for_h2 = re.sub(r"^#{1,3}\s*", "", line).strip()
        blocks.append(_h_block(2, title_for_h2))
        if pending_star_line:
            blocks.append(_p_block(pending_star_line, color="gray"))
        return True, False, None

    if pending_star_line:
        blocks.append(_p_block(pending_star_line, color="gray"))
        pending_star_line = None

    if re.match(r"^(?:<b>|\*\*)?📄\s*The\s*Details[:：]?(?:</b>|\*\*)?$", plain_clean, re.I):
        return True, True, None

    if plain_clean.startswith("📄"):
        stripped_det = re.sub(
            r"^(?:<(?:b|strong)>)?\s*📄\s*The\s*Details[:：]\s*(?:</(?:b|strong)>)?",
            lambda m: "<b>" if re.match(r"^<(?:b|strong)>", m.group(0), re.I) and not re.search(r"</(?:b|strong)>$", m.group(0), re.I) else "",
            line,
            flags=re.I,
        ).strip()
        if stripped_det:
            blocks.append(_p_block(stripped_det))
        return True, True, None

    return False, in_details, pending_star_line


def _default_embed_url(var_name: str) -> str:
    shared_dir = Path(__file__).resolve().parent.parent
    repo_root = shared_dir.parent
    extra = (
        (repo_root / "us stock bot" / ".env",)
        if var_name == "US_STOCK_NOTION_EMBED_URL"
        else ((repo_root / "a-share-bot" / ".env",) if var_name == "A_SHARE_NOTION_EMBED_URL" else ())
    )
    u = read_env_value(
        var_name,
        dotenv_paths=(shared_dir / ".env", repo_root / ".env", *extra),
    )
    return u if u.lower().startswith(("http://", "https://")) else ""


def convert_to_blocks(
    content: str,
    source: str = "",
    *,
    us_embed_url: str | None = None,
    cn_embed_url: str | None = None,
) -> list[dict]:
    """将稿件转换为 Notion Blocks 结构，并按信源优化指标表格、折叠区与目录层级（正文不使用 Callout 框）"""
    blocks: list[dict] = []
    lines = content.splitlines()
    is_gh = ("GitHub & HN" in source)
    is_ai_daily = ("AI 产业日报" in source)
    is_us = ("美股" in source)
    is_a_share = ("A股" in source)
    is_x_or_builder = ("X 热点" in source or "AI Builder" in source)

    us_fn = na_attr("get_us_embed_url", lambda: _default_embed_url("US_STOCK_NOTION_EMBED_URL"))
    cn_fn = na_attr("get_cn_embed_url", lambda: _default_embed_url("A_SHARE_NOTION_EMBED_URL"))
    resolved_us_embed = ((us_fn() if us_fn else "") if us_embed_url is None else (us_embed_url or "")) if is_us else ""
    resolved_cn_embed = ((cn_fn() if cn_fn else "") if cn_embed_url is None else (cn_embed_url or "")) if is_a_share else ""

    inserted_us_embed = False
    inserted_cn_embed = False
    in_us_news = False
    in_details = False
    in_sector_section = False
    seen_gh_content = False
    pending_star_line: str | None = None
    has_x_builder_items = is_x_or_builder and any(
        _is_x_builder_topic_heading(l.strip()) for l in lines if l.strip()
    )
    seen_first_topic = False

    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        if not line:
            i += 1
            continue

        plain_no_b = html.unescape(re.sub(r"</?(?:b|strong)>", "", line, flags=re.I)).strip()
        plain_clean = re.sub(r"^#{1,3}\s*", "", plain_no_b).strip()

        if is_us and re.match(r"^(?:#\s*)?(?:<b>)?📋\s*美股要闻", plain_no_b):
            in_us_news = True
            in_details = False
            in_sector_section = False

        if is_gh and not seen_gh_content and re.match(r"^🐙\s*GitHub\s+(?:Trending|Weekly)", plain_clean, re.I):
            i += 1
            continue

        if is_ai_daily and re.match(r"^📋\s*AI\s*产业日报", plain_clean):
            i += 1
            continue

        if is_x_or_builder:
            if re.match(r"^(?:🔥\s*X\s*热点\s*&\s*AI\s*Builder|🛠\uFE0F?\s*AI\s*Builder)", plain_clean):
                i += 1
                continue
            is_topic_h2 = _is_x_builder_topic_heading(line)
            if is_topic_h2 or (plain_clean.startswith("⚡") and "30秒速览" not in plain_clean) or line.startswith(("---", "━━━")):
                seen_first_topic = True
            elif has_x_builder_items and not seen_first_topic:
                i += 1
                continue
            if is_topic_h2:
                blocks.append(_h_block(2, re.sub(r"^#{1,3}\s*", "", line).strip()))
                i += 1
                continue

        if line.startswith("---") or line.startswith("━━━"):
            if pending_star_line:
                blocks.append(_p_block(pending_star_line, color="gray"))
                pending_star_line = None
            in_details = False
            in_sector_section = False
            seen_gh_content = True
            blocks.append({"object": "block", "type": "divider", "divider": {}})
            i += 1
            continue

        if "30秒速览" in plain_no_b and (line.startswith(("<b>", "#", ">", "⚡", "30秒速览", "**")) or re.match(r"^#{1,3}\s*⚡?\s*30秒速览", line)):
            i += 1
            while i < len(lines) and (
                re.match(r"^(?:[-*]\s+|[•·●▪>])", lines[i].strip()) or not lines[i].strip()
            ):
                i += 1
            continue

        if is_a_share or (is_us and not in_us_news):
            tbl_blk, next_i = _try_consume_metric_table(
                lines, i, is_us=is_us, in_us_news=in_us_news, is_a_share=is_a_share
            )
            if tbl_blk is not None:
                blocks.append(tbl_blk)
                i = next_i
                continue

        if is_us and not in_us_news and plain_clean.startswith("🍰") and ("自选股明细" in plain_clean or "自选股追踪" in plain_clean) and not _split_metric_row(line):
            wl_blocks, i = _try_consume_us_watchlist_table(lines, i, line, plain_no_b)
            blocks.extend(wl_blocks)
            continue

        if (is_a_share or (is_us and not in_us_news)) and plain_clean.startswith(("🎯", "🚦")) and not re.match(r"^(?:-\s+|[·•●▪]\s*)", line):
            in_sector_section = False
            h2_txt = plain_no_b if (line.startswith("<b>") and line.endswith("</b>") and line.count("<b>") == 1) else re.sub(r"^#{1,3}\s*", "", line).strip()
            blocks.append(_h_block(2, strip_heading_instructions(h2_txt)))
            i += 1
            continue

        if is_gh and (plain_clean.startswith("🔥 持续霸榜") or plain_clean.startswith("🔁 持续霸榜")):
            seen_gh_content = True
            gh_toggles, i = _try_consume_gh_toggle(lines, i, plain_clean)
            blocks.extend(gh_toggles)
            continue

        if is_gh:
            seen_gh_content = True
            gh_blk, next_i = _handle_gh_line(lines, i, line, plain_clean)
            if gh_blk is not None:
                blocks.append(gh_blk)
                i = next_i
                continue

        if is_ai_daily or (is_us and in_us_news):
            handled, in_details, pending_star_line = _handle_ai_news_line(
                blocks, line, plain_clean, in_details=in_details, pending_star_line=pending_star_line
            )
            if handled:
                i += 1
                continue

        if line.startswith("### "):
            blocks.append(_h_block(3, line[4:].strip()))
            i += 1
            continue
        if line.startswith("## "):
            h2_txt = line[3:].strip()
            h2_plain = _strip_tags_plain(h2_txt)
            if is_a_share or (is_us and not in_us_news):
                if h2_plain.startswith(("🔥", "❄️")):
                    in_sector_section = True
                elif h2_plain.startswith(("🔭", "🎯", "🚦", "⚡")):
                    in_sector_section = False
                    h2_txt = strip_heading_instructions(h2_txt)
            blocks.append(_h_block(2, h2_txt))
            i += 1
            continue
        if line.startswith("# "):
            in_sector_section = False
            h1_text = _format_a_share_heading(line[2:].strip()) if is_a_share else line[2:].strip()
            blocks.append(_h_block(1, h1_text))
            inserted_us_embed, inserted_cn_embed = _maybe_append_embed_toggle(
                blocks, h1_text,
                is_us=is_us, in_us_news=in_us_news, resolved_us_embed=resolved_us_embed,
                inserted_us_embed=inserted_us_embed, is_a_share=is_a_share,
                resolved_cn_embed=resolved_cn_embed, inserted_cn_embed=inserted_cn_embed,
            )
            i += 1
            continue

        if _is_h1_line(line, plain_no_b):
            in_sector_section = False
            h1_text = _format_a_share_heading(plain_no_b) if is_a_share else plain_no_b
            blocks.append(_h_block(1, h1_text))
            inserted_us_embed, inserted_cn_embed = _maybe_append_embed_toggle(
                blocks, h1_text,
                is_us=is_us, in_us_news=in_us_news, resolved_us_embed=resolved_us_embed,
                inserted_us_embed=inserted_us_embed, is_a_share=is_a_share,
                resolved_cn_embed=resolved_cn_embed, inserted_cn_embed=inserted_cn_embed,
            )
            i += 1
            continue

        if line.startswith("<b>") and line.endswith("</b>") and line.count("<b>") == 1 and any(plain_no_b.startswith(p) for p in _H2_PREFIXES):
            h2_out = plain_no_b
            if is_a_share or (is_us and not in_us_news):
                if plain_no_b.startswith(("🔥", "❄️")) or (is_a_share and plain_no_b.startswith("⚡") and "看点" in plain_no_b):
                    in_sector_section = True
                elif plain_no_b.startswith(("🔭", "🎯", "🚦", "⚡")):
                    in_sector_section = False
                    h2_out = strip_heading_instructions(plain_no_b)
            blocks.append(_h_block(2, h2_out))
            i += 1
            continue

        if (
            in_sector_section
            and (is_a_share or (is_us and not in_us_news))
            and re.match(r"^\d+\\?\.\s+\S", plain_clean)
        ):
            if (
                len(plain_clean) <= 80
                and "—" not in plain_clean
                and not re.search(r"[:：]\s*\S{8,}", plain_clean)
            ):
                blocks.append(_h_block(3, re.sub(r"^#{1,3}\s*", "", line).strip()))
            else:
                blocks.append(_p_block(line))
            i += 1
            continue

        bullet_m = re.match(r"^(?:-\s+|[·•●▪]\s*)", line)
        if bullet_m:
            item_txt = line[bullet_m.end():].strip()
            item_plain = _strip_tags_plain(item_txt)
            # Defensive fold: if a ruler bullet ends with an empty colon and is followed by
            # bare index lines (e.g. "标普：... / 纳指：... / 罗素..."), inline them cleanly.
            if (
                (is_us or is_a_share)
                and re.match(r"^📏\s*客观价位标尺[:：]$", item_plain)
            ):
                folded: list[str] = []
                k = i + 1
                while k < len(lines):
                    nxt_raw = lines[k].strip()
                    if not nxt_raw:
                        break
                    if re.match(r"^(?:-\s+|[·•●▪]\s*|#|<h|<b>\s*[🔥❄️⚡🔭🎯🚦🍰])", nxt_raw):
                        break
                    nxt_plain = _strip_tags_plain(nxt_raw)
                    if re.match(r"^(?:标普|纳指|纳斯达克|罗素|上证|创业板|科创)", nxt_plain):
                        folded.append(nxt_raw)
                        k += 1
                    else:
                        break
                if folded:
                    item_txt = f"{item_txt}{' | '.join(folded)}"
                    item_plain = _strip_tags_plain(item_txt)
                    i = k - 1
            blk = _bullet_block(item_txt, color=("gray" if _is_metadata_line(item_plain) else None))
            is_indented_sub = bool(re.match(r"^(?:  +|\t+)(?:-\s+|[·•●▪]\s*)", raw))
            if is_indented_sub and blocks and blocks[-1]["type"] == "bulleted_list_item":
                parent_children = blocks[-1]["bulleted_list_item"].setdefault("children", [])
                parent_children.append(blk)
            else:
                blocks.append(blk)
            i += 1
            continue

        num_txt = _extract_numbered_body(line)
        if num_txt is not None:
            num_plain = _strip_tags_plain(num_txt)
            blocks.append(_num_block(num_txt, color=("gray" if _is_metadata_line(num_plain) else None)))
            i += 1
            continue

        blocks.append(_p_block(line, color=("gray" if _is_metadata_line(plain_clean) else None)))
        i += 1

    if pending_star_line:
        blocks.append(_p_block(pending_star_line, color="gray"))

    cleaned_body: list[dict] = []
    for b in blocks:
        if b["type"] == "divider":
            if not cleaned_body or cleaned_body[-1]["type"] in ("divider", "heading_1"):
                continue
        cleaned_body.append(b)
    while cleaned_body and cleaned_body[-1]["type"] == "divider":
        cleaned_body.pop()

    return cleaned_body
