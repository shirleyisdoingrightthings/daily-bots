"""Context assembly, watchlist formatting, memory formatting, and summary helpers for US market reports."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

_BOT_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _BOT_DIR.parent / "shared"
for _p in (str(_BOT_DIR), str(_SHARED_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bot_utils import format_exa_catalyst_block  # noqa: E402
from market_events import _format_financial_events_block  # noqa: E402
from quant_utils import compute_us_regime_hint, extract_signal_and_focus, format_signal_calibration  # noqa: E402
from us_catalog import (  # noqa: E402
    CORE_BREADTH_30,
    INDICES,
    MACRO,
    RISK_GAUGES,
    SECTOR_STOCKS,
    SECTORS,
    WATCHLIST,
    _US_MA_MAP,
    _fmt_intraday_structure,
    _num,
    _pct,
    _resolve_session_vix,
    fmt_quote,
)


def _format_us_memory_block(all_rows: list[dict], max_memory_days: int = 5) -> str:
    rows = all_rows[-max_memory_days:]
    if not rows:
        return "暂无历史盘面记忆（今日为首日建档）"
    lines = ["（写稿提示：请对比下方前几日盘面记忆，在板块轮动与核心叙事中点出某板块是“连续多日领涨/领跌”还是“单日高低切换反转”，并在信号灯与前日关注验证中复盘。）"]
    for r in rows:
        g_str = "、".join(r.get("top3_gainers", []))
        l_str = "、".join(r.get("top3_losers", []))
        lines.append(
            f"- [{r.get('session', '?')}] 指数：{r.get('indices', '?')}\n"
            f"  · 领涨Top3：{g_str} | 领跌Top3：{l_str}\n"
            f"  · 当日信号灯：{r.get('signal', '未知')} | 当日重点关注：{r.get('focus', '未知')}"
        )
    lines.append(f"- {format_signal_calibration(all_rows, close_field='spx_close', id_field='session')}")
    return "\n".join(lines)


def _extract_us_signal_and_focus(report_text: str) -> tuple[str, str]:
    return extract_signal_and_focus(
        report_text,
        signal_prefixes=("信号灯状态", "美股信号灯", "信号灯与"),
        focus_prefixes=("相对强弱关注", "前日关注验证", "观察清单", "风险观察", "重点关注", "关注方向"),
        track_dashboard=False,
    )


def _format_custom_watchlist_block(custom_wl: dict | None, quotes: dict) -> str:
    """格式化自定义分层自选股汇总（单行总览 + 逐层成分股明细），无配置时返回空串。"""
    if not custom_wl:
        return ""
    group_summaries = []
    detail_lines = []
    all_items = []
    for g in custom_wl.get("groups") or []:
        g_name = g["name"]
        g_emoji = g.get("emoji", "•")
        g_pcts = []
        ticker_strs = []
        for t in g.get("tickers") or []:
            sym = t["symbol"]
            nm = t.get("name", sym)
            qq = quotes.get(sym)
            if qq and _pct(qq) is not None:
                p_val = _pct(qq)
                g_pcts.append(p_val)
                all_items.append((sym, nm, qq.get("last", "?"), qq.get("change_pct", "?"), p_val))
                ticker_strs.append(f"{sym} {qq.get('last', '?')} ({qq.get('change_pct', '?')})")
            else:
                ticker_strs.append(f"{sym} 未知")
        if g_pcts:
            avg_p = sum(g_pcts) / len(g_pcts)
            avg_str = f"{avg_p:+.2f}%"
            short_g = g_name.rstrip("层")
            group_summaries.append(f"{g_emoji} {short_g} {avg_str}")
            detail_lines.append(f"{g_emoji} {g_name}（均值 {avg_str}）：{' | '.join(ticker_strs)}")
        else:
            detail_lines.append(f"{g_emoji} {g_name}（均值 未知）：{' | '.join(ticker_strs)}")

    if not all_items:
        return ""
    up = sum(1 for x in all_items if x[4] > 0)
    down = sum(1 for x in all_items if x[4] < 0)
    flat = len(all_items) - up - down
    sorted_all = sorted(all_items, key=lambda x: x[4], reverse=True)
    best = sorted_all[0]
    worst = sorted_all[-1]
    flat_s = f" {flat} 平" if flat else ""
    summary_line = (
        f"总览：{len(all_items)} 只 {up} 涨 {down} 跌{flat_s} | "
        f"{' · '.join(group_summaries)} | "
        f"最强 {best[0]} ({best[3]}) · 最弱 {worst[0]} ({worst[3]})"
    )
    title = f"{custom_wl.get('emoji', '⭐')} {custom_wl.get('name', '自选股')}"
    return f"【{title}追踪（共 {len(all_items)} 只）】\n{summary_line}\n" + "\n".join(detail_lines)


def build_context(
    data: dict,
    *,
    load_memory_fn: Callable[[], list] | None = None,
    mem_block: str | None = None,
    watchlist: list[str] | None = None,
    max_memory_days: int = 5,
) -> str:
    """拼出交给写稿模型的完整买方量化 context。"""
    q = data["quotes"]
    c = data.get("crypto") or {}
    cp = c.get("prices", {})
    cg = c.get("global", {})
    cperp = c.get("perp") or {}
    rvols = data.get("rvols") or {}

    idx_lines = []
    for sym, name in INDICES:
        qq = q.get(sym)
        intra = _fmt_intraday_structure(qq, rvol=rvols.get(sym)) if sym in (".SPX", ".IXIC", ".RUT") else ""
        intra_s = f" | {intra}" if intra else ""
        idx_lines.append(f"{name}: {fmt_quote(qq)}{intra_s}")
    idx = "\n".join(idx_lines)

    sess_str = data.get("session") or ""
    y2 = _num((q.get("US2Y") or {}).get("last"))
    y10 = _num((q.get("US10Y") or {}).get("last"))
    y10_tip = _num((q.get("US10YTIP") or {}).get("last"))
    spread_2s10s = f" | 2s10s利差 {(y10 - y2) * 100:+.1f}bp" if (y2 is not None and y10 is not None) else ""
    bei_str = f" | 10Y盈亏平衡通胀(BEI) {y10 - y10_tip:.2f}%" if (y10 is not None and y10_tip is not None) else ""
    vix_l, vix_disp = _resolve_session_vix(q, sess_str)
    vix3m_q = q.get(".VIX3M") or {}
    vix3m_date = str(vix3m_q.get("last_time") or "")[:10]
    vix3m_l = _num(vix3m_q.get("last"))
    if sess_str and vix3m_date and vix3m_date > sess_str:
        vix3m_l = _num(vix3m_q.get("previous_day_closing")) or vix3m_l
    vix_ratio_val = (vix_l / vix3m_l) if (vix_l and vix3m_l and vix3m_l > 0) else None
    vix_term = ""
    if vix_ratio_val is not None:
        t_lbl = "倒挂/Backwardation(短期恐慌极值)" if vix_ratio_val >= 1.0 else "升水/Contango(常态)"
        vix_term = f" | VIX/VIX3M={vix_ratio_val:.2f}({t_lbl})"

    bjt_ts = datetime.now().strftime("%H:%M BJT")
    mac_parts = []
    for sym, name in MACRO:
        if sym == ".VIX":
            mac_parts.append(f"{name} {vix_disp}")
        else:
            mac_parts.append(f"{name} {fmt_quote(q.get(sym))}")
    mac = " | ".join(mac_parts)
    core_cross = f"{mac}{spread_2s10s}{bei_str}{vix_term} | 比特币(24h实时) {cp.get('BTC', '未知')}（24h资产抓取于 {bjt_ts}）"

    sec_rows = []
    for sym, name in SECTORS:
        qq = q.get(sym)
        if qq:
            sec_rows.append((name, sym, qq.get("change_pct", "?"), _pct(qq)))
    sec_rows.sort(key=lambda r: (r[3] is None, -(r[3] or 0)))
    sec = "\n".join(f"{n}({s}): {p}" for n, s, p, _ in sec_rows)

    def _sector_top3_stocks(sec_sym: str, is_gainer: bool, sec_pct: float | None = None) -> str:
        members = SECTOR_STOCKS.get(sec_sym, [])
        items = []
        for m_sym, m_cn in members:
            mq = q.get(m_sym)
            p_val = _pct(mq) if mq else None
            if mq and p_val is not None:
                items.append((m_sym, m_cn, mq.get("last", "?"), mq.get("change_pct", "?"), p_val))
        if not is_gainer:
            filtered = [x for x in items if x[4] < 0]
            if not filtered:
                return "板块内核心成分股全线收涨（无下跌个股）"
            filtered.sort(key=lambda x: x[4])
            top3 = filtered[:3]
            suffix = f"（注：核心成分股中仅 {len(top3)} 只收跌）" if len(top3) < 3 else ""
            return "、".join(f"{cn}({sym}) {last} ({pct})" for sym, cn, last, pct, _ in top3) + suffix
        if sec_pct is not None and sec_pct > 0:
            pos = [x for x in items if x[4] > 0]
            if pos:
                items = pos
        items.sort(key=lambda x: x[4], reverse=True)
        top3 = items[:3]
        if not top3:
            return "暂无成分股行情"
        return "、".join(f"{cn}({sym}) {last} ({pct})" for sym, cn, last, pct, _ in top3)

    valid_secs = [r for r in sec_rows if r[3] is not None]
    top3_gain_secs = valid_secs[:3]
    top3_lose_secs = list(reversed(valid_secs[-3:])) if len(valid_secs) >= 3 else []

    sec_top3_gain_lines = []
    for idx_i, (n, s, p, p_num) in enumerate(top3_gain_secs, 1):
        sec_top3_gain_lines.append(
            f"{idx_i}. 【{n}({s})】 板块涨跌幅：{p}\n"
            f"   · 板块内领涨 Top 3：{_sector_top3_stocks(s, is_gainer=True, sec_pct=p_num)}"
        )
    sec_top3_lose_lines = []
    for idx_i, (n, s, p, p_num) in enumerate(top3_lose_secs, 1):
        sec_top3_lose_lines.append(
            f"{idx_i}. 【{n}({s})】 板块涨跌幅：{p}\n"
            f"   · 板块内领跌 Top 3：{_sector_top3_stocks(s, is_gainer=False, sec_pct=p_num)}"
        )
    sec_detail_block = (
        "🔥 领涨 Top 3 板块（及板块内涨幅 Top 3 个股）：\n"
        + ("\n".join(sec_top3_gain_lines) or "未知")
        + "\n\n❄️ 领跌 Top 3 板块（及板块内跌幅 Top 3 个股）：\n"
        + ("\n".join(sec_top3_lose_lines) or "未知")
    )

    mv = []
    for sym in (WATCHLIST if watchlist is None else watchlist):
        qq = q.get(sym)
        change = _pct(qq or {})
        if change is not None:
            mv.append((sym, qq.get("last", "?"), qq["change_pct"], change))
    mv.sort(key=lambda r: r[3], reverse=True)
    gainers = "\n".join(f"{s}: {p} ({c})" for s, p, c, pct in mv[:8] if pct > 0)
    losers = "\n".join(f"{s}: {p} ({c})" for s, p, c, pct in reversed(mv[-8:]) if pct < 0)

    spx = q.get(".SPX", {})
    rut = q.get(".RUT", {})
    rsp = q.get("RSP", {})
    spx_pct = _pct(spx)
    rut_pct = _pct(rut)
    rsp_pct = _pct(rsp)
    spread_str = f" (RSP-SPX剪刀差 {rsp_pct - spx_pct:+.2f}%)" if (spx_pct is not None and rsp_pct is not None) else ""
    rut_spread_str = f" | 小大盘风格差(RUT-SPX) {rut_pct - spx_pct:+.2f}%" if (spx_pct is not None and rut_pct is not None) else ""
    hyg_pct = _pct(q.get("HYG") or {})
    iei_pct = _pct(q.get("IEI") or {})
    credit_dn_str = ""
    hyg_iei_diff: float | None = None
    if hyg_pct is not None and iei_pct is not None:
        hyg_iei_diff = hyg_pct - iei_pct
        c_lbl = "信用利差收窄" if hyg_iei_diff > 0.05 else ("信用利差走阔" if hyg_iei_diff < -0.05 else "信用利差走平")
        credit_dn_str = f" | 久期中性信用代理(HYG-IEI) {hyg_iei_diff:+.2f}% ({c_lbl})"
    risk_str = " | ".join(f"{name}: {fmt_quote(q.get(sym))}" for sym, name in RISK_GAUGES) + credit_dn_str

    ma_trends = data.get("ma_trends") or {}
    ma_display_lines: list[str] = []
    ruler_parts: list[str] = []
    for sym, _ in INDICES:
        raw_ma = ma_trends.get(sym)
        if not raw_ma or sym not in _US_MA_MAP:
            continue
        if " | 客观标尺=" in raw_ma:
            ma_body, ruler_val = raw_ma.split(" | 客观标尺=", 1)
            if ruler_val.strip():
                ruler_parts.append(ruler_val.strip())
        else:
            ma_body = raw_ma
        ma_display_lines.append(f"{_US_MA_MAP[sym][1]} 双维度趋势与波动率: {ma_body}")
    ma_lines = "\n".join(ma_display_lines) or "均线与波动率数据暂缺"

    def _above_ma200_flag(ma_text: str) -> bool | None:
        if "年线上方" in ma_text:
            return True
        if "跌破年线" in ma_text:
            return False
        return None

    sec_up = sum(1 for _, _, _, v in sec_rows if v is not None and v > 0)
    sec_down = sum(1 for _, _, _, v in sec_rows if v is not None and v < 0)
    us_regime_hint = compute_us_regime_hint(
        spx_above_ma200=_above_ma200_flag(ma_trends.get(".SPX", "")),
        ixic_above_ma200=_above_ma200_flag(ma_trends.get(".IXIC", "")),
        vix_ratio=vix_ratio_val,
        vix_val=vix_l,
        hyg_iei=hyg_iei_diff,
        sec_up=sec_up,
        sec_total=len(valid_secs),
    )
    b30_vals = [_pct(q.get(sym) or {}) for sym in CORE_BREADTH_30]
    b30_up = sum(1 for v in b30_vals if v is not None and v > 0)
    b30_down = sum(1 for v in b30_vals if v is not None and v < 0)
    ruler_line = (
        f"\n客观价位标尺（脚本预计算，下档支撑 → 现价 → 上档阻力）：{' | '.join(ruler_parts)}"
        if ruler_parts
        else ""
    )
    breadth_block = (
        f"11大GICS板块：{sec_up} 涨 {sec_down} 跌 | "
        f"30只全行业均衡权重：{b30_up} 涨 {b30_down} 跌 | "
        f"等权标普(RSP)：{fmt_quote(rsp)}{spread_str}{rut_spread_str}\n"
        f"行业与久期中性信用风向标：{risk_str}\n"
        f"客观状态灯锚点（脚本预计算）：{us_regime_hint}{ruler_line}"
    )

    perp_parts = []
    for coin in ("BTC", "ETH"):
        pm = cperp.get(coin)
        if pm:
            perp_parts.append(f"{coin} 年化资金费率 {pm['ann_funding']} / OI 24h {pm['oi_24h_chg']} ({pm['venue']})")
    perp_line = ("\n永续合约杠杆定位: " + " | ".join(perp_parts)) if perp_parts else ""

    crypto_block = (
        f"恐惧贪婪指数: {c.get('fear_val', '未知')} ({c.get('fear_label', '未知')}) | "
        f"全球加密市值: {cg.get('total_market_cap_b', '未知')} ({cg.get('market_cap_change_24h', '未知')}) | "
        f"BTC 市占率: {cg.get('btc_dominance', '未知')}（{cg.get('bull_bear_label', '未知')}）{perp_line}\n"
        f"BTC: {cp.get('BTC', '未知')} | ETH: {cp.get('ETH', '未知')} | BNB: {cp.get('BNB', '未知')}\n"
        f"SOL: {cp.get('SOL', '未知')} | XRP: {cp.get('XRP', '未知')} | HYPE: {cp.get('HYPE', '未知')}"
    )
    events_block = _format_financial_events_block(data.get("fin_events"))
    custom_wl_block = _format_custom_watchlist_block(data.get("custom_watchlist"), q)
    custom_wl_section = f"{custom_wl_block}\n----------------\n" if custom_wl_block else ""
    exa_block = format_exa_catalyst_block(data.get("exa_catalysts") or [])
    exa_section = f"{exa_block}\n----------------\n" if exa_block else ""
    exa_macro_lines = data.get("exa_macro_lines") or []
    exa_macro_section = (
        "【📡 Exa 高波动当日宏观冲击补查】\n" + "\n".join(exa_macro_lines) + "\n----------------\n"
    ) if exa_macro_lines else ""
    ledger_blk = (data.get("ledger_block") or "").strip()
    ledger_section = (
        f"【跨 Bot 去重参考：今日其他 Bot（尤其 09:00 AI 产业日报）已播清单，美股要闻默认跳过同事件】\n"
        f"{ledger_blk}\n----------------\n"
    ) if ledger_blk else ""
    if mem_block is not None:
        mem_str = mem_block
    else:
        mem_rows = load_memory_fn() if load_memory_fn is not None else []
        mem_str = _format_us_memory_block(mem_rows, max_memory_days=max_memory_days)

    return (
        f"【收盘交易日】{data['session']}\n"
        f"----------------\n"
        + ledger_section
        + f"【🧠 跨日盘面状态记忆（最近 5 个交易日板块轮动、信号灯与关注方向追踪）】\n{mem_str}\n"
        f"----------------\n"
        f"【核心跨资产指数（股市日内结构 + 2Y/10Y/2s10s + VIX/VIX3M + 汇商加密）】\n{idx}\n{core_cross}\n"
        f"标普 开{spx.get('open','?')} 高{spx.get('high','?')} 低{spx.get('low','?')} "
        f"52周高{spx.get('yrhiprice','?')} 52周低{spx.get('yrloprice','?')}\n"
        f"----------------\n"
        f"【均衡宽度、久期中性信用与双维度趋势/波动率】\n{breadth_block}\n{ma_lines}\n"
        f"----------------\n"
        f"【加密货币（24h 含永续合约杠杆定位）】\n{crypto_block}\n"
        f"----------------\n"
        f"【Financial Events（收盘日宏观实际值 + NYSE 休市提醒 + 未来 5 交易日财报与宏观）】\n{events_block}\n"
        f"----------------\n"
        + exa_macro_section
        + custom_wl_section
        + f"【11大板块表现（按涨跌幅排序）】\n{sec}\n"
        f"----------------\n"
        f"【领涨 Top 3 板块 & 领跌 Top 3 板块（含各板块内 Top 3 个股）】\n{sec_detail_block}\n"
        f"----------------\n"
        f"【全市场焦点个股涨幅前 8】\n{gainers}\n"
        f"----------------\n"
        f"【全市场焦点个股跌幅前 8】\n{losers}\n"
        f"----------------\n"
        + exa_section
        + "\n"
        + "\n".join(data["news_lines"])
    )


def _summary_and_metrics(data: dict) -> tuple:
    q = data["quotes"]
    spx, ixic = q.get(".SPX", {}), q.get(".IXIC", {})
    vix = q.get(".VIX", {})
    btc = (data.get("crypto") or {}).get("prices", {}).get("BTC", "?")
    summary = (
        f"收盘{data['session']} 标普{spx.get('last','?')}({spx.get('change_pct','?')}) "
        f"纳指{ixic.get('last','?')}({ixic.get('change_pct','?')}) "
        f"VIX{vix.get('last','?')} BTC {btc} → 抓取{len(data['entries'])}条 → 保留{data['news_count']}条"
    )
    metrics = {
        "session": data["session"],
        "spx": spx.get("last"), "spx_pct": spx.get("change_pct"),
        "ixic_pct": ixic.get("change_pct"), "vix": vix.get("last"),
        "btc": btc,
        "rss_fetched": len(data["entries"]), "rss_kept": data["news_count"],
        "rss_zero_sources": data["zero_sources"],
        "rss_source_stats": data["source_stats"],
        "rss_stale_sources": data["stale_sources"],
    }
    return summary, metrics
