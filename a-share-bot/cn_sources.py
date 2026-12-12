"""Network & market data fetchers for A-share reports (quotes, breadth, sectors, telegraph, K-line)."""

from __future__ import annotations

import html
import json
import math
import re
import sys
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Callable

_BOT_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _BOT_DIR.parent / "shared"
if str(_BOT_DIR) not in sys.path:
    sys.path.insert(0, str(_BOT_DIR))
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from bot_utils import (  # noqa: E402
    bot_fromtimestamp,
    bot_now,
    exa_search_fallback,
    get_thread_session,
    parallel_map,
    retry_sleep,
)
from cn_catalog import (  # noqa: E402
    _PSEUDO_INDUSTRY_BLACKLIST,
    _SINA_GLOBAL_RELEVANT_RE,
    _SINA_HIGH_SIGNAL_RE,
    _SINA_MINOR_COUNTRY_NOISE_RE,
    _SINA_NOISE_RE,
    _SINA_TIER0_POLICY_RE,
    _UA,
    _is_month_end,
    _parse_int_count,
    _parse_sina_ctime,
    _pick_sector_top3,
    _prev_cn_trading_day,
    _safe_float,
    _tracked_core_names,
)
from market_holidays import CN_HOLIDAYS as _CN_HOLIDAYS  # noqa: E402
from quant_utils import (  # noqa: E402
    calc_bollinger_20,
    calc_hv20,
    calc_hv60,
    calc_wilder_rsi,
    fetch_cls_kline_bars,
    fetch_gtimg_kline_bars,
    format_vol_regime,
)


def fetch_gtimg_quotes(
    codes: list[str],
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """通过腾讯财经 qt.gtimg.cn 批量拉取 A 股与海外映射行情（含 HTTP 状态检查与 2 次退避重试）。"""
    if not codes:
        return {}
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    unique_codes = list(dict.fromkeys(codes))
    batch_size = 50
    batches = [unique_codes[i : i + batch_size] for i in range(0, len(unique_codes), batch_size)]

    def _fetch_batch(batch: list[str]) -> dict[str, dict[str, Any]]:
        url = "https://qt.gtimg.cn/q=" + ",".join(batch)
        resp = None
        for attempt in range(3):
            try:
                r = get_sess().get(url, headers={"User-Agent": _UA}, timeout=15)
                r.raise_for_status()
                r.encoding = "gbk"
                resp = r
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"[WARN] qt.gtimg.cn 批量请求重试 3 次均失败: {exc}", file=sys.stderr)
                else:
                    retry_sleep(0.8 * (attempt + 1))
        if resp is None:
            return {}
        batch_out: dict[str, dict[str, Any]] = {}
        for line in resp.text.splitlines():
            line = line.strip()
            if not line.startswith("v_"):
                continue
            m = re.match(r'^v_([A-Za-z0-9_.]+)="([^"]*)";?$', line)
            if not m:
                continue
            code, body = m.group(1), m.group(2)
            parts = body.split("~")
            if len(parts) < 35:
                continue
            name = parts[1].strip()
            last = _safe_float(parts[3])
            prev_close = _safe_float(parts[4])
            open_p = _safe_float(parts[5])
            pct = _safe_float(parts[32])
            high = _safe_float(parts[33])
            low = _safe_float(parts[34])
            turnover_rate = _safe_float(parts[38]) if len(parts) > 38 else 0.0
            amplitude = _safe_float(parts[43]) if len(parts) > 43 else 0.0
            raw_amount = _safe_float(parts[37]) if len(parts) > 37 else 0.0
            amount_yi = raw_amount / 1e4 if raw_amount else 0.0

            batch_out[code] = {
                "code": code,
                "name": name,
                "last": last,
                "prev_close": prev_close,
                "open": open_p,
                "high": high,
                "low": low,
                "pct": pct,
                "pct_str": f"{pct:+.2f}%",
                "turnover_rate": turnover_rate,
                "amplitude": amplitude,
                "amount_yi": amount_yi,
                "time": parts[30] if len(parts) > 30 else "",
            }
        return batch_out

    parts = parallel_map(_fetch_batch, batches, max_workers=4, total_timeout=20, default={})
    out: dict[str, dict[str, Any]] = {}
    for part in parts:
        if part:
            out.update(part)
    return out


