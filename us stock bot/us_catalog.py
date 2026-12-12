"""Static catalogs, regex filters, quote formatters, and pure helpers for US market & crypto reports."""

from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

_BOT_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _BOT_DIR.parent / "shared"
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from bot_utils import DEFAULT_BROWSER_UA  # noqa: E402

_UA = DEFAULT_BROWSER_UA

CNBC_QUOTE_URL = (
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
    "?symbols={syms}&requestMethod=itv&noform=1&partnerId=2&fund=1"
    "&exthrs=1&output=json"
)

INDICES = [(".SPX", "标普500"), (".IXIC", "纳斯达克"), (".DJI", "道琼斯"), (".RUT", "罗素2000")]
MACRO = [
    ("US2Y", "2年期美债"), ("US10Y", "10年期美债"), ("US10YTIP", "10年期TIPS实际利率"),
    (".MOVE", "债市波动MOVE"), (".VIX", "VIX"), (".VIX3M", "VIX3M"),
    (".DXY", "美元指数"), ("JPY=", "美元/日元(24h实时)"),
    ("XAU=", "伦敦金(24h实时)"), ("@LCO.1", "布伦特原油(24h实时)"),
]
RISK_GAUGES = [("SOXX", "半导体ETF(SOXX)"), ("HYG", "高收益债(HYG)"), ("IEI", "中期美债(IEI)")]
SECTORS = [
    ("XLK", "科技"), ("XLC", "通信服务"), ("XLY", "可选消费"),
    ("XLP", "必需消费"), ("XLE", "能源"), ("XLF", "金融"),
    ("XLV", "医疗"), ("XLI", "工业"), ("XLB", "原材料"),
    ("XLRE", "房地产"), ("XLU", "公用事业"),
]

SECTOR_STOCKS = {
    "XLK":  [("NVDA", "英伟达"), ("AAPL", "苹果"), ("MSFT", "微软"), ("AVGO", "博通"),
             ("AMD", "AMD"), ("ORCL", "甲骨文"), ("CRM", "Salesforce"), ("MU", "美光"),
             ("QCOM", "高通"), ("PLTR", "Palantir"), ("ADBE", "Adobe"), ("INTC", "英特尔")],
    "XLC":  [("META", "Meta"), ("GOOGL", "Alphabet"), ("NFLX", "奈飞"),
             ("TMUS", "T-Mobile"), ("DIS", "迪士尼"), ("VZ", "Verizon"),
             ("CMCSA", "康卡斯特"), ("T", "AT&T")],
    "XLY":  [("AMZN", "亚马逊"), ("TSLA", "特斯拉"), ("HD", "家得宝"),
             ("MCD", "麦当劳"), ("NKE", "耐克"), ("BKNG", "Booking"),
             ("LOW", "劳氏"), ("TJX", "TJX"), ("SBUX", "星巴克")],
    "XLP":  [("WMT", "沃尔玛"), ("COST", "好市多"), ("PG", "宝洁"),
             ("KO", "可口可乐"), ("PEP", "百事"), ("PM", "菲利普莫里斯"),
             ("MDLZ", "亿滋"), ("CL", "高露洁")],
    "XLE":  [("XOM", "埃克森美孚"), ("CVX", "雪佛龙"), ("COP", "康菲石油"),
             ("SLB", "斯伦贝谢"), ("EOG", "EOG能源"), ("OXY", "西方石油"),
             ("MPC", "马拉松原油"), ("PSX", "菲利普斯66")],
    "XLF":  [("BRK.B", "伯克希尔"), ("JPM", "摩根大通"), ("V", "Visa"),
             ("MA", "万事达"), ("GS", "高盛"), ("COIN", "Coinbase"),
             ("BAC", "美国银行"), ("MS", "摩根士丹利")],
    "XLV":  [("LLY", "礼来"), ("UNH", "联合健康"), ("JNJ", "强生"),
             ("ABBV", "艾伯维"), ("MRK", "默沙东"), ("ISRG", "直觉外科"),
             ("TMO", "赛默飞"), ("AMGN", "安进")],
    "XLI":  [("GE", "GE航空"), ("CAT", "卡特彼勒"), ("RTX", "雷神技术"),
             ("UNP", "联合太平洋"), ("HON", "霍尼韦尔"), ("ETN", "伊顿"),
             ("DE", "迪尔"), ("LMT", "洛克希德马丁")],
    "XLB":  [("LIN", "林德气体"), ("NEM", "纽蒙特矿业"), ("FCX", "自由港麦克莫兰"),
             ("SHW", "宣伟"), ("APD", "空气化工"), ("NUE", "纽柯钢铁"),
             ("ECL", "艺康"), ("DD", "杜邦")],
    "XLRE": [("PLD", "安博"), ("AMT", "美国电塔"), ("EQIX", "Equinix"),
             ("WELL", "Welltower"), ("SPG", "西蒙地产"), ("O", "Realty Income"),
             ("PSA", "Public Storage"), ("DLR", "Digital Realty")],
    "XLU":  [("NEE", "NextEra"), ("CEG", "Constellation核电"), ("VST", "Vistra电力"),
             ("SO", "南方电力"), ("DUK", "杜克能源"), ("AEP", "美国电力"),
             ("SRE", "Sempra"), ("D", "Dominion")],
}

