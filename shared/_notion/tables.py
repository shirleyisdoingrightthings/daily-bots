"""Notion metric & watchlist table row splitting, cell formatting, and fit-width updates."""

from __future__ import annotations

import re

from report_prefixes import MARKET_METRIC_LABELS, SOURCE_LINK_PREFIXES, STORY_METADATA_PREFIXES
from _notion import TABLE_PAGE_WIDTH_PX
from _notion.rich_text import _circled, _earliest_mmdd, _merge_same_day_events, _spans_new_year, _strip_tags_plain

_METRIC_PREFIXES = tuple(MARKET_METRIC_LABELS)
_WATCHLIST_LAYER_PREFIXES = ("⚡", "🔌", "🏗", "🧠", "🚀")
_META_PREFIXES = (*STORY_METADATA_PREFIXES, *SOURCE_LINK_PREFIXES, "素材：")


def _is_star_line(line: str) -> bool:
    plain = _strip_tags_plain(line).strip()
    return bool(re.match(r"^⭐+(?:\s+#\S+.*)?$", plain))


def _is_metadata_line(plain_clean: str) -> bool:
    return plain_clean.startswith(_META_PREFIXES) or _is_star_line(plain_clean)


def _bold_watchlist_tickers(val: str) -> str:
    """为 AI 自选股明细行中的 Ticker 代码自动加粗（如 CEG 235.28 -> <b>CEG</b> 235.28）。"""
    if not val:
        return val
    parts = [p.strip() for p in val.split("|") if p.strip()]
    out = []
    for p in parts:
        if p.startswith("<b>"):
            out.append(p)
        else:
            out.append(re.sub(r"^([A-Z]{1,5}(?:\.[A-Z])?)(?=\s)", r"<b>\1</b>", p))
    return " | ".join(out)


