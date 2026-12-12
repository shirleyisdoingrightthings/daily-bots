"""
quant_utils.py — 美股与 A 股 Bot 共用的量化技术指标、腾讯/财联社日 K 拉取、HV20/HV60、状态灯锚点与 60 日滚动盘面记忆存取。
"""

from __future__ import annotations

import html
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

_SHARED_DIR = Path(__file__).resolve().parent
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from bot_utils import DEFAULT_BROWSER_UA, atomic_json_update, get_thread_session  # noqa: E402


def calc_wilder_rsi(closes: list[float], period: int = 14) -> float | None:
    """按 Wilder 平滑法计算 RSI；全平盘序列（avg_gain == avg_loss == 0）统一返回 50.0。"""
    if len(closes) < period + 1:
        return None
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_gain = sum(gains[:period]) / float(period)
    avg_loss = sum(losses[:period]) / float(period)
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + g) / float(period)
        avg_loss = (avg_loss * (period - 1) + l) / float(period)
    if avg_loss == 0:
        return 50.0 if avg_gain == 0 else 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def calc_bollinger_20(
    closes: list[float],
    period: int = 20,
    num_std: float = 2.0,
) -> tuple[float, float, float, float] | None:
    """计算布林带 (mid, upper, lower, pct_b)；标准差为 0 时返回 None。"""
    if len(closes) < period:
        return None
    win = closes[-period:]
    mid = sum(win) / float(period)
    var = sum((x - mid) ** 2 for x in win) / float(period)
    std = math.sqrt(var)
    if std <= 0:
        return None
    upper = mid + num_std * std
    lower = mid - num_std * std
    pct_b = (closes[-1] - lower) / (upper - lower)
    return mid, upper, lower, pct_b


def calc_hv(
    closes: list[float],
    window: int = 20,
    *,
    min_points: int | None = None,
) -> float | None:
    """计算指定窗口期的年化对数收益已实现波动率（单位：%）。"""
    if window < 2 or len(closes) < window + 1:
        return None
    win = closes[-(window + 1):]
    rets = [
        math.log(win[i] / win[i - 1])
        for i in range(1, len(win))
        if win[i - 1] > 0 and win[i] > 0
    ]
    need = min_points if min_points is not None else max(5, int(window * 0.75))
    if len(rets) < need:
        return None
    mean_r = sum(rets) / len(rets)
    var = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
    return math.sqrt(max(var, 0.0) * 252.0) * 100.0


def calc_hv20(closes: list[float]) -> float | None:
    """计算 20 日年化对数收益已实现波动率 HV20（单位：%）。"""
    return calc_hv(closes, 20, min_points=15)


def calc_hv60(closes: list[float]) -> float | None:
    """计算 60 日年化对数收益已实现波动率 HV60（单位：%）。"""
    return calc_hv(closes, 60, min_points=45)


def format_vol_regime(hv20: float | None, hv60: float | None) -> str:
    """基于 HV20/HV60 比值判断波动率扩张或收敛，消除单一 20 日窗口悬崖效应。"""
    if hv20 is None or hv60 is None or hv60 <= 0:
        return ""
    ratio = hv20 / hv60
    lbl = "扩张" if ratio >= 1.20 else ("收敛" if ratio <= 0.80 else "平稳")
    return f"HV60={hv60:.1f}% · HV20/60={ratio:.2f}({lbl})"


