"""Static catalogs, regex filters, calendar utilities, and pure helpers for A-share reports."""

from __future__ import annotations

import calendar
import re
import sys
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_BOT_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _BOT_DIR.parent / "shared"
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from bot_utils import DEFAULT_BROWSER_UA  # noqa: E402
from market_holidays import CN_HOLIDAYS as _CN_HOLIDAYS  # noqa: E402

_UA = DEFAULT_BROWSER_UA

# 1. A股核心宽基与风格指数（含大小盘与红利杠铃锚）
CN_INDICES = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
    ("sh000300", "沪深300"),
    ("sh000905", "中证500"),
    ("sh000852", "中证1000"),
    ("sz399303", "国证2000"),
    ("bj899050", "北证50"),
    ("sh000922", "中证红利"),
]

# 仅对 5 大主指数 + 中证1000 做 255 日量化技术诊断（控制并发与信息密度）
MA_TARGET_INDICES = ("sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000852")

CN_BOND_ETFS = [
    ("sh511260", "10年国债ETF"),
    ("sh511090", "30年国债ETF"),
]
CN_CSI300_ETFS = [
    ("sh510300", "沪深300ETF华泰柏瑞"),
    ("sh510310", "沪深300ETF易方达"),
    ("sh510330", "沪深300ETF华夏"),
    ("sz159919", "沪深300ETF嘉实"),
]
CN_BROAD_ETFS = [
    ("sh510300", "沪深300ETF"),
    ("sh510050", "上证50ETF"),
    ("sh512100", "中证1000ETF"),
    ("sh588000", "科创50ETF"),
]
CN_ETF_INDEX_PAIRS = [
    ("sh510300", "sh000300", "沪深300ETF"),
    ("sh512100", "sh000852", "中证1000ETF"),
    ("sh588000", "sh000688", "科创50ETF"),
]

# 2. A股 16 大高纯度机构主线板块池（96 只核心龙头样本）
CN_SECTOR_POOL: dict[str, list[tuple[str, str]]] = {
    "海外AI算力与光模块": [
        ("sz300308", "中际旭创"), ("sz300502", "新易盛"), ("sh601138", "工业富联"),
        ("sz300394", "天孚通信"), ("sz002463", "沪电股份"), ("sz300476", "胜宏科技"),
    ],
    "国产算力与半导体芯片": [
        ("sh688256", "寒武纪"), ("sh688041", "海光信息"), ("sh688981", "中芯国际"),
        ("sz002371", "北方华创"), ("sh688012", "中微公司"), ("sh603986", "兆易创新"),
    ],
    "AI应用与计算机软件": [
        ("sh688111", "金山办公"), ("sz002230", "科大讯飞"), ("sz300442", "润泽科技"),
        ("sz000063", "中兴通讯"), ("sh600845", "宝信软件"), ("sz000977", "浪潮信息"),
    ],
    "人形机器人与智驾硬件": [
        ("sh601689", "拓普集团"), ("sz002050", "三花智控"), ("sz300124", "汇川技术"),
        ("sh688017", "绿的谐波"), ("sz002472", "双环传动"), ("sh603728", "鸣志电器"),
    ],
    "消费电子与果链": [
        ("sz002475", "立讯精密"), ("sz002241", "歌尔股份"), ("sz300433", "蓝思科技"),
        ("sz002938", "鹏鼎控股"), ("sh688036", "传音控股"), ("sz002600", "领益智造"),
    ],
    "纯银行与四大行权重": [
        ("sh601398", "工商银行"), ("sh601288", "农业银行"), ("sh601939", "建设银行"),
        ("sh600036", "招商银行"), ("sh601166", "兴业银行"), ("sh601988", "中国银行"),
    ],
    "券商与金融IT": [
        ("sz300059", "东方财富"), ("sh600030", "中信证券"), ("sh601688", "华泰证券"),
        ("sz300033", "同花顺"), ("sz300803", "指南针"), ("sh601318", "中国平安"),
    ],
    "煤炭电力与高股息红利": [
        ("sh601088", "中国神华"), ("sh601225", "陕西煤业"), ("sh600900", "长江电力"),
        ("sh601898", "中煤能源"), ("sh600025", "华能水电"), ("sh600941", "中国移动"),
    ],
    "油气化工与航运顺周期": [
        ("sh600938", "中国海油"), ("sh601857", "中国石油"), ("sh600309", "万华化学"),
        ("sh601919", "中远海控"), ("sz002493", "荣盛石化"), ("sh600989", "宝丰能源"),
    ],
    "有色金属与贵金属": [
        ("sh601899", "紫金矿业"), ("sh603993", "洛阳钼业"), ("sh600547", "山东黄金"),
        ("sz000807", "云铝股份"), ("sh601600", "中国铝业"), ("sh600489", "中金黄金"),
    ],
    "国防军工与低空商业航天": [
        ("sh600760", "中航沈飞"), ("sh600893", "航发动力"), ("sz000768", "中航西飞"),
        ("sh600118", "中国卫星"), ("sz002085", "万丰奥威"), ("sh688122", "西部超导"),
    ],
    "光伏储能与锂电新能源": [
        ("sz300750", "宁德时代"), ("sz300274", "阳光电源"), ("sh601012", "隆基绿能"),
        ("sh600438", "通威股份"), ("sz002460", "赣锋锂业"), ("sz300014", "亿纬锂能"),
    ],
    "汽车整车与智能出行": [
        ("sz002594", "比亚迪"), ("sh601127", "赛力斯"), ("sz000625", "长安汽车"),
        ("sh601633", "长城汽车"), ("sh600066", "宇通客车"), ("sh600660", "福耀玻璃"),
    ],
    "出海家电与工程机械": [
        ("sz000333", "美的集团"), ("sh600690", "海尔智家"), ("sz000651", "格力电器"),
        ("sh600031", "三一重工"), ("sz000425", "徐工机械"), ("sz000338", "潍柴动力"),
    ],
    "食品饮料与白酒消费": [
        ("sh600519", "贵州茅台"), ("sz000858", "五粮液"), ("sz000568", "泸州老窖"),
        ("sh600809", "山西汾酒"), ("sh600887", "伊利股份"), ("sh603288", "海天味业"),
    ],
    "创新药与医疗器械": [
        ("sh600276", "恒瑞医药"), ("sh688235", "百济神州"), ("sz300760", "迈瑞医疗"),
        ("sh603259", "药明康德"), ("sh688271", "联影医疗"), ("sz300015", "爱尔眼科"),
    ],
}