def _format_us_metric_cell(label: str, val: str) -> str:
    """将美股核心指标表右侧单元格按语义拆分为圆圈序号 ①②③ 分区，增强 Notion 表格阅读区分度。"""
    if not val or "\n" in val:
        return val

    def _num_lines(raw_lines: list[str]) -> str:
        return "\n".join(f"{_circled(i)} {ln}" for i, ln in enumerate(raw_lines))

    if "核心指数" in label:
        parts = [p.strip() for p in val.split("|") if p.strip()]
        if len(parts) >= 5:
            eq, rates, comm, other = [], [], [], []
            for p in parts:
                if any(k in p for k in ("标普", "纳斯达克", "纳指", "道琼斯", "道指", "罗素")):
                    eq.append(p)
                elif any(k in p for k in ("美债", "2s10s", "TIPS", "BEI", "MOVE", "VIX", "美元", "USD/JPY", "日元", "实际利率")):
                    rates.append(p)
                elif any(k in p for k in ("伦敦金", "黄金", "原油", "布油", "比特币", "BTC")):
                    comm.append(p)
                else:
                    other.append(p)
            lines = []
            if eq:
                lines.append("股指：" + " | ".join(eq))
            if rates:
                lines.append("利率与波动：" + " | ".join(rates))
            if comm:
                lines.append("大宗与加密：" + " | ".join(comm))
            if other:
                lines.append("其他：" + " | ".join(other))
            if len(lines) >= 2:
                return _num_lines(lines)

    if "市场宽度" in label or "宽度与信用" in label:
        head, diag = (val.split("—", 1)[0].strip(), val.split("—", 1)[1].strip()) if "—" in val else (val, "")
        parts = [p.strip() for p in head.split("|") if p.strip()]
        breadth, gauges = [], []
        for p in parts:
            if any(k in p for k in ("半导体", "SOX", "高收益债", "HYG", "IEI", "信用")):
                gauges.append(p)
            else:
                breadth.append(p)
        lines = []
        if breadth:
            lines.append("广度：" + " | ".join(breadth))
        if gauges:
            lines.append("风向标：" + " | ".join(gauges))
        if diag:
            lines.append("诊断：" + diag)
        if len(lines) >= 2:
            return _num_lines(lines)

    if "趋势" in label or "乖离率" in label:
        head, judge = (val.split("—", 1)[0].strip(), val.split("—", 1)[1].strip()) if "—" in val else (val, "")
        parts = [p.strip() for p in head.split("|") if p.strip()]
        lines = []
        for p in parts:
            m_idx = re.match(r"^(标普\s*500|纳斯达克|纳指|道琼斯|道指|罗素\s*2000(?:\s*\(IWM\))?)\s+(.+)$", p)
            if m_idx:
                lines.append(f"{m_idx.group(1)}：{m_idx.group(2)}")
            else:
                lines.append(p)
        if judge:
            lines.append(f"短线判定：{judge}")
        if len(lines) >= 2:
            return _num_lines(lines)

    if "加密货币" in label:
        parts = [p.strip() for p in val.split("|") if p.strip()]
        mood, perp_p, coins = [], [], []
        for p in parts:
            if any(k in p for k in ("永续杠杆", "资金费率", "费率", "OI 24h", "币本位OI")):
                perp_p.append(re.sub(r"^永续杠杆[:：\s]*", "", p))
            elif any(k in p for k in ("恐贪", "总市值", "市占率")):
                mood.append(p)
            else:
                coins.append(p)
        lines = []
        if mood:
            lines.append("情绪与结构：" + " | ".join(mood))
        if perp_p:
            lines.append("永续杠杆：" + " | ".join(perp_p))
        if coins:
            lines.append("主流币 (24h)：" + " | ".join(coins))
        if len(lines) >= 2:
            return _num_lines(lines)

    if "Financial Events" in label or "事件" in label:
        _ev_next = r"(?=\s*\|\s*(?:当日宏观实际|宏观日程|财报预告)[:：]|$)"
        act_m = re.search(rf"当日宏观实际[:：]\s*(.+?){_ev_next}", val)
        earn_m = re.search(rf"财报预告[:：]\s*(.+?){_ev_next}", val)
        macro_m = re.search(rf"宏观日程[:：]\s*(.+?){_ev_next}", val)
        spans_new_year = _spans_new_year(val)
        blocks_dated: list[tuple[tuple[int, int], str]] = []
        if act_m:
            blocks_dated.append(((0, 0), f"当日实际与休市：{act_m.group(1).strip()}"))
        if macro_m:
            m_items = [x.strip() for x in re.split(r"\s*[|｜·]\s*", macro_m.group(1)) if x.strip()]
            m_str = _merge_same_day_events(m_items, inner_sep="、", group_sep=" | ")
            blocks_dated.append((_earliest_mmdd(m_str, spans_new_year=spans_new_year), f"宏观日程：{m_str}"))
        if earn_m:
            e_items = [x.strip() for x in re.split(r"\s*[|｜·]\s*", earn_m.group(1)) if x.strip()]
            e_str = _merge_same_day_events(e_items, inner_sep="、", group_sep=" | ")
            blocks_dated.append((_earliest_mmdd(e_str, spans_new_year=spans_new_year), f"财报预告：{e_str}"))
        if len(blocks_dated) >= 2:
            blocks_dated.sort(key=lambda x: x[0])
            return _num_lines([txt for _, txt in blocks_dated])
        if len(blocks_dated) == 1:
            return f"① {blocks_dated[0][1]}"

    if "自选股" in label:
        parts = [p.strip() for p in val.split("|") if p.strip()]
        if len(parts) >= 3:
            hl = re.sub(r"(最强|最弱)\s+([A-Z]{1,5}(?:\.[A-Z])?)", r"\1 <b>\2</b>", parts[2])
            return _num_lines([f"整体表现：{parts[0]} | {hl}", f"分层均幅：{parts[1]}"])
        if len(parts) == 2:
            return _num_lines([parts[0], parts[1]])

    return val