def fetch_sina_macro_and_futures(
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """直连新浪财经拉取 24h 实时跨资产与股指期货主力（离岸人民币 USDCNH、富时 A50、伦敦金、布油、IF/IC/IM）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    codes = ["fx_susdcnh", "hf_CHA50CFD", "hf_XAU", "hf_OIL", "nf_IF0", "nf_IC0", "nf_IM0"]
    out: dict[str, dict[str, Any]] = {}
    try:
        r = get_sess().get(
            "https://hq.sinajs.cn/list=" + ",".join(codes),
            headers={"User-Agent": _UA, "Referer": "https://finance.sina.com.cn/"},
            timeout=10,
        )
        r.raise_for_status()
        r.encoding = "gbk"
    except Exception as exc:
        print(f"[WARN] 新浪跨资产/期货行情抓取异常: {exc}", file=sys.stderr)
        return out

    for line in r.text.splitlines():
        m = re.match(r'^var hq_str_([A-Za-z0-9_]+)="([^"]*)";?$', line.strip())
        if not m:
            continue
        code, body = m.group(1), m.group(2)
        if not body:
            continue
        p = body.split(",")
        if code == "fx_susdcnh" and len(p) >= 9:
            last = _safe_float(p[1])
            prev_c = _safe_float(p[3])
            if last > 0:
                pct = ((last - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0
                out[code] = {
                    "name": "离岸人民币(USDCNH)",
                    "last": last,
                    "pct": pct,
                    "time": p[0],
                }
        elif code.startswith("hf_") and len(p) >= 13:
            last = _safe_float(p[0])
            prev_c = _safe_float(p[7])
            if last > 0:
                pct = ((last - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0
                label_map = {
                    "hf_CHA50CFD": "富时中国A50期指",
                    "hf_XAU": "伦敦金(24h实时)",
                    "hf_OIL": "布伦特原油(24h实时)",
                }
                out[code] = {
                    "name": label_map.get(code, p[13] if len(p) > 13 else code),
                    "last": last,
                    "pct": pct,
                    "date": p[12],
                    "time": p[6],
                }
        elif code.startswith("nf_") and len(p) >= 15:
            last = _safe_float(p[3])
            prev_settle = _safe_float(p[13]) or _safe_float(p[14])
            if last > 0:
                pct = ((last - prev_settle) / prev_settle * 100.0) if prev_settle > 0 else 0.0
                out[code] = {
                    "name": code.replace("nf_", ""),
                    "last": last,
                    "pct": pct,
                }
    return out


def fetch_btc_realtime(
    *,
    session_fn: Callable[[], Any] | None = None,
    proxy_url: str = "",
) -> dict[str, Any] | None:
    """直连 OKX 公共行情抓取 24h 实时 BTC 报价（直连受阻时自动回退代理与 CoinGecko）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    sessions = [get_sess()]
    if proxy_url:
        sessions.append(get_thread_session(proxy_url=proxy_url))
    for sess in sessions:
        try:
            r = sess.get(
                "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT",
                headers={"User-Agent": _UA},
                timeout=6,
            )
            r.raise_for_status()
            rows = (r.json() or {}).get("data") or []
            if rows:
                last = _safe_float(rows[0].get("last"))
                o24 = _safe_float(rows[0].get("open24h"))
                if last > 0:
                    pct = ((last - o24) / o24 * 100.0) if o24 > 0 else 0.0
                    return {"last": last, "pct": pct}
        except Exception:
            continue
    for sess in sessions:
        try:
            r = sess.get(
                "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd&include_24hr_change=true",
                headers={"User-Agent": _UA},
                timeout=6,
            )
            r.raise_for_status()
            btc = (r.json() or {}).get("bitcoin") or {}
            last = _safe_float(btc.get("usd"))
            if last > 0:
                return {"last": last, "pct": _safe_float(btc.get("usd_24h_change"))}
        except Exception:
            continue
    return None


def _fetch_cls_breadth(
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """通过财联社公开行情接口拉取全市场涨跌平家数。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    hdrs = {"User-Agent": _UA, "Referer": "https://www.cls.cn/"}
    sources = (
        ("https://x-quote.cls.cn/v2/quote/a/stock/emotion?app=CailianpressWeb&os=web&sv=7.7.5", 3, "财联社全市场"),
        ("https://x-quote.cls.cn/quote/index/home?app=CailianpressWeb&os=web&sv=7.7.5", 2, "财联社沪深A股"),
    )
    last_exc: Exception | None = None
    for url, exchanges, src_label in sources:
        for attempt in range(2):
            try:
                r = get_sess().get(url, headers=hdrs, timeout=8)
                r.raise_for_status()
                d = (r.json() or {}).get("data") or {}
                ud = d.get("up_down_dis") or {}
                up_n = _parse_int_count(ud.get("rise_num"))
                dn_n = _parse_int_count(ud.get("fall_num"))
                fl_n = _parse_int_count(ud.get("flat_num"))
                if up_n is not None and dn_n is not None and (up_n + dn_n) >= 2000:
                    out: dict[str, Any] = {
                        "up": up_n,
                        "down": dn_n,
                        "breadth_exchanges": exchanges,
                        "breadth_source": src_label,
                    }
                    if fl_n is not None:
                        out["flat"] = fl_n
                    deg = _parse_int_count(d.get("market_degree"))
                    if deg is not None:
                        out["market_degree"] = deg
                    return out
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    retry_sleep(0.4)
    if last_exc is not None:
        print(f"[WARN] 财联社全市场宽度抓取失败: {last_exc}", file=sys.stderr)
    return {}


def _fetch_ths_limit_fallback(
    trade_date_compact: str,
    missing_keys: set[str],
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """同花顺涨跌停/炸板/连板高度公开接口（与东财 push2ex 同口径热备）。"""
    if not missing_keys:
        return {}
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    hdrs = {"User-Agent": _UA, "Referer": "https://data.10jqka.com.cn/"}
    ep_map = {
        "zt": f"https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?page=1&limit=1&filter=HS,GEM2STAR&date={trade_date_compact}",
        "dt": f"https://data.10jqka.com.cn/dataapi/limit_up/lower_limit_pool?page=1&limit=1&filter=HS,GEM2STAR&date={trade_date_compact}",
        "zb": f"https://data.10jqka.com.cn/dataapi/limit_up/open_limit_pool?page=1&limit=1&filter=HS,GEM2STAR&date={trade_date_compact}",
        "max_lbc": f"https://data.10jqka.com.cn/dataapi/limit_up/continuous_limit_up?filter=HS,GEM2STAR&date={trade_date_compact}",
    }

    def _one(key: str) -> dict[str, Any]:
        url = ep_map.get(key)
        if not url:
            return {}
        try:
            r = get_sess().get(url, headers=hdrs, timeout=8)
            r.raise_for_status()
            payload = r.json() or {}
            if payload.get("status_code") not in (0, None):
                return {}
            data = payload.get("data")
            if key == "max_lbc":
                if isinstance(data, list):
                    heights = (_parse_int_count(x.get("height")) for x in data if isinstance(x, dict))
                    mx = max((h for h in heights if h is not None), default=0)
                    return {"max_lbc": mx} if mx > 0 else {}
                return {}
            if isinstance(data, dict):
                total = _parse_int_count((data.get("page") or {}).get("total"))
                if total is not None:
                    return {key: total}
        except Exception as exc:
            print(f"[WARN] 同花顺涨跌停备源({key})抓取失败: {exc}", file=sys.stderr)
        return {}

    keys_list = [k for k in ("zt", "dt", "zb", "max_lbc") if k in missing_keys]
    out: dict[str, Any] = {}
    for part in parallel_map(_one, keys_list, max_workers=len(keys_list), total_timeout=12, default={}):
        out.update(part)
    return out


def fetch_cn_breadth_and_limits(
    trade_date_compact: str,
    *,
    session_fn: Callable[[], Any] | None = None,
    fetch_cls_breadth_fn: Callable[[], dict[str, Any]] | None = None,
    fetch_ths_limit_fn: Callable[[str, set[str]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """拉取全市场真实涨跌平家数（财联社主源）与自然涨停/跌停/炸板/最高连板（东财 push2ex + 同花顺热备）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    cls_breadth = fetch_cls_breadth_fn or (lambda: _fetch_cls_breadth(session_fn=get_sess))
    ths_fallback = fetch_ths_limit_fn or (lambda d, mk: _fetch_ths_limit_fallback(d, mk, session_fn=get_sess))
    em_hdrs = {"User-Agent": _UA, "Referer": "https://quote.eastmoney.com/"}

    def limits(key: str, ep: str) -> dict[str, Any]:
        res: dict[str, Any] = {}
        try:
            u = (
                f"https://push2ex.eastmoney.com/{ep}"
                f"?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=30"
                f"&sort=lbc:desc&date={trade_date_compact}"
            )
            r = get_sess().get(u, headers=em_hdrs, timeout=8)
            r.raise_for_status()
            d = (r.json() or {}).get("data") or {}
            tc = _parse_int_count(d.get("tc"))
            if tc is not None:
                res[key] = tc
            if key == "zt":
                pool = d.get("pool") or []
                levels = (_parse_int_count(x.get("lbc")) for x in pool if isinstance(x, dict))
                max_lbc = max((level for level in levels if level is not None), default=0)
                if max_lbc > 0:
                    res["max_lbc"] = max_lbc
        except Exception as exc:
            print(f"[WARN] 东财涨跌停({key})抓取失败: {exc}", file=sys.stderr)
        return res

    jobs = [
        cls_breadth,
        partial(limits, "zt", "getTopicZTPool"),
        partial(limits, "dt", "getTopicDTPool"),
        partial(limits, "zb", "getTopicZBPool"),
    ]
    res: dict[str, Any] = {}
    for result in parallel_map(lambda job: job(), jobs, max_workers=4, total_timeout=20, default={}):
        res.update(result)

    missing_limits = {k for k in ("zt", "dt", "zb", "max_lbc") if res.get(k) is None}
    if missing_limits:
        ths_fill = ths_fallback(trade_date_compact, missing_limits)
        for k, v in ths_fill.items():
            if res.get(k) is None:
                res[k] = v
    return res


def fetch_cn_turnover_history(
    *,
    session_fn: Callable[[], Any] | None = None,
    fetch_cls_kline_fn: Callable[..., list] | None = None,
) -> dict[str, float]:
    """通过财联社 K 线（business_balance）拉取最近 25 个交易日沪深两市精确人民币成交额（亿元）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    cls_kline = fetch_cls_kline_fn or fetch_cls_kline_bars

    def market_history(secu_code: str) -> dict[str, float]:
        bars = cls_kline(
            secu_code,
            days=25,
            session=get_sess(),
            timeout=8,
            user_agent=_UA,
            log_label="A股两市成交额",
        )
        mp: dict[str, float] = {}
        for row in bars:
            if len(row) >= 7:
                amt_yi = _safe_float(row[6]) / 1e8
                if amt_yi > 0:
                    mp[str(row[0]).strip()] = amt_yi
        return mp

    sh_mp, sz_mp = parallel_map(
        market_history, ["sh000001", "sz399001"], max_workers=2, total_timeout=20, default={}
    )
    common_dates = sorted(set(sh_mp.keys()) & set(sz_mp.keys()))
    return {d: round(sh_mp[d] + sz_mp[d], 1) for d in common_dates}


def _fetch_cls_sectors_top3(
    exclude_families: set[str] | None = None,
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, Any] | None:
    """财联社二级细分行业领涨/领跌榜（主源）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    hdrs = {"User-Agent": _UA, "Referer": "https://www.cls.cn/"}
    excl = exclude_families or set()

    def _query_side(rever: int, want_negative: bool) -> list[dict[str, Any]]:
        u = (
            "https://x-quote.cls.cn/web_quote/plate/plate_list"
            f"?app=CailianpressWeb&os=web&sv=7.7.5&type=industry&way=change&page=1&rever={rever}"
        )
        for attempt in range(2):
            try:
                r = get_sess().get(u, headers=hdrs, timeout=8)
                r.raise_for_status()
                rows = ((r.json() or {}).get("data") or {}).get("plate_data") or []
                parsed: list[dict[str, Any]] = []
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    name = str(row.get("secu_name") or "").strip()
                    if not name or name in _PSEUDO_INDUSTRY_BLACKLIST:
                        continue
                    up_n = _parse_int_count(row.get("limit_up"))
                    dn_n = _parse_int_count(row.get("limit_down"))
                    if up_n is None or dn_n is None or (up_n + dn_n) < 8:
                        continue
                    pct = _safe_float(row.get("change")) * 100.0
                    if want_negative and pct >= 0:
                        continue
                    if not want_negative and pct <= 0:
                        continue
                    main_diff = row.get("main_fund_diff")
                    main_net_yi = round(_safe_float(main_diff) / 1e8, 1) if main_diff is not None else None
                    first_st = row.get("first_stock")
                    lead_stock = None
                    if isinstance(first_st, dict) and first_st.get("secu_name"):
                        lead_stock = {
                            "name": str(first_st["secu_name"]).strip(),
                            "pct": round(_safe_float(first_st.get("change")) * 100.0, 2),
                        }
                    parsed.append({
                        "code": str(row.get("secu_code") or ""),
                        "name": name,
                        "pct": pct,
                        "amount_yi": 0.0,
                        "main_net_yi": main_net_yi,
                        "up": up_n,
                        "down": dn_n,
                        "lead_stock": lead_stock,
                        "stocks": [],
                        "source": "财联社细分行业",
                    })
                return _pick_sector_top3(parsed, excl, reverse=(not want_negative))
            except Exception as exc:
                if attempt == 1:
                    print(f"[WARN] 财联社细分行业榜(rever={rever})抓取失败: {exc}", file=sys.stderr)
                else:
                    retry_sleep(0.4)
        return []

    gainers, losers = parallel_map(
        lambda rev: _query_side(rev, want_negative=(rev == 0)), [1, 0],
        max_workers=2, total_timeout=20, default=[],
    )
    if not gainers and not losers:
        return None
    return {"gainers": gainers, "losers": losers, "source": "财联社细分行业"}


def _fetch_tencent_sectors_top3(
    exclude_families: set[str] | None = None,
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, Any] | None:
    """腾讯申万一级 31 行业榜（高质备源）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    excl = exclude_families or set()
    try:
        r = get_sess().get(
            "https://proxy.finance.qq.com/cgi/cgi-bin/rank/pt/getRank"
            "?board_type=hy&sort_type=priceRatio&direct=down&offset=0&count=50",
            headers={"User-Agent": _UA, "Referer": "https://gu.qq.com/"},
            timeout=8,
        )
        r.raise_for_status()
        rank_list = ((r.json() or {}).get("data") or {}).get("rank_list") or []
    except Exception as exc:
        print(f"[WARN] 腾讯申万行业榜抓取失败: {exc}", file=sys.stderr)
        return None

    rows: list[dict[str, Any]] = []
    for row in rank_list:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name in _PSEUDO_INDUSTRY_BLACKLIST:
            continue
        zgb = str(row.get("zgb") or "").strip()
        up_n, dn_n, cnt = None, None, 0
        if "/" in zgb:
            parts = zgb.split("/", 1)
            u_val = _parse_int_count(parts[0])
            tot_val = _parse_int_count(parts[1])
            if u_val is not None and tot_val is not None and tot_val >= u_val:
                up_n, dn_n, cnt = u_val, tot_val - u_val, tot_val
        amt_yi = _safe_float(row.get("turnover")) / 1e4
        if cnt < 8 or amt_yi < 50.0:
            continue
        pct = _safe_float(row.get("zdf"))
        zljlr = row.get("zljlr")
        main_net_yi = round(_safe_float(zljlr) / 1e4, 1) if zljlr not in (None, "") else None
        lzg = row.get("lzg")
        lead_stock = None
        if isinstance(lzg, dict) and lzg.get("name"):
            lead_stock = {
                "name": str(lzg["name"]).strip(),
                "pct": round(_safe_float(lzg.get("zdf")), 2),
            }
        rows.append({
            "code": str(row.get("code") or ""),
            "name": name,
            "pct": pct,
            "amount_yi": round(amt_yi, 1),
            "main_net_yi": main_net_yi,
            "up": up_n,
            "down": dn_n,
            "lead_stock": lead_stock,
            "stocks": [],
            "source": "腾讯申万行业",
        })

    gainers = _pick_sector_top3([x for x in rows if x["pct"] > 0], excl, reverse=True)
    losers = _pick_sector_top3([x for x in rows if x["pct"] < 0], excl, reverse=False)
    if not gainers and not losers:
        return None
    return {"gainers": gainers, "losers": losers, "source": "腾讯申万行业"}


def _fetch_sina_sectors_top3(
    exclude_families: set[str] | None = None,
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, Any] | None:
    """新浪财经行业板块免费备用榜单（当财联社与腾讯行业接口均不可用时启用）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    excl = exclude_families or set()
    try:
        r = get_sess().get(
            "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php",
            headers={"User-Agent": _UA, "Referer": "https://finance.sina.com.cn/"},
            timeout=8,
        )
        r.raise_for_status()
        raw = r.text or ""
        s_idx, e_idx = raw.find("{"), raw.rfind("}")
        if s_idx < 0 or e_idx <= s_idx:
            return None
        payload = json.loads(raw[s_idx:e_idx + 1])
    except Exception as exc:
        print(f"[WARN] 新浪备用行业榜抓取失败: {exc}", file=sys.stderr)
        return None

    rows: list[dict[str, Any]] = []
    for _k, val in (payload.items() if isinstance(payload, dict) else ()):
        cols = [c.strip() for c in str(val or "").split(",")]
        if len(cols) < 8:
            continue
        code, name = cols[0], cols[1]
        if not name or name in _PSEUDO_INDUSTRY_BLACKLIST:
            continue
        cnt = int(_safe_float(cols[2]))
        pct = _safe_float(cols[5])
        amt_yi = _safe_float(cols[7]) / 1e8
        if cnt < 8 or amt_yi < 50.0:
            continue
        rows.append({
            "code": code,
            "name": name,
            "pct": pct,
            "amount_yi": amt_yi,
            "up": None,
            "down": None,
            "stocks": [],
            "source": "新浪行业",
        })

    gainers = _pick_sector_top3([x for x in rows if x["pct"] > 0], excl, reverse=True)
    losers = _pick_sector_top3([x for x in rows if x["pct"] < 0], excl, reverse=False)
    if not gainers and not losers:
        return None
    return {"gainers": gainers, "losers": losers, "source": "新浪行业"}


def fetch_cn_sectors_top3(
    exclude_families: set[str] | None = None,
    *,
    session_fn: Callable[[], Any] | None = None,
    fetch_cls_sectors_fn: Callable[[set[str]], dict[str, Any] | None] | None = None,
    fetch_tencent_sectors_fn: Callable[[set[str]], dict[str, Any] | None] | None = None,
    fetch_sina_sectors_fn: Callable[[set[str]], dict[str, Any] | None] | None = None,
) -> dict[str, Any] | None:
    """抓取全市场盘外行业领涨/领跌 Top 3：财联社二级细分主源 → 腾讯申万一级备源 → 新浪行业保底。"""
    excl = exclude_families or set()
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    cls_fn = fetch_cls_sectors_fn or (lambda ef: _fetch_cls_sectors_top3(ef, session_fn=get_sess))
    tx_fn = fetch_tencent_sectors_fn or (lambda ef: _fetch_tencent_sectors_top3(ef, session_fn=get_sess))
    sina_fn = fetch_sina_sectors_fn or (lambda ef: _fetch_sina_sectors_top3(ef, session_fn=get_sess))
    return cls_fn(excl) or tx_fn(excl) or sina_fn(excl)


def fetch_cn_margin_balance(
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """抓取东财数据中心 T-1 两融余额及融资净买入（免费公开 JSON）。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    try:
        r = get_sess().get(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params={
                "reportName": "RPTA_RZRQ_LSHJ",
                "columns": "DIM_DATE,RZYE,RQYE,RZRQYE,RZJME",
                "pageSize": "3",
                "sortColumns": "DIM_DATE",
                "sortTypes": "-1",
            },
            headers={"User-Agent": _UA, "Referer": "https://data.eastmoney.com/"},
            timeout=8,
        )
        r.raise_for_status()
        rows = ((r.json() or {}).get("result") or {}).get("data") or []
        if not rows:
            return {}
        row = rows[0]
        rzrqye_yi = _safe_float(row.get("RZRQYE")) / 1e8
        if rzrqye_yi <= 0:
            return {}
        rzye_yi = _safe_float(row.get("RZYE")) / 1e8
        rqye_yi = _safe_float(row.get("RQYE")) / 1e8
        rzjme_yi = _safe_float(row.get("RZJME")) / 1e8
        delta_yi = None
        if len(rows) >= 2:
            prev_total = _safe_float(rows[1].get("RZRQYE")) / 1e8
            if prev_total > 0:
                delta_yi = rzrqye_yi - prev_total
        return {
            "date": str(row.get("DIM_DATE") or "")[:10],
            "rzye_yi": round(rzye_yi, 1),
            "rqye_yi": round(rqye_yi, 1),
            "rzrqye_yi": round(rzrqye_yi, 1),
            "rzjme_yi": round(rzjme_yi, 1),
            "delta_yi": round(delta_yi, 1) if delta_yi is not None else None,
        }
    except Exception as exc:
        print(f"[WARN] 东财两融余额抓取失败: {exc}", file=sys.stderr)
        return {}


def fetch_ma_trend_detail(
    code: str,
    live_quote: dict[str, Any] | None = None,
    today_str: str = "",
    live_date_compact: str = "",
    *,
    strict_prior_close: bool = False,
    intraday_minutes: int = 240,
    session_fn: Callable[[], Any] | None = None,
    fetch_gtimg_kline_fn: Callable[..., list] | None = None,
    fetch_cls_kline_fn: Callable[..., list] | None = None,
) -> dict[str, Any]:
    """拉取 255 日 K 线并计算 MA20/50/200、HV20、Z_vol、CLV、RVOL、RSI(14)、布林 %B 与 52W 回撤。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    gt_fn = fetch_gtimg_kline_fn or fetch_gtimg_kline_bars
    cls_fn = fetch_cls_kline_fn or fetch_cls_kline_bars
    try:
        klines = gt_fn(
            code,
            days=255,
            endpoints=("fqkline/get",),
            session=get_sess(),
            timeout=12,
            user_agent=_UA,
            log_label="A股",
        )
        if not klines and code.startswith(("sh", "sz")):
            klines = cls_fn(
                code,
                days=255,
                session=get_sess(),
                timeout=10,
                user_agent=_UA,
                log_label="A股",
            )
        if not klines:
            return {"text": "", "bar": None}

        if strict_prior_close and today_str:
            klines = [r for r in klines if len(r) >= 5 and str(r[0]).strip() < today_str]
            if len(klines) < 20:
                return {"text": "", "bar": None}

        if len(klines) < 20:
            return {"text": "", "bar": None}

        closes = [_safe_float(r[2]) for r in klines if len(r) >= 5 and _safe_float(r[2]) > 0]
        highs = [_safe_float(r[3]) for r in klines if len(r) >= 5 and _safe_float(r[3]) > 0]
        if len(closes) < 20:
            return {"text": "", "bar": None}

        last_bar = klines[-1]
        last_bar_date = str(last_bar[0]).strip()
        live_last = _safe_float((live_quote or {}).get("last"))
        live_high = _safe_float((live_quote or {}).get("high"))
        live_low = _safe_float((live_quote or {}).get("low"))
        today_compact = today_str.replace("-", "") if today_str else ""

        appended_today = False
        if (
            not strict_prior_close
            and live_last > 0
            and today_str
            and live_date_compact == today_compact
        ):
            if today_str > last_bar_date:
                closes.append(live_last)
                if live_high > 0:
                    highs.append(live_high)
                appended_today = True
            elif today_str == last_bar_date:
                closes[-1] = live_last
                if live_high > 0 and highs:
                    highs[-1] = max(highs[-1], live_high)

        cur = closes[-1]
        ma20 = sum(closes[-20:]) / 20.0
        ma50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else None
        ma200 = sum(closes[-200:]) / 200.0 if len(closes) >= 200 else None
        bias20 = (cur - ma20) / ma20 * 100.0 if ma20 > 0 else 0.0

        hv20 = calc_hv20(closes)
        hv60 = calc_hv60(closes)
        z_str = ""
        if hv20 and hv20 > 0 and ma20 > 0 and cur > 0:
            hv20_20d = (hv20 / 100.0) / math.sqrt(252.0) * math.sqrt(20.0)
            if hv20_20d > 0:
                z_vol = math.log(cur / ma20) / hv20_20d
                z_str = f" · Z_vol={z_vol:+.2f}σ"

        if ma50 is not None and ma200 is not None:
            if cur > ma50 > ma200:
                trend = "🟢中期多头"
            elif cur < ma50 < ma200:
                trend = "🔴中期空头(跌破年线)"
            elif cur < ma200:
                trend = "🔴弱势震荡(年线下方)"
            else:
                trend = "🟡震荡整理(年线上方)"
        else:
            trend = "🟢多头" if cur > ma20 else "🔴空头"

        parts = [trend, f"MA20={ma20:.2f} ({bias20:+.2f}%{z_str})"]
        if ma50 is not None:
            parts.append(f"MA50={ma50:.2f} ({(cur - ma50) / ma50 * 100.0:+.1f}%)")
        if ma200 is not None:
            d200 = (cur - ma200) / ma200 * 100.0
            pos200 = "年线上方" if cur >= ma200 else "跌破年线"
            parts.append(f"MA200={ma200:.2f} ({d200:+.1f}%/{pos200})")
        if hv20 is not None:
            sigma_1d = cur * (hv20 / 100.0) / math.sqrt(252.0)
            parts.append(f"HV20={hv20:.1f}%(1σ日波±{sigma_1d:.0f}点/0.5σ±{sigma_1d * 0.5:.0f})")
        vr_str = format_vol_regime(hv20, hv60)
        if vr_str:
            parts.append(vr_str)

        live_open = _safe_float((live_quote or {}).get("open"))
        bar_open_cur = (
            live_open
            if (not strict_prior_close and live_open > 0 and live_date_compact == today_compact)
            else (_safe_float(last_bar[1]) if len(last_bar) >= 5 else 0.0)
        )
        if bar_open_cur > 0 and cur > 0:
            half_bar = (bar_open_cur + cur) / 2.0
            parts.append(f"实体半柱={half_bar:.1f}")

        if appended_today:
            bh, bl, bc = live_high, live_low, live_last
        elif not strict_prior_close and live_high > 0 and live_low > 0 and live_date_compact == today_compact and today_str == last_bar_date:
            bh, bl, bc = live_high, live_low, live_last
        else:
            bh = _safe_float(last_bar[3]) if len(last_bar) >= 5 else 0.0
            bl = _safe_float(last_bar[4]) if len(last_bar) >= 5 else 0.0
            bc = _safe_float(last_bar[2]) if len(last_bar) >= 5 else 0.0
        if bh > bl > 0 and bc > 0:
            clv = max(0.0, min(1.0, (bc - bl) / (bh - bl)))
            parts.append(f"CLV={clv:.2f}")

        if not appended_today and len(last_bar) >= 6 and len(klines) >= 21:
            lv = _safe_float(last_bar[5])
            pvs = [_safe_float(r[5]) for r in klines[-21:-1] if len(r) >= 6 and _safe_float(r[5]) > 0]
            if lv > 0 and len(pvs) >= 15:
                avg_v = sum(pvs) / len(pvs)
                if avg_v > 0:
                    if not strict_prior_close and 0 < intraday_minutes < 240 and last_bar_date == today_str:
                        scale = 240.0 / max(intraday_minutes, 30)
                        parts.append(f"RVOL={lv * scale / avg_v:.2f}x(折算全天)")
                    else:
                        parts.append(f"RVOL={lv / avg_v:.2f}x")

        rsi = calc_wilder_rsi(closes, 14)
        if rsi is not None:
            if rsi >= 70:
                r_lbl = "超买"
            elif rsi >= 60:
                r_lbl = "偏强"
            elif rsi <= 30:
                r_lbl = "超卖"
            elif rsi <= 40:
                r_lbl = "偏弱近超卖"
            else:
                r_lbl = "中性"
            parts.append(f"RSI(14)={rsi:.1f} ({r_lbl})")

        bb = calc_bollinger_20(closes, 20, 2.0)
        if bb is not None:
            _, upper, lower, pct_b = bb
            rb = round(pct_b, 2)
            if rb >= 1.0:
                b_lbl = "突破上轨"
            elif rb >= 0.8:
                b_lbl = "近上轨"
            elif rb <= 0.0:
                b_lbl = "跌破下轨"
            elif rb <= 0.2:
                b_lbl = "近下轨支撑"
            else:
                b_lbl = "中轨区间"
            parts.append(f"布林%B={pct_b:.2f} ({b_lbl}, 上轨 {upper:.1f}/下轨 {lower:.1f})")

        if highs:
            hi_52 = max(highs[-245:])
            if hi_52 > 0:
                parts.append(f"距52W高 {(cur - hi_52) / hi_52 * 100.0:+.1f}%")

        prev_c = _safe_float(klines[-2][2]) if len(klines) >= 2 else 0.0
        bar_close = _safe_float(last_bar[2])
        bar_pct = ((bar_close - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0
        bar_hi = _safe_float(last_bar[3])
        bar_lo = _safe_float(last_bar[4])
        bar_amp = ((bar_hi - bar_lo) / prev_c * 100.0) if prev_c > 0 and bar_hi > bar_lo else 0.0
        return {
            "text": " | ".join(parts),
            "above_ma200": (cur >= ma200) if ma200 is not None else None,
            "bar": {
                "date": last_bar_date,
                "close": bar_close,
                "pct": bar_pct,
                "amplitude": bar_amp,
            },
        }
    except Exception as exc:
        print(f"[WARN] A股({code}) 255日K抓取失败: {exc}", file=sys.stderr)
        return {"text": "", "bar": None}


def fetch_sina_telegraph(
    limit: int = 35,
    session_mode: str = "close",
    max_age_hours: int | None = None,
    now_dt: datetime | None = None,
    *,
    session_fn: Callable[[], Any] | None = None,
    holidays: set[str] | frozenset[str] = _CN_HOLIDAYS,
) -> list[str]:
    """抓取新浪财经 7x24 小时滚动电报（华尔街见闻备用兜底），Tier-0 政策重磅强制置顶。"""
    get_sess = session_fn or (lambda: get_thread_session(direct=True, headers={"User-Agent": _UA}))
    ref_now = now_dt or bot_now("Asia/Shanghai")
    prev_td = _prev_cn_trading_day(ref_now, holidays)
    gap_days = max(1, (ref_now.date() - prev_td.date()).days)
    if max_age_hours is None:
        max_age_hours = max(36, gap_days * 24 + 12)
    cutoff = ref_now - timedelta(hours=max_age_hours)
    core_names = _tracked_core_names()

    post_close_start = prev_td.replace(hour=15, minute=0, second=0, microsecond=0)
    premarket_upper = ref_now.replace(hour=9, minute=25, second=0, microsecond=0)

    collected: list[tuple[int, datetime, str, str]] = []
    seen: set[str] = set()
    feed_specs = (
        [(10, "A股市场", 35, 2), (4, "公司/行业", 35, 2), (0, "宏观/外围", 40, 1)]
        if session_mode == "premarket"
        else [(10, "A股市场", 30, 1), (4, "公司/行业", 30, 1), (0, "宏观/政策", 40, 1)]
    )
    tasks = [
        (tag_id, tag_label, pg_size, page)
        for tag_id, tag_label, pg_size, max_pages in feed_specs
        for page in range(1, max_pages + 1)
    ]

    def _fetch_page(task: tuple[int, str, int, int]) -> list[dict[str, Any]]:
        tag_id, _tag_label, pg_size, page = task
        url = (
            "https://zhibo.sina.com.cn/api/zhibo/feed"
            f"?page={page}&page_size={pg_size}&zhibo_id=152&tag_id={tag_id}&dire=f&dpc=1"
        )
        try:
            resp = get_sess().get(url, headers={"User-Agent": _UA}, timeout=10)
            resp.raise_for_status()
            return (
                resp.json()
                .get("result", {})
                .get("data", {})
                .get("feed", {})
                .get("list", [])
            ) or []
        except Exception as exc:
            print(f"[WARN] 新浪 7x24 电报(tag={tag_id}, p={page})抓取异常: {exc}", file=sys.stderr)
            return []

    page_results = parallel_map(_fetch_page, tasks, max_workers=5, total_timeout=20, default=[])

    for (tag_id, tag_label, _pg_size, _page), feed_list in zip(tasks, page_results):
        for row in (feed_list or []):
            rich = row.get("rich_text") or ""
            txt = re.sub(r"<[^>]+>", "", html.unescape(rich)).strip()
            txt = re.sub(r"\s+", " ", txt)
            ctime = (row.get("create_time") or "").strip()
            dt = _parse_sina_ctime(ctime)
            if dt is not None and dt < cutoff:
                continue
            if session_mode == "premarket" and dt is not None and dt >= premarket_upper:
                continue
            if len(txt) < 20:
                continue
            hits_core = any(nm in txt for nm in core_names)
            if _SINA_NOISE_RE.search(txt) and not hits_core:
                continue
            if _SINA_MINOR_COUNTRY_NOISE_RE.search(txt) and not hits_core:
                continue
            if tag_id != 10 and not (_SINA_GLOBAL_RELEVANT_RE.search(txt) or hits_core):
                continue
            key = re.sub(r"[【】\[\]\s，。,:：]", "", txt)[:32]
            if key in seen:
                continue
            seen.add(key)

            sort_dt = dt or datetime.min
            in_overnight = bool(
                session_mode == "premarket"
                and dt is not None
                and post_close_start <= dt < premarket_upper
            )
            win_tag = " · 盘后-盘前" if in_overnight else ""
            is_tier0 = bool(_SINA_TIER0_POLICY_RE.search(txt))
            is_high = is_tier0 or bool(_SINA_HIGH_SIGNAL_RE.search(txt) or hits_core)
            tier = 2 if is_tier0 else (1 if is_high else 0)
            max_len = 500 if is_tier0 else 280
            tier_tag = " · ★政策/宏观" if is_tier0 else ""
            collected.append((tier, sort_dt, ctime, f"[{ctime} · {tag_label}{win_tag}{tier_tag}] {txt[:max_len]}"))

    if not collected:
        try:
            wscn_r = get_sess().get(
                "https://api-one-wscn.awtmt.com/apiv1/content/lives"
                "?channel=a-stock-channel&client=pc&limit=35",
                headers={"User-Agent": _UA, "Referer": "https://wallstreetcn.com/"},
                timeout=10,
            )
            wscn_r.raise_for_status()
            wscn_items = ((wscn_r.json() or {}).get("data") or {}).get("items") or []
            for item in wscn_items:
                if not isinstance(item, dict):
                    continue
                raw_txt = item.get("content_text") or item.get("content") or ""
                txt = re.sub(r"<[^>]+>", "", html.unescape(str(raw_txt))).strip()
                txt = re.sub(r"\s+", " ", txt)
                if len(txt) < 20:
                    continue
                ts_val = item.get("display_time")
                dt = bot_fromtimestamp(int(ts_val), "Asia/Shanghai") if ts_val else None
                if dt is not None and dt < cutoff:
                    continue
                if session_mode == "premarket" and dt is not None and dt >= premarket_upper:
                    continue
                hits_core = any(nm in txt for nm in core_names)
                if _SINA_NOISE_RE.search(txt) and not hits_core:
                    continue
                if _SINA_MINOR_COUNTRY_NOISE_RE.search(txt) and not hits_core:
                    continue
                key = re.sub(r"[【】\[\]\s，。,:：]", "", txt)[:32]
                if key in seen:
                    continue
                seen.add(key)
                ctime = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""
                sort_dt = dt or datetime.min
                in_overnight = bool(
                    session_mode == "premarket"
                    and dt is not None
                    and post_close_start <= dt < premarket_upper
                )
                win_tag = " · 盘后-盘前" if in_overnight else ""
                is_tier0 = bool(_SINA_TIER0_POLICY_RE.search(txt))
                is_high = is_tier0 or bool(_SINA_HIGH_SIGNAL_RE.search(txt) or hits_core)
                tier = 2 if is_tier0 else (1 if is_high else 0)
                max_len = 500 if is_tier0 else 280
                tier_tag = " · ★政策/宏观" if is_tier0 else ""
                collected.append((tier, sort_dt, ctime, f"[{ctime} · 华尔街见闻{win_tag}{tier_tag}] {txt[:max_len]}"))
        except Exception as exc:
            print(f"[WARN] 华尔街见闻 7x24 备用电报抓取异常: {exc}", file=sys.stderr)

    tier0_all = sorted([c for c in collected if c[0] == 2], key=lambda x: (x[1], x[2]), reverse=True)
    tier0 = tier0_all[:12]
    t0_set = {c[3] for c in tier0}
    tier0_extra = [c for c in tier0_all[12:] if c[3] not in t0_set]
    rest_high = sorted([c for c in collected if c[0] == 1 and c[3] not in t0_set], key=lambda x: (x[1], x[2]), reverse=True)
    rest_low = sorted([c for c in collected if c[0] == 0 and c[3] not in t0_set], key=lambda x: (x[1], x[2]), reverse=True)
    picked = (tier0 + rest_high + rest_low + tier0_extra)[:limit]
    picked.sort(key=lambda x: (1 if x[0] == 2 else 0, x[1], x[2]), reverse=True)
    return [line for _, _, _, line in picked]


def enrich_cn_macro_events(
    telegraph: list[str],
    today_str: str,
    *,
    exa_search_fn: Callable[..., list[dict[str, Any]]] | None = None,
) -> list[str]:
    """当月 20 日 LPR 报价或月末官方 PMI 日若电报未明确覆盖结果，调用 1 次轻量 Exa /search 补盲。"""
    try:
        dt = datetime.strptime(today_str, "%Y-%m-%d")
    except ValueError:
        return []
    blob = "\n".join(telegraph)
    queries: list[tuple[str, str]] = []
    if dt.day in (20, 21, 22) and "LPR" not in blob:
        queries.append(("LPR报价", f"中国 央行 LPR 报价 1年期 5年期 贷款市场报价利率 {today_str[:7]}"))
    if (_is_month_end(dt) or dt.day == 1) and "PMI" not in blob:
        release = dt - timedelta(days=1) if dt.day == 1 else dt
        queries.append(("官方PMI", f"国家统计局 中国制造业采购经理指数 PMI {release:%Y-%m}"))
    if not queries:
        return []

    search_fn = exa_search_fn or exa_search_fallback
    out: list[str] = []
    for label, q in queries[:1]:
        hits = search_fn(
            q,
            num_results=2,
            max_chars=500,
            category="news",
            start_published_date=(dt - timedelta(days=2)).strftime("%Y-%m-%d"),
        )
        for h in hits:
            if h.get("text"):
                out.append(f"· [Exa日程核实·{label}] {h['title']}：{h['text'][:240]} ({h['url']})")
    return out