# 3. 海外市场与 A 股产业链先行映射报价
US_MAPPING = [
    ("us.INX", "标普500"),
    ("us.IXIC", "纳斯达克"),
    ("us.DJI", "道琼斯"),
    ("usKWEB", "中概互联ETF(KWEB)"),
    ("usFXI", "中国大盘ETF(FXI)"),
    ("usSOXX", "费城半导体ETF(SOXX)"),
    ("usNVDA", "英伟达(AI算力映射)"),
    ("usAVGO", "博通(AI网络/ASIC映射)"),
    ("usCOHR", "Coherent(光模块映射)"),
    ("usMU", "美光(存储映射)"),
    ("usAAPL", "苹果(果链/消费电子映射)"),
    ("usTSLA", "特斯拉(机器人/智驾映射)"),
]

_PSEUDO_INDUSTRY_BLACKLIST = {
    "次新股", "开发区", "纺织机械", "陶瓷行业", "玻璃行业", "综合行业",
    "自行车", "家具行业", "仪器仪表", "塑料制品", "物资外贸", "印刷包装",
}

_CN_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_SINA_NOISE_RE = re.compile(
    r"(?:互动平台|投资者关系|答复称|股票交易异常波动|股票交易严重异常波动|"
    r"解除质押|补充质押|股东户数|召开.*股东大会|大宗交易成交|龙虎榜营业部|"
    r"广州车展|速成车|带病体保险|公关报告|体验中心|新车上市|上市发布)"
)
_SINA_TIER0_POLICY_RE = re.compile(
    r"(?:政治局|国常会|国务院|央行|中国人民银行|证监会|财政部|发改委|工信部|商务部|国家数据局|"
    r"平准基金|中央汇金|降准|降息|LPR|MLF|逆回购|特别国债|社融|M2|CPI|PPI|PMI|GDP|关税|对华|中美|出口管制)"
)
_SINA_HIGH_SIGNAL_RE = re.compile(
    r"(?:政治局|国常会|国务院|央行|中国人民银行|证监会|财政部|发改委|工信部|商务部|统计局|国家数据局|"
    r"平准基金|中央汇金|降准|降息|LPR|MLF|逆回购|专项债|特别国债|社融|M2|CPI|PPI|PMI|GDP|进出口|工业利润|"
    r"收评|午评|北向|南向|成交额|融资余额|关税|美联储|美债|中概|英伟达|算力|半导体|芯片|光模块|人工智能|AI|机器人|新能源|黄金|原油|夜盘期货)"
)
_MARKET_RECAP_LINE_RE = re.compile(r"【(?:A股)?(?:收评|午评|早评|开盘|午间|涨停分析)")
_SINA_GLOBAL_RELEVANT_RE = re.compile(
    r"(?:中国|国内|中国人民银行|中国央行|央行|证监会|发改委|工信部|中国财政部|财政部拟|超长期特别国债|专项债|商务部|统计局|国常会|政治局|国务院|国家数据局|"
    r"平准基金|中央汇金|A股|沪深|上证|创业板|科创|北证|北向|南向|人民币|离岸人民币|夜盘期货|中概|港股|"
    r"美联储|欧央行|欧洲央行|日本央行|美国财政部|美债|纳斯达克|标普|英伟达|苹果|特斯拉|关税|对华|中美|黄金|布伦特|欧佩克|OPEC|芯片|半导体|算力|人工智能)"
)
_SINA_MINOR_COUNTRY_NOISE_RE = re.compile(
    r"(?:罗马尼亚|匈牙利|捷克|波兰|希腊|保加利亚|塞尔维亚|立陶宛|爱沙尼亚|拉脱维亚|冰岛|挪威克朗|列伊|福林|"
    r"哥斯达黎加|新西兰|泰国出口|巴西央行|土耳其|瑞典央行|瑞士央行|墨西哥|印尼|菲律宾|马来西亚|"
    r"安哥拉|尼日利亚|肯尼亚|南非兰特|苏里南|巴拉圭|乌拉圭|秘鲁|哥伦比亚|智利比索|厄瓜多尔|欧洲议会|边际贷款利率借款|"
    r"指政府蓄意低报|选举干预)"
)


