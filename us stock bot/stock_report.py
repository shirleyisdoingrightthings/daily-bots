#!/usr/bin/python3
"""
美股收盘 & 24h 加密行情合盘日报
- Orchestrator + backward-compatible facade over `us_catalog`, `us_sources`, `us_context`, `market_events`.
- 运行模式：fetch / news-raw / send
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime
from functools import partial
from pathlib import Path

import requests

_BOT_DIR = Path(__file__).resolve().parent
REPO_ROOT = _BOT_DIR.parent
for _p in (str(_BOT_DIR), str(REPO_ROOT / "shared")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import us_sources as _uss  # noqa: E402
from _bot_core.delivery_state import delivery_part, serialize_delivery  # noqa: E402
from bot_utils import (  # noqa: E402, F401
    DEFAULT_BROWSER_UA,
    already_ran_today,
    archive_and_sync_notion,
    atomic_json_write,
    atomic_write_text,
    emit_fetch_output,
    exa_agent_verify_catalysts,
    exa_enrich_enabled,
    exa_fetch_contents,
    exa_search_fallback,
    extract_hrefs,
    fetch_article_text,
    fetch_rss,
    finalize_notion_and_log,
    format_exa_catalyst_block,
    format_ledger_context,
    get_thread_session,
    load_daily_ledger,
    load_sent_urls,
    make_logger,
    make_pending_saver,
    notion_log_tag,
    parallel_map,
    parse_entry_date,
    proxy_ok,
    record_daily_ledger,
    record_sent_urls,
    redact_secrets,
    sanitize_html,
    send_feishu,
    update_zero_streak,
    url_key,
    validate_draft_freshness_and_identity,
    with_retry,
)
from market_events import _canonical_macro_name, _format_financial_events_block, _parse_market_cap  # noqa: E402, F401
from market_holidays import NYSE_HOLIDAYS as _NYSE_HOLIDAYS  # noqa: E402, F401
from quant_utils import (  # noqa: E402, F401
    calc_bollinger_20,
    calc_hv20,
    calc_hv60,
    calc_wilder_rsi,
    classify_signal_color,
    compute_us_regime_hint,
    extract_signal_and_focus,
    fetch_gtimg_kline_bars,
    format_signal_calibration,
    format_vol_regime,
    load_market_memory,
    save_market_memory,
)
from us_catalog import (  # noqa: E402, F401
    CNBC_QUOTE_URL,
    CORE_BREADTH_30,
    INDICES,
    MACRO,
    RISK_GAUGES,
    RSS_SOURCES,
    SECTORS,
    SECTOR_STOCKS,
    WATCHLIST,
    _MACRO_EVENT_RE,
    _MACRO_NOISE_RE,
    _NOISE_NEWS_TITLE_RE,
    _NYSE_HALF_DAYS,
    _SKIP_EXA_TITLE_RE,
    _US_BRAND_ALIASES,
    _US_MA_MAP,
    _apply_spot_to_perp_oi,
    _fmt_intraday_structure,
    _format_oi_chg_str,
    _match_watchlist_hits,
    _num,
    _pct,
    _resolve_session_vix,
    _rss_source_label,
    _select_uncovered_us_movers,
    fmt_quote,
    load_custom_watchlist as _catalog_load_custom_watchlist,
    session_date,
)
from us_context import (  # noqa: E402, F401
    _extract_us_signal_and_focus,
    _format_custom_watchlist_block,
    _format_us_memory_block as _ctx_format_us_memory_block,
    _summary_and_metrics,
    build_context as _ctx_build_context,
)

LOG_FILE = Path(__file__).parent / "logs" / "run.log"
JSONL_FILE = Path(__file__).parent / "logs" / "run.jsonl"
LOG_FILE.parent.mkdir(exist_ok=True)
CACHE_FILE = Path(__file__).parent / "pending_messages.json"

DRAFT_MARKET = Path(__file__).parent / "logs" / "report_market.txt"
DRAFT_NEWS = Path(__file__).parent / "logs" / "report_news.txt"
FETCH_META = Path(__file__).parent / "logs" / "fetch_meta.json"
LAST_CONTEXT = Path(__file__).parent / "logs" / "last_context.txt"
SENT_URLS = Path(__file__).parent / "logs" / "sent_urls.json"
ZERO_STREAK = Path(__file__).parent / "logs" / ".zero_streak.json"
ZERO_STREAK_THRESHOLD = 3
LAST_SESSION = Path(__file__).parent / "logs" / ".last_session"
MARKET_MEMORY = Path(__file__).parent / "logs" / "market_memory.json"
MAX_MEMORY_DAYS = 5
MAX_MEMORY_STORAGE = 60
WATCHLIST_FILE = Path(os.getenv("WATCHLIST_FILE") or (Path(__file__).parent / "watchlist.json"))

_PROXY = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
SESSION = requests.Session()
SESSION.proxies = {"http": _PROXY, "https": _PROXY}
_ORIG_SESSION = SESSION


def _http_session() -> requests.Session:
    if (
        SESSION is not _ORIG_SESSION
        or "get" in getattr(SESSION, "__dict__", {})
        or "post" in getattr(SESSION, "__dict__", {})
    ):
        return SESSION
    return get_thread_session(proxy_url=_PROXY or None)


if _PROXY:
    os.environ.setdefault("HTTP_PROXY", _PROXY)
    os.environ.setdefault("HTTPS_PROXY", _PROXY)

write_log = make_logger(LOG_FILE, JSONL_FILE)
save_pending = make_pending_saver(CACHE_FILE)

FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", "")
COINGECKO_API_KEY = os.getenv("COINGECKO_API_KEY", "")
_UA = DEFAULT_BROWSER_UA


# ---- Backward-compatible helpers & wrappers (preserve test patch seams) ----

def _compute_rsi14(closes: list[float]) -> float | None:
    return calc_wilder_rsi(closes, period=14)


def _compute_bollinger_20(closes: list[float]) -> tuple[float, float, float, float] | None:
    return calc_bollinger_20(closes, period=20, num_std=2.0)


def _compute_hv20(closes: list[float]) -> float | None:
    return calc_hv20(closes)


def load_custom_watchlist(path: Path | None = None) -> dict | None:
    return _catalog_load_custom_watchlist(path or WATCHLIST_FILE)


@with_retry(max_retries=2, base_delay=5, exceptions=(Exception,))
def fetch_quotes(symbols: list) -> dict:
    return _uss.fetch_quotes(symbols, session_fn=_http_session)


def _fetch_crypto_perp_metrics(spot_chg_map: dict[str, float | None] | None = None) -> dict:
    return _uss._fetch_crypto_perp_metrics(spot_chg_map, session_fn=_http_session)


def fetch_crypto_snapshot() -> dict:
    return _uss.fetch_crypto_snapshot(session_fn=_http_session, coingecko_api_key=COINGECKO_API_KEY)


def build_news_context(
    entries: list,
    custom_wl_syms: list[str] | None = None,
    today_ledger_urls: set | None = None,
    session_str: str = "",
) -> tuple:
    return _uss.build_news_context(
        entries,
        custom_wl_syms=custom_wl_syms,
        today_ledger_urls=today_ledger_urls,
        session_str=session_str,
        sent_urls_path=SENT_URLS,
        load_sent_urls_fn=load_sent_urls,
        fetch_article_text_fn=fetch_article_text,
        exa_enrich_enabled_fn=exa_enrich_enabled,
        exa_fetch_fn=exa_fetch_contents,
        exa_search_fn=exa_search_fallback,
    )


def fetch_us_ma_trends_detail(session_str: str = "", vix_val: float | None = None) -> tuple[dict, dict]:
    return _uss.fetch_us_ma_trends_detail(
        session_str=session_str,
        vix_val=vix_val,
        fetch_gtimg_kline_fn=fetch_gtimg_kline_bars,
    )


def fetch_financial_events(
    session_str: str,
    custom_wl_syms: set[str] | None = None,
    days_ahead: int = 5,
) -> dict:
    return _uss.fetch_financial_events(
        session_str,
        custom_wl_syms=custom_wl_syms,
        days_ahead=days_ahead,
        session_fn=_http_session,
    )


def _exa_macro_surprise_check(
    session_str: str,
    quotes: dict,
    fin_events: dict,
    news_lines: list[str],
) -> list[str]:
    return _uss._exa_macro_surprise_check(
        session_str, quotes, fin_events, news_lines, exa_search_fn=exa_search_fallback
    )


def _load_us_memory() -> list:
    return load_market_memory(MARKET_MEMORY)


def _format_us_memory_block() -> str:
    return _ctx_format_us_memory_block(_load_us_memory(), max_memory_days=MAX_MEMORY_DAYS)


def build_context(data: dict) -> str:
    return _ctx_build_context(
        data,
        load_memory_fn=_load_us_memory,
        mem_block=_format_us_memory_block(),
        watchlist=WATCHLIST,
        max_memory_days=MAX_MEMORY_DAYS,
    )


def send_report(text: str) -> int:
    webhook = os.getenv("FEISHU_WEBHOOK", "") or FEISHU_WEBHOOK
    return send_feishu(sanitize_html(text), webhook)


def _proxy_ok() -> bool:
    global _PROXY
    ok, _PROXY = proxy_ok(_PROXY, SESSION)
    return ok


# ---- Gathering & Run Modes ----

def gather(*, skip_if_session: str = "") -> dict | None:
    print("📈 抓取行情...", file=sys.stderr)
    custom_wl = load_custom_watchlist()
    custom_wl_syms = custom_wl["all_symbols"] if custom_wl else []
    if custom_wl:
        print(f"  ✓ 已加载个人自选股配置《{custom_wl['name']}》（{len(custom_wl_syms)} 只）", file=sys.stderr)

    sector_member_syms = [sym for members in SECTOR_STOCKS.values() for sym, _ in members]
    all_syms = list(dict.fromkeys(
        [s for s, _ in INDICES] + [s for s, _ in MACRO] + [s for s, _ in RISK_GAUGES] +
        [s for s, _ in SECTORS] + CORE_BREADTH_30 + WATCHLIST + sector_member_syms + custom_wl_syms + ["RSP"]
    ))
    quotes = {}
    try:
        quotes = fetch_quotes(all_syms)
    except Exception as e:
        print(f"[WARN] CNBC 行情抓取失败: {redact_secrets(str(e))}", file=sys.stderr)

    if not quotes or not quotes.get(".SPX"):
        print("[WARN] CNBC 行情源无标普数据，视为行情抓取失败", file=sys.stderr)
        return None
    print(f"  ✓ {len(quotes)} 个标的", file=sys.stderr)

    sess = session_date(quotes)
    if not sess:
        print("[WARN] 推不出收盘交易日，视为行情抓取失败", file=sys.stderr)
        return None
    print(f"  最近收盘交易日: {sess}", file=sys.stderr)
    if skip_if_session and sess == skip_if_session:
        return {"skipped_session": sess, "session": sess}

    vix_num, _ = _resolve_session_vix(quotes, sess)
    ledger = load_daily_ledger(exclude_bot="🗽 美股与加密")
    today_ledger_urls = ledger.get("urls") or set()
    ledger_block = format_ledger_context(exclude_bot="🗽 美股与加密")

    default_crypto = {
        "prices": {k: "未知" for k in ("BTC", "ETH", "SOL", "BNB", "XRP", "HYPE")},
        "global": {
            "btc_dominance": "未知",
            "total_market_cap_b": "未知",
            "market_cap_change_24h": "未知",
            "bull_bear_label": "未知",
        },
        "fear_val": "未知",
        "fear_label": "未知",
        "perp": {},
    }
    default_events = {"window": "", "holiday_alerts": [], "today_actuals": [], "earnings": [], "macro": []}

    def _run_rss_batch():
        rss_lists = parallel_map(
            lambda src_item: fetch_rss(src_item[0], src_item[1]),
            RSS_SOURCES,
            max_workers=6,
            total_timeout=35,
            default=[],
        )
        entries = []
        fetched_counts: dict = {}
        for (url, _limit), es in zip(RSS_SOURCES, rss_lists):
            es = es or []
            domain = _rss_source_label(url)
            for e in es:
                e["__src"] = domain
            entries.extend(es)
            fetched_counts[domain] = fetched_counts.get(domain, 0) + len(es)
            print(f"  ✓ {len(es)} 条  {url}", file=sys.stderr)
        news_lines, kept_per_source, drops = build_news_context(
            entries,
            custom_wl_syms=custom_wl_syms,
            today_ledger_urls=today_ledger_urls,
            session_str=sess,
        )
        return entries, fetched_counts, news_lines, kept_per_source, drops

    print("\n📡 抓取 RSS 源...", file=sys.stderr)
    bg_jobs = [
        ("crypto", dict(default_crypto), "加密行情", fetch_crypto_snapshot),
        ("events", dict(default_events), "财报与宏观日程", partial(fetch_financial_events, sess, set(custom_wl_syms))),
        ("ma", ({}, {}), "美股均线/技术指标", partial(fetch_us_ma_trends_detail, session_str=sess, vix_val=vix_num)),
        ("rss", ([], {}, [], {}, {"dup": 0, "already_sent": 0, "stale": 0, "off_topic": 0, "ledger_dup": 0}), "RSS 新闻", _run_rss_batch),
    ]
    bg_results = parallel_map(
        lambda job: job[3](),
        bg_jobs,
        max_workers=4,
        total_timeout=45,
        default=None,
        on_error=lambda job, exc: print(f"[WARN] {job[2]}抓取异常: {redact_secrets(str(exc))}", file=sys.stderr),
    )
    bg_map = {key: (default_val if res is None else res) for (key, default_val, _lbl, _fn), res in zip(bg_jobs, bg_results)}
    crypto = bg_map["crypto"]
    fin_events = bg_map["events"]
    ma_trends, rvols = bg_map["ma"]
    entries, fetched_counts, news_lines, kept_per_source, drops = bg_map["rss"]

    news_count = len(news_lines)
    source_stats = {d: {"fetched": n, "kept": kept_per_source.get(d, 0)} for d, n in fetched_counts.items()}
    zero_sources = [d for d, s in source_stats.items() if s["kept"] == 0]
    stale_sources = update_zero_streak(ZERO_STREAK, zero_sources, list(source_stats), threshold=ZERO_STREAK_THRESHOLD)
    try:
        streak_now = json.loads(ZERO_STREAK.read_text(encoding="utf-8"))
    except Exception:
        streak_now = {}

    print(f"\n📰 共抓取 {len(entries)} 条 → 保留 {news_count} 条有效新闻", file=sys.stderr)
    print(
        f"   过滤明细：重复 {drops['dup']} · 已播过 {drops['already_sent']} · "
        f"超 48h {drops['stale']} · 非美股 {drops.get('off_topic', 0)} · "
        f"无正文 {drops.get('no_content', 0)}",
        file=sys.stderr,
    )
    for d, s in sorted(source_stats.items(), key=lambda kv: -kv[1]["kept"]):
        n = streak_now.get(d, 0)
        flag = f"  ⚠️ 零产（连续 {n} 天）" if s["kept"] == 0 else ""
        print(f"   {d:26s} 抓{s['fetched']:>2} → 留{s['kept']:>2}{flag}", file=sys.stderr)

    print("\n🪙 抓取加密核心行情...", file=sys.stderr)
    print(f"  ✓ BTC {crypto['prices'].get('BTC', '未知')} | 恐贪指数 {crypto['fear_val']} ({crypto['fear_label']})", file=sys.stderr)

    print("\n📅 抓取未来 5 个交易日重大财报与宏观日程...", file=sys.stderr)
    print(f"  ✓ 财报 {len(fin_events.get('earnings') or [])} 条 | 宏观 {len(fin_events.get('macro') or [])} 条", file=sys.stderr)

    exa_catalysts = []
    exa_macro_lines = []
    if exa_enrich_enabled():
        uncovered = _select_uncovered_us_movers(quotes, news_lines, max_total=6, custom_wl=custom_wl)
        if uncovered:
            print(
                f"\n🔍 触发 Exa Agent 异动股定向催化补盲（{len(uncovered)} 只未命中 RSS）："
                + "、".join(f"{u['symbol']}({u['pct_change']})" for u in uncovered),
                file=sys.stderr,
            )
            exa_jobs = [
                ("cat", partial(exa_agent_verify_catalysts, uncovered, market_label="美股", session_date=sess, max_entities=6)),
                ("mac", partial(_exa_macro_surprise_check, sess, quotes, fin_events, news_lines)),
            ]
            exa_res = parallel_map(
                lambda job: job[1](),
                exa_jobs,
                max_workers=2,
                total_timeout=195,
                default=[],
                on_error=lambda job, exc: print(f"[WARN] Exa {job[0]} 异常: {redact_secrets(str(exc))}", file=sys.stderr),
            )
            exa_catalysts = exa_res[0] or []
            exa_macro_lines = exa_res[1] or []
        else:
            exa_macro_lines = _exa_macro_surprise_check(sess, quotes, fin_events, news_lines)
        if exa_macro_lines:
            print(f"  ✓ Exa 高波动当日宏观冲击补查命中 {len(exa_macro_lines)} 条", file=sys.stderr)

    return {
        "quotes": quotes, "session": sess,
        "crypto": crypto,
        "ma_trends": ma_trends,
        "rvols": rvols,
        "fin_events": fin_events,
        "custom_watchlist": custom_wl,
        "ledger_block": ledger_block,
        "exa_catalysts": exa_catalysts,
        "exa_macro_lines": exa_macro_lines,
        "news_lines": news_lines,
        "news_count": news_count, "entries": entries,
        "zero_sources": zero_sources, "source_stats": source_stats,
        "stale_sources": stale_sources,
        "today": datetime.now().strftime("%Y-%m-%d"),
    }


def run_fetch() -> int:
    if already_ran_today(LOG_FILE):
        print("=== SKIP_ALREADY_RAN ===")
        return 0

    if not _proxy_ok():
        print(f"=== SKIP_PROXY === {redact_secrets(_PROXY)}")
        return 0

    try:
        last = LAST_SESSION.read_text(encoding="utf-8").strip()
    except Exception:
        last = ""

    if os.getenv("FORCE_RUN") == "1":
        last = ""
    data = gather(skip_if_session=last)
    if data is None:
        print("=== SKIP_NO_QUOTES ===")
        write_log("WARN", "行情数据抓取失败，跳过本次发送，等待下次运行")
        return 0

    sess = data["session"]
    if data.get("skipped_session") or (sess and sess == last):
        print(f"=== SKIP_NO_NEW_SESSION === {sess}")
        write_log("WARN", f"无有效新闻（{sess} 收盘已播报过，无新交易日）")
        return 0

    summary, metrics = _summary_and_metrics(data)
    q = data["quotes"]
    sec_rows = []
    for sym, name in SECTORS:
        qq = q.get(sym)
        if qq and _pct(qq) is not None:
            sec_rows.append((name, sym, qq.get("change_pct", "?"), _pct(qq)))
    sec_rows.sort(key=lambda r: -r[3])
    spx_q, ixic_q, dji_q = q.get(".SPX", {}), q.get(".IXIC", {}), q.get(".DJI", {})
    snapshot = {
        "session": sess,
        "spx_close": _num(spx_q.get("last")),
        "indices": (
            f"标普 {spx_q.get('last','?')}({spx_q.get('change_pct','?')}) | "
            f"纳指 {ixic_q.get('last','?')}({ixic_q.get('change_pct','?')}) | "
            f"道指 {dji_q.get('last','?')}({dji_q.get('change_pct','?')})"
        ),
        "top3_gainers": [f"{n}({s} {p})" for n, s, p, _ in sec_rows[:3]],
        "top3_losers": [f"{n}({s} {p})" for n, s, p, _ in reversed(sec_rows[-3:])] if len(sec_rows) >= 3 else [],
    }
    atomic_json_write(
        FETCH_META,
        {"log_summary": summary, "metrics": metrics, "session": sess, "snapshot": snapshot},
        indent=None,
    )

    out = [
        "=== FETCH_OK ===",
        f"今天日期：{data['today']}",
        f"收盘交易日：{sess}",
        f"保留 {data['news_count']} 条有效新闻（共抓取 {len(data['entries'])} 条）",
    ]
    if last and last != sess:
        out.append(f"上次播报的收盘交易日：{last}")
    if data["zero_sources"]:
        out.append(f"零产源：{', '.join(data['zero_sources'])}")
    if data["stale_sources"]:
        out.append("=== SOURCE_ALERT ===")
        for d, n in data["stale_sources"].items():
            out.append(f"{d} 已连续 {n} 天零产，建议从 RSS_SOURCES 移除或更换")
        out.append("=== SOURCE_ALERT_END ===")
    out += ["=== CONTEXT_BEGIN ===", build_context(data), "=== CONTEXT_END ==="]
    emit_fetch_output(out, LAST_CONTEXT)
    return 0


def run_news_raw() -> int:
    """只读直抓实时美股 RSS 要闻并打印到 stdout（零写入、零 Antigravity/LLM 额度）。"""
    if not _proxy_ok():
        print(f"=== SKIP_PROXY === {redact_secrets(_PROXY)}")
        return 0
    custom_wl = load_custom_watchlist()
    custom_wl_syms = custom_wl["all_symbols"] if custom_wl else []
    ledger = load_daily_ledger(exclude_bot="🗽 美股与加密")
    lines = _uss.fetch_us_news_live(
        custom_wl_syms=custom_wl_syms,
        today_ledger_urls=ledger.get("urls") or set(),
        sent_urls_path=SENT_URLS,
        fetch_rss_fn=fetch_rss,
        build_news_fn=lambda *a, **kw: _uss.build_news_context(
            *a,
            load_sent_urls_fn=load_sent_urls,
            fetch_article_text_fn=fetch_article_text,
            **{k: v for k, v in kw.items() if k not in ("load_sent_urls_fn", "fetch_article_text_fn")},
        ),
    )
    if not lines:
        print("=== NO_NEWS ===")
        return 0
    emit_fetch_output(["=== NEWS_RAW_OK ===", *lines], save_to=None)
    return 0


@serialize_delivery(lambda *args, **kwargs: LOG_FILE)
def run_send() -> int:
    t0 = time.time()

    if already_ran_today(LOG_FILE):
        print("今天已成功运行过，跳过发送。如需强制请设置 FORCE_RUN=1。", file=sys.stderr)
        return 0

    if not DRAFT_MARKET.exists() or not DRAFT_NEWS.exists():
        write_log("FAIL", f"稿子文件缺失：需要 {DRAFT_MARKET.name} 与 {DRAFT_NEWS.name}")
        return 1
    market = DRAFT_MARKET.read_text(encoding="utf-8").strip()
    news = DRAFT_NEWS.read_text(encoding="utf-8").strip()
    if not market or not news:
        write_log("FAIL", "稿子文件为空（消息①或②）")
        return 1

    try:
        meta = json.loads(FETCH_META.read_text(encoding="utf-8"))
    except Exception:
        meta = {"log_summary": "AI写稿", "metrics": {}, "session": ""}
    sess_date = meta.get("session") or datetime.now().strftime("%Y-%m-%d")
    local_only = os.getenv("BOT_LOCAL_ONLY", "").strip() == "1"

    for dp, content, markers, need_hrefs in (
        (DRAFT_MARKET, market, ("美股收盘", "加密行情"), False),
        (DRAFT_NEWS, news, ("美股要闻",), True),
    ):
        ok_fresh, fresh_err = validate_draft_freshness_and_identity(
            dp,
            content,
            fetch_meta_path=FETCH_META,
            webhook=os.getenv("FEISHU_WEBHOOK", "") or FEISHU_WEBHOOK,
            expected_title_markers=markers,
            expected_date=sess_date if meta.get("session") else None,
            require_hrefs=need_hrefs,
            require_webhook=not local_only,
        )
        if not ok_fresh:
            write_log("FAIL", f"美股草稿校验拦截（{dp.name}）：{fresh_err}")
            return 1

    clean_market = sanitize_html(market)
    clean_news = sanitize_html(news)

    if local_only:
        print("📄 本地归档模式（--local-only），跳过飞书推送...", file=sys.stderr)
    else:
        print("📨 推送到飞书...", file=sys.stderr)
        market_already_sent = (meta.get("market_sent_session") == sess_date)
        if not market_already_sent:
            save_pending([clean_market, clean_news])
            try:
                with delivery_part("market"):
                    send_report(market)
            except Exception as e:
                write_log("FAIL", redact_secrets(f"飞书推送失败：{e}"))
                return 1
            try:
                if FETCH_META.exists():
                    meta.setdefault("fetch_completed_at", FETCH_META.stat().st_mtime)
                meta["market_sent_session"] = sess_date
                atomic_json_write(FETCH_META, meta, indent=None)
            except OSError as e:
                print(f"[WARN] 未能保存行情发送进度: {e}", file=sys.stderr)
        else:
            print("  ℹ️ 消息①（行情）本场次已发送，断点续发仅推送消息②（要闻）...", file=sys.stderr)
        save_pending([clean_news])
        try:
            with delivery_part("news"):
                send_report(news)
        except Exception as e:
            write_log("FAIL", redact_secrets(f"飞书推送失败：{e}"))
            return 1
        if "market_sent_session" in meta:
            meta.pop("market_sent_session", None)
            try:
                atomic_json_write(FETCH_META, meta, indent=None)
            except Exception:
                pass
        CACHE_FILE.unlink(missing_ok=True)
        print("  ✓ 推送成功", file=sys.stderr)

    hrefs = extract_hrefs(market) + extract_hrefs(news)
    if hrefs:
        total = record_sent_urls(SENT_URLS, hrefs)
        print(f"  ✓ 已归档 {len(hrefs)} 条链接用于跨天去重（档案共 {total} 条）", file=sys.stderr)

    record_daily_ledger("🗽 美股与加密", clean_news, hrefs, date_str=datetime.now().strftime("%Y-%m-%d"))

    if meta.get("session"):
        try:
            atomic_write_text(LAST_SESSION, meta["session"])
        except Exception as e:
            print(f"[WARN] .last_session 写入失败: {e}", file=sys.stderr)

    try:
        snap = meta.get("snapshot") or {}
        if snap.get("session"):
            sig, focus = _extract_us_signal_and_focus(market)
            entry = {**snap, "signal": sig, "signal_color": classify_signal_color(sig), "focus": focus}
            saved = save_market_memory(
                MARKET_MEMORY, entry, id_field="session", max_days=MAX_MEMORY_STORAGE
            )
            print(f"  ✓ 已更新美股跨日盘面状态记忆库（保留最近 {len(saved)} 个交易日）", file=sys.stderr)
    except Exception as e:
        print(f"[WARN] market_memory.json 写入失败: {e}", file=sys.stderr)

    combined_report = f"{clean_market}\n\n---\n\n{clean_news}"
    log_status_label = "本地归档成功（--local-only，跳过飞书）" if local_only else "飞书推送成功"
    finalize_notion_and_log(
        combined_report,
        source_name="🗽 美股与加密",
        date_str=sess_date,
        archive_dir=DRAFT_MARKET.parent / "archive",
        archive_filename=f"{sess_date}.txt",
        skip_notion_if_unconfigured=local_only,
        archive_and_sync_notion_fn=archive_and_sync_notion,
        write_log=write_log,
        log_prefix=f"AI写稿 → {meta.get('log_summary', '')} → {log_status_label}",
        base_metrics=meta.get("metrics", {}),
        extra_metrics={"ai_calls": 0, "source": "antigravity"},
        started_at=t0,
        local_only=local_only,
    )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="美股收盘日报")
    parser.add_argument(
        "--mode", choices=["fetch", "news-raw", "send"], required=True,
        help="fetch=抓取并输出 context（零 API）/ news-raw=休市日直抓实时新闻 / send=发送写好的两稿",
    )
    parsed = parser.parse_args()

    try:
        if parsed.mode == "fetch":
            sys.exit(run_fetch())
        if parsed.mode == "news-raw":
            sys.exit(run_news_raw())
        sys.exit(run_send())
    except Exception:
        err = redact_secrets(traceback.format_exc().strip().splitlines()[-1])
        write_log("FAIL", err)
        raise
