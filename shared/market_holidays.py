"""Exchange closures used by market reporting and delivery health."""

from __future__ import annotations

from datetime import date, datetime

# Note: 2027 China statutory holiday dates below are projected estimates pending
# the official State Council publication; verify before 2027 begins.
CN_HOLIDAYS_PROJECTED_YEARS = frozenset({2027})

CN_HOLIDAYS = {
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06", "2026-05-01", "2026-05-04", "2026-05-05", "2026-06-19",
    "2026-09-25", "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
    "2027-01-01",
    "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11", "2027-02-12",
    "2027-04-05", "2027-05-03", "2027-05-04", "2027-05-05", "2027-06-09",
    "2027-09-15", "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
}

NYSE_HOLIDAYS = {
    "2026-01-01": "元旦",
    "2026-01-19": "马丁路德金纪念日",
    "2026-02-16": "总统日",
    "2026-04-03": "耶稣受难日",
    "2026-05-25": "阵亡将士纪念日",
    "2026-06-19": "六月节",
    "2026-07-03": "独立日补休",
    "2026-09-07": "劳动节",
    "2026-11-26": "感恩节",
    "2026-12-25": "圣诞节",
    "2027-01-01": "元旦",
    "2027-01-18": "马丁路德金纪念日",
    "2027-02-15": "总统日",
    "2027-03-26": "耶稣受难日",
    "2027-05-31": "阵亡将士纪念日",
    "2027-06-18": "六月节补休",
    "2027-07-05": "独立日补休",
    "2027-09-06": "劳动节",
    "2027-11-25": "感恩节",
    "2027-12-24": "圣诞节补休",
}


def holiday_coverage_warnings(ref_date: datetime | date | None = None) -> list[str]:
    """检查休市表年份覆盖边界与推算年份，供 dbot doctor 提前预警。"""
    if isinstance(ref_date, datetime):
        cur_year, cur_month = ref_date.year, ref_date.month
    elif isinstance(ref_date, date):
        cur_year, cur_month = ref_date.year, ref_date.month
    else:
        from _bot_core.runtime import bot_now
        cur = bot_now()
        cur_year, cur_month = cur.year, cur.month

    warnings_out: list[str] = []
    cn_max = max(int(d[:4]) for d in CN_HOLIDAYS)
    nyse_max = max(int(d[:4]) for d in NYSE_HOLIDAYS)

    if cur_year > cn_max:
        warnings_out.append(
            f"A 股休市表 CN_HOLIDAYS 仅覆盖至 {cn_max} 年（当前 {cur_year} 年），请尽快更新 shared/market_holidays.py"
        )
    elif cur_year == cn_max and cur_month >= 11:
        warnings_out.append(
            f"A 股休市表 CN_HOLIDAYS 覆盖至 {cn_max} 年底，建议提前补充 {cn_max + 1} 年法定休市日"
        )

    if cur_year > nyse_max:
        warnings_out.append(
            f"美股休市表 NYSE_HOLIDAYS 仅覆盖至 {nyse_max} 年（当前 {cur_year} 年），请尽快更新 shared/market_holidays.py"
        )
    elif cur_year == nyse_max and cur_month >= 11:
        warnings_out.append(
            f"美股休市表 NYSE_HOLIDAYS 覆盖至 {nyse_max} 年底，建议提前补充 {nyse_max + 1} 年休市日"
        )

    projected_target: int | None = None
    if cur_year in CN_HOLIDAYS_PROJECTED_YEARS:
        projected_target = cur_year
    elif cur_month >= 11 and (cur_year + 1) in CN_HOLIDAYS_PROJECTED_YEARS:
        projected_target = cur_year + 1
    if projected_target is not None:
        warnings_out.append(
            f"{projected_target} 年中国法定节假日表当前为推算值，待国务院正式公布后请核对 shared/market_holidays.py"
        )

    return warnings_out
