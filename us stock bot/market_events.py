"""Parsing and context formatting for US market events."""

from __future__ import annotations

import re


def _parse_market_cap(raw: str) -> float:
    if not raw:
        return 0.0
    s = str(raw).replace("$", "").replace(",", "").strip().upper()
    mult = 1.0
    if s.endswith("T"):
        mult, s = 1e12, s[:-1]
    elif s.endswith("B"):
        mult, s = 1e9, s[:-1]
    elif s.endswith("M"):
        mult, s = 1e6, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return 0.0


def _canonical_macro_name(ev_name: str) -> tuple[str, str]:
    low_ev = ev_name.lower()
    if "core pce" in low_ev:
        return "core_pce", "美国核心 PCE"
    if "pce" in low_ev or "personal consumption" in low_ev:
        return "pce", "美国 PCE"
    if "core cpi" in low_ev:
        return "core_cpi", "美国核心 CPI"
    if "cpi" in low_ev or "consumer price" in low_ev:
        return "cpi", "美国 CPI"
    if "nonfarm" in low_ev or "non-farm" in low_ev:
        return "nfp", "美国非农就业"
    if "unemployment" in low_ev:
        return "unemp", "美国失业率"
    if "gdp" in low_ev or "gross domestic" in low_ev:
        return "gdp", "美国 GDP"
    if "ism manufacturing" in low_ev:
        return "ism_mfg", "ISM 制造业 PMI"
    if "ism services" in low_ev or "ism non-manufacturing" in low_ev:
        return "ism_svc", "ISM 服务业 PMI"
    if "retail sales" in low_ev:
        return "retail", "美国零售销售"
    if "ppi" in low_ev or "producer price" in low_ev:
        return "ppi", "美国 PPI"
    if "cb consumer confidence" in low_ev:
        return "cb_conf", "美国谘商会消费者信心"
    if "auction" in low_ev:
        return re.sub(r"\s+", " ", low_ev), ev_name
    if "fomc" in low_ev or "federal funds" in low_ev or "fed interest rate" in low_ev or "fed chair" in low_ev:
        m_fomc = re.match(r"^fomc\s+member\s+([A-Za-z.\- ]+?)\s+speaks\b", ev_name.strip(), flags=re.I)
        if m_fomc:
            return re.sub(r"\s+", " ", low_ev), f"FOMC 票委 {m_fomc.group(1).strip()} 讲话"
        m_chair = re.match(r"^fed\s+chair\s+([A-Za-z.\- ]+?)\s+speaks\b", ev_name.strip(), flags=re.I)
        if m_chair:
            return re.sub(r"\s+", " ", low_ev), f"美联储主席 {m_chair.group(1).strip()} 讲话"
        return re.sub(r"\s+", " ", low_ev), ev_name
    key = re.sub(r"\s*\([^)]*\)|\b(?:MoM|YoY|QoQ|s\.a\.|n\.s\.a\.|Prelim|Final|Rev)\b", "", low_ev, flags=re.I).strip()
    return key, ev_name


def _format_financial_events_block(events: dict | None) -> str:
    """格式化收盘日已公布宏观实际值、NYSE 休市/半日市提醒及未来 5 交易日财报与宏观日程。"""
    if not events:
        return "暂无未来 5 日日程数据"
    holiday_alerts = events.get("holiday_alerts") or []
    today_actuals = events.get("today_actuals") or []
    earn_items = events.get("earnings") or []
    macro_items = events.get("macro") or []
    lines = [f"时间窗口：{events.get('window', '')}"]
    if holiday_alerts:
        lines.append("NYSE 休市/半日市提醒：" + " | ".join(holiday_alerts))
    if today_actuals:
        a_strs = []
        for a in today_actuals:
            cmp_parts = [f"实际{a['actual']}"]
            if a.get("consensus"):
                cmp_parts.append(f"预期{a['consensus']}")
            if a.get("previous"):
                cmp_parts.append(f"前值{a['previous']}")
            a_strs.append(f"{a['event']}（{' / '.join(cmp_parts)}）")
        lines.append("收盘日已公布核心宏观实际值：" + " | ".join(a_strs))
    if earn_items:
        e_strs = []
        for e in earn_items:
            mmdd = e["date"][5:]
            star = "★" if e.get("is_custom") else ""
            t_str = f" {e['time']}" if e.get("time") else ""
            mcap_b = e["market_cap"] / 1e9 if e.get("market_cap") else 0
            cap_str = f" (${mcap_b:,.0f}B)" if mcap_b >= 10 else ""
            e_strs.append(f"{mmdd}{t_str} {star}{e['symbol']}{cap_str}")
        lines.append("即将到来的重大财报（★为个人自选股）：" + " | ".join(e_strs))
    else:
        lines.append("即将到来的重大财报：未来5个交易日暂无市值≥500亿美元或自选股财报")
    if macro_items:
        _data_rel_re = re.compile(r"(?:CPI|PCE|PPI|GDP|PMI|非农|失业率|零售销售|消费者信心)", re.I)
        _has_verb_re = re.compile(r"(?:公布|发布|讲话|会议|决议|拍卖|Speaks|Auction|Decision)", re.I)
        m_strs = []
        for m in macro_items:
            mmdd = m["date"][5:]
            ev_disp = m["event"]
            if _data_rel_re.search(ev_disp) and not _has_verb_re.search(ev_disp):
                ev_disp = f"{ev_disp} 公布"
            extra = []
            if m.get("consensus"):
                extra.append(f"预期{m['consensus']}")
            if m.get("previous"):
                extra.append(f"前值{m['previous']}")
            ex_s = f"（{'/'.join(extra)}）" if extra else ""
            m_strs.append(f"{mmdd} {ev_disp}{ex_s}")
        lines.append("美国核心宏观日程：" + " | ".join(m_strs))
    else:
        lines.append("美国核心宏观日程：未来5个交易日暂无 FOMC/CPI/PCE/非农/GDP/ISM/长债拍卖 公布")
    return "\n".join(lines)
