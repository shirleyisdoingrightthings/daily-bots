"""Formatting helpers for A-share market context and memory."""

from __future__ import annotations

import html
import re
from typing import Any


def _extract_signal_and_focus(report_text: str) -> tuple[str, str]:
    clean = re.sub(r"<[^>]+>", "", html.unescape(report_text))
    sig, focus = "未知", "未知"
    in_dashboard = False
    for raw_line in clean.splitlines():
        line = raw_line.strip().lstrip("·•- ")
        if line.startswith(("🎯", "🚦")):
            in_dashboard = True
            continue
        if in_dashboard and line.startswith(("🔥", "❄️", "⚡", "🔭")):
            in_dashboard = False
        if not in_dashboard and sig != "未知" and focus != "未知":
            continue
        line_no_em = re.sub(r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\s])+", "", line).strip()
        if sig == "未知" and line_no_em.startswith(("信号灯与", "信号灯状态", "大盘信号灯", "早盘信号灯")):
            sig = re.sub(r"^[^：:]+[：:]\s*", "", line_no_em)[:90]
        elif (in_dashboard or focus == "未知") and (
            line_no_em.startswith(("相对强弱关注", "前日关注验证", "早盘关注方向", "早盘重点关注", "重点关注", "关注方向", "风险观察清单"))
            or ("重点关注" in line_no_em[:16])
            or ("前日关注" in line_no_em[:16])
        ):
            focus = re.sub(r"^[^：:]+[：:]\s*", "", line_no_em)[:110]
    return sig, focus


def _format_sector_block(title: str, sec_list: list[dict[str, Any]], is_gainer: bool) -> list[str]:
    lines = [f"\n{title}"]
    role_label = "板块内涨幅 Top 3" if is_gainer else "板块内跌幅 Top 3"
    for i, sec in enumerate(sec_list, 1):
        amt_tag = f" | 样本成交 {sec['amount_yi']:.1f} 亿" if sec.get("amount_yi") else ""
        lines.append(f"\n{i}. 【{sec['name']}】 板块均幅：{sec['pct']:+.2f}%{amt_tag}")
        stocks = sec.get("stocks") or []
        if stocks:
            lines.append(f"   {role_label}：")
            for st in stocks:
                extra = f" | 换手 {st['turnover']:.2f}%" if st.get("turnover") else ""
                lines.append(
                    f"   · {st['name']} ({st['code']})：{st['last']:.2f} ({st['pct']:+.2f}%) | 成交 {st['amount_yi']:.1f} 亿{extra}"
                )
        elif sec.get("up") is not None:
            src_lbl = sec.get("source") or "全行业参考"
            extra_bits = []
            if sec.get("main_net_yi") is not None:
                extra_bits.append(f"主力净流入 {sec['main_net_yi']:+.1f} 亿")
            lead = sec.get("lead_stock")
            if isinstance(lead, dict) and lead.get("name"):
                extra_bits.append(f"领涨股 {lead['name']} ({lead.get('pct', 0.0):+.2f}%)")
            extra_s = (" | " + " | ".join(extra_bits)) if extra_bits else ""
            lines.append(f"   · 板块内上涨 {sec['up']} 只 / 下跌 {sec['down']} 只{extra_s}（{src_lbl}）")
        else:
            lines.append("   · （注：核心成分股中无符合该方向的标的）")
    return lines