CORE_BREADTH_30 = [
    "NVDA", "AAPL", "MSFT", "AVGO",
    "META", "GOOGL", "NFLX",
    "AMZN", "TSLA", "HD",
    "WMT", "COST", "PG",
    "BRK.B", "JPM", "V",
    "LLY", "UNH", "JNJ",
    "GE", "CAT", "UNP",
    "XOM", "CVX",
    "LIN", "FCX",
    "PLD", "AMT",
    "NEE", "CEG",
]

WATCHLIST = [
    "NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "AVGO",
    "AMD", "NFLX", "ORCL", "CRM", "ADBE", "INTC", "MU", "QCOM",
    "PLTR", "SMCI", "ARM", "TSM", "JPM", "BRK.B", "LLY", "UNH",
    "XOM", "WMT", "COIN", "MSTR",
]

RSS_SOURCES = [
    ("https://www.cnbc.com/id/100003114/device/rss/rss.html",        10),
    ("https://www.cnbc.com/id/20910258/device/rss/rss.html",          8),
    ("https://www.cnbc.com/id/15839135/device/rss/rss.html",          8),
    ("https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",   6),
    ("https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness", 6),
    ("https://www.federalreserve.gov/feeds/press_all.xml",            5),
]

_NOISE_NEWS_TITLE_RE = re.compile(
    r"(?:\b3\s+key\s+takeaways\s+for\s+long-term\s+investors\b|"
    r"\binside\s+india\s+newsletter\b|"
    r"\bk-beauty\s+stocks\b|"
    r"\bshould\s+you\s+(?:buy|avoid)\b|\bhere.?s\s+why\s+i.?m\s+buying\b|\bbetter\s+buy\s*:|"
    r"\bi\s+think\s+it.?s\s+a\s+buy\b|\bhas\s+turned\s+\$|\bweek\s+in\s+review\b|"
    r"^(?:opinion|commentary|cramer|liesman)\s*:|"
    r"\bjim\s+cramer.?s\b|\bcramer.?s\s+lightning\s+round\b|"
    r"\b(?:kospi|nikkei|hang\s+seng|asx\s+200|ftse\s+100)\s+(?:leads|climbs|drops|falls|rises)\b.*\basia(?:-pacific)?\s+markets\b|"
    r"\blifts\s+asia\s+markets\b|\beuropean\s+markets\s+(?:open|close|head)\b)",
    re.IGNORECASE,
)

