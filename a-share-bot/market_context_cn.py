"""Formatting and assembly helpers for A-share market context, memory, and snapshots."""

from __future__ import annotations

import html
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

_BOT_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _BOT_DIR.parent / "shared"
if str(_BOT_DIR) not in sys.path:
    sys.path.insert(0, str(_BOT_DIR))
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from bot_utils import bot_now, bot_timestamp  # noqa: E402
from cn_catalog import (  # noqa: E402
    CN_BOND_ETFS,
    CN_BROAD_ETFS,
    CN_CSI300_ETFS,
    CN_ETF_INDEX_PAIRS,
    CN_INDICES,
    CN_SECTOR_POOL,
    US_MAPPING,
    _build_cn_macro_calendar_hints,
    _fmt_cn_weekday,
    _next_cn_trading_day,
    _safe_float,
)
from quant_utils import (  # noqa: E402
    classify_signal_color,
    compute_cn_regime_hint,
    extract_signal_and_focus,
    format_signal_calibration,
)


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


def _load_latest_a_share_close_archive(archive_dir: Path, today_str: str = "") -> tuple[str, str]:
    """读取最近一份早于 today_str 的 A 股收盘复盘归档（作为次日开盘前瞻的「前日收盘复盘」底座）。"""
    if not archive_dir.exists():
        return "", ""
    candidates = sorted(archive_dir.glob("*_close.txt"), reverse=True)
    for p in candidates:
        dt_part = p.stem.replace("_close", "")
        if today_str and dt_part >= today_str:
            continue
        try:
            txt = p.read_text(encoding="utf-8").strip()
            if txt:
                return dt_part, txt[:3200]
        except Exception:
            continue
    return "", ""


def _load_latest_us_report(
    us_bot_dir: Path,
    now: datetime | None = None,
    us_inx_date: str = "",
) -> tuple[str, str, str, str]:
    """自动读取今早刚跑完的《美股收盘 & 加密行情日报》，并交叉校验 us.INX 实时交易日。"""
    ref_now = now or bot_now("Asia/Shanghai")
    ref_ts = bot_timestamp(ref_now, "Asia/Shanghai")
    m_path = us_bot_dir / "logs" / "report_market.txt"
    n_path = us_bot_dir / "logs" / "report_news.txt"
    us_market = ""
    us_news = ""
    us_source_label = ""

    if m_path.exists():
        try:
            age_h = (ref_ts - m_path.stat().st_mtime) / 3600.0
            if age_h <= 84:
                us_market = m_path.read_text(encoding="utf-8").strip()
                us_source_label = f"承接 us stock bot 最新成稿（更新于 {age_h:.1f} 小时前）"
        except Exception:
            pass
    if n_path.exists():
        try:
            age_h = (ref_ts - n_path.stat().st_mtime) / 3600.0
            if age_h <= 84:
                us_news = n_path.read_text(encoding="utf-8").strip()
        except Exception:
            pass

    if not us_market:
        us_arch = us_bot_dir / "logs" / "archive"
        if us_arch.exists():
            for p in sorted(us_arch.glob("*.txt"), reverse=True):
                try:
                    age_h = (ref_now.timestamp() - p.stat().st_mtime) / 3600.0
                    if age_h > 84:
                        continue
                    raw = p.read_text(encoding="utf-8").strip()
                    if raw:
                        parts = re.split(r"\n\s*---+\s*\n", raw, maxsplit=1)
                        us_market = parts[0].strip()
                        us_news = parts[1].strip() if len(parts) > 1 else ""
                        us_source_label = f"承接 us stock bot 归档稿（{p.stem}）"
                        break
                except Exception:
                    continue

    m_dt = re.search(r"美股收盘\s*&\s*加密行情\s*·\s*(\d{4}-\d{2}-\d{2})", html.unescape(us_market))
    n_dt = re.search(r"美股要闻\s*·\s*(\d{4}-\d{2}-\d{2})", us_news)
    us_sess_date = m_dt.group(1) if m_dt else ""
    if us_sess_date and n_dt and n_dt.group(1) != us_sess_date:
        us_news = ""

    expected_days_back = 3 if ref_now.weekday() == 0 else 1
    expected_us_date = (ref_now - timedelta(days=expected_days_back)).strftime("%Y-%m-%d")
    us_holiday_warn = ""

    norm_inx_dt = ""
    if us_inx_date:
        m_i = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", us_inx_date)
        if m_i:
            norm_inx_dt = f"{m_i.group(1)}-{m_i.group(2)}-{m_i.group(3)}"

    if norm_inx_dt and norm_inx_dt < expected_us_date:
        us_holiday_warn = (
            f"⚠️ 隔夜美股休市提示：昨夜（{expected_us_date}）美股无新增收盘，实时美股报价仍停留在 "
            f"{norm_inx_dt} 旧收盘（已于前一日 A 股盘面消化）！请直接以 24h 实时「富时 A50 期指 + 离岸人民币 USDCNH + 伦敦金/布油 + BTC」及国内盘后政策为今日定价主锚，严禁把旧美股涨跌当成今日新增利空/利多重复预警！"
        )
        us_market = ""
        us_news = ""
    elif us_sess_date and us_sess_date < expected_us_date:
        if norm_inx_dt and norm_inx_dt >= expected_us_date:
            us_holiday_warn = (
                f"⚠️ 提示：隔夜美股（{norm_inx_dt}）正常收盘，但今早美股日报成稿停留在旧日期 {us_sess_date} 未更新；"
                "已自动屏蔽过期旧稿，请直接依据下方最新海外实时报价与国内电报撰写映射。"
            )
            us_market = ""
            us_news = ""
        else:
            us_holiday_warn = (
                f"⚠️ 隔夜美股休市提示：昨夜（{expected_us_date}）美股无新增收盘，本地最新美股成稿为 "
                f"{us_sess_date} 旧收盘（已于前一日 A 股盘面消化），已自动折叠旧正文，严禁二次计价！"
            )
            us_market = ""
            us_news = ""

    news_summary = ""
    if us_news:
        clean_n = re.sub(r"<[^>]+>", "", html.unescape(us_news))
        news_lines = [ln.strip() for ln in clean_n.splitlines() if ln.strip()]
        picked = []
        for ln in news_lines:
            if ln.startswith("📋") or ln.startswith("- "):
                picked.append(ln)
            elif len(picked) >= 6:
                break
        news_summary = "\n".join(picked[:7])

    return us_source_label, us_market[:5200], news_summary, us_holiday_warn


