"""Network fetchers for US equities, crypto markets, technicals, financial events, and news."""

from __future__ import annotations

import html
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

_BOT_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _BOT_DIR.parent / "shared"
for _p in (str(_BOT_DIR), str(_SHARED_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bot_utils import (  # noqa: E402
    exa_enrich_enabled,
    exa_fetch_contents,
    exa_search_fallback,
    fetch_article_text,
    fetch_rss,
    get_thread_session,
    load_sent_urls,
    parallel_map,
    parse_entry_date,
    redact_secrets,
    url_key,
)
from market_events import _canonical_macro_name, _parse_market_cap  # noqa: E402
from market_holidays import NYSE_HOLIDAYS as _NYSE_HOLIDAYS  # noqa: E402
from quant_utils import (  # noqa: E402
    calc_bollinger_20,
    calc_hv20,
    calc_hv60,
    calc_wilder_rsi,
    fetch_gtimg_kline_bars,
    format_vol_regime,
)
from us_catalog import (  # noqa: E402
    CNBC_QUOTE_URL,
    RSS_SOURCES,
    WATCHLIST,
    _MACRO_EVENT_RE,
    _MACRO_NOISE_RE,
    _NOISE_NEWS_TITLE_RE,
    _NYSE_HALF_DAYS,
    _SKIP_EXA_TITLE_RE,
    _UA,
    _US_MA_MAP,
    _apply_spot_to_perp_oi,
    _format_oi_chg_str,
    _match_watchlist_hits,
    _num,
    _pct,
    _rss_source_label,
)


def fetch_quotes(
    symbols: list,
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict:
    """分批取回全部标的行情（每批最多 50 个），返回 {symbol: quote_dict}。"""
    if not symbols:
        return {}
    get_sess = session_fn or (lambda: get_thread_session())
    batch_size = 50
    batches = [symbols[i:i + batch_size] for i in range(0, len(symbols), batch_size)]
    errors: list[Exception] = []

    def _fetch_batch(chunk: list) -> dict:
        url = CNBC_QUOTE_URL.format(syms="|".join(chunk))
        resp = get_sess().get(url, headers={"User-Agent": _UA}, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        quotes = data.get("FormattedQuoteResult", {}).get("FormattedQuote", [])
        if isinstance(quotes, dict):
            quotes = [quotes]
        batch_out: dict = {}
        for q in quotes:
            sym = q.get("symbol")
            if sym:
                batch_out[sym] = q
        return batch_out

    parts = parallel_map(
        _fetch_batch,
        batches,
        max_workers=4,
        total_timeout=18,
        default=None,
        on_error=lambda _chunk, exc: errors.append(exc),
    )
    if errors:
        raise errors[0]
    merged: dict = {}
    for part in parts:
        if part:
            merged.update(part)
    return merged


def _fetch_crypto_perp_metrics(
    spot_chg_map: dict[str, float | None] | None = None,
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict:
    """抓取 BTC/ETH 永续合约年化资金费率与 24h 持仓量（OI）变化%。"""
    get_sess = session_fn or (lambda: get_thread_session())
    spot_map = spot_chg_map or {}
    out: dict = {}

    def _fetch_okx_part(task: tuple[str, str, str]):
        ccy, inst, kind = task
        if kind == "fr":
            try:
                r_fr = get_sess().get(
                    f"https://www.okx.com/api/v5/public/funding-rate?instId={inst}",
                    headers={"User-Agent": _UA},
                    timeout=8,
                )
                r_fr.raise_for_status()
                fr_rows = r_fr.json().get("data") or []
                if not fr_rows:
                    return None
                return float(fr_rows[0]["fundingRate"]) * 3.0 * 365.0 * 100.0
            except Exception:
                return None

        try:
            r_oi = get_sess().get(
                f"https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-volume?ccy={ccy}&period=1H",
                headers={"User-Agent": _UA},
                timeout=8,
            )
            r_oi.raise_for_status()
            raw_rows = r_oi.json().get("data") or []
            parsed_rows = []
            for row in raw_rows:
                if len(row) >= 2:
                    try:
                        parsed_rows.append((int(row[0]), float(row[1])))
                    except (TypeError, ValueError):
                        continue
            parsed_rows.sort(key=lambda x: x[0], reverse=True)
            if len(parsed_rows) >= 2:
                ts_now, oi_now = parsed_rows[0]
                target_ts = ts_now - 86_400_000
                prev_row = min(parsed_rows[1:], key=lambda x: abs(x[0] - target_ts))
                if abs(prev_row[0] - target_ts) <= 3 * 3_600_000 and prev_row[1] > 0:
                    return (oi_now - prev_row[1]) / prev_row[1] * 100.0
        except Exception:
            pass
        return None

    okx_tasks = [
        ("BTC", "BTC-USDT-SWAP", "fr"),
        ("BTC", "BTC-USDT-SWAP", "oi"),
        ("ETH", "ETH-USDT-SWAP", "fr"),
        ("ETH", "ETH-USDT-SWAP", "oi"),
    ]
    okx_res = parallel_map(_fetch_okx_part, okx_tasks, max_workers=4, total_timeout=12, default=None)
    for idx, ccy in enumerate(("BTC", "ETH")):
        ann_fr = okx_res[idx * 2]
        oi_usd_chg = okx_res[idx * 2 + 1]
        if ann_fr is None:
            continue
        out[ccy] = {
            "ann_funding": f"{ann_fr:+.2f}%",
            "oi_24h_chg": _format_oi_chg_str(oi_usd_chg, spot_map.get(ccy)),
            "venue": "OKX",
        }

    if len(out) < 2:
        try:
            r_hl = get_sess().post(
                "https://api.hyperliquid.xyz/info",
                json={"type": "metaAndAssetCtxs"},
                headers={"User-Agent": _UA},
                timeout=8,
            )
            r_hl.raise_for_status()
            meta, ctxs = r_hl.json()
            names = [u["name"] for u in meta.get("universe", [])]
            for ccy in ("BTC", "ETH"):
                if ccy in out or ccy not in names:
                    continue
                c = ctxs[names.index(ccy)]
                ann_fr = float(c["funding"]) * 24.0 * 365.0 * 100.0
                out[ccy] = {"ann_funding": f"{ann_fr:+.2f}%", "oi_24h_chg": "未知", "venue": "Hyperliquid"}
        except Exception:
            pass
    return out


def fetch_crypto_snapshot(
    *,
    session_fn: Callable[[], Any] | None = None,
    coingecko_api_key: str = "",
) -> dict:
    """抓取核心币价、全球加密市值/BTC 市占率、恐惧贪婪指数与永续合约资金费率/OI。"""
    get_sess = session_fn or (lambda: get_thread_session())
    cg_headers = {"x-cg-demo-api-key": coingecko_api_key} if coingecko_api_key else {}
    default_prices = {k: "未知" for k in ("BTC", "ETH", "SOL", "BNB", "XRP", "HYPE")}
    default_global = {
        "btc_dominance": "未知",
        "total_market_cap_b": "未知",
        "market_cap_change_24h": "未知",
        "bull_bear_label": "未知",
    }

    def _fetch_cg_prices() -> tuple[dict, float | None, float | None]:
        try:
            url = (
                "https://api.coingecko.com/api/v3/simple/price"
                "?ids=bitcoin,ethereum,solana,binancecoin,ripple,hyperliquid"
                "&vs_currencies=usd&include_24hr_change=true"
            )
            resp = get_sess().get(url, headers=cg_headers, timeout=15)
            resp.raise_for_status()
            pdata = resp.json()
            btc_chg = pdata.get("bitcoin", {}).get("usd_24h_change")
            eth_chg = pdata.get("ethereum", {}).get("usd_24h_change")

            def _fmt_cg(key: str) -> str:
                d = pdata.get(key, {})
                price = d.get("usd", 0)
                change = d.get("usd_24h_change", 0) or 0
                if not price:
                    return "未知"
                sign = "+" if change >= 0 else ""
                return f"${price:,.2f} ({sign}{change:.2f}%)"

            p_out = {
                "BTC":  _fmt_cg("bitcoin"),
                "ETH":  _fmt_cg("ethereum"),
                "SOL":  _fmt_cg("solana"),
                "BNB":  _fmt_cg("binancecoin"),
                "XRP":  _fmt_cg("ripple"),
                "HYPE": _fmt_cg("hyperliquid"),
            }
            if all(v == "未知" for v in p_out.values()):
                raise ValueError("CoinGecko 返回全空币价")
            return p_out, btc_chg, eth_chg
        except Exception as e:
            print(f"[WARN] CoinGecko 加密币价抓取失败: {redact_secrets(str(e))}，尝试 OKX 现货兜底", file=sys.stderr)
            okx_out = dict(default_prices)
            okx_chg: dict[str, float | None] = {}

            def _fetch_okx_ccy(ccy: str) -> tuple[str, str, float | None] | None:
                try:
                    r_t = get_sess().get(
                        f"https://www.okx.com/api/v5/market/ticker?instId={ccy}-USDT",
                        headers={"User-Agent": _UA},
                        timeout=6,
                    )
                    r_t.raise_for_status()
                    t_rows = (r_t.json() or {}).get("data") or []
                    if t_rows:
                        last = _num(t_rows[0].get("last"))
                        o24 = _num(t_rows[0].get("open24h"))
                        if last is not None and last > 0:
                            pct = ((last - o24) / o24 * 100.0) if (o24 and o24 > 0) else 0.0
                            sign = "+" if pct >= 0 else ""
                            return ccy, f"${last:,.2f} ({sign}{pct:.2f}%)", pct
                except Exception:
                    return None
                return None

            for res in parallel_map(
                _fetch_okx_ccy,
                ("BTC", "ETH", "SOL", "BNB", "XRP", "HYPE"),
                max_workers=6,
                total_timeout=8,
                default=None,
            ):
                if res:
                    ccy, disp, pct = res
                    okx_out[ccy] = disp
                    okx_chg[ccy] = pct
            return okx_out, okx_chg.get("BTC"), okx_chg.get("ETH")

    def _fetch_cg_global_raw() -> tuple[float, float, float] | None:
        try:
            resp = get_sess().get("https://api.coingecko.com/api/v3/global", headers=cg_headers, timeout=15)
            resp.raise_for_status()
            d = resp.json().get("data", {})
            btc_dom = d.get("market_cap_percentage", {}).get("btc", 0) or 0
            total_mc = d.get("total_market_cap", {}).get("usd", 0) or 0
            mc_chg = d.get("market_cap_change_percentage_24h_usd", 0) or 0
            return float(btc_dom), float(total_mc), float(mc_chg)
        except Exception as e:
            print(f"[WARN] 加密全球市值抓取失败: {redact_secrets(str(e))}", file=sys.stderr)
            return None

    def _fetch_fng() -> tuple[str, str]:
        try:
            resp = get_sess().get("https://api.alternative.me/fng/?limit=1", timeout=10)
            resp.raise_for_status()
            d = resp.json()["data"][0]
            return d["value"], d["value_classification"]
        except Exception as e:
            print(f"[WARN] 恐惧贪婪主源(alternative.me)失败: {redact_secrets(str(e))}，尝试 CMC 备用...", file=sys.stderr)
            try:
                resp = get_sess().get(
                    "https://api.coinmarketcap.com/data-api/v3/fear-greed/historical?limit=1",
                    headers={"User-Agent": _UA},
                    timeout=10,
                )
                resp.raise_for_status()
                point = resp.json()["data"]["dataList"][-1]
                return str(point["score"]), point["name"]
            except Exception as e2:
                print(f"[WARN] 恐惧贪婪备用源(CMC)也失败: {redact_secrets(str(e2))}", file=sys.stderr)
                return "未知", "未知"

    jobs: list[tuple[str, Callable[[], Any]]] = [
        ("prices", _fetch_cg_prices),
        ("global", _fetch_cg_global_raw),
        ("fng", _fetch_fng),
        ("perp", lambda: _fetch_crypto_perp_metrics(session_fn=get_sess)),
    ]
    results = parallel_map(lambda j: j[1](), jobs, max_workers=4, total_timeout=20, default=None)
    res_map = {k: v for (k, _), v in zip(jobs, results)}

    prices, btc_chg_num, eth_chg_num = res_map.get("prices") or (dict(default_prices), None, None)
    global_raw = res_map.get("global")
    fear_val, fear_label = res_map.get("fng") or ("未知", "未知")
    perp = res_map.get("perp") or {}

    global_mkt = dict(default_global)
    if global_raw is not None:
        btc_dom, total_mc, mc_chg = global_raw
        lag_tag = ""
        if btc_chg_num is not None and btc_dom >= 50:
            if (btc_chg_num * mc_chg < 0 and abs(btc_chg_num - mc_chg) >= 2.0) or abs(btc_chg_num - mc_chg) >= 3.5:
                lag_tag = "·口径延迟"
        btc_dom_r = round(btc_dom, 1)
        if btc_dom_r >= 58.0:
            label = "BTC 主导·避险偏强"
        elif btc_dom_r >= 52.0:
            label = "过渡区·BTC与山寨拉锯"
        elif btc_dom_r >= 46.0:
            label = "偏牛·资金轮动山寨"
        else:
            label = "山寨季·高风险偏好"
        global_mkt = {
            "btc_dominance": f"{btc_dom_r:.1f}%",
            "total_market_cap_b": f"${total_mc / 1e9:,.0f}B",
            "market_cap_change_24h": f"{'+' if mc_chg >= 0 else ''}{mc_chg:.2f}%{lag_tag}",
            "bull_bear_label": label,
        }

    _apply_spot_to_perp_oi(perp, {"BTC": btc_chg_num, "ETH": eth_chg_num})
    return {
        "prices": prices,
        "global": global_mkt,
        "fear_val": fear_val,
        "fear_label": fear_label,
        "perp": perp,
    }


def build_news_context(
    entries: list,
    custom_wl_syms: list[str] | None = None,
    today_ledger_urls: set | None = None,
    session_str: str = "",
    *,
    sent_urls_path: Path | None = None,
    load_sent_urls_fn: Callable[[Path], set] | None = None,
    fetch_article_text_fn: Callable[..., str] | None = None,
    exa_enrich_enabled_fn: Callable[[], bool] | None = None,
    exa_fetch_fn: Callable[..., dict[str, str]] | None = None,
    exa_search_fn: Callable[..., list[dict]] | None = None,
) -> tuple:
    """整理新闻素材，返回 (news_lines, kept_per_source, drop_stats)。"""
    now = datetime.now(timezone.utc)
    time_limit = now - timedelta(days=2)
    seen_urls: set = set()
    load_sent = load_sent_urls_fn or load_sent_urls
    sent_before = load_sent(sent_urls_path) if sent_urls_path is not None else set()
    ledger_urls = today_ledger_urls or set()
    fetch_art = fetch_article_text_fn or fetch_article_text
    exa_enabled = (exa_enrich_enabled_fn or exa_enrich_enabled)()
    exa_fetch = exa_fetch_fn or exa_fetch_contents
    exa_search = exa_search_fn or exa_search_fallback

    kept_per_source: dict = {}
    drops = {"dup": 0, "already_sent": 0, "stale": 0, "off_topic": 0, "ledger_dup": 0}
    picked = []

    for entry in entries:
        title = getattr(entry, "title", None)
        if not title:
            continue
        url = getattr(entry, "link", "") or getattr(entry, "id", "")
        uk = url_key(url)
        if not uk or uk in seen_urls:
            drops["dup"] += 1
            continue
        seen_urls.add(uk)
        if uk in sent_before:
            drops["already_sent"] += 1
            continue
        if uk in ledger_urls:
            drops["ledger_dup"] += 1
            continue
        if _NOISE_NEWS_TITLE_RE.search(title):
            drops["off_topic"] += 1
            continue
        pub = parse_entry_date(entry)
        if not pub or pub < time_limit:
            drops["stale"] += 1
            continue
        pub_date = pub.strftime("%Y-%m-%d")
        snippet = getattr(entry, "summary", "") or ""
        src = getattr(entry, "__src", "?")
        kept_per_source[src] = kept_per_source.get(src, 0) + 1
        picked.append((title, url, src, snippet, pub_date))

    def _material(item):
        title, url, src, snippet, pub_date = item
        body = fetch_art(url, max_chars=900)
        text = body[:900] if body else snippet[:500]
        kind = "正文" if body else "摘要"
        return {"src": src, "title": title, "url": url, "text": text, "kind": kind, "pub_date": pub_date}

    def _material_fallback(item):
        title, url, src, snippet, pub_date = item
        return {"src": src, "title": title, "url": url, "text": snippet[:500], "kind": "摘要", "pub_date": pub_date}

    lines = []
    if picked:
        raw_rows = parallel_map(_material, picked, max_workers=8, total_timeout=30, default=None)
        rows = [
            r if r is not None else _material_fallback(item)
            for item, r in zip(picked, raw_rows)
        ]

        if exa_enabled:
            _EXA_HIGH_SIGNAL_RE = re.compile(
                r"\b(?:PCE|CPI(?!-W)|inflation|Fed(?:eral\s+Reserve)?|Powell|Warsh|tariff|CDS|credit|"
                r"downgrade|hedge\s+fund|lost\s+\d+%|Treasury\s+auction|SEC|DOJ|FCC|antitrust|"
                r"earnings|guidance|CapEx|billion|rate\s+(?:hike|cut))\b",
                re.IGNORECASE,
            )

            def _exa_row_prio(row: dict) -> tuple[int, int, int]:
                hits_wl = bool(_match_watchlist_hits(row["title"], row["text"], custom_wl_syms))
                hits_sig = bool(_EXA_HIGH_SIGNAL_RE.search(row["title"] + " " + row["text"][:200]))
                sig_rank = 0 if (hits_wl or hits_sig) else 1
                src_name = row["src"]
                src_rank = 0 if ("dowjones" in src_name or "wsj" in src_name) else (1 if "cnbc" in src_name else 2)
                return (sig_rank, src_rank, len(row["text"]))

            short_rows = [
                r for r in rows
                if r["kind"] == "摘要"
                and len(r["text"].strip()) < 350
                and not _SKIP_EXA_TITLE_RE.search(r["title"])
            ]
            short_rows.sort(key=_exa_row_prio)
            target_rows = short_rows[:8]
            if target_rows:
                exa_bodies = exa_fetch([r["url"] for r in target_rows], max_chars=900)
                upgraded = 0
                for r in target_rows:
                    got = exa_bodies.get(url_key(r["url"]))
                    if got and len(got) >= 300:
                        r["text"] = got[:900]
                        r["kind"] = "Exa补全正文"
                        upgraded += 1
                if upgraded:
                    print(f"  ✓ Exa /contents 补全 {upgraded}/{len(target_rows)} 条短摘要正文", file=sys.stderr)

                still_short = [r for r in target_rows if len(r["text"].strip()) < 280][:5]
                if still_short:
                    since_iso = (now - timedelta(days=2)).strftime("%Y-%m-%d")
                    _EARNINGS_RE = re.compile(
                        r"\b(?:earnings|quarterly results|Q[1-4]\s+(?:results|earnings|revenue)|FY\d{2,4}|"
                        r"revenue|guidance|10-[KQ]|8-K|6-K|EPS|beats?|misses?)\b",
                        re.IGNORECASE,
                    )
                    _NON_CORP_FILING_RE = re.compile(
                        r"\b(?:hedge fund|tells investors|investor letter|lost\s+\d+%)\b",
                        re.IGNORECASE,
                    )
                    _EXA_NOISE_DOMAINS = [
                        "analystmarkets.com", "newser.ai", "newser.com", "marketbeat.com", "fool.com",
                    ]
                    _TITLE_STOP = {
                        "this", "that", "with", "from", "into", "over", "after", "before", "about",
                        "their", "they", "them", "what", "when", "where", "which", "while", "will",
                        "would", "could", "should", "have", "has", "been", "being", "more", "most",
                        "than", "then", "says", "said", "tells", "report", "reports", "news",
                        "first", "second", "third", "fourth", "quarter", "year", "years", "week",
                        "weeks", "month", "months", "days", "today", "stock", "stocks", "market",
                        "markets", "shares", "price", "prices", "investors", "company", "firm",
                        "other", "under", "amid", "says", "wall", "street",
                    }

                    def _hit_matches_title(orig_title: str, hit_title: str, hit_body: str) -> bool:
                        toks = [
                            w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]{3,}", orig_title)
                            if w.lower() not in _TITLE_STOP
                        ]
                        if not toks:
                            return True
                        hay = (hit_title + " " + hit_body[:500]).lower()
                        matched = sum(1 for t in set(toks) if t in hay)
                        need = 2 if len(set(toks)) >= 3 else 1
                        return matched >= need

                    def _search_one_short(r: dict) -> tuple[str, str] | None:
                        is_fin_report = (
                            (
                                "earnings" in r["src"].lower()
                                or "15839135" in r["src"]
                                or bool(_EARNINGS_RE.search(r["title"]))
                            )
                            and not _NON_CORP_FILING_RE.search(r["title"])
                        )
                        hits = []
                        if is_fin_report:
                            hits = exa_search(
                                r["title"],
                                num_results=2,
                                max_chars=900,
                                category="financial report",
                                start_published_date=since_iso,
                                exclude_domains=_EXA_NOISE_DOMAINS,
                            )
                        if not hits:
                            is_fin_report = False
                            hits = exa_search(
                                r["title"],
                                num_results=2,
                                max_chars=900,
                                category="news",
                                start_published_date=since_iso,
                                exclude_domains=_EXA_NOISE_DOMAINS,
                            )
                        snippets = []
                        for h in hits:
                            raw_t = (h.get("text") or "").strip()
                            clean_t = re.sub(r"!\[[^\]]*\]\([^)]*\)|\[[^\]]*\]\([^)]*\)|[#|*`]{2,}", " ", raw_t)
                            clean_t = re.sub(r"\s+", " ", clean_t).strip()
                            if (
                                len(clean_t) >= 120
                                and "ai-generated" not in clean_t.lower()
                                and "gemini 3" not in clean_t.lower()
                                and _hit_matches_title(r["title"], h.get("title", ""), clean_t)
                            ):
                                snippets.append(f"{h['title']}：{clean_t[:460]}")
                        if snippets:
                            kind = "摘要+Exa财报补充" if is_fin_report else "摘要+Exa补充"
                            return (" | ".join(snippets), kind)
                        return None

                    search_res = parallel_map(
                        _search_one_short,
                        still_short,
                        max_workers=4,
                        total_timeout=25,
                        default=None,
                    )
                    searched = 0
                    for r, res in zip(still_short, search_res):
                        if res:
                            joined, kind = res
                            r["text"] = f"{r['text']}\n[Exa补充背景] {joined}"
                            r["kind"] = kind
                            searched += 1
                    if searched:
                        print(f"  ✓ Exa /search 补全 {searched}/{len(still_short)} 条付费墙/短摘要背景", file=sys.stderr)

        MIN_USABLE = 50
        _EARNINGS_STALE_RE = re.compile(r"\b(?:earnings|quarter|Q[1-4]|FY\d{2,4}|same-store|beats?|misses?|guidance)\b", re.I)
        for r in rows:
            if len(r["text"].strip()) < MIN_USABLE:
                drops["no_content"] = drops.get("no_content", 0) + 1
                kept_per_source[r["src"]] = max(0, kept_per_source.get(r["src"], 1) - 1)
                continue
            wl_hits = _match_watchlist_hits(r["title"], r["text"], custom_wl_syms)
            wl_tag = f"\n[命中AI自选股] {', '.join(wl_hits)}" if wl_hits else ""
            stale_earn_tag = ""
            if session_str and r.get("pub_date") and r["pub_date"] < session_str and _EARNINGS_STALE_RE.search(r["title"]) and not wl_hits:
                stale_earn_tag = f"\n[⚠️ T-1 滞后财报提示] 发布于 {r['pub_date']}（早于收盘日 {session_str}），中小盘请勿入选"
            lines.append(
                f"[原始英文标题] {r['title']}\n[发布日期] {r.get('pub_date', '?')}\n[链接] {r['url']}\n[媒体] {r['src']}{wl_tag}{stale_earn_tag}\n"
                f"[正文/摘要（{r['kind']}）] {r['text'].strip()[:900]}\n----"
            )
    return lines, kept_per_source, drops


def fetch_us_ma_trends_detail(
    session_str: str = "",
    vix_val: float | None = None,
    *,
    fetch_gtimg_kline_fn: Callable[..., list] | None = None,
) -> tuple[dict, dict]:
    """拉取腾讯 220 日美股日 K，计算双维度趋势、HV20/VRP、RVOL、RSI(14) 与布林 %B，并校验 K 线日期。"""
    kline_fn = fetch_gtimg_kline_fn or fetch_gtimg_kline_bars

    def _fetch_one(entry: tuple[str, tuple[str, str]]) -> tuple[str, str | None, float | None]:
        cnbc_sym, (gt_code, label) = entry
        klines = kline_fn(
            gt_code,
            days=220,
            endpoints=("usfqkline/get", "fqkline/get"),
            timeout=8,
            user_agent=_UA,
            log_label=label,
        )
        if len(klines) < 20:
            return cnbc_sym, None, None
        try:
            last_bar_date = str(klines[-1][0])[:10] if klines and len(klines[-1]) >= 1 else ""
            date_warn = ""
            is_lagged = bool(session_str and last_bar_date and last_bar_date != session_str)
            if is_lagged:
                print(f"[WARN] {label}({gt_code}) K线末日 {last_bar_date} != CNBC收盘日 {session_str}", file=sys.stderr)
                date_warn = f"⚠️K线滞后({last_bar_date}) | "

            closes = [float(r[2]) for r in klines if len(r) >= 5 and _num(r[2]) is not None]
            if len(closes) < 20:
                return cnbc_sym, None, None
            cur = closes[-1]
            ma20 = sum(closes[-20:]) / 20.0
            ma50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else None
            ma200 = sum(closes[-200:]) / 200.0 if len(closes) >= 200 else None
            bias20 = (cur - ma20) / ma20 * 100.0 if ma20 else 0.0
            bb = calc_bollinger_20(closes, period=20, num_std=2.0)

            hv20 = calc_hv20(closes)
            z_str = ""
            if bb is not None and ma20 > 0:
                import math
                if hv20 and hv20 > 0 and cur > 0:
                    hv20_20d = (hv20 / 100.0) / math.sqrt(252.0) * math.sqrt(20.0)
                    if hv20_20d > 0:
                        z_vol = math.log(cur / ma20) / hv20_20d
                        z_str = f" · Z_vol={z_vol:+.2f}σ"

            if ma50 is not None and ma200 is not None:
                if cur > ma50 > ma200:
                    mid_trend = "🟢中期多头"
                elif cur < ma50 < ma200:
                    mid_trend = "🔴中期空头(跌破年线)"
                elif cur < ma200:
                    mid_trend = "🔴弱势震荡(年线下方)"
                else:
                    mid_trend = "🟡震荡整理(年线上方)"
            else:
                mid_trend = "🟢短期多头" if cur >= ma20 else "🔴短期空头"

            hv60 = calc_hv60(closes)
            hv_str = ""
            if hv20 is not None and hv20 > 0:
                if cnbc_sym == ".SPX" and vix_val is not None:
                    vrp = vix_val - hv20
                    hv_str = f"HV20={hv20:.1f}% / VRP={vrp:+.1f}pt"
                else:
                    hv_str = f"HV20={hv20:.1f}%"
                vr_str = format_vol_regime(hv20, hv60)
                if vr_str:
                    hv_str = f"{hv_str} · {vr_str}"

            rvol_str = ""
            rv_val: float | None = None
            last_vol = _num(klines[-1][5]) if len(klines[-1]) >= 6 else None
            if not is_lagged and last_vol is not None and last_vol > 0 and len(klines) >= 21:
                prev_vols = []
                for r in klines[-21:-1]:
                    pv = _num(r[5]) if len(r) >= 6 else None
                    if pv is not None and pv > 0:
                        prev_vols.append(pv)
                if len(prev_vols) >= 15:
                    avg_v20 = sum(prev_vols) / len(prev_vols)
                    if avg_v20 > 0:
                        rv_val = last_vol / avg_v20
                        rvol_str = f"RVOL={rv_val:.2f}x"

            extra_parts = []
            if ma50 is not None:
                d50 = (cur - ma50) / ma50 * 100.0
                extra_parts.append(f"MA50={ma50:,.1f}({d50:+.1f}%)")
            if ma200 is not None:
                d200 = (cur - ma200) / ma200 * 100.0
                pos200 = "年线上方" if cur >= ma200 else "跌破年线"
                extra_parts.append(f"MA200={ma200:,.1f}({d200:+.1f}%/{pos200})")
            if hv_str:
                extra_parts.append(hv_str)
            if rvol_str:
                extra_parts.append(rvol_str)

            rsi14 = calc_wilder_rsi(closes, period=14)
            if rsi14 is not None:
                if rsi14 >= 70:
                    rsi_lbl = "超买警惕"
                elif rsi14 >= 60:
                    rsi_lbl = "偏强"
                elif rsi14 <= 30:
                    rsi_lbl = "超卖反弹区"
                elif rsi14 <= 40:
                    rsi_lbl = "偏弱近超卖"
                else:
                    rsi_lbl = "中性"
                extra_parts.append(f"RSI(14)={rsi14:.1f}({rsi_lbl})")

            if bb is not None:
                _, upper, lower, pct_b = bb
                pct_b_r = round(pct_b, 2)
                if pct_b_r > 1.0:
                    bb_lbl = "破上轨"
                elif pct_b_r >= 0.8:
                    bb_lbl = "近上轨"
                elif pct_b_r < 0.0:
                    bb_lbl = "破下轨"
                elif pct_b_r <= 0.2:
                    bb_lbl = "近下轨支撑"
                else:
                    bb_lbl = "中轨区间"
                extra_parts.append(f"布林%B={pct_b_r:.2f}({bb_lbl}, 上轨{upper:,.1f}/下轨{lower:,.1f})")

            extra_str = (" | " + " | ".join(extra_parts)) if extra_parts else ""
            text_val = f"{date_warn}{mid_trend} | MA20={ma20:,.2f}({bias20:+.2f}%{z_str}){extra_str}"
            return cnbc_sym, text_val, rv_val
        except Exception as exc:
            print(f"[WARN] {label}({gt_code}) 日K解析计算异常: {exc}", file=sys.stderr)
            return cnbc_sym, None, None

    out: dict = {}
    rvols: dict = {}
    rows = parallel_map(_fetch_one, list(_US_MA_MAP.items()), max_workers=4, total_timeout=20, default=None)
    for row in rows:
        if not row:
            continue
        sym, text_val, rv_val = row
        if text_val is not None:
            out[sym] = text_val
        if rv_val is not None:
            rvols[sym] = rv_val
    return out, rvols


def fetch_financial_events(
    session_str: str,
    custom_wl_syms: set[str] | None = None,
    days_ahead: int = 5,
    *,
    session_fn: Callable[[], Any] | None = None,
) -> dict:
    """从 Nasdaq Calendar API 并行拉取：① 宏观实际值 ② NYSE 休市提醒 ③ 未来 5 交易日财报与宏观日程。"""
    get_sess = session_fn or (lambda: get_thread_session())
    custom_wl = {s.upper() for s in (custom_wl_syms or set())}
    priority_syms = custom_wl | {s.upper() for s in WATCHLIST}

    try:
        base_dt = datetime.strptime(session_str, "%Y-%m-%d")
    except Exception:
        base_dt = datetime.now()

    holiday_alerts: list[str] = []
    for offset in range(1, 5):
        cand_s = (base_dt + timedelta(days=offset)).strftime("%Y-%m-%d")
        mmdd = cand_s[5:]
        if cand_s in _NYSE_HOLIDAYS:
            holiday_alerts.append(f"⚠️ {mmdd} {_NYSE_HOLIDAYS[cand_s]}美股休市")
        elif cand_s in _NYSE_HALF_DAYS:
            holiday_alerts.append(f"⏰ {mmdd} {_NYSE_HALF_DAYS[cand_s]}")

    target_dates: list[str] = []
    cur = base_dt
    while len(target_dates) < days_ahead:
        cur += timedelta(days=1)
        d_s = cur.strftime("%Y-%m-%d")
        if cur.weekday() < 5 and d_s not in _NYSE_HOLIDAYS:
            target_dates.append(d_s)

    last_year = int(max(_NYSE_HOLIDAYS)[:4])
    if max(cur, base_dt + timedelta(days=4)).year > last_year:
        holiday_alerts.append(f"⚠️ NYSE 休市表仅覆盖至 {last_year} 年，超出范围的交易日仅按工作日估算")

    headers = {
        "User-Agent": _UA,
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/",
    }

    def _fetch_today_actuals(dt_str: str) -> list[dict]:
        out_act: list[dict] = []
        if not dt_str:
            return out_act
        try:
            r = get_sess().get(
                f"https://api.nasdaq.com/api/calendar/economicevents?date={dt_str}",
                headers=headers,
                timeout=12,
            )
            if r.status_code != 200:
                return out_act
            rows = (r.json().get("data") or {}).get("rows") or []
            seen: set[str] = set()
            for row in rows:
                country = str(row.get("country") or "").strip()
                if country.lower() not in ("united states", "us", "u.s."):
                    continue
                ev_name = html.unescape(str(row.get("eventName") or "")).strip()
                if not ev_name or _MACRO_NOISE_RE.search(ev_name) or not _MACRO_EVENT_RE.search(ev_name):
                    continue
                actual = html.unescape(str(row.get("actual") or "")).replace("\xa0", "").strip()
                if not actual or actual in ("-", "--", "N/A", "n/a"):
                    continue
                key, disp_ev = _canonical_macro_name(ev_name)
                if key in seen:
                    continue
                seen.add(key)
                cons = html.unescape(str(row.get("consensus") or "")).replace("\xa0", "").strip()
                prev = html.unescape(str(row.get("previous") or "")).replace("\xa0", "").strip()
                out_act.append({"date": dt_str, "event": disp_ev, "actual": actual, "consensus": cons, "previous": prev})
        except Exception as exc:
            print(f"[WARN] Nasdaq 宏观实际值抓取失败 ({dt_str}): {redact_secrets(str(exc))}", file=sys.stderr)
        return out_act

    def _fetch_day_earnings(dt_str: str) -> list[dict]:
        day_earn: list[dict] = []
        try:
            r = get_sess().get(
                f"https://api.nasdaq.com/api/calendar/earnings?date={dt_str}",
                headers=headers,
                timeout=12,
            )
            if r.status_code == 200:
                rows = (r.json().get("data") or {}).get("rows") or []
                for row in rows:
                    sym = str(row.get("symbol") or "").strip().upper()
                    if not sym:
                        continue
                    mcap = _parse_market_cap(row.get("marketCap") or "")
                    in_custom = sym in custom_wl
                    in_prio = sym in priority_syms
                    if not in_prio and mcap < 50_000_000_000:
                        continue
                    t_raw = str(row.get("time") or "").lower()
                    t_lbl = "盘前" if "pre" in t_raw else ("盘后" if "after" in t_raw else "")
                    day_earn.append({
                        "date": dt_str,
                        "symbol": sym,
                        "name": str(row.get("name") or sym).strip(),
                        "market_cap": mcap,
                        "time": t_lbl,
                        "eps_forecast": str(row.get("epsForecast") or "").strip(),
                        "is_custom": in_custom,
                    })
        except Exception as exc:
            print(f"[WARN] Nasdaq 财报日历抓取失败 ({dt_str}): {redact_secrets(str(exc))}", file=sys.stderr)
        return day_earn

    def _fetch_day_econ(dt_str: str) -> list[dict]:
        day_econ: list[dict] = []
        try:
            r2 = get_sess().get(
                f"https://api.nasdaq.com/api/calendar/economicevents?date={dt_str}",
                headers=headers,
                timeout=12,
            )
            if r2.status_code == 200:
                rows2 = (r2.json().get("data") or {}).get("rows") or []
                seen_ev: set[str] = set()
                for row in rows2:
                    country = str(row.get("country") or "").strip()
                    if country.lower() not in ("united states", "us", "u.s."):
                        continue
                    ev_name = html.unescape(str(row.get("eventName") or "")).strip()
                    if not ev_name or _MACRO_NOISE_RE.search(ev_name) or not _MACRO_EVENT_RE.search(ev_name):
                        continue
                    actual = html.unescape(str(row.get("actual") or "")).replace("\xa0", "").strip()
                    if actual and actual not in ("-", "--", "N/A", "n/a"):
                        continue
                    key, disp_ev = _canonical_macro_name(ev_name)
                    if key in seen_ev:
                        continue
                    seen_ev.add(key)
                    cons = html.unescape(str(row.get("consensus") or "")).replace("\xa0", "").strip()
                    prev = html.unescape(str(row.get("previous") or "")).replace("\xa0", "").strip()
                    day_econ.append({
                        "date": dt_str,
                        "event": disp_ev,
                        "consensus": cons,
                        "previous": prev,
                    })
        except Exception as exc:
            print(f"[WARN] Nasdaq 宏观日程抓取失败 ({dt_str}): {redact_secrets(str(exc))}", file=sys.stderr)
        return day_econ

    all_earnings: list[dict] = []
    all_macro: list[dict] = []
    today_actuals: list[dict] = []
    tasks = [("actuals", session_str)] + [("earnings", d) for d in target_dates] + [("econ", d) for d in target_dates]

    def _run_event_task(task: tuple[str, str]) -> list[dict]:
        kind, dt_str = task
        if kind == "actuals":
            return _fetch_today_actuals(dt_str)
        if kind == "earnings":
            return _fetch_day_earnings(dt_str)
        return _fetch_day_econ(dt_str)

    try:
        task_results = parallel_map(_run_event_task, tasks, max_workers=8, total_timeout=20, default=[])
        for (kind, _dt_str), res in zip(tasks, task_results):
            if not res:
                continue
            if kind == "actuals":
                today_actuals = res
            elif kind == "earnings":
                all_earnings.extend(res)
            else:
                all_macro.extend(res)
    except Exception as e:
        print(f"[WARN] Financial Events 抓取失败: {redact_secrets(str(e))}", file=sys.stderr)

    _time_rank = {"盘前": 0, "": 1, "盘后": 2}
    seen_e: set[tuple[str, str]] = set()
    uniq_earnings = []
    for item in sorted(
        all_earnings,
        key=lambda x: (x["date"], _time_rank.get(x["time"], 1), not x["is_custom"], -x["market_cap"]),
    ):
        k = (item["date"], item["symbol"])
        if k not in seen_e:
            seen_e.add(k)
            uniq_earnings.append(item)

    all_macro.sort(key=lambda x: x["date"])
    return {
        "window": f"{target_dates[0]} ~ {target_dates[-1]}" if target_dates else "",
        "holiday_alerts": holiday_alerts,
        "today_actuals": today_actuals[:6],
        "earnings": uniq_earnings[:8],
        "macro": all_macro[:6],
    }


def _exa_macro_surprise_check(
    session_str: str,
    quotes: dict,
    fin_events: dict,
    news_lines: list[str],
    *,
    exa_search_fn: Callable[..., list[dict]] | None = None,
) -> list[str]:
    """当收盘日出现高波动且当日宏观实际值未覆盖核心通胀/拍卖时，用 Exa /search 补查。"""
    spx = quotes.get(".SPX") or {}
    vix = quotes.get(".VIX") or {}
    hi, lo = _num(spx.get("high")), _num(spx.get("low"))
    prev_c = _num(spx.get("previous_day_closing")) or lo
    amp = ((hi - lo) / prev_c * 100.0) if (hi and lo and prev_c and prev_c > 0) else 0.0
    vix_pct = abs(_pct(vix) or 0.0)
    if amp < 1.5 and vix_pct < 5.0:
        return []
    actual_blob = " ".join(a.get("event", "") for a in (fin_events.get("today_actuals") or []))
    substantive_news = [ln for ln in news_lines if "federalreserve.gov" not in ln and len(ln) >= 600]
    check_blob = actual_blob + "\n" + "\n".join(substantive_news)
    if re.search(r"\b(?:Core\s+PCE|CPI(?!-W)|Nonfarm\s+Payrolls|FOMC\s+decision|Treasury\s+auction)\b|核心\s*PCE", check_blob, re.I):
        return []
    search_fn = exa_search_fn or exa_search_fallback
    hits = search_fn(
        f"US economic data Core PCE CPI GDP Treasury auction Fed reaction {session_str}",
        num_results=2,
        max_chars=700,
        category="news",
        start_published_date=session_str,
        exclude_domains=["analystmarkets.com", "newser.ai", "newser.com"],
    )
    out = []
    for h in hits:
        if h.get("text") and len(h["text"].strip()) >= 120:
            out.append(f"· [Exa当日宏观冲击补查] {h['title']}：{h['text'][:450]} ({h['url']})")
    return out


def fetch_us_news_live(
    *,
    custom_wl_syms: list[str] | None = None,
    today_ledger_urls: set | None = None,
    sent_urls_path: Path | None = None,
    fetch_rss_fn: Callable[..., list] | None = None,
    build_news_fn: Callable[..., tuple] | None = None,
) -> list[str]:
    """Fetch live US/global financial RSS news read-only (zero disk writes, zero LLM quota)."""
    rss_fn = fetch_rss_fn or fetch_rss
    news_fn = build_news_fn or build_news_context
    rss_lists = parallel_map(
        lambda src_item: rss_fn(src_item[0], src_item[1]),
        RSS_SOURCES,
        max_workers=6,
        total_timeout=25,
        default=[],
    )
    entries = []
    for (url, _limit), es in zip(RSS_SOURCES, rss_lists):
        domain = _rss_source_label(url)
        for e in (es or []):
            e["__src"] = domain
        entries.extend(es or [])

    lines, _kept, _drops = news_fn(
        entries,
        custom_wl_syms=custom_wl_syms,
        today_ledger_urls=today_ledger_urls,
        session_str="",
        sent_urls_path=sent_urls_path,
        exa_enrich_enabled_fn=lambda: False,
    )
    return lines