def _safe_float(v: Any) -> float:
    try:
        return float(v)
    except Exception:
        return 0.0


def _parse_int_count(value: Any) -> int | None:
    """行情计数字段可能为 "-"；保留真实零值，缺失时不参与统计。"""
    digits = str(value).strip()
    return int(digits) if digits.isascii() and digits.isdecimal() else None


def _fmt_cn_weekday(dt: datetime) -> str:
    return _CN_WEEKDAYS[dt.weekday()]


def _is_cn_holiday(day: datetime, holidays: set[str] | frozenset[str] = _CN_HOLIDAYS) -> bool:
    last_year = int(max(holidays)[:4])
    if day.year > last_year:
        warnings.warn(f"A 股休市表仅覆盖至 {last_year} 年，{day.year} 年交易日仅按工作日估算")
    return day.strftime("%Y-%m-%d") in holidays


def _next_cn_trading_day(ref_dt: datetime, holidays: set[str] | frozenset[str] = _CN_HOLIDAYS) -> datetime:
    """结合周末与 _CN_HOLIDAYS 向后推算下一个真实 A 股交易日。"""
    cur = ref_dt + timedelta(days=1)
    for _ in range(15):
        if cur.weekday() < 5 and not _is_cn_holiday(cur, holidays):
            return cur
        cur += timedelta(days=1)
    return ref_dt + timedelta(days=1)


def _prev_cn_trading_day(ref_dt: datetime, holidays: set[str] | frozenset[str] = _CN_HOLIDAYS) -> datetime:
    """结合周末与 _CN_HOLIDAYS 向前推算上一个真实 A 股交易日。"""
    cur = ref_dt - timedelta(days=1)
    for _ in range(15):
        if cur.weekday() < 5 and not _is_cn_holiday(cur, holidays):
            return cur
        cur -= timedelta(days=1)
    return ref_dt - timedelta(days=1)


def _elapsed_cn_trading_minutes(now: datetime) -> int:
    """计算 A 股当日已交易分钟数（09:30-11:30 为 120m，13:00-15:00 为 120m，总 240m）。"""
    hm = now.hour * 60 + now.minute
    if hm <= 9 * 60 + 30:
        return 0
    if hm < 11 * 60 + 30:
        return hm - (9 * 60 + 30)
    if hm < 13 * 60:
        return 120
    if hm < 15 * 60:
        return 120 + (hm - 13 * 60)
    return 240