_SKIP_EXA_TITLE_RE = re.compile(
    r"(tipped\s+to\s+open|lower\s+open\s+predicted|should\s+you\s+(?:buy|avoid)|"
    r"here.?s\s+why\s+i.?m\s+buying|i\s+think\s+it.?s\s+a\s+buy|has\s+turned\s+\$|"
    r"market\s+sharply\s+lower|market\s+may|stock\s+market\s+tipped|"
    r"stock\s+market\s+news|stocks\s+(?:finish|close|pare|slide|rally|rebound|slip|rise|fall)|"
    r"wall\s+street\s+can.?t|live\s*coverage|week\s+in\s+review)",
    re.IGNORECASE,
)

_US_BRAND_ALIASES = {
    "NVDA": ("nvidia",), "AAPL": ("apple",), "MSFT": ("microsoft",), "AVGO": ("broadcom",),
    "AMD": ("advanced micro devices",), "ORCL": ("oracle",), "CRM": ("salesforce",),
    "MU": ("micron",), "QCOM": ("qualcomm",), "PLTR": ("palantir",), "ADBE": ("adobe",),
    "INTC": ("intel",), "SMCI": ("super micro", "supermicro"), "ARM": ("arm holdings",),
    "TSM": ("tsmc", "taiwan semiconductor"), "META": ("meta platforms", "facebook"),
    "GOOGL": ("alphabet", "google"), "NFLX": ("netflix",), "TMUS": ("t-mobile",),
    "DIS": ("disney",), "VZ": ("verizon",), "AMZN": ("amazon",), "TSLA": ("tesla",),
    "HD": ("home depot",), "MCD": ("mcdonald",), "NKE": ("nike",), "BKNG": ("booking",),
    "WMT": ("walmart",), "COST": ("costco",), "PG": ("procter",), "KO": ("coca-cola",),
    "PEP": ("pepsico",), "PM": ("philip morris",), "XOM": ("exxon",), "CVX": ("chevron",),
    "COP": ("conocophillips",), "SLB": ("schlumberger",), "EOG": ("eog resources",),
    "OXY": ("occidental",), "BRK.B": ("berkshire",), "JPM": ("jpmorgan", "jp morgan"),
    "V": ("visa",), "MA": ("mastercard",), "GS": ("goldman sachs",), "COIN": ("coinbase",),
    "MSTR": ("microstrategy", "strategy inc"), "LLY": ("eli lilly", "lilly"),
    "UNH": ("unitedhealth",), "JNJ": ("johnson & johnson",), "ABBV": ("abbvie",),
    "MRK": ("merck",), "ISRG": ("intuitive surgical",), "GE": ("ge aerospace",),
    "CAT": ("caterpillar",), "RTX": ("raytheon", "rtx corp"), "UNP": ("union pacific",),
    "HON": ("honeywell",), "ETN": ("eaton",), "LIN": ("linde",), "NEM": ("newmont",),
    "FCX": ("freeport",), "SHW": ("sherwin-williams",), "APD": ("air products",),
    "NUE": ("nucor",), "PLD": ("prologis",), "AMT": ("american tower",),
    "EQIX": ("equinix",), "WELL": ("welltower",), "SPG": ("simon property",),
    "O": ("realty income",), "NEE": ("nextera",), "CEG": ("constellation energy",),
    "VST": ("vistra",), "SO": ("southern company",), "DUK": ("duke energy",),
    "AEP": ("american electric",),
    "GEV": ("ge vernova",), "VRT": ("vertiv",), "ANET": ("arista networks", "arista"),
    "CRWV": ("coreweave",), "NBIS": ("nebius",), "ANT": ("anthropic",),
    "MRVL": ("marvell",), "ASML": ("asml",), "NOW": ("servicenow",),
    "CRWD": ("crowdstrike",),
    "T": ("at&t", "att"), "MS": ("morgan stanley",), "DE": ("deere", "john deere"),
    "CL": ("colgate", "colgate-palmolive"), "DD": ("dupont",), "D": ("dominion energy", "dominion"),
}

