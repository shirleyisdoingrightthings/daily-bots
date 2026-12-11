"""Formatting helpers for A-share market context and memory."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_SHARED_DIR = Path(__file__).resolve().parent.parent / "shared"
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from quant_utils import extract_signal_and_focus  # noqa: E402


def _extract_signal_and_focus(report_text: str) -> tuple[str, str]:
    return extract_signal_and_focus(
        report_text,
        signal_prefixes=("信号灯与", "信号灯状态", "大盘信号灯", "早盘信号灯"),
        focus_prefixes=(
            "相对强弱关注",
            "前日关注验证",
            "早盘关注方向",
            "早盘重点关注",
            "重点关注",
            "关注方向",
            "风险观察清单",
        ),
        track_dashboard=True,
    )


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
                lead_pct = float(lead.get("pct") or 0.0)
                if is_gainer and lead_pct > 0:
                    extra_bits.append(f"领涨股 {lead['name']} ({lead_pct:+.2f}%)")
                elif not is_gainer and lead_pct < 0:
                    extra_bits.append(f"领跌参考股 {lead['name']} ({lead_pct:+.2f}%)")
            extra_s = (" | " + " | ".join(extra_bits)) if extra_bits else ""
            lines.append(f"   · 板块内上涨 {sec['up']} 只 / 下跌 {sec['down']} 只{extra_s}（{src_lbl}）")
        else:
            lines.append("   · （注：核心成分股中无符合该方向的标的）")
    return lines