def _industry_family_key(name: str) -> str:
    """将细分行业归并至大类家族，避免 银行 / 银行Ⅱ / 股份制银行Ⅲ 同屏重复刷榜。"""
    clean = re.sub(r"(?:行业|[ⅠⅡⅢⅣⅤ1-3]+)$", "", name.strip())
    for fam, kws in (
        ("银行", ("银行", "农商行", "城商行", "股份制银行", "国有大型银行")),
        ("半导体", ("半导体", "集成电路", "芯片", "分立器件")),
        ("光通信", ("通信设备", "光通信", "元件", "印制电路板")),
        ("煤炭", ("煤炭", "焦炭")),
        ("券商", ("证券", "多元金融")),
        ("保险", ("保险",)),
        ("电力", ("电力", "水电", "火电", "核电")),
        ("电池", ("电池", "能源金属", "光伏")),
        ("白酒", ("白酒", "酿酒", "食品饮料")),
        ("汽车", ("乘用车", "商用车", "汽车")),
        ("军工", ("军工", "航天", "航空装备")),
        ("医药", ("医药", "医疗", "创新药", "生物制品")),
        ("油气", ("油气", "石油", "石化", "航运")),
    ):
        if any(k in clean for k in kws):
            return fam
    return clean[:4]


def _pick_sector_top3(
    items: list[dict[str, Any]],
    exclude_families: set[str],
    *,
    reverse: bool,
) -> list[dict[str, Any]]:
    ordered = sorted(items, key=lambda x: x["pct"], reverse=reverse)
    non_overlap, overlap = [], []
    seen_fams: set[str] = set()
    for item in ordered:
        fam = _industry_family_key(item["name"])
        if fam in seen_fams:
            continue
        seen_fams.add(fam)
        (overlap if fam in exclude_families else non_overlap).append(item)
    return (non_overlap + overlap)[:3]