_US_MA_MAP = {
    ".SPX": ("us.INX", "标普500"),
    ".IXIC": ("us.IXIC", "纳斯达克"),
    ".RUT": ("usIWM.AM", "罗素2000(IWM)"),
}

_NYSE_HALF_DAYS = {
    "2026-11-27": "黑色星期五（美东 13:00 提前收盘）",
    "2026-12-24": "平安夜（美东 13:00 提前收盘）",
    "2027-11-26": "黑色星期五（美东 13:00 提前收盘）",
}

_MACRO_EVENT_RE = re.compile(
    r"\b(?:FOMC|Federal Funds|Fed Interest Rate|Fed Chair|"
    r"CPI|Consumer Price Index|Core CPI|"
    r"PCE|Personal Consumption Expenditures|Core PCE|"
    r"Nonfarm Payrolls|Non-Farm Payrolls|Unemployment Rate|"
    r"GDP|Gross Domestic Product|"
    r"ISM Manufacturing|ISM Services|ISM Non-Manufacturing|"
    r"Retail Sales|PPI|Producer Price Index|CB Consumer Confidence|"
    r"(?:10|20|30)-Year\s+(?:Note|Bond)\s+Auction)\b",
    re.IGNORECASE,
)
_MACRO_NOISE_RE = re.compile(r"\b(?:Redbook|Chain Store|MBA|EIA|API|Bill Auction|Baker Hughes)\b", re.IGNORECASE)


def _rss_source_label(url: str) -> str:
    """Disambiguate multi-feed domains (CNBC/WSJ) so source_stats, zero-streak, and Exa routing track each feed."""
    if "www.cnbc.com/id/" in url:
        m = re.search(r"/id/(\d+)/", url)
        if m:
            return f"www.cnbc.com/{m.group(1)}"
    if "feeds.content.dowjones.io/" in url:
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if slug:
            return f"feeds.content.dowjones.io/{slug}"
    return url.split("/")[2]


def _num(s):
    """CNBC 返回的价格带千分位逗号与百分号，统一转成 float；失败返回 None。"""
    if s is None:
        return None
    try:
        value = float(str(s).replace(",", "").replace("%", "").strip())
        return value if math.isfinite(value) else None
    except ValueError:
        return None


def _pct(quote: dict) -> float | None:
    change = quote.get("change_pct")
    return 0.0 if str(change).strip().upper() == "UNCH" else _num(change)


def fmt_quote(q: dict) -> str:
    """格式化为「7,489.72 (+0.70%)」；2Y/10Y/TIPS 美债优先按 bp 格式化。"""
    if not q:
        return "未知"
    last = q.get("last", "?")
    pct = q.get("change_pct", "")
    if q.get("symbol") in ("US10Y", "US2Y", "US10YTIP"):
        if str(pct).endswith("bp"):
            return f"{last} ({pct})"
        chg = _num(q.get("change"))
        if chg is not None:
            return f"{last} ({chg * 100:+.1f}bp)"
    if pct:
        return f"{last} ({pct})"
    return f"{last}"


def session_date(quotes: dict) -> str:
    """取美国现金市场的交易日；指数时间缺失时用同场收盘的 ETF。"""
    cash_symbols = [symbol for symbol, _ in INDICES + SECTORS + RISK_GAUGES] + ["RSP"]
    for symbol in cash_symbols:
        stamp = (quotes.get(symbol) or {}).get("last_time")
        if not isinstance(stamp, str):
            continue
        try:
            day = datetime.strptime(re.split(r"[T ]", stamp.strip(), maxsplit=1)[0], "%Y-%m-%d")
        except ValueError:
            continue
        if day.weekday() < 5:
            return day.date().isoformat()
    return ""