def _format_memory_block(cn_list: list[dict[str, Any]], max_memory_days: int = 5) -> list[str]:
    if not cn_list:
        return []
    lines = [
        "",
        "==========================================",
        "【零、🧠 A股跨日盘面状态记忆（最近 5 个交易日轮动、量能、宽度与风格差追踪）】",
        "==========================================",
        "（写稿提示：请对比前几日量能、涨跌家数与主线轮动，判断某板块是连续强势接力还是一日游切换，并复盘前日观点兑现。）",
    ]
    for row in cn_list[-max_memory_days:]:
        g_str = "、".join(row.get("top3_gainers", []))
        l_str = "、".join(row.get("top3_losers", []))
        extra_bits = []
        if row.get("breadth_str"):
            extra_bits.append(f"宽度：{row['breadth_str']}")
        if row.get("style_str"):
            extra_bits.append(f"风格差：{row['style_str']}")
        extra_s = (" | " + " | ".join(extra_bits)) if extra_bits else ""
        lines.append(
            f"- [{row.get('date', '?')}] 指数：{row.get('indices', '?')} | 量能：{row.get('turnover', '?')}{extra_s}\n"
            f"  · 领涨Top3：{g_str} | 领跌Top3：{l_str}\n"
            f"  · 当日信号灯：{row.get('signal', '未知')} | 当日重点关注：{row.get('focus', '未知')}"
        )
    lines.append(f"- {format_signal_calibration(cn_list, close_field='sh_close', id_field='date')}")
    return lines