def _format_a_share_metric_cell(label: str, val: str) -> str:
    """将独立 A 股指标表右侧单元格按语义拆分为圆圈序号 ①②③ 分区，对齐美股 Notion 表格阅读体验。"""
    if not val or "\n" in val:
        return val

    def _num_lines(raw_lines: list[str]) -> str:
        return "\n".join(f"{_circled(i)} {ln}" for i, ln in enumerate(raw_lines))

    if "海外市场映射" in label or "隔夜" in label:
        parts = [p.strip() for p in val.split("|") if p.strip()]
        if len(parts) >= 4:
            eq, cn_ext, macro = [], [], []
            for p in parts:
                if any(k in p for k in ("A50", "富时", "人民币", "USDCNH", "中概", "KWEB", "FXI", "阿里", "拼多多", "京东")):
                    cn_ext.append(p)
                elif any(k in p for k in ("美债", "国债", "VIX", "美元", "伦敦金", "黄金", "原油", "布油", "夜盘", "比特币", "BTC")):
                    macro.append(p)
                else:
                    eq.append(p)
            lines = []
            if cn_ext:
                lines.append("中国资产与汇率：" + " | ".join(cn_ext))
            if eq:
                lines.append("美股与产业链：" + " | ".join(eq))
            if macro:
                lines.append("利率与跨资产：" + " | ".join(macro))
            if len(lines) >= 2:
                return _num_lines(lines)

    if "前日 A 股收盘" in label or "前日A股收盘" in label or "核心指数" in label:
        parts = [p.strip() for p in val.split("|") if p.strip()]
        if len(parts) >= 4:
            idx_p, extra_p = [], []
            for p in parts:
                if any(k in p for k in ("成交", "两融", "融资", "主线", "宽度", "涨停", "跌停", "封板", "风格差", "大小盘", "成长红利", "国家队", "ETF", "期指", "基差")) or re.search(r"\d+\s*涨", p):
                    extra_p.append(p)
                else:
                    idx_p.append(p)
            lines = []
            if idx_p and extra_p:
                lines.append("指数：" + " | ".join(idx_p))
                lines.append("量能与宽度：" + " | ".join(extra_p))
            elif len(idx_p) >= 5:
                broad, style = [], []
                for p in idx_p:
                    if any(k in p for k in ("沪深", "中证", "国证", "红利", "微盘")):
                        style.append(p)
                    else:
                        broad.append(p)
                if broad and style:
                    lines.append("宽基指数：" + " | ".join(broad))
                    lines.append("风格指数：" + " | ".join(style))
            if len(lines) >= 2:
                return _num_lines(lines)

    if "量化技术" in label or "趋势" in label or "乖离率" in label:
        head, judge = (val.split("—", 1)[0].strip(), val.split("—", 1)[1].strip()) if "—" in val else (val, "")
        parts = [p.strip() for p in head.split("|") if p.strip()]
        lines = []
        for p in parts:
            m_idx = re.match(r"^(上证(?:指数)?|深证(?:成指)?|创业板(?:指)?|科创\s*50|沪深\s*300|中证\s*500|中证\s*1000|国证\s*2000|中证红利)\s+(.+)$", p)
            if m_idx:
                lines.append(f"{m_idx.group(1)}：{m_idx.group(2)}")
            else:
                lines.append(p)
        if judge:
            lines.append(f"技术判定：{judge}")
        if len(lines) >= 2:
            return _num_lines(lines)

    if "宏观" in label or "事件" in label or "日程" in label:
        parts = [p.strip() for p in val.split("|") if p.strip()]
        if len(parts) >= 2:
            return _num_lines(parts)

    if "市场宽度" in label or "两市量能" in label or "宽度与情绪" in label or "量能与资金" in label:
        if "—" in val:
            head, diag = val.split("—", 1)
            return _num_lines([head.strip(), f"诊断：{diag.strip()}"])

    return val


def _split_watchlist_row(raw_line: str) -> tuple[str, str] | None:
    """将美股独立自选股区块中的单层行（⚡/🔌/🏗️/🧠/🚀）拆分为 2 列 (层级, 成分股收盘表现)"""
    plain = _strip_tags_plain(raw_line).lstrip("·•-* ").strip()
    if not plain or len(plain) < 6 or not plain.startswith(_WATCHLIST_LAYER_PREFIXES):
        return None
    m_plain = re.match(r"^(.{2,32}?)\s*(?:：|(?<!\d):(?!\d))\s*(.+)$", plain)
    if not m_plain:
        return None
    return m_plain.group(1).strip(), m_plain.group(2).strip()