def format_price_ruler(
    label: str,
    cur: float | None,
    *,
    lower: float | None = None,
    upper: float | None = None,
    ma20: float | None = None,
    ma50: float | None = None,
    ma200: float | None = None,
) -> str:
    """以现价为锚生成直观的「下档支撑 → 现价 → 上档阻力」单行客观价位标尺（纯客观点位，无下单指令）。"""
    if cur is None or not math.isfinite(cur) or cur <= 0:
        return ""

    raw_levels: list[tuple[float, str]] = []
    for val, role in (
        (lower, "下轨"),
        (ma20, "MA20"),
        (ma50, "MA50"),
        (ma200, "年线"),
        (upper, "上轨"),
    ):
        if val is not None and math.isfinite(val) and val > 0:
            raw_levels.append((float(val), role))
    if not raw_levels:
        return ""

    def _fmt(v: float) -> str:
        return f"{v:,.1f}"

    supports = sorted([(v, r) for v, r in raw_levels if v < cur * 0.9995], key=lambda x: x[0])
    resistances = sorted([(v, r) for v, r in raw_levels if v > cur * 1.0005], key=lambda x: x[0])

    # 下档支撑保留距现价最近的 2 个有效参考位；若年线在下档且被挤出，优先保留最近 1 位 + 年线
    if len(supports) > 2:
        picked_sup = supports[-2:]
        ma200_sup = next((x for x in supports if x[1] == "年线"), None)
        if ma200_sup and ma200_sup not in picked_sup:
            picked_sup = sorted([ma200_sup, supports[-1]], key=lambda x: x[0])
        supports = picked_sup

    # 上档阻力保留距现价最近的 3 个关键修复位；当 3 条均线均压在上方时省略更远端的布林上轨，减少视觉噪音
    if len(resistances) > 3:
        non_upper = [x for x in resistances if x[1] != "上轨"]
        if len(non_upper) >= 3:
            resistances = non_upper[:3]
        else:
            resistances = resistances[:3]

    sup_str = " / ".join(f"{_fmt(v)}({r})" for v, r in supports)
    res_str = " / ".join(f"{_fmt(v)}({r})" for v, r in resistances)
    cur_note = ""
    if not supports and lower is not None and cur <= lower:
        cur_note = "(破下轨)"
    elif not resistances and upper is not None and cur >= upper:
        cur_note = "(破上轨)"

    parts: list[str] = []
    if sup_str:
        parts.append(f"支撑 {sup_str}")
    parts.append(f"现价 {_fmt(cur)}{cur_note}")
    if res_str:
        parts.append(f"阻力 {res_str}")
    return f"{label} " + " → ".join(parts)


def classify_signal_color(signal_text: str) -> str:
    """将状态灯文本归类为 green / yellow / red。"""
    s = str(signal_text or "")
    if "🟢" in s:
        return "green"
    if "🔴" in s:
        return "red"
    if "🟡" in s:
        return "yellow"
    if any(k in s for k in ("顺风", "偏多", "进攻")):
        return "green"
    if any(k in s for k in ("防守", "控仓", "承压")):
        return "red"
    if any(k in s for k in ("震荡", "分化", "平开")):
        return "yellow"
    return ""


def _resolve_memory_close(row: dict[str, Any], close_field: str) -> float | None:
    val = row.get(close_field)
    if val is not None:
        try:
            f = float(val)
            if math.isfinite(f) and f > 0:
                return f
        except (TypeError, ValueError):
            pass
    idx_text = str(row.get("indices") or "")
    m = re.search(r"(?:标普|上证)\s*([\d,]+(?:\.\d+)?)", idx_text)
    if not m:
        return None
    try:
        f = float(m.group(1).replace(",", ""))
        return f if (math.isfinite(f) and f > 0) else None
    except ValueError:
        return None


def _parse_iso_date_opt(val: Any):
    s = str(val or "").strip()[:10]
    if len(s) != 10:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def compute_signal_calibration(
    rows: list[dict[str, Any]],
    *,
    close_field: str = "bench_close",
    id_field: str = "date",
) -> dict[str, Any]:
    """基于本地记忆序列统计各色状态灯发出后的 T+1 / T+5 基准指数表现。"""
    ordered = sorted(
        [r for r in (rows or []) if isinstance(r, dict)],
        key=lambda r: str(r.get(id_field) or ""),
    )
    t1: dict[str, list[float]] = {"green": [], "yellow": [], "red": []}
    t5: dict[str, list[float]] = {"green": [], "yellow": [], "red": []}
    closes = [_resolve_memory_close(r, close_field) for r in ordered]
    dates = [_parse_iso_date_opt(r.get(id_field)) for r in ordered]
    for i, row in enumerate(ordered):
        c0 = closes[i]
        if c0 is None or c0 <= 0:
            continue
        color = str(row.get("signal_color") or "").strip().lower()
        if color not in t1:
            color = classify_signal_color(row.get("signal", ""))
        if color not in t1:
            continue
        d0 = dates[i]
        if i + 1 < len(ordered):
            c1 = closes[i + 1]
            d1 = dates[i + 1]
            gap_ok = (d0 is None or d1 is None or (d1 - d0).days <= 12)
            if gap_ok and c1 is not None and c1 > 0:
                t1[color].append((c1 / c0 - 1.0) * 100.0)
        if i + 5 < len(ordered):
            c5 = closes[i + 5]
            d5 = dates[i + 5]
            gap_ok = (d0 is None or d5 is None or (d5 - d0).days <= 25)
            if gap_ok and c5 is not None and c5 > 0:
                t5[color].append((c5 / c0 - 1.0) * 100.0)
    return {
        "t1": t1,
        "t5": t5,
        "t1_total": sum(len(v) for v in t1.values()),
        "t5_total": sum(len(v) for v in t5.values()),
    }