def build_cn_context_and_meta(
    payload: dict[str, Any],
    *,
    cur: datetime,
    mem_cn: list[dict[str, Any]],
    us_bot_dir: Path,
    archive_dir: Path,
    load_us_report_fn: Callable[[datetime, str], tuple[str, str, str, str]] | None = None,
    load_close_archive_fn: Callable[[str], tuple[str, str]] | None = None,
    next_trading_day_fn: Callable[[datetime], datetime] | None = None,
    macro_hints_fn: Callable[[datetime], list[str]] | None = None,
    max_memory_days: int = 5,
) -> tuple[list[str], dict[str, Any]]:
    """Assemble full A-share LLM context lines and fetch metadata from collected payload."""
    today_str = cur.strftime("%Y-%m-%d")
    session_mode = str(payload.get("session_mode") or "close")
    session_label = {
        "premarket": "开盘前瞻（09:05–09:24 盘前）",
        "close": "收盘复盘（16:15 盘后）",
    }.get(session_mode, "收盘复盘（16:15 盘后）")

    sh_date = str(payload.get("sh_date") or "")
    is_premarket_intraday = bool(payload.get("is_premarket_intraday"))
    elapsed_mins = int(payload.get("elapsed_mins") or 240)
    is_close_intraday = bool(payload.get("is_close_intraday"))
    quotes: dict[str, dict[str, Any]] = payload.get("quotes") or {}
    cn_pool_sectors: dict[str, Any] = payload.get("cn_pool_sectors") or {"gainers": [], "losers": []}
    sina_macro: dict[str, dict[str, Any]] = payload.get("sina_macro") or {}
    btc_rt: dict[str, Any] | None = payload.get("btc_rt")
    em_breadth: dict[str, Any] = payload.get("em_breadth") or {}
    em_sectors: dict[str, Any] | None = payload.get("em_sectors")
    em_turnover_hist: dict[str, float] = payload.get("em_turnover_hist") or {}
    cn_margin: dict[str, Any] = payload.get("cn_margin") or {}
    telegraph: list[str] = payload.get("telegraph") or []
    ma_detail_map: dict[str, dict[str, Any]] = payload.get("ma_detail_map") or {}
    exa_catalyst_block = str(payload.get("exa_catalyst_block") or "")
    exa_macro_lines: list[str] = payload.get("exa_macro_lines") or []

    cn_pool_codes = [c for members in CN_SECTOR_POOL.values() for c, _ in members]
    sh_amt = quotes.get("sh000001", {}).get("amount_yi", 0.0)
    sz_amt = quotes.get("sz399001", {}).get("amount_yi", 0.0)
    bj_amt = quotes.get("bj899050", {}).get("amount_yi", 0.0)
    cn_total_amt = sh_amt + sz_amt
    cn_all_amt = cn_total_amt + bj_amt

    effective_trade_date = (
        (ma_detail_map.get("sh000001", {}).get("bar") or {}).get("date")
        if is_premarket_intraday
        else (f"{sh_date[:4]}-{sh_date[4:6]}-{sh_date[6:8]}" if len(sh_date) == 8 else today_str)
    ) or today_str

    merged_turn: dict[str, float] = {}
    for row in mem_cn:
        rdate = str(row.get("date") or "").strip()
        ramt = _safe_float(row.get("turnover_yi"))
        if ramt <= 0 and row.get("turnover"):
            m_amt = re.search(r"([\d,.]+)", str(row.get("turnover") or ""))
            if m_amt:
                ramt = _safe_float(m_amt.group(1).replace(",", ""))
        if rdate and ramt > 0:
            merged_turn[rdate] = ramt
    for d, v in (em_turnover_hist or {}).items():
        if v and v > 0:
            merged_turn[d] = float(v)

    prev_amt_yi = 0.0
    turnover_20d_rvol_str = ""
    hist_prior_dates = [d for d in sorted(merged_turn.keys()) if d < effective_trade_date]
    em_prior_count = sum(1 for d in (em_turnover_hist or {}) if d < effective_trade_date and (em_turnover_hist.get(d) or 0) > 0)
    if hist_prior_dates:
        prev_amt_yi = merged_turn[hist_prior_dates[-1]]
        recent_20 = [merged_turn[d] for d in hist_prior_dates[-20:] if merged_turn[d] > 0]
        if len(recent_20) >= 10 and cn_total_amt > 0 and not is_premarket_intraday and not is_close_intraday:
            avg20_amt = sum(recent_20) / len(recent_20)
            if avg20_amt > 0:
                src_note = "·含本地记忆" if em_prior_count < 10 else ""
                turnover_20d_rvol_str = f" · 较20日均额({avg20_amt:,.0f}亿) {cn_total_amt / avg20_amt:.2f}x{src_note}"
        elif len(recent_20) >= 3 and cn_total_amt > 0 and not is_premarket_intraday and not is_close_intraday:
            avg_amt = sum(recent_20) / len(recent_20)
            if avg_amt > 0:
                turnover_20d_rvol_str = f" · 较近{len(recent_20)}日均额({avg_amt:,.0f}亿) {cn_total_amt / avg_amt:.2f}x（本地记忆自算）"

    if prev_amt_yi <= 0:
        for row in reversed(mem_cn):
            if row.get("date") and row["date"] < effective_trade_date:
                if row.get("turnover_yi"):
                    prev_amt_yi = _safe_float(row["turnover_yi"])
                    break
                m_amt = re.search(r"([\d,.]+)", str(row.get("turnover") or ""))
                if m_amt:
                    prev_amt_yi = _safe_float(m_amt.group(1).replace(",", ""))
                    break

    amt_delta_str = ""
    if prev_amt_yi > 0 and not is_premarket_intraday and not is_close_intraday:
        diff_yi = cn_total_amt - prev_amt_yi
        diff_pct = diff_yi / prev_amt_yi * 100.0
        amt_delta_str = f"（较前日 {diff_yi:+,.1f} 亿 / {diff_pct:+.1f}%{turnover_20d_rvol_str}）"
    elif turnover_20d_rvol_str:
        amt_delta_str = f"（{turnover_20d_rvol_str.lstrip(' ·')}）"

    active_pool_quotes = [
        quotes[c] for c in cn_pool_codes
        if quotes.get(c) and quotes[c].get("last", 0) > 0 and (quotes[c].get("amount_yi", 0) > 0 or quotes[c].get("open", 0) > 0)
    ]
    cn_stk_up = sum(1 for q in active_pool_quotes if q.get("pct", 0) > 0)
    cn_stk_down = sum(1 for q in active_pool_quotes if q.get("pct", 0) < 0)
    cn_sec_all = []
    for members in CN_SECTOR_POOL.values():
        vals = [
            quotes[c]["pct"] for c, _ in members
            if quotes.get(c) and quotes[c].get("last", 0) > 0 and (quotes[c].get("amount_yi", 0) > 0 or quotes[c].get("open", 0) > 0)
        ]
        if vals:
            cn_sec_all.append(sum(vals) / len(vals))
    cn_sec_up = sum(1 for v in cn_sec_all if v > 0)
    cn_sec_down = sum(1 for v in cn_sec_all if v < 0)

    pct_300 = quotes.get("sh000300", {}).get("pct", 0.0)
    pct_1000 = quotes.get("sh000852", {}).get("pct", 0.0)
    pct_cy = quotes.get("sz399006", {}).get("pct", 0.0)
    pct_div = quotes.get("sh000922", {}).get("pct", 0.0)
    style_1000_300 = pct_1000 - pct_300
    style_cy_div = pct_cy - pct_div
    style_str = f"小大盘差(中证1000-沪深300) {style_1000_300:+.2f}% | 成长红利差(创业板-中证红利) {style_cy_div:+.2f}%"

    prev_basis: dict[str, float] = {}
    for row in reversed(mem_cn):
        if row.get("date") and row["date"] < effective_trade_date and isinstance(row.get("futures_basis"), dict):
            prev_basis = row["futures_basis"]
            break

    basis_parts = []
    current_basis: dict[str, float] = {}
    im_basis_pct: float | None = None
    for fut_code, spot_code, lbl, bkey in (
        ("nf_IF0", "sh000300", "IF主力", "IF"),
        ("nf_IC0", "sh000905", "IC主力", "IC"),
        ("nf_IM0", "sh000852", "IM主力", "IM"),
    ):
        fq = sina_macro.get(fut_code)
        sq = quotes.get(spot_code)
        if fq and sq and sq.get("last", 0) > 0:
            diff_pt = fq["last"] - sq["last"]
            diff_pct = diff_pt / sq["last"] * 100.0
            current_basis[bkey] = round(diff_pt, 1)
            if bkey == "IM":
                im_basis_pct = diff_pct
            tag = "升水" if diff_pt >= 0 else "贴水"
            delta_tag = ""
            if bkey in prev_basis:
                delta_tag = f" · 较前日 {diff_pt - float(prev_basis[bkey]):+.1f}点"
            basis_parts.append(f"{lbl} {fq['last']:.1f} ({tag} {diff_pt:+.1f}点/{diff_pct:+.2f}%{delta_tag})")

    now_hhmm = cur.strftime("%H:%M BJT")
    next_td = (next_trading_day_fn or _next_cn_trading_day)(cur)
    next_td_str = f"{next_td.strftime('%Y-%m-%d')}（{_fmt_cn_weekday(next_td)}）"
    out: list[str] = [
        f"=== FETCH_{session_mode.upper()}_OK ===",
        "=== CONTEXT_BEGIN ===",
        f"今天日期：{today_str}（{_fmt_cn_weekday(cur)}）",
        f"下个交易日：{next_td_str}",
        f"场次模式：{session_label}（{session_mode}）",
        f"A股最近已收盘交易日：{effective_trade_date}",
    ]
    if is_premarket_intraday:
        out.append(
            f"⚠️ [盘中调试保护] 当前抓取时间为 {now_hhmm}（A股已开盘），255 日量化技术锚点已自动锁定前日收盘（{effective_trade_date}）；"
            "下方面板实时行情快照仅供参考，请严格以「前日收盘归档」和锁定后的量化锚点作为前日基准！"
        )
    if is_close_intraday:
        out.append(
            f"⚠️ [盘中实时快照 {now_hhmm}，非 15:00 收盘价] 本次因 FORCE_RUN=1 于盘中触发，RVOL 已按已交易 {elapsed_mins}/240 分钟折算全天，严禁将该快照写入跨日收盘记忆库！"
        )

    out.extend(_format_memory_block(mem_cn, max_memory_days=max_memory_days))

    live_macro_bits = []
    for mk in ("hf_CHA50CFD", "fx_susdcnh", "hf_XAU", "hf_OIL"):
        mv = sina_macro.get(mk)
        if mv:
            fmt = f"{mv['last']:.4f}" if mk == "fx_susdcnh" else f"{mv['last']:,.2f}"
            live_macro_bits.append(f"{mv['name']} {fmt} ({mv['pct']:+.2f}%)")
    if btc_rt:
        live_macro_bits.append(f"比特币(24h实时) ${btc_rt['last']:,.0f} ({btc_rt['pct']:+.2f}%)")

    us_inx_dt = quotes.get("us.INX", {}).get("time", "")
    if session_mode == "premarket":
        us_loader = load_us_report_fn or (lambda dt, inx_dt: _load_latest_us_report(us_bot_dir, dt, inx_dt))
        us_src, us_mkt_txt, us_news_sum, us_holiday_warn = us_loader(cur, us_inx_dt)
        out.extend([
            "",
            "==========================================",
            f"【一、🌍 海外市场与 24h 实时定价锚（{us_src or '直接采用实时跨资产与海外映射报价'}）】",
            "==========================================",
        ])
        if live_macro_bits:
            out.append(f"· 实时跨资产先导锚（抓取于 {now_hhmm}）：" + " | ".join(live_macro_bits))
        if us_holiday_warn:
            out.append(us_holiday_warn)
        out.append("· 海外指数与 A 股产业链映射报价（括号内为最近交易日）：")
        for code, label in US_MAPPING:
            q = quotes.get(code)
            if q:
                q_dt = str(q.get("time") or "")[:10]
                dt_s = f" [{q_dt}]" if q_dt else ""
                out.append(f"  - {label} ({code})：{q['last']} ({q['pct_str']}){dt_s}")
        if us_mkt_txt:
            out.append("\n· 今早《美股收盘 & 加密行情日报》正稿参考（请直接承接其中 2Y/10Y 美债、VIX/VIX3M、AI 自选股五层分化与核心叙事）：")
            out.append(us_mkt_txt)
        if us_news_sum:
            out.append("\n· 今早《美股要闻》30 秒速览：")
            out.append(us_news_sum)

        close_loader = load_close_archive_fn or (lambda td: _load_latest_a_share_close_archive(archive_dir, td))
        prev_dt, prev_close_txt = close_loader(today_str)
        if prev_close_txt:
            out.extend([
                "",
                "==========================================",
                f"【二、📜 前一日 A 股收盘复盘归档（{prev_dt}，用于盘前主线延续性与兑现研判）】",
                "==========================================",
                prev_close_txt,
            ])
    else:
        close_us_holiday_warn = ""
        expected_us_back = 3 if cur.weekday() == 0 else 1
        expected_us_dt = (cur - timedelta(days=expected_us_back)).strftime("%Y-%m-%d")
        m_close_inx = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", us_inx_dt or "")
        if m_close_inx:
            inx_iso = f"{m_close_inx.group(1)}-{m_close_inx.group(2)}-{m_close_inx.group(3)}"
            if inx_iso < expected_us_dt:
                close_us_holiday_warn = (
                    f"⚠️ 隔夜美股休市提示：昨夜（{expected_us_dt}）美股无新增收盘，下方美股报价为 {inx_iso} 旧收盘（已于前一日消化），"
                    "严禁称作“隔夜美股”或作为今日走出独立行情的对比基准！"
                )
        out.extend([
            "",
            "==========================================",
            f"【一、🌍 实时跨资产锚与海外参照（抓取于 {now_hhmm}）】",
            "==========================================",
        ])
        if live_macro_bits:
            out.append("- 实时跨资产先导锚：" + " | ".join(live_macro_bits))
        if close_us_holiday_warn:
            out.append(close_us_holiday_warn)
        for code, label in US_MAPPING:
            q = quotes.get(code)
            if q:
                q_dt = str(q.get("time") or "")[:10]
                dt_s = f" [{q_dt}]" if q_dt else ""
                out.append(f"- {label} ({code})：{q['last']} ({q['pct_str']}){dt_s}")

    idx_title = (
        "【三、🇨🇳 A股核心指数、微观结构宽度与 255 日量化技术锚点（MA20/50/200 · HV20 · Z_vol · CLV · RVOL · RSI14 · 布林%B）】"
        if session_mode == "premarket"
        else "【二、🇨🇳 A股今日核心指数、微观结构宽度与 255 日量化技术诊断（MA20/50/200 · HV20 · Z_vol · CLV · RVOL · RSI14 · 布林%B）】"
    )
    br_parts = []
    if em_breadth.get("up") is not None:
        exchanges = em_breadth.get("breadth_exchanges", 3)
        if exchanges == 3:
            label = "全市场真实宽度"
        elif em_breadth.get("breadth_source"):
            label = f"沪深A股真实宽度（{em_breadth['breadth_source']}）"
        else:
            label = f"部分市场宽度（{exchanges}/3 家交易所）"
        br_parts.append(f"{label} {em_breadth['up']} 涨 / {em_breadth['down']} 跌")
    if em_breadth.get("zt") is not None:
        lbc_s = f"（最高 {em_breadth['max_lbc']} 连板）" if em_breadth.get("max_lbc") else ""
        br_parts.append(f"自然涨停 {em_breadth['zt']} 家{lbc_s}")
    if em_breadth.get("dt") is not None:
        br_parts.append(f"跌停 {em_breadth['dt']} 家")
    if em_breadth.get("zb") is not None:
        zt_n = em_breadth.get("zt")
        zb_n = em_breadth["zb"]
        rate = ""
        if zt_n is not None and zt_n + zb_n > 0:
            rate = f"（封板率 {zt_n / (zt_n + zb_n):.0%}）"
        br_parts.append(f"炸板 {zb_n} 家{rate}")
    breadth_real_str = " | ".join(br_parts)

    bond_str = " | ".join(
        f"{lbl} {quotes[c]['last']:.3f} ({quotes[c]['pct_str']})"
        for c, lbl in CN_BOND_ETFS if quotes.get(c) and quotes[c].get("last", 0) > 0
    )
    csi300_etf_amt = sum(quotes[c]["amount_yi"] for c, _ in CN_CSI300_ETFS if quotes.get(c) and quotes[c].get("last", 0) > 0)
    etf_parts: list[str] = []
    if csi300_etf_amt > 0 and quotes.get("sh510300"):
        etf_parts.append(f"沪深300四龙头ETF {quotes['sh510300']['pct_str']} (合计成交 {csi300_etf_amt:.1f}亿)")
    for c, lbl in CN_BROAD_ETFS[1:]:
        if quotes.get(c) and quotes[c].get("last", 0) > 0:
            etf_parts.append(f"{lbl} {quotes[c]['pct_str']} (成交 {quotes[c]['amount_yi']:.1f}亿)")
    broad_etf_str = " | ".join(etf_parts)

    etf_arb_alerts: list[str] = []
    for etf_c, idx_c, lbl in CN_ETF_INDEX_PAIRS:
        eq = quotes.get(etf_c)
        iq = quotes.get(idx_c)
        if eq and iq and eq.get("last", 0) > 0 and iq.get("last", 0) > 0:
            sp = eq["pct"] - iq["pct"]
            if sp >= 0.80:
                etf_arb_alerts.append(f"⚠️ {lbl}相对指数显著溢价 {sp:+.2f}%（ETF {eq['pct_str']} vs 指数 {iq['pct_str']}，留意{next_td_str}开盘 AP 申购套利机械抛压）")
            elif sp <= -0.80:
                etf_arb_alerts.append(f"⚠️ {lbl}相对指数显著折价 {sp:+.2f}%（ETF {eq['pct_str']} vs 指数 {iq['pct_str']}，留意{next_td_str}开盘 AP 赎回套利承接）")

    out.extend([
        "",
        "==========================================",
        idx_title,
        "==========================================",
        f"- 沪深两市合计成交额：{cn_total_amt:,.1f} 亿元（上证 {sh_amt:,.1f} 亿 + 深证 {sz_amt:,.1f} 亿；含北交所全市场约 {cn_all_amt:,.1f} 亿）{amt_delta_str}",
        f"- 风格因子差：{style_str}",
    ])
    if breadth_real_str:
        out.append(f"- {breadth_real_str}")
    out.append(
        f"- 机构主线池宽度：{len(cn_sec_all)} 大主线 {cn_sec_up} 涨 {cn_sec_down} 跌 | "
        f"{len(active_pool_quotes)} 只活跃龙头 {cn_stk_up} 涨 {cn_stk_down} 跌"
    )
    if bond_str:
        out.append(f"- 国内利率代理（股债跷跷板）：{bond_str}")
    if basis_parts:
        out.append("- 股指期货主力基差：" + " | ".join(basis_parts))
    if broad_etf_str:
        out.append(f"- 宽基 ETF 成交额代理（含国家队核心标的）：{broad_etf_str}")
    if cn_margin and cn_margin.get("rzrqye_yi", 0) > 0:
        d_part = f"较前日 {cn_margin['delta_yi']:+.1f} 亿 | " if cn_margin.get("delta_yi") is not None else ""
        out.append(
            f"- 两融杠杆资金（T-1，{cn_margin.get('date', '?')}）：两融余额 {cn_margin['rzrqye_yi']:,.1f} 亿"
            f"（{d_part}融资余额 {cn_margin.get('rzye_yi', 0.0):,.1f} 亿 · 融资净买入 {cn_margin.get('rzjme_yi', 0.0):+.1f} 亿）"
        )
    if etf_arb_alerts:
        out.append("- 宽基 ETF 场内折溢价异动监测：" + " | ".join(etf_arb_alerts))

    for code, label in CN_INDICES:
        q = quotes.get(code)
        if not q:
            continue
        md = ma_detail_map.get(code) or {}
        ma_info = f" | {md['text']}" if md.get("text") else ""
        if is_premarket_intraday and md.get("bar"):
            b = md["bar"]
            out.append(f"- {label} ({code}) [前收 {b['date']}]：{b['close']:.2f} ({b['pct']:+.2f}%) | 振幅 {b['amplitude']:.2f}%{ma_info}")
        else:
            out.append(f"- {label} ({code})：{q['last']:.2f} ({q['pct_str']}) | 振幅 {q['amplitude']:.2f}%{ma_info}")

    above_cnt = 0
    tot_cnt = 0
    for mcode in ("sh000001", "sz399006", "sh000688"):
        md = ma_detail_map.get(mcode) or {}
        ab = md.get("above_ma200")
        if ab is None and md.get("text"):
            if "年线上方" in md["text"]:
                ab = True
            elif "跌破年线" in md["text"]:
                ab = False
        if ab is not None:
            tot_cnt += 1
            if ab:
                above_cnt += 1
    cn_regime_hint = compute_cn_regime_hint(
        above_ma200_count=above_cnt,
        ma200_total=tot_cnt,
        up_count=em_breadth.get("up"),
        down_count=em_breadth.get("down"),
        sec_up=cn_sec_up,
        sec_total=len(cn_sec_all),
        im_basis_pct=im_basis_pct,
        limit_up=em_breadth.get("zt"),
        limit_down=em_breadth.get("dt"),
    )
    out.append(f"- 客观状态灯锚点（脚本预计算）：{cn_regime_hint}")

    sec_title = (
        "【四、🇨🇳 A股 16 大高纯度机构主线领涨/领跌 Top 3（主榜）与全市场行业补充】"
        if session_mode == "premarket"
        else "【三、🇨🇳 A股今日 16 大高纯度机构主线领涨/领跌 Top 3（主榜）与全市场行业补充】"
    )
    out.extend([
        "",
        "==========================================",
        sec_title,
        "==========================================",
    ])
    out.extend(_format_sector_block("🔥 A股 16 大机构主线领涨 Top 3（主榜，含样本总成交额）：", cn_pool_sectors["gainers"], is_gainer=True))
    out.extend(_format_sector_block("❄️ A股 16 大机构主线领跌 Top 3（主榜，严禁混入收涨股）：", cn_pool_sectors["losers"], is_gainer=False))
    if em_sectors:
        sec_src = em_sectors.get("source") or "全市场行业榜"
        out.extend(_format_sector_block(f"⚡ 盘外热点行业参考（{sec_src}，已过滤迷你伪行业）：", em_sectors["gainers"], is_gainer=True))
        out.extend(_format_sector_block(f"⚡ 盘外承压行业参考（{sec_src}）：", em_sectors["losers"], is_gainer=False))

    cn_cal_hints = (macro_hints_fn or _build_cn_macro_calendar_hints)(cur)
    if cn_cal_hints:
        out.extend([
            "",
            "==========================================",
            "【📅 国内宏观发布窗口提示（未来 5 个自然日）】",
            "==========================================",
            "· " + " | ".join(cn_cal_hints),
        ])

    tele_title = (
        f"【五、📰 收盘后至开盘前（上一交易日 15:00 – 今日 09:24）宏观政策与行业电报（已净化，最新 {len(telegraph)} 条）】"
        if session_mode == "premarket"
        else f"【四、📰 实时 7x24 财经电报与政策/行业/公司催化（已净化，最新 {len(telegraph)} 条）】"
    )
    out.extend([
        "",
        "==========================================",
        tele_title,
        "==========================================",
    ])
    for t in telegraph:
        out.append(f"· {t}")

    if exa_catalyst_block:
        out.extend(["", "==========================================", exa_catalyst_block, "=========================================="])
    if exa_macro_lines:
        out.extend([
            "",
            "==========================================",
            f"【七、📡 Exa 轻量检索补充（当日重要宏观/日程结果，共 {len(exa_macro_lines)} 条）】",
            "==========================================",
            *exa_macro_lines,
        ])

    out.append("=== CONTEXT_END ===")

    sh_q = quotes.get("sh000001", {})
    cy_q = quotes.get("sz399006", {})
    kc_q = quotes.get("sh000688", {})

    snapshot_for_memory = None
    if not is_close_intraday:
        snapshot_for_memory = {
            "date": effective_trade_date,
            "cn": {
                "date": effective_trade_date,
                "indices": (
                    f"上证 {sh_q.get('last', 0):.2f} ({sh_q.get('pct_str', '?')}) | "
                    f"创业板 {cy_q.get('last', 0):.2f} ({cy_q.get('pct_str', '?')}) | "
                    f"科创50 {kc_q.get('last', 0):.2f} ({kc_q.get('pct_str', '?')})"
                ),
                "turnover": f"{cn_total_amt:,.1f}亿",
                "turnover_yi": round(cn_total_amt, 1),
                "sh_close": round(sh_q.get("last", 0.0), 2),
                "csi300_close": round(quotes.get("sh000300", {}).get("last", 0.0), 2),
                "futures_basis": current_basis,
                "breadth_str": breadth_real_str or f"{cn_stk_up}涨/{cn_stk_down}跌(样本)",
                "style_str": f"1000-300 {style_1000_300:+.2f}%",
                "style_1000_300": round(style_1000_300, 2),
                "top3_gainers": [f"{s['name']}({s['pct']:+.2f}%)" for s in cn_pool_sectors["gainers"]],
                "top3_losers": [f"{s['name']}({s['pct']:+.2f}%)" for s in cn_pool_sectors["losers"]],
            },
        }

    meta = {
        "log_summary": f"A股({session_mode}) 255日量化微观结构+16大主线 ({len(quotes)}标的) + 电报 {len(telegraph)} 条",
        "metrics": {
            "session": session_mode,
            "quotes_count": len(quotes),
            "telegraph_count": len(telegraph),
            "intraday_snapshot": is_close_intraday,
        },
        "snapshot": snapshot_for_memory,
    }
    return out, meta


def classify_cn_memory_entry(snap: dict[str, Any], text_cn: str) -> dict[str, Any]:
    sig, focus = _extract_signal_and_focus(text_cn)
    return {**snap["cn"], "signal": sig, "signal_color": classify_signal_color(sig), "focus": focus}