def compute_pool_sectors_top3(
    sector_pool: dict[str, list[tuple[str, str]]],
    quotes: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """基于实时行情计算 16 大高纯度机构主线均值与板块总成交额（剔除停牌股），领跌板块严格不混入收涨股。"""
    sectors: list[dict[str, Any]] = []
    for sec_name, members in sector_pool.items():
        valid_stocks = []
        for code, fallback_name in members:
            q = quotes.get(code)
            if q and q["last"] > 0 and (q.get("amount_yi", 0.0) > 0 or q.get("open", 0.0) > 0):
                valid_stocks.append({
                    "code": code,
                    "name": fallback_name or q["name"],
                    "last": q["last"],
                    "pct": q["pct"],
                    "amount_yi": q["amount_yi"],
                    "turnover": q["turnover_rate"],
                })
        if not valid_stocks:
            continue
        avg_pct = sum(s["pct"] for s in valid_stocks) / len(valid_stocks)
        total_amt = sum(s["amount_yi"] for s in valid_stocks)
        sectors.append({
            "name": sec_name,
            "pct": avg_pct,
            "amount_yi": total_amt,
            "all_stocks": valid_stocks,
        })

    sectors_sorted = sorted(sectors, key=lambda x: x["pct"], reverse=True)
    gainers = []
    for sec in sectors_sorted[:3]:
        pos = [s for s in sec["all_stocks"] if s["pct"] > 0]
        pool_use = pos if (sec["pct"] > 0 and pos) else sec["all_stocks"]
        top3_up = sorted(pool_use, key=lambda s: s["pct"], reverse=True)[:3]
        gainers.append({
            "name": sec["name"],
            "pct": sec["pct"],
            "amount_yi": sec["amount_yi"],
            "stocks": top3_up,
        })

    losers = []
    for sec in reversed(sectors_sorted[-3:]):
        neg = [s for s in sec["all_stocks"] if s["pct"] < 0]
        top3_down = sorted(neg, key=lambda s: s["pct"])[:3]
        losers.append({
            "name": sec["name"],
            "pct": sec["pct"],
            "amount_yi": sec["amount_yi"],
            "stocks": top3_down,
        })

    return {"gainers": gainers, "losers": losers}


def _parse_sina_ctime(raw: str) -> datetime | None:
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    return None


def _clean_cn_name(name: str) -> str:
    s = re.sub(r"\([^)]*\)", "", name or "")
    s = re.sub(r"(股份|集团|控股|有限|公司)$", "", s.strip())
    return s.strip()


def _tracked_core_names() -> tuple[str, ...]:
    names: list[str] = []
    for members in CN_SECTOR_POOL.values():
        for _, nm in members:
            core = _clean_cn_name(nm)
            if len(core) >= 2 and core not in names:
                names.append(core)
    return tuple(names)


def _is_month_end(day: datetime) -> bool:
    return day.day == calendar.monthrange(day.year, day.month)[1]


def _build_cn_macro_calendar_hints(now: datetime) -> list[str]:
    """根据国家统计局/央行法定月度发布窗口，提示未来 5 个自然日内即将公布的中国核心宏观数据。"""
    schedule = [
        (1, "财新中国制造业 PMI"),
        (3, "财新中国服务业 PMI"),
        (7, "中国外汇储备 / 进出口贸易数据窗口"),
        (9, "中国 CPI / PPI 通胀数据窗口"),
        (10, "中国社融 / M2 / 新增人民币贷款窗口（10–15日）"),
        (15, "央行 MLF 续作操作 & 国家统计局宏观三驾马车（工业/消费/固投）"),
        (20, "央行 1 年期 / 5 年期 LPR 报价（09:00）"),
        (27, "国家统计局规模以上工业企业利润"),
    ]
    hints: list[str] = []
    seen_ev: set[str] = set()
    for offset in range(0, 6):
        d = now + timedelta(days=offset)
        day_num = d.day
        mmdd = d.strftime("%m-%d")
        if _is_month_end(d):
            tag = "今日" if offset == 0 else mmdd
            hints.append(f"{tag} 国家统计局官方制造业 / 非制造业 PMI（月末 09:30）")
        for target_day, desc in schedule:
            if day_num == target_day and desc not in seen_ev:
                seen_ev.add(desc)
                tag = "今日" if offset == 0 else mmdd
                hints.append(f"{tag} {desc}")
    return hints


def _format_std_symbol(code: str) -> str:
    if code.startswith("sh"):
        return f"{code[2:]}.SH"
    if code.startswith("sz"):
        return f"{code[2:]}.SZ"
    if code.startswith("us"):
        return code[2:]
    return code


def _select_uncovered_a_share_movers(
    cn_pool_sectors: dict[str, list[dict[str, Any]]],
    telegraph: list[str],
    max_total: int = 5,
    all_quotes: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """筛出新浪电报未实质报道、但涨跌幅 >= 4.0% 的 A 股领涨/领跌龙头，用于 Exa 定向补盲。"""
    substantive_lines = [t for t in telegraph if not _MARKET_RECAP_LINE_RE.search(t)]
    blob = "\n".join(substantive_lines)
    by_sym: dict[str, tuple[float, dict[str, Any]]] = {}

    def _consider(st: dict[str, Any], sec_name: str) -> None:
        pct = st.get("pct", 0.0)
        if abs(pct) < 4.0:
            return
        name = st["name"]
        core = _clean_cn_name(name)
        if core and len(core) >= 2 and core in blob:
            return
        sym = _format_std_symbol(st["code"])
        score = abs(pct) + (1.5 if st.get("amount_yi", 0.0) >= 30.0 else 0.0)
        if sym not in by_sym or score > by_sym[sym][0]:
            by_sym[sym] = (
                score,
                {
                    "symbol": sym,
                    "name": name,
                    "pct_change": f"{pct:+.2f}%",
                    "direction": "up" if pct > 0 else "down",
                    "sector": sec_name,
                },
            )

    for sec in cn_pool_sectors.get("gainers", []) + cn_pool_sectors.get("losers", []):
        for st in sec.get("stocks", []):
            _consider(st, sec["name"])

    if all_quotes:
        for sec_name, members in CN_SECTOR_POOL.items():
            for code, nm in members:
                q = all_quotes.get(code)
                if q and q.get("last", 0) > 0 and q.get("amount_yi", 0) >= 20.0 and abs(q.get("pct", 0)) >= 5.0:
                    _consider({
                        "code": code,
                        "name": nm or q["name"],
                        "pct": q["pct"],
                        "amount_yi": q["amount_yi"],
                    }, sec_name)

    ranked = sorted(by_sym.values(), key=lambda x: x[0], reverse=True)
    return [item for _, item in ranked[:max_total]]