def _resolve_session_vix(quotes: dict, session_str: str) -> tuple[float | None, str]:
    """防 CBOE VIX 在节假日或盘后全球交易时段跨日串期。"""
    vq = quotes.get(".VIX") or {}
    if not vq:
        return None, "未知"
    v_date = str(vq.get("last_time") or "")[:10]
    if session_str and v_date and v_date > session_str:
        prev_c = _num(vq.get("previous_day_closing"))
        live_l = vq.get("last", "?")
        if prev_c is not None and prev_c > 0:
            return prev_c, f"{prev_c:.2f} (收盘口径; 盘后实时 {live_l})"
        return None, f"{live_l} (跨日实时/{v_date})"
    return _num(vq.get("last")), fmt_quote(vq)


def _fmt_intraday_structure(q: dict | None, rvol: float | None = None) -> str:
    """计算并格式化指数日内结构：振幅%、收盘位置 CLV、RVOL 与距 52 周高点回撤%。"""
    if not q:
        return ""
    last = _num(q.get("last"))
    hi = _num(q.get("high"))
    lo = _num(q.get("low"))
    prev_c = _num(q.get("previous_day_closing"))
    yrhi = _num(q.get("yrhiprice"))
    parts = []
    if last is not None and hi is not None and lo is not None and hi > lo and lo > 0:
        denom = prev_c if (prev_c is not None and prev_c > 0) else lo
        amp = (hi - lo) / denom * 100.0
        clv = max(0.0, min(1.0, (last - lo) / (hi - lo)))
        parts.append(f"日内低{lo:,.1f}/高{hi:,.1f}")
        parts.append(f"振幅 {amp:.2f}%")
        parts.append(f"CLV={clv:.2f}")
    if rvol is not None and rvol > 0:
        parts.append(f"RVOL={rvol:.2f}x")
    if last is not None and yrhi is not None and yrhi > 0:
        dd52 = (last - yrhi) / yrhi * 100.0
        parts.append(f"距52W高 {dd52:+.2f}%")
    return " · ".join(parts)


def _match_watchlist_hits(title: str, text: str, wl_syms: list[str] | None) -> list[str]:
    """检测新闻标题或正文是否命中个人自选股池。"""
    if not wl_syms:
        return []
    blob = f"{title}\n{text[:1000]}"
    low = blob.lower()
    hits = []
    for sym in wl_syms:
        s = sym.upper()
        matched = False
        if len(s) >= 3 and re.search(rf"\b{re.escape(s)}\b", blob):
            matched = True
        else:
            for alias in _US_BRAND_ALIASES.get(s, ()):
                if alias in low:
                    matched = True
                    break
        if matched:
            hits.append(s)
    return hits


def _format_oi_chg_str(oi_usd_chg: float | None, spot_chg: float | None) -> str:
    if oi_usd_chg is None:
        return "未知"
    if spot_chg is not None and (1.0 + spot_chg / 100.0) > 0:
        oi_coin_chg = ((1.0 + oi_usd_chg / 100.0) / (1.0 + spot_chg / 100.0) - 1.0) * 100.0
        return f"币本位{oi_coin_chg:+.2f}% (USD {oi_usd_chg:+.2f}%)"
    return f"USD {oi_usd_chg:+.2f}%"


def _apply_spot_to_perp_oi(perp: dict, spot_map: dict[str, float | None]) -> None:
    for ccy, pm in (perp or {}).items():
        if not isinstance(pm, dict):
            continue
        oi_str = str(pm.get("oi_24h_chg") or "")
        m = re.match(r"^USD\s+([+-]?\d+(?:\.\d+)?)%$", oi_str)
        if not m:
            continue
        spot_chg = spot_map.get(ccy)
        if spot_chg is not None:
            pm["oi_24h_chg"] = _format_oi_chg_str(float(m.group(1)), spot_chg)