def _summarize_bucket(bucket: dict[str, list[float]]) -> list[str]:
    parts: list[str] = []
    for color, emoji in (("green", "🟢"), ("yellow", "🟡"), ("red", "🔴")):
        vals = bucket.get(color) or []
        if not vals:
            continue
        mean_r = sum(vals) / len(vals)
        if color == "green":
            hit = round(sum(1 for v in vals if v > 0) / len(vals) * 100)
            parts.append(f"{emoji} n={len(vals)} 胜率{hit}% 均幅{mean_r:+.1f}%")
        elif color == "red":
            hit = round(sum(1 for v in vals if v <= 0) / len(vals) * 100)
            parts.append(f"{emoji} n={len(vals)} 命中{hit}% 均幅{mean_r:+.1f}%")
        else:
            amp = sum(abs(v) for v in vals) / len(vals)
            parts.append(f"{emoji} n={len(vals)} 均幅{mean_r:+.1f}%(均振幅{amp:.1f}%)")
    return parts


def format_signal_calibration(
    rows: list[dict[str, Any]],
    *,
    close_field: str = "bench_close",
    id_field: str = "date",
) -> str:
    """格式化状态灯 T+1 / T+5 后验校准摘要，样本不足 3 笔时显示累计进度。"""
    stats = compute_signal_calibration(rows, close_field=close_field, id_field=id_field)
    t1_n = stats["t1_total"]
    t5_n = stats["t5_total"]
    if t1_n < 3:
        return f"信号灯后验校准：样本积累中（已结算 T+1: {t1_n}/3 · T+5: {t5_n}/3）"
    t1_parts = _summarize_bucket(stats["t1"])
    out = f"信号灯后验校准（近 {t1_n} 笔 T+1）：" + " | ".join(t1_parts)
    if t5_n >= 3:
        t5_parts = _summarize_bucket(stats["t5"])
        if t5_parts:
            out += f"；T+5({t5_n} 笔)：" + " | ".join(t5_parts)
    return out


def compute_us_regime_hint(
    *,
    spx_above_ma200: bool | None,
    ixic_above_ma200: bool | None,
    vix_ratio: float | None,
    vix_val: float | None,
    hyg_iei: float | None,
    sec_up: int,
    sec_total: int,
) -> str:
    """确定性预计算美股市场状态灯锚点，消除主观漂移。"""
    score = 0
    reasons: list[str] = []
    if spx_above_ma200 is True:
        score += 2
        reasons.append("SPX>MA200")
    elif spx_above_ma200 is False:
        score -= 2
        reasons.append("SPX<MA200")
    if ixic_above_ma200 is True:
        score += 1
        reasons.append("IXIC>MA200")
    elif ixic_above_ma200 is False:
        score -= 1
        reasons.append("IXIC<MA200")
    if vix_ratio is not None:
        if vix_ratio >= 1.00:
            score -= 2
            reasons.append("VIX期限倒挂")
        elif vix_ratio >= 0.95 and (vix_val or 0.0) >= 20.0:
            score -= 1
            reasons.append("VIX高位升水收窄")
        elif vix_ratio < 0.90 and (vix_val or 99.0) < 18.0:
            score += 1
            reasons.append("VIX低位升水")
    if hyg_iei is not None:
        if hyg_iei > 0.10:
            score += 1
            reasons.append("信用收窄")
        elif hyg_iei < -0.10:
            score -= 1
            reasons.append("信用走阔")
    if sec_total > 0:
        ratio = sec_up / float(sec_total)
        if ratio >= 0.65:
            score += 1
            reasons.append("板块广度强")
        elif ratio <= 0.35:
            score -= 1
            reasons.append("板块广度弱")
    label = "🟢 顺风偏多" if score >= 2 else ("🔴 防守观察" if score <= -2 else "🟡 震荡分化")
    return f"{label}（得分 {score:+d}：{' / '.join(reasons) or '中性'}）"


