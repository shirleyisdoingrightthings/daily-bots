"""
quant_utils.py — 美股与 A 股 Bot 共用的量化技术指标、腾讯日 K 拉取与 5 日盘面记忆存取。
"""

from __future__ import annotations

import json
import math
import sys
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


def calc_hv20(closes: list[float]) -> float | None:
    """计算 20 日年化对数收益已实现波动率 HV20（单位：%）。"""
    if len(closes) < 21:
        return None
    win = closes[-21:]
    rets = [
        math.log(win[i] / win[i - 1])
        for i in range(1, len(win))
        if win[i - 1] > 0 and win[i] > 0
    ]
    if len(rets) < 15:
        return None
    mean_r = sum(rets) / len(rets)
    var = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
    return math.sqrt(max(var, 0.0) * 252.0) * 100.0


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