def _select_uncovered_us_movers(
    quotes: dict,
    news_lines: list,
    max_total: int = 10,
    custom_wl: dict | None = None,
) -> list:
    """挑出 RSS 新闻未覆盖、但在领涨/领跌板块 Top 3、全市场权重或个人自选股中波动显著的美股标的。"""
    news_blob = "\n".join(news_lines)
    news_low = news_blob.lower()

    def _is_covered(sym: str) -> bool:
        if len(sym) >= 3 and re.search(rf"\b{re.escape(sym)}\b", news_blob):
            return True
        for alias in _US_BRAND_ALIASES.get(sym, ()):
            if alias in news_low:
                return True
        return False

    sec_rows = []
    for sym, name in SECTORS:
        qq = quotes.get(sym)
        if qq and _pct(qq) is not None:
            sec_rows.append((name, sym, _pct(qq)))
    sec_rows.sort(key=lambda r: -r[2])
    focus_secs = [(n, s, True) for n, s, _ in sec_rows[:3]] + [(n, s, False) for n, s, _ in sec_rows[-3:]]

    sym_cn = {m_sym: m_cn for members in SECTOR_STOCKS.values() for m_sym, m_cn in members}
    if custom_wl:
        for g in custom_wl.get("groups") or []:
            for t in g.get("tickers") or []:
                sym_cn.setdefault(t["symbol"], t.get("name") or t["symbol"])

    candidates = {}

    def _consider(sym: str, sector_label: str, priority: bool = False):
        qq = quotes.get(sym)
        pct = _pct(qq) if qq else None
        if pct is None or _is_covered(sym):
            return
        if sym not in candidates:
            candidates[sym] = {
                "symbol": sym,
                "name": sym_cn.get(sym) or qq.get("shortName") or sym,
                "pct": pct,
                "pct_change": qq.get("change_pct", f"{pct:+.2f}%"),
                "sector": sector_label,
                "priority": priority,
            }
        elif priority:
            candidates[sym]["priority"] = True

    for sec_name, sec_sym, is_gainer in focus_secs:
        members = []
        for m_sym, _ in SECTOR_STOCKS.get(sec_sym, []):
            mq = quotes.get(m_sym)
            p = _pct(mq) if mq else None
            if p is not None and ((not is_gainer and p < 0) or (is_gainer and p > 0)):
                members.append((m_sym, p))
        members.sort(key=lambda x: x[1], reverse=is_gainer)
        for m_idx, (m_sym, m_pct) in enumerate(members[:3]):
            _consider(m_sym, f"{sec_name}({sec_sym})", priority=(m_idx == 0 and abs(m_pct) >= 2.0))

    mv = []
    for sym in WATCHLIST:
        qq = quotes.get(sym)
        p = _pct(qq) if qq else None
        if p is not None:
            mv.append((sym, p))
    mv.sort(key=lambda x: -x[1])
    for sym, p in mv[:5] + mv[-5:]:
        _consider(sym, "全市场焦点权重", priority=(abs(p) >= 4.0))

    if custom_wl:
        wl_name = custom_wl.get("name") or "自选股"
        for g in custom_wl.get("groups") or []:
            g_lbl = f"{wl_name}-{g.get('name', '')}"
            for t in g.get("tickers") or []:
                sym = t["symbol"]
                qq = quotes.get(sym)
                p = _pct(qq) if qq else None
                if p is not None and abs(p) >= 2.5:
                    _consider(sym, g_lbl, priority=True)

    all_rows = [r for r in candidates.values() if abs(r["pct"]) >= 1.5]
    if not all_rows:
        all_rows = sorted(candidates.values(), key=lambda r: -abs(r["pct"]))[:3]

    gainers = sorted([r for r in all_rows if r["pct"] > 0], key=lambda r: (not r["priority"], -r["pct"]))
    losers = sorted([r for r in all_rows if r["pct"] < 0], key=lambda r: (not r["priority"], r["pct"]))

    g_cap = max(2, max_total // 2) if max_total >= 8 else min(2, max_total)
    l_cap = max(0, max_total - g_cap)
    picked = gainers[:g_cap] + losers[:l_cap]
    if len(picked) < max_total:
        used = {r["symbol"] for r in picked}
        rest = sorted([r for r in all_rows if r["symbol"] not in used], key=lambda r: (not r["priority"], -abs(r["pct"])))
        picked.extend(rest[: max_total - len(picked)])

    return [
        {
            "symbol": r["symbol"],
            "name": r["name"],
            "pct_change": r["pct_change"],
            "sector": r["sector"],
            "kind": "stock",
        }
        for r in picked[:max_total]
    ]


def _select_sharp_us_sectors(
    quotes: dict,
    *,
    threshold: float = 2.0,
    max_sectors: int = 2,
) -> list[dict]:
    """挑出单日大幅异动（|涨跌幅| >= threshold）的领涨/领跌美股板块 ETF，用于板块级宏观/地缘催化核查。"""
    sec_rows = []
    for sym, name in SECTORS:
        qq = quotes.get(sym)
        p = _pct(qq) if qq else None
        if qq and p is not None:
            sec_rows.append((name, sym, qq.get("change_pct", f"{p:+.2f}%"), p))
    if not sec_rows:
        return []
    sec_rows.sort(key=lambda r: -r[3])
    edge_secs = sec_rows[:3] + sec_rows[-3:]
    seen: set[str] = set()
    sharp = []
    for name, sym, pct_s, p in sorted(edge_secs, key=lambda r: -abs(r[3])):
        if sym in seen or abs(p) < threshold:
            continue
        seen.add(sym)
        is_gainer = p > 0
        members = []
        for m_sym, _ in SECTOR_STOCKS.get(sym, []):
            mq = quotes.get(m_sym)
            mp = _pct(mq) if mq else None
            if mp is not None and ((is_gainer and mp > 0) or (not is_gainer and mp < 0)):
                members.append((m_sym, mq.get("change_pct", f"{mp:+.2f}%"), mp))
        members.sort(key=lambda x: x[2], reverse=is_gainer)
        top_desc = " / ".join(f"{ms} {mp_s}" for ms, mp_s, _ in members[:3])
        disp_name = f"{name}板块({sym} / {top_desc})" if top_desc else f"{name}板块({sym})"
        sharp.append({
            "symbol": sym,
            "name": disp_name,
            "pct_change": pct_s,
            "sector": f"{name}({sym})",
            "kind": "sector",
        })
        if len(sharp) >= max_sectors:
            break
    return sharp


def load_custom_watchlist(path: Path | None = None) -> dict | None:
    """加载个人分层自选股配置（watchlist.json）。文件不存在时静默返回 None。"""
    if not path or not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        groups = []
        all_symbols: list[str] = []
        seen: set[str] = set()
        for g in raw.get("groups") or []:
            g_name = str(g.get("name") or "").strip()
            g_emoji = str(g.get("emoji") or "•").strip()
            tickers = []
            for t in g.get("tickers") or []:
                if isinstance(t, str):
                    sym, nm = t.strip().upper(), t.strip().upper()
                elif isinstance(t, dict):
                    sym = str(t.get("symbol") or "").strip().upper()
                    nm = str(t.get("name") or sym).strip()
                else:
                    continue
                if not sym:
                    continue
                tickers.append({"symbol": sym, "name": nm})
                if sym not in seen:
                    seen.add(sym)
                    all_symbols.append(sym)
            if g_name and tickers:
                groups.append({
                    "name": g_name,
                    "emoji": g_emoji,
                    "description": str(g.get("description") or "").strip(),
                    "tickers": tickers,
                })
        if not groups:
            return None
        return {
            "name": str(raw.get("name") or "自选股").strip(),
            "emoji": str(raw.get("emoji") or "⭐").strip(),
            "methodology": str(raw.get("methodology") or "").strip(),
            "groups": groups,
            "all_symbols": all_symbols,
        }
    except Exception as e:
        print(f"[WARN] 加载自选股配置 {path} 失败: {e}", file=sys.stderr)
        return None