def compute_cn_regime_hint(
    *,
    above_ma200_count: int,
    ma200_total: int,
    up_count: int | None,
    down_count: int | None,
    sec_up: int,
    sec_total: int,
    im_basis_pct: float | None,
    limit_up: int | None = None,
    limit_down: int | None = None,
) -> str:
    """确定性预计算 A 股市场状态灯锚点，消除主观漂移。"""
    score = 0
    reasons: list[str] = []
    if ma200_total > 0:
        if above_ma200_count == ma200_total:
            score += 2
            reasons.append("宽基全在年线上")
        elif above_ma200_count == 0:
            score -= 2
            reasons.append("宽基均在年线下")
    if up_count is not None and down_count is not None and (up_count + down_count) > 0:
        ratio = up_count / float(up_count + down_count)
        if ratio >= 0.60:
            score += 1
            reasons.append("普涨")
        elif ratio <= 0.35:
            score -= 1
            reasons.append("普跌")
    if sec_total > 0:
        s_ratio = sec_up / float(sec_total)
        if s_ratio >= 0.65:
            score += 1
            reasons.append("主线广度强")
        elif s_ratio <= 0.35:
            score -= 1
            reasons.append("主线广度弱")
    if limit_up is not None and limit_down is not None and limit_down > limit_up and limit_down >= 20:
        score -= 1
        reasons.append("跌停多于涨停")
    if im_basis_pct is not None and im_basis_pct <= -0.80:
        score -= 1
        reasons.append("IM深贴水")
    label = "🟢 顺风偏多" if score >= 2 else ("🔴 防守观察" if score <= -2 else "🟡 震荡分化")
    return f"{label}（得分 {score:+d}：{' / '.join(reasons) or '中性'}）"


def fetch_gtimg_kline_bars(
    gt_code: str,
    *,
    days: int = 220,
    endpoints: tuple[str, ...] = ("fqkline/get",),
    session: Any = None,
    timeout: int = 8,
    user_agent: str = DEFAULT_BROWSER_UA,
    log_label: str = "",
) -> list[list]:
    """拉取腾讯财经日 K 线（优先前复权 qfqday，回退 day），支持多接口回退与会话注入。"""
    sess = session or get_thread_session(direct=True)
    last_err: str | None = None
    for ep in endpoints:
        try:
            url = f"https://web.ifzq.gtimg.cn/appstock/app/{ep}?param={gt_code},day,,,{days},qfq"
            resp = sess.get(url, headers={"User-Agent": user_agent}, timeout=timeout)
            status = getattr(resp, "status_code", None)
            if isinstance(status, int) and status != 200:
                last_err = f"HTTP {status}"
                continue
            if hasattr(resp, "raise_for_status"):
                resp.raise_for_status()
            node = resp.json().get("data", {}).get(gt_code, {})
            cand = node.get("qfqday") or node.get("day") or []
            if cand:
                return cand
        except Exception as exc:
            last_err = str(exc)
    if last_err and log_label:
        print(f"[WARN] {log_label}({gt_code}) 日K抓取失败: {last_err}", file=sys.stderr)
    return []