def _split_metric_row(raw_line: str) -> tuple[str, str] | None:
    """将金融报告顶部单行指标拆分为表格 (指标维度, 核心数据) 两列"""
    plain = _strip_tags_plain(raw_line).lstrip("·•-* ").strip()
    if not plain or len(plain) < 6 or not plain.startswith(_METRIC_PREFIXES):
        return None
    if re.match(r"^(?:📊\s*美股收盘|🇨🇳\s*A\s*股)", plain):
        return None

    m_plain = re.match(r"^(.{2,28}?)\s*(?:：|(?<!\d):(?!\d)|—|–)\s*(.+)$", plain)
    if not m_plain:
        return None

    if "<a " not in raw_line.lower():
        return m_plain.group(1).strip(), m_plain.group(2).strip()

    m_raw = re.match(
        r"^(?:[-·•]\s*)?(?:<(?:b|strong)\b[^>]*>)?([^：<>\n]{2,28}?)(?:</(?:b|strong)>)?\s*(?:：|(?<!https)(?<!http)(?<!\d):(?!\d)|—|–)\s*(?:</(?:b|strong)>)?\s*(.+)$",
        raw_line.strip(),
        re.I,
    )
    if m_raw:
        k = _strip_tags_plain(m_raw.group(1)).strip()
        v = re.sub(r"^\s*</(?:b|strong)>\s*", "", m_raw.group(2)).strip()
        if k and v:
            return k, v
    return m_plain.group(1).strip(), m_plain.group(2).strip()


def _display_units(text: str) -> int:
    plain = re.sub(r"<[^>]+>", "", text)
    plain = re.sub(r"[*`\\]", "", plain).strip()
    return sum(2 if ord(ch) > 127 else 1 for ch in plain)


def _compute_table_col_widths(table_html: str) -> list[int]:
    """为 Notion table 块计算总宽 708px 的黄金列宽（双列表格如指标/状态采用 196/512）。"""
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", table_html, flags=re.S)
    if not rows:
        return []
    first_cells = re.findall(r"<td\b[^>]*>(.*?)</td>", rows[0], flags=re.S)
    ncols = len(first_cells)
    if ncols <= 0:
        return []
    if ncols == 1:
        return [TABLE_PAGE_WIDTH_PX]
    if ncols == 2:
        col0_max = 0
        col1_max = 0
        for row in rows:
            cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.S)
            if len(cells) >= 2:
                col0_max = max(col0_max, _display_units(cells[0]))
                col1_max = max(col1_max, _display_units(cells[1]))
        if col0_max <= 30 and col1_max > col0_max:
            return [196, TABLE_PAGE_WIDTH_PX - 196]
        return [TABLE_PAGE_WIDTH_PX // 2, TABLE_PAGE_WIDTH_PX - TABLE_PAGE_WIDTH_PX // 2]
    base = TABLE_PAGE_WIDTH_PX // ncols
    widths = [base] * ncols
    widths[-1] += TABLE_PAGE_WIDTH_PX - base * ncols
    return widths


def _build_fit_width_updates(markdown: str) -> list[dict]:
    """扫描 Notion Markdown v1 表格，构造 fit-page-width='true' + <colgroup> 的 PATCH content_updates。"""
    updates: list[dict] = []
    seen_old: set[str] = set()
    pattern = re.compile(
        r"(<table\b([^>]*)>)(?:\s*<colgroup>.*?</colgroup>)?(.*?</table>)",
        flags=re.S,
    )
    for m in pattern.finditer(markdown):
        old_table = m.group(0)
        raw_attrs = m.group(2) or ""
        body_and_close = m.group(3)
        widths = _compute_table_col_widths(old_table)
        if not widths:
            continue
        attrs = ['fit-page-width="true"']
        if 'header-row="true"' in raw_attrs:
            attrs.append('header-row="true"')
        if 'header-column="true"' in raw_attrs:
            attrs.append('header-column="true"')
        cols_html = "\n".join(f'<col width="{w}">' for w in widths)
        new_table = f'<table {" ".join(attrs)}>\n<colgroup>\n{cols_html}\n</colgroup>{body_and_close}'
        if new_table != old_table and old_table not in seen_old:
            seen_old.add(old_table)
            updates.append({"old_str": old_table, "new_str": new_table})
    return updates
