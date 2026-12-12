#!/usr/bin/python3
"""
🇨🇳 A股智能决策日报（09:05–09:24 开盘前瞻紧接美股收盘日报 + 16:15 收盘复盘）
- Orchestrator + backward-compatible facade over `cn_catalog`, `cn_sources`, `market_context_cn`.
- 运行模式：fetch / raw-fetch / render / send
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
from typing import Any, Callable

import requests

_BOT_DIR = Path(__file__).resolve().parent
REPO_ROOT = _BOT_DIR.parent
for _p in (str(_BOT_DIR), str(REPO_ROOT / "shared")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cn_sources as _cs  # noqa: E402
from cn_catalog import (  # noqa: E402, F401
    CN_BOND_ETFS,
    CN_BROAD_ETFS,
    CN_CSI300_ETFS,
    CN_ETF_INDEX_PAIRS,
    CN_INDICES,
    CN_SECTOR_POOL,
    MA_TARGET_INDICES,
    US_MAPPING,
    _build_cn_macro_calendar_hints,
    _clean_cn_name,
    _elapsed_cn_trading_minutes,
    _fmt_cn_weekday,
    _format_std_symbol,
    _industry_family_key,
    _is_cn_holiday as _catalog_is_cn_holiday,
    _is_month_end,
    _next_cn_trading_day as _catalog_next_cn_trading_day,
    _parse_int_count,
    _parse_sina_ctime,
    _pick_sector_top3,
    _prev_cn_trading_day as _catalog_prev_cn_trading_day,
    _safe_float,
    _select_uncovered_a_share_movers,
    _tracked_core_names,
    compute_pool_sectors_top3,
)
from market_context_cn import (  # noqa: E402, F401
    _extract_signal_and_focus,
    _format_memory_block,
    _format_sector_block,
    _load_latest_a_share_close_archive as _ctx_load_close_archive,
    _load_latest_us_report as _ctx_load_us_report,
    build_cn_context_and_meta,
    classify_cn_memory_entry,
)
from _bot_core.delivery import send_with_pending  # noqa: E402
from _bot_core.delivery_state import delivery_part, serialize_delivery  # noqa: E402
from market_holidays import CN_HOLIDAYS as _CN_HOLIDAYS  # noqa: E402
from bot_utils import (  # noqa: E402, F401
    DEFAULT_BROWSER_UA,
    archive_and_sync_notion,
    atomic_json_write,
    bot_fromtimestamp,
    bot_now,
    bot_today,
    emit_fetch_output,
    exa_agent_verify_catalysts,
    exa_enrich_enabled,
    exa_search_fallback,
    extract_report_date,
    finalize_notion_and_log,
    format_exa_catalyst_block,
    get_thread_session,
    make_logger,
    make_pending_saver,
    notion_log_tag,
    parallel_map,
    redact_secrets,
    retry_sleep,
    sanitize_html,
    select_a_share_draft,
    send_feishu,
    validate_a_share_draft_session,
    validate_raw_cache,
)
from quant_utils import (  # noqa: E402, F401
    calc_bollinger_20,
    calc_hv20,
    calc_hv60,
    calc_wilder_rsi,
    classify_signal_color,
    compute_cn_regime_hint,
    fetch_cls_kline_bars,
    fetch_gtimg_kline_bars,
    format_signal_calibration,
    format_vol_regime,
    load_market_memory,
    save_market_memory,
)

BASE = Path(__file__).parent
LOG_FILE = BASE / "logs" / "run.log"
JSONL_FILE = BASE / "logs" / "run.jsonl"
LOG_FILE.parent.mkdir(exist_ok=True)
CACHE_FILE = BASE / "pending_messages.json"
FETCH_META = BASE / "logs" / "fetch_meta.json"
LAST_CONTEXT = BASE / "logs" / "last_context.txt"
MARKET_MEMORY = BASE / "logs" / "market_memory.json"
ARCHIVE_DIR = BASE / "logs" / "archive"
MAX_MEMORY_DAYS = 5
MAX_MEMORY_STORAGE = 60

DRAFT_CN = BASE / "logs" / "report_cn.txt"
US_BOT_DIR = REPO_ROOT / "us stock bot"

FEISHU_WEBHOOK_CN = os.getenv("FEISHU_WEBHOOK_CN", "")
_PROXY = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or ""

write_log = make_logger(LOG_FILE, JSONL_FILE)
save_pending = make_pending_saver(CACHE_FILE)

DIRECT_SESSION = requests.Session()
DIRECT_SESSION.trust_env = False
DIRECT_SESSION.proxies = {}
_ORIG_DIRECT_SESSION = DIRECT_SESSION
_UA = DEFAULT_BROWSER_UA


def _direct_session() -> requests.Session:
    if DIRECT_SESSION is not _ORIG_DIRECT_SESSION or "get" in getattr(DIRECT_SESSION, "__dict__", {}):
        return DIRECT_SESSION
    return get_thread_session(direct=True, headers={"User-Agent": _UA})


def _session_meta_path(session_mode: str) -> Path:
    return BASE / "logs" / f"fetch_meta_{session_mode}.json"


def _session_raw_cache_path(session_mode: str) -> Path:
    return BASE / "logs" / f"raw_cache_{session_mode}.json"


def _session_draft_path(session_mode: str) -> Path:
    return select_a_share_draft(BASE / "logs", DRAFT_CN, session_mode)


def _is_cn_holiday(day: datetime) -> bool:
    return _catalog_is_cn_holiday(day, _CN_HOLIDAYS)


def _next_cn_trading_day(ref_dt: datetime) -> datetime:
    return _catalog_next_cn_trading_day(ref_dt, _CN_HOLIDAYS)


def _prev_cn_trading_day(ref_dt: datetime) -> datetime:
    return _catalog_prev_cn_trading_day(ref_dt, _CN_HOLIDAYS)


def _calc_wilder_rsi(closes: list[float], period: int = 14) -> float | None:
    return calc_wilder_rsi(closes, period=period)


def _calc_bollinger_pct_b(closes: list[float], period: int = 20, num_std: float = 2.0) -> tuple[float, float, float] | None:
    bb = calc_bollinger_20(closes, period=period, num_std=num_std)
    if bb is None:
        return None
    _, upper, lower, pct_b = bb
    return pct_b, upper, lower


def _calc_hv20(closes: list[float]) -> float | None:
    return calc_hv20(closes)


# ---- Backward-compatible source wrappers (preserve test patch seams) ----

def fetch_gtimg_quotes(codes: list[str]) -> dict[str, dict[str, Any]]:
    return _cs.fetch_gtimg_quotes(codes, session_fn=_direct_session)


def fetch_sina_macro_and_futures() -> dict[str, dict[str, Any]]:
    return _cs.fetch_sina_macro_and_futures(session_fn=_direct_session)


def fetch_btc_realtime() -> dict[str, Any] | None:
    return _cs.fetch_btc_realtime(session_fn=_direct_session, proxy_url=_PROXY)


def _fetch_cls_breadth() -> dict[str, Any]:
    return _cs._fetch_cls_breadth(session_fn=_direct_session)


def _fetch_ths_limit_fallback(trade_date_compact: str, missing_keys: set[str]) -> dict[str, Any]:
    return _cs._fetch_ths_limit_fallback(trade_date_compact, missing_keys, session_fn=_direct_session)


def fetch_cn_breadth_and_limits(trade_date_compact: str) -> dict[str, Any]:
    return _cs.fetch_cn_breadth_and_limits(
        trade_date_compact,
        session_fn=_direct_session,
        fetch_cls_breadth_fn=_fetch_cls_breadth,
        fetch_ths_limit_fn=_fetch_ths_limit_fallback,
    )


def fetch_cn_turnover_history() -> dict[str, float]:
    return _cs.fetch_cn_turnover_history(session_fn=_direct_session, fetch_cls_kline_fn=fetch_cls_kline_bars)


def _fetch_cls_sectors_top3(exclude_families: set[str] | None = None) -> dict[str, Any] | None:
    return _cs._fetch_cls_sectors_top3(exclude_families, session_fn=_direct_session)


def _fetch_tencent_sectors_top3(exclude_families: set[str] | None = None) -> dict[str, Any] | None:
    return _cs._fetch_tencent_sectors_top3(exclude_families, session_fn=_direct_session)


def _fetch_sina_sectors_top3(exclude_families: set[str] | None = None) -> dict[str, Any] | None:
    return _cs._fetch_sina_sectors_top3(exclude_families, session_fn=_direct_session)


def fetch_cn_sectors_top3(exclude_families: set[str] | None = None) -> dict[str, Any] | None:
    return _cs.fetch_cn_sectors_top3(
        exclude_families,
        session_fn=_direct_session,
        fetch_cls_sectors_fn=_fetch_cls_sectors_top3,
        fetch_tencent_sectors_fn=_fetch_tencent_sectors_top3,
        fetch_sina_sectors_fn=_fetch_sina_sectors_top3,
    )


def fetch_cn_margin_balance() -> dict[str, Any]:
    return _cs.fetch_cn_margin_balance(session_fn=_direct_session)


def fetch_ma_trend_detail(
    code: str,
    live_quote: dict[str, Any] | None = None,
    today_str: str = "",
    live_date_compact: str = "",
    *,
    strict_prior_close: bool = False,
    intraday_minutes: int = 240,
) -> dict[str, Any]:
    return _cs.fetch_ma_trend_detail(
        code,
        live_quote,
        today_str,
        live_date_compact,
        strict_prior_close=strict_prior_close,
        intraday_minutes=intraday_minutes,
        session_fn=_direct_session,
        fetch_gtimg_kline_fn=fetch_gtimg_kline_bars,
        fetch_cls_kline_fn=fetch_cls_kline_bars,
    )


def fetch_sina_telegraph(
    limit: int = 35,
    session_mode: str = "close",
    max_age_hours: int | None = None,
    now_dt: datetime | None = None,
) -> list[str]:
    return _cs.fetch_sina_telegraph(
        limit=limit,
        session_mode=session_mode,
        max_age_hours=max_age_hours,
        now_dt=now_dt,
        session_fn=_direct_session,
        holidays=_CN_HOLIDAYS,
    )


def enrich_cn_macro_events(telegraph: list[str], today_str: str) -> list[str]:
    return _cs.enrich_cn_macro_events(telegraph, today_str, exa_search_fn=exa_search_fallback)


def _load_market_memory() -> list[dict[str, Any]]:
    return load_market_memory(MARKET_MEMORY, key="cn")


def _load_latest_a_share_close_archive(today_str: str = "") -> tuple[str, str]:
    return _ctx_load_close_archive(ARCHIVE_DIR, today_str)


def _load_latest_us_report(now: datetime | None = None, us_inx_date: str = "") -> tuple[str, str, str, str]:
    return _ctx_load_us_report(US_BOT_DIR, now, us_inx_date)


# ---- Orchestration (fetch / raw-fetch / render / send) ----

def _session_ran_today(log_file: Path, session_mode: str) -> bool:
    if os.getenv("FORCE_RUN") == "1" or not log_file.exists():
        return False
    today_prefix = bot_today(dt_cls=datetime)
    tag = f"({session_mode})"
    try:
        for line in log_file.read_text(encoding="utf-8").splitlines():
            if line.startswith(today_prefix) and "[OK]" in line and tag in line:
                return True
    except Exception:
        return False
    return False


def _is_in_window(now: datetime, session_mode: str) -> tuple[bool, str]:
    """严格时段防呆：premarket 锁死 08:30–09:24，close 锁死 >= 15:00。"""
    if session_mode == "premarket":
        if now.hour < 8 or (now.hour == 8 and now.minute < 30):
            return False, "未到 08:30 开盘前瞻窗口（premarket），自动跳过"
        if now.hour > 9 or (now.hour == 9 and now.minute > 24):
            return False, "已过 09:24 开盘前瞻窗口（已进入 09:25 集合竞价/开盘时段，premarket 自动跳过）"
    elif session_mode == "close":
        if now.hour < 15:
            return False, "未到 15:00 收盘时间（close），禁止盘中生成收盘复盘，自动跳过"
    return True, ""


def _check_fetch_guards(session_mode: str, now: datetime) -> int | None:
    if os.getenv("FORCE_RUN") != "1":
        in_win, skip_msg = _is_in_window(now, session_mode)
        if not in_win:
            print("=== SKIP_EXPIRED ===")
            write_log("WARN", skip_msg, metrics={"session": session_mode})
            return 0

    if _session_ran_today(LOG_FILE, session_mode):
        print("=== SKIP_ALREADY_RAN ===")
        return 0

    holiday = _is_cn_holiday(now)
    if (now.weekday() >= 5 or holiday) and os.getenv("FORCE_RUN") != "1":
        print("=== SKIP_NON_TRADING_DAY ===")
        reason = "法定节假日" if holiday else "周末非交易日"
        write_log("WARN", f"{reason}（{session_mode}），未出稿", metrics={"session": session_mode})
        return 0
    return None


def _collect_raw_payload(session_mode: str, now: datetime) -> tuple[dict[str, Any] | None, int]:
    today_str = now.strftime("%Y-%m-%d")
    session_label = {
        "premarket": "开盘前瞻（09:05–09:24 盘前）",
        "close": "收盘复盘（16:15 盘后）",
    }.get(session_mode, "收盘复盘（16:15 盘后）")
    print(f"🇨🇳 正在抓取 A股（{session_label}）255 日量化微观结构与实时报价...", file=sys.stderr)

    cn_pool_codes = [c for members in CN_SECTOR_POOL.values() for c, _ in members]
    all_codes = list(dict.fromkeys(
        [c for c, _ in CN_INDICES]
        + [c for c, _ in CN_BOND_ETFS]
        + [c for c, _ in CN_CSI300_ETFS]
        + [c for c, _ in CN_BROAD_ETFS]
        + [c for c, _ in US_MAPPING]
        + cn_pool_codes
    ))
    quotes = fetch_gtimg_quotes(all_codes)
    sh_q = quotes.get("sh000001")
    if not sh_q or sh_q.get("last", 0) <= 0:
        print("[WARN] qt.gtimg.cn 上证指数行情不可用，跳过本次抓取", file=sys.stderr)
        write_log("WARN", f"A股行情抓取失败（{session_mode}）", metrics={"session": session_mode})
        return None, 1

    today_compact = now.strftime("%Y%m%d")
    sh_time = str(sh_q.get("time") or "")
    sh_date = sh_time[:8] if len(sh_time) >= 8 and sh_time[:8].isdigit() else ""
    is_premarket_intraday = (session_mode == "premarket" and sh_date == today_compact)
    elapsed_mins = _elapsed_cn_trading_minutes(now)
    is_close_intraday = (session_mode == "close" and sh_date == today_compact and now.hour < 15)

    cn_pool_sectors = compute_pool_sectors_top3(CN_SECTOR_POOL, quotes)
    top_pool_fams = {
        _industry_family_key(s["name"])
        for s in (cn_pool_sectors["gainers"] + cn_pool_sectors["losers"])
    }
    trade_date_for_em = (
        _prev_cn_trading_day(now).strftime("%Y%m%d")
        if is_premarket_intraday
        else (sh_date or today_compact)
    )

    jobs: list[tuple[str, Any, str, Callable[[], Any]]] = [
        ("sina_macro", {}, "新浪跨资产/期指", fetch_sina_macro_and_futures),
        ("btc_rt", None, "BTC实时行情", fetch_btc_realtime),
        ("em_breadth", {}, "全市场宽度与涨跌停", partial(fetch_cn_breadth_and_limits, trade_date_for_em)),
        ("em_sectors", None, "全市场行业榜", partial(fetch_cn_sectors_top3, top_pool_fams)),
        ("em_turnover_hist", {}, "财联社25日成交额", fetch_cn_turnover_history),
        ("cn_margin", {}, "两融余额", fetch_cn_margin_balance),
        ("telegraph", [], "新浪7x24电报", partial(fetch_sina_telegraph, limit=35, session_mode=session_mode, now_dt=now)),
        *[
            (
                f"ma:{c}",
                {},
                f"255日技术({c})",
                partial(
                    fetch_ma_trend_detail,
                    c,
                    quotes.get(c),
                    today_str,
                    sh_date,
                    strict_prior_close=is_premarket_intraday,
                    intraday_minutes=(240 if is_premarket_intraday else elapsed_mins),
                ),
            )
            for c in MA_TARGET_INDICES
        ],
    ]
    raw_results = parallel_map(
        lambda job: job[3](),
        jobs,
        max_workers=12,
        total_timeout=35,
        default=None,
        on_error=lambda job, exc: print(f"[WARN] {job[2]} 抓取异常，平滑降级跳过: {redact_secrets(str(exc))}", file=sys.stderr),
    )
    collected_map: dict[str, Any] = {}
    for (key, default_val, _label, _fn), res in zip(jobs, raw_results):
        collected_map[key] = default_val if res is None else res

    sina_macro = collected_map["sina_macro"]
    btc_rt = collected_map["btc_rt"]
    em_breadth = collected_map["em_breadth"]
    em_sectors = collected_map["em_sectors"]
    em_turnover_hist = collected_map["em_turnover_hist"]
    cn_margin = collected_map["cn_margin"]
    telegraph = collected_map["telegraph"]
    ma_detail_map = {c: collected_map[f"ma:{c}"] for c in MA_TARGET_INDICES}

    exa_catalyst_block = ""
    exa_macro_lines: list[str] = []
    if exa_enrich_enabled():
        exa_jobs = [partial(enrich_cn_macro_events, telegraph, today_str)]
        if session_mode == "close":
            uncovered = _select_uncovered_a_share_movers(
                cn_pool_sectors, telegraph, max_total=5, all_quotes=quotes
            )
            if uncovered:
                print(
                    f"🔍 触发 Exa Agent A 股异动定向催化补盲（{len(uncovered)} 只）："
                    + "、".join(f"{u['name']}({u['pct_change']})" for u in uncovered),
                    file=sys.stderr,
                )
                exa_jobs.append(partial(
                    exa_agent_verify_catalysts, uncovered,
                    market_label="中国A股", session_date=today_str, max_entities=5,
                ))
        exa_results = parallel_map(
            lambda job: job(), exa_jobs, max_workers=2, total_timeout=255, default=[],
            on_error=lambda _, exc: print(f"[WARN] Exa 补盲失败: {redact_secrets(str(exc))}", file=sys.stderr),
        )
        exa_macro_lines = exa_results[0]
        if len(exa_results) == 2:
            exa_catalyst_block = format_exa_catalyst_block(
                exa_results[1], title="【六、🔍 Exa Agent A股异动个股定向催化核查（仅保留权威公告与一线合规媒体交叉验证）】",
            )

    payload: dict[str, Any] = {
        "date_str": today_str,
        "session_mode": session_mode,
        "fetched_at": now.isoformat(),
        "fetched_at_ts": time.time(),
        "sh_date": sh_date,
        "is_premarket_intraday": is_premarket_intraday,
        "elapsed_mins": elapsed_mins,
        "is_close_intraday": is_close_intraday,
        "quotes": quotes,
        "cn_pool_sectors": cn_pool_sectors,
        "sina_macro": sina_macro,
        "btc_rt": btc_rt,
        "em_breadth": em_breadth,
        "em_sectors": em_sectors,
        "em_turnover_hist": em_turnover_hist,
        "cn_margin": cn_margin,
        "telegraph": telegraph,
        "ma_detail_map": ma_detail_map,
        "exa_catalyst_block": exa_catalyst_block,
        "exa_macro_lines": exa_macro_lines,
    }
    return payload, 0


def _render_from_payload(payload: dict[str, Any], *, now: datetime | None = None) -> int:
    cur = now or bot_now(dt_cls=datetime)
    session_mode = str(payload.get("session_mode") or "close")
    mem_cn = _load_market_memory()
    out, meta = build_cn_context_and_meta(
        payload,
        cur=cur,
        mem_cn=mem_cn,
        us_bot_dir=US_BOT_DIR,
        archive_dir=ARCHIVE_DIR,
        load_us_report_fn=lambda dt, inx_dt: _load_latest_us_report(dt, inx_dt),
        load_close_archive_fn=_load_latest_a_share_close_archive,
        next_trading_day_fn=_next_cn_trading_day,
        macro_hints_fn=_build_cn_macro_calendar_hints,
        max_memory_days=MAX_MEMORY_DAYS,
    )
    atomic_json_write(_session_meta_path(session_mode), meta, indent=2)
    atomic_json_write(FETCH_META, meta, indent=2)
    emit_fetch_output(out, LAST_CONTEXT)
    return 0


def _is_raw_cache_valid(
    cache_data: object,
    today_str: str,
    session_mode: str,
    now: datetime,
) -> tuple[bool, str]:
    return validate_raw_cache(
        cache_data, today_str, {"quotes": dict}, identity={"session_mode": session_mode}, now=now,
    )


def run_fetch(session_mode: str) -> int:
    now = bot_now(dt_cls=datetime)
    guard_rc = _check_fetch_guards(session_mode, now)
    if guard_rc is not None:
        return guard_rc
    payload, err_rc = _collect_raw_payload(session_mode, now)
    if payload is None:
        return err_rc
    return _render_from_payload(payload, now=now)


def run_raw_fetch(session_mode: str) -> int:
    """仅执行网络行情/电报/K线抓取并原子落盘 raw_cache_{session}.json（不读美股正稿）。"""
    now = bot_now(dt_cls=datetime)
    guard_rc = _check_fetch_guards(session_mode, now)
    if guard_rc is not None:
        return guard_rc
    payload, err_rc = _collect_raw_payload(session_mode, now)
    if payload is None:
        return err_rc
    atomic_json_write(_session_raw_cache_path(session_mode), payload, indent=2)
    print(
        f"=== RAW_FETCH_OK === A股({session_mode}) {len(payload['quotes'])}标的 + 电报{len(payload['telegraph'])}条"
    )
    return 0


def run_render(session_mode: str) -> int:
    """读取 raw_cache_{session}.json 与最新美股正稿/前日收盘归档，在本地组装 last_context.txt。"""
    now = bot_now(dt_cls=datetime)
    guard_rc = _check_fetch_guards(session_mode, now)
    if guard_rc is not None:
        return guard_rc

    cache_path = _session_raw_cache_path(session_mode)
    cache_data = None
    if cache_path.is_file():
        try:
            cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache_data = None
    ok, reason = _is_raw_cache_valid(cache_data, now.strftime("%Y-%m-%d"), session_mode, now)
    if not ok:
        print(f"[render] {cache_path.name} 不可用 ({reason})，回退至完整 fetch...", file=sys.stderr)
        return run_fetch(session_mode)

    assert isinstance(cache_data, dict)
    return _render_from_payload(cache_data, now=now)


_validate_draft_session = validate_a_share_draft_session


@serialize_delivery(lambda session_override=None: LOG_FILE)
def run_send(session_override: str | None = None) -> int:
    t0 = time.time()
    meta_path = _session_meta_path(session_override) if session_override else FETCH_META
    used_fallback_meta = False
    if session_override and not meta_path.exists():
        meta_path = FETCH_META
        used_fallback_meta = True
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    except Exception:
        meta = {}
    if used_fallback_meta and meta.get("metrics", {}).get("session") != session_override:
        meta = {}
    sess_mode = session_override or meta.get("metrics", {}).get("session") or "close"

    if _session_ran_today(LOG_FILE, sess_mode):
        print(f"今天已成功发送过 ({sess_mode})，跳过发送。如需强制请设置 FORCE_RUN=1。", file=sys.stderr)
        return 0

    local_only = os.getenv("BOT_LOCAL_ONLY", "").strip() == "1"
    webhook = os.getenv("FEISHU_WEBHOOK_CN", "") or FEISHU_WEBHOOK_CN
    if not local_only and (not webhook or "your-a-share-webhook-token" in webhook):
        write_log("FAIL", f"未配置 A 股独立飞书 Webhook FEISHU_WEBHOOK_CN（{sess_mode}）", metrics={"session": sess_mode})
        return 1

    draft_path = _session_draft_path(sess_mode)
    if not draft_path.exists():
        write_log("FAIL", f"A股稿件缺失（{sess_mode}；未找到 {draft_path.name}）", metrics={"session": sess_mode})
        return 1

    if os.getenv("FORCE_RUN") != "1":
        try:
            now_cur = bot_now(dt_cls=datetime)
            today_date = now_cur.date()
            today_iso = now_cur.strftime("%Y-%m-%d")
            draft_mtime = draft_path.stat().st_mtime
            if bot_fromtimestamp(draft_mtime, dt_cls=datetime).date() != today_date:
                write_log("FAIL", f"A股草稿非今日更新（{sess_mode}），已拦截发送", metrics={"session": sess_mode})
                return 1
            if not meta_path.exists() or (used_fallback_meta and meta.get("metrics", {}).get("session") != sess_mode):
                write_log("FAIL", f"缺少今日 {sess_mode} fetch 元数据，拒绝发送（可用 FORCE_RUN=1 强制发送）", metrics={"session": sess_mode})
                return 1
            meta_stat = meta_path.stat()
            if bot_fromtimestamp(meta_stat.st_mtime, dt_cls=datetime).date() != today_date:
                write_log("FAIL", f"A股 fetch 元数据非今日更新（{sess_mode}），疑似旧稿，已拦截发送", metrics={"session": sess_mode})
                return 1
            if meta.get("fetch_date") and meta["fetch_date"] != today_iso:
                write_log("FAIL", f"A股 fetch 日期 ({meta['fetch_date']}) 非今日（{sess_mode}），已拦截发送", metrics={"session": sess_mode})
                return 1
            if draft_mtime + 2.0 < meta_stat.st_mtime:
                write_log(
                    "FAIL",
                    f"草稿 {draft_path.name} 早于本次 fetch 快照（疑似旧场次残留草稿，{sess_mode}），已拦截发送",
                    metrics={"session": sess_mode},
                )
                return 1
        except OSError as exc:
            write_log("FAIL", f"无法核实草稿或 fetch 元数据时间（{sess_mode}）: {exc}", metrics={"session": sess_mode})
            return 1

    text_cn = draft_path.read_text(encoding="utf-8").strip()
    if not text_cn:
        write_log("FAIL", f"A股稿件为空（{sess_mode}）", metrics={"session": sess_mode})
        return 1

    ok_sess, err_sess = _validate_draft_session(text_cn, sess_mode)
    if not ok_sess:
        write_log("FAIL", err_sess, metrics={"session": sess_mode})
        return 1

    snap = meta.get("snapshot") or {}
    rtype = {"premarket": "开盘前瞻", "close": "收盘复盘"}.get(sess_mode, "收盘复盘")
    today = bot_today(dt_cls=datetime)
    doc_date = today if sess_mode == "premarket" else (snap.get("date") or today)
    if os.getenv("FORCE_RUN") != "1" and doc_date != today:
        write_log("FAIL", f"A股快照日期({doc_date})与今日({today})不一致（{sess_mode}），已拦截发送", metrics={"session": sess_mode})
        return 1
    draft_date = extract_report_date(text_cn)
    if os.getenv("FORCE_RUN") != "1" and draft_date and draft_date != doc_date:
        write_log(
            "FAIL",
            f"A股稿件日期({draft_date})与目标场次日期({doc_date})不一致（{sess_mode}），疑似旧稿残留，已拦截发送",
            metrics={"session": sess_mode},
        )
        return 1

    clean_cn = sanitize_html(text_cn)
    if local_only:
        print("📄 本地归档模式（--local-only），跳过飞书推送...", file=sys.stderr)
    else:
        print("📨 正在推送《🇨🇳 A股报告》至 A 股飞书机器人...", file=sys.stderr)
        secret_cn = os.getenv("FEISHU_SECRET_CN", "")
        with delivery_part(sess_mode):
            sent_cn = send_with_pending(
                clean_cn,
                save_pending=save_pending,
                send=lambda report: send_feishu(report, webhook, secret=secret_cn),
                cache_file=CACHE_FILE,
                on_error=lambda err: write_log("FAIL", f"{err} ({sess_mode})", metrics={"session": sess_mode}),
            )
        if sent_cn is None:
            return 1
        print(f"  ✓ A股推送成功（{sent_cn} 条）", file=sys.stderr)

    try:
        if sess_mode == "close" and snap and snap.get("cn") and not (meta.get("metrics") or {}).get("intraday_snapshot"):
            cn_entry = classify_cn_memory_entry(snap, text_cn)
            saved = save_market_memory(
                MARKET_MEMORY,
                cn_entry,
                id_field="date",
                max_days=MAX_MEMORY_STORAGE,
                key="cn",
                sort_by_id=True,
            )
            print(f"  ✓ 已更新 A 股跨日盘面状态记忆库（保留最近 {len(saved)} 个交易日）", file=sys.stderr)
    except Exception as exc:
        print(f"[WARN] 更新 market_memory.json 失败: {exc}", file=sys.stderr)

    log_status_label = "本地归档成功（--local-only，跳过飞书）" if local_only else "飞书推送成功"
    finalize_notion_and_log(
        clean_cn,
        source_name="🇨🇳 A股",
        date_str=doc_date,
        archive_dir=ARCHIVE_DIR,
        archive_filename=f"{doc_date}_{sess_mode}.txt",
        report_type=rtype,
        skip_notion_if_unconfigured=local_only,
        archive_and_sync_notion_fn=archive_and_sync_notion,
        write_log=write_log,
        log_prefix=f"A股({len(text_cn)}字) {log_status_label} ({sess_mode})",
        base_metrics=meta.get("metrics") or {},
        extra_metrics={"session": sess_mode, "cn_chars": len(text_cn)},
        started_at=t0,
        local_only=local_only,
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="🇨🇳 A股智能决策日报（开盘前瞻 + 收盘复盘）")
    parser.add_argument("--mode", choices=["fetch", "raw-fetch", "render", "send"], required=True)
    parser.add_argument("--session", choices=["premarket", "close"], default=None)
    args = parser.parse_args()
    if args.mode == "fetch":
        return run_fetch(session_mode=args.session or "close")
    if args.mode == "raw-fetch":
        return run_raw_fetch(session_mode=args.session or "close")
    if args.mode == "render":
        return run_render(session_mode=args.session or "close")
    return run_send(session_override=args.session)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        tb = redact_secrets(traceback.format_exc())
        write_log("CRASH", f"未捕获异常:\n{tb[-600:]}")
        print(tb, file=sys.stderr)
        sys.exit(1)