def fetch_cls_kline_bars(
    secu_code: str,
    *,
    days: int = 255,
    session: Any = None,
    timeout: int = 8,
    user_agent: str = DEFAULT_BROWSER_UA,
    log_label: str = "",
) -> list[list[str]]:
    """拉取财联社日 K 线（返回 [date, open, close, high, low, volume, amount_rmb]），同时提供精确人民币成交额。"""
    sess = session or get_thread_session(direct=True)
    url = (
        "https://x-quote.cls.cn/quote/stock/kline"
        f"?secu_code={secu_code}&app=CailianpressWeb&os=web&sv=7.7.5&type=fd1&limit={int(days)}"
    )
    try:
        resp = sess.get(
            url,
            headers={"User-Agent": user_agent, "Referer": "https://www.cls.cn/"},
            timeout=timeout,
        )
        status = getattr(resp, "status_code", None)
        if isinstance(status, int) and status != 200:
            raise RuntimeError(f"HTTP {status}")
        if hasattr(resp, "raise_for_status"):
            resp.raise_for_status()
        payload = resp.json() or {}
        rows = payload.get("data") or []
        bars: list[list[str]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_dt = str(row.get("date") or "").strip()
            if len(raw_dt) == 8 and raw_dt.isdigit():
                dt_iso = f"{raw_dt[:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
            elif len(raw_dt) == 10 and raw_dt[4] == "-":
                dt_iso = raw_dt
            else:
                continue
            open_px = row.get("open_px")
            close_px = row.get("close_px")
            high_px = row.get("high_px")
            low_px = row.get("low_px")
            try:
                if close_px is None or float(close_px) <= 0:
                    continue
            except (TypeError, ValueError):
                continue
            vol = row.get("business_amount") or 0
            bal = row.get("business_balance") or 0
            bars.append([
                dt_iso,
                str(open_px if open_px is not None else close_px),
                str(close_px),
                str(high_px if high_px is not None else close_px),
                str(low_px if low_px is not None else close_px),
                str(vol),
                str(bal),
            ])
        return bars
    except Exception as exc:
        if log_label:
            print(f"[WARN] {log_label}({secu_code}) 财联社日K抓取失败: {exc}", file=sys.stderr)
        return []


def load_market_memory(path: Path | str, *, key: str | None = None) -> list[dict[str, Any]]:
    """读取跨日盘面状态记忆库（支持顶级 list 或 dict[key] 两种结构）。"""
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if key is None:
            return data if isinstance(data, list) else []
        if isinstance(data, dict):
            rows = data.get(key, [])
            return rows if isinstance(rows, list) else []
    except Exception:
        pass
    return []


def save_market_memory(
    path: Path | str,
    entry: dict[str, Any],
    *,
    id_field: str,
    max_days: int = 5,
    key: str | None = None,
    sort_by_id: bool = False,
) -> list[dict[str, Any]]:
    """按 id_field 去重追加并保留最近 max_days 条，原子写回 JSON 文件。"""
    def append_entry(data):
        rows = data.get(key, []) if key is not None and isinstance(data, dict) else data
        if not isinstance(rows, list):
            rows = []
        rows = [r for r in rows if isinstance(r, dict) and r.get(id_field) != entry.get(id_field)]
        rows.append(entry)
        if sort_by_id:
            rows.sort(key=lambda r: str(r.get(id_field, "")))
        trimmed = rows[-max_days:]
        if key is None:
            return trimmed
        payload = data if isinstance(data, dict) else {}
        payload[key] = trimmed
        return payload

    result = atomic_json_update(path, append_entry, indent=2)
    return result[key] if key is not None else result


def extract_signal_and_focus(
    report_text: str,
    *,
    signal_prefixes: tuple[str, ...],
    focus_prefixes: tuple[str, ...],
    track_dashboard: bool = False,
) -> tuple[str, str]:
    """从美股或 A 股战报 HTML 中提取当日信号灯定性与关注焦点，供跨日记忆写入。"""
    clean = re.sub(r"<[^>]+>", "", html.unescape(report_text))
    sig, focus = "未知", "未知"
    in_dashboard = False
    for raw_line in clean.splitlines():
        line = raw_line.strip().lstrip("·•- ")
        if track_dashboard:
            if line.startswith(("🎯", "🚦")):
                in_dashboard = True
                continue
            if in_dashboard and line.startswith(("🔥", "❄️", "⚡", "🔭")):
                in_dashboard = False
            if not in_dashboard and sig != "未知" and focus != "未知":
                continue
        line_no_em = re.sub(r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\s])+", "", line).strip()
        if (not track_dashboard or sig == "未知") and line_no_em.startswith(signal_prefixes):
            sig = re.sub(r"^[^：:]+[：:]\s*", "", line_no_em)[:90]
        elif (not track_dashboard or in_dashboard or focus == "未知") and (
            line_no_em.startswith(focus_prefixes)
            or "重点关注" in line_no_em[:16]
            or "前日关注" in line_no_em[:16]
        ):
            focus = re.sub(r"^[^：:]+[：:]\s*", "", line_no_em)[:110]
    return sig, focus
