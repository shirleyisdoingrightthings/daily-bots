"""URL normalization, sent-URL history, zero-streak tracking, and daily topic ledger."""

from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from _bot_core import bu_attr
from _bot_core.runtime import atomic_json_update

SENT_URLS_KEEP_DAYS = 7

_HREF_RE = re.compile(r'href\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_URL_KEY_X_RE = re.compile(
    r"https?://(?:(?:www|mobile)\.)?(?:x|twitter)\.com/([A-Za-z0-9_]+)/status/(\d+)",
    re.IGNORECASE,
)
_URL_KEY_REDDIT_RE = re.compile(
    r"https?://(?:(?:www|old|new|np)\.)?reddit\.com/r/([A-Za-z0-9_]+)/comments/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
X_POST_RE = re.compile(
    r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)"
)


def _days_ago_str(days: int) -> str:
    dt_cls = bu_attr("datetime", datetime)
    return (dt_cls.now() - timedelta(days=days)).strftime("%Y-%m-%d")


def url_key(url: str) -> str:
    """归一化 URL 作为跨源/跨天去重键。"""
    if not url:
        return ""
    raw = url.strip()
    m_x = _URL_KEY_X_RE.search(raw)
    if m_x:
        return f"https://x.com/{m_x.group(1).lower()}/status/{m_x.group(2)}"
    m_rd = _URL_KEY_REDDIT_RE.search(raw)
    if m_rd:
        return f"https://reddit.com/r/{m_rd.group(1).lower()}/comments/{m_rd.group(2).lower()}"
    try:
        parts = urlsplit(raw)
        scheme = "https" if parts.scheme.lower() in ("http", "https") else parts.scheme.lower()
        host = parts.netloc.lower()
        for prefix in ("www.", "old.", "mobile.", "m."):
            if host.startswith(prefix):
                host = host[len(prefix):]
                break
        path = parts.path.rstrip("/").lower()
        qs_keep = []
        if host == "news.ycombinator.com" and path == "/item":
            qs_keep = [(k.lower(), v) for k, v in parse_qsl(parts.query) if k.lower() == "id" and v]
        elif host == "youtube.com" and path == "/watch":
            qs_keep = [(k.lower(), v) for k, v in parse_qsl(parts.query) if k.lower() == "v" and v]
        query = urlencode(qs_keep) if qs_keep else ""
        if scheme and host:
            return urlunsplit((scheme, host, path, query, ""))
    except Exception:
        pass
    u = raw.split("#", 1)[0].split("?", 1)[0]
    return u.rstrip("/").lower()


def load_sent_urls(path, keep_days: int = SENT_URLS_KEEP_DAYS) -> set[str]:
    """读出保留期内已推送的 URL 键集合；文件不存在/损坏一律返回空集（不阻断出稿）。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return set()
    if not isinstance(data, dict):
        return set()
    cutoff = _days_ago_str(keep_days)
    key_fn = bu_attr("url_key", url_key)
    return {key_fn(k) for k, d in data.items() if isinstance(d, str) and d >= cutoff and key_fn(k)}


def record_sent_urls(path, urls, keep_days: int = SENT_URLS_KEEP_DAYS) -> int:
    """把本次实际推送的 URL 记入档案并裁掉过期条目，返回归档总量（加锁原子写入）。"""
    p = Path(path)
    dt_cls = bu_attr("datetime", datetime)
    today = dt_cls.now().strftime("%Y-%m-%d")
    cutoff = _days_ago_str(keep_days)
    key_fn = bu_attr("url_key", url_key)

    def _mutate(data):
        if not isinstance(data, dict):
            data = {}
        cleaned = {}
        for k, d in data.items():
            if isinstance(d, str) and d >= cutoff:
                nk = key_fn(k)
                if nk:
                    cleaned[nk] = max(cleaned.get(nk, ""), d)
        for u in urls:
            k = key_fn(u)
            if k:
                cleaned[k] = today
        return cleaned

    try:
        saved = bu_attr("atomic_json_update", atomic_json_update)(p, _mutate, indent=0)
        return len(saved)
    except Exception as e:
        print(f"[WARN] sent_urls 写入失败: {e}", file=sys.stderr)
        return 0


def extract_hrefs(html_text: str) -> list[str]:
    """从稿件中抽出所有 <a href="..."> 的 URL（只要 http/https）。"""
    if not html_text:
        return []
    return [u for u in _HREF_RE.findall(html_text) if u.lower().startswith("http")]


def update_zero_streak(path, zero_sources, all_sources, threshold: int = 3) -> dict:
    """更新各源连续零产天数，返回达到阈值的 {源: 天数}（建议移除的源，加锁原子写）。"""
    p = Path(path)
    zero = set(zero_sources)

    def _mutate(streak):
        if not isinstance(streak, dict):
            streak = {}
        for s in zero:
            streak[s] = int(streak.get(s, 0)) + 1
        return {s: n for s, n in streak.items() if s in zero}

    try:
        streak = bu_attr("atomic_json_update", atomic_json_update)(p, _mutate)
    except Exception as e:
        print(f"[WARN] zero_streak 写入失败: {e}", file=sys.stderr)
        streak = {s: 1 for s in zero}

    return {s: n for s, n in sorted(streak.items()) if n >= threshold}


DAILY_LEDGER_FILE = Path(__file__).resolve().parent.parent / "logs" / "daily_topic_ledger.json"
DAILY_LEDGER_KEEP_DAYS = 7


def _extract_report_date(report_text: str, default: str | None = None) -> str | None:
    fn = bu_attr("extract_report_date", None)
    if fn is None:
        from _bot_core.delivery import extract_report_date as fn
    return fn(report_text, default=default)


def extract_report_headlines(report_text: str) -> list[str]:
    """从 HTML 稿件中提取各条目的小标题，供跨 Bot 账本展示今日已播话题。"""
    if not report_text:
        return []
    headlines: list[str] = []
    skip_prefixes = (
        "📋", "🔥", "🛠", "🛠️", "🚀", "⚡", "📎", "🔧", "👤", "素材", "数据来源",
        "一、", "二、", "今日", "本周", "Original:",
    )
    for raw_line in report_text.splitlines():
        line = raw_line.strip()
        if not line or "<b>" not in line:
            continue
        if line.startswith(("原推：", "原帖：", "长文：", "- ", "• ", "· ")):
            continue
        plain = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
        if not plain or len(plain) > 180:
            continue
        if any(plain.startswith(p) for p in skip_prefixes):
            continue
        if (
            re.match(r"^\d+\.\s+\S+", plain)
            or ("<a href=" in line and "<b>" in line)
        ):
            headlines.append(plain[:140] + ("…" if len(plain) > 140 else ""))
    return headlines


def record_daily_ledger(
    bot_name: str,
    report_text: str,
    urls: list[str] | None = None,
    *,
    date_str: str | None = None,
    ledger_path: Path | None = None,
) -> None:
    """将某 Bot 当日已发布/归档的稿件条目与 URL 原子加锁记入共享当日账本。"""
    default_ledger = bu_attr("DAILY_LEDGER_FILE", DAILY_LEDGER_FILE)
    target_path = Path(ledger_path) if ledger_path is not None else default_ledger
    dt_cls = bu_attr("datetime", datetime)
    key_fn = bu_attr("url_key", url_key)
    hrefs_fn = bu_attr("extract_hrefs", extract_hrefs)
    headlines_fn = bu_attr("extract_report_headlines", extract_report_headlines)
    x_re = bu_attr("X_POST_RE", X_POST_RE)
    try:
        doc_date = (
            date_str
            or _extract_report_date(report_text)
            or dt_cls.now().strftime("%Y-%m-%d")
        )
        all_hrefs = list(hrefs_fn(report_text)) + list(urls or [])
        norm_urls: set[str] = set()
        x_ids: set[str] = set()
        for u in all_hrefs:
            k = key_fn(u)
            if k:
                norm_urls.add(k)
            m = x_re.search(u or "")
            if m:
                x_ids.add(m.group(2))

        headlines = headlines_fn(report_text)
        cutoff = _days_ago_str(DAILY_LEDGER_KEEP_DAYS)

        def _mutate(data):
            if not isinstance(data, dict):
                data = {}
            cleaned = {d: v for d, v in data.items() if isinstance(d, str) and d >= cutoff and isinstance(v, dict)}
            day_bucket = cleaned.setdefault(doc_date, {})
            day_bucket[bot_name] = {
                "ts": dt_cls.now().strftime("%Y-%m-%d %H:%M:%S"),
                "headlines": headlines,
                "urls": sorted(norm_urls),
                "x_status_ids": sorted(x_ids),
            }
            return cleaned

        bu_attr("atomic_json_update", atomic_json_update)(target_path, _mutate, indent=2)
    except Exception as e:
        print(f"  [WARN] 写入跨 Bot 账本失败（不影响主流程）: {e}", file=sys.stderr)


def load_daily_ledger(
    date_str: str | None = None,
    *,
    days: int = 1,
    exclude_bot: str | None = None,
    exclude_bots: set[str] | tuple[str, ...] | None = None,
    ledger_path: Path | None = None,
) -> dict:
    """读取指定日期（默认今天或 REPORT_DATE，可通过 days>1 扩展至近 N 天）前序 Bot 已播出的 URL 集合、X status ID 集合与标题明细。"""
    os_mod = bu_attr("os", os)
    dt_cls = bu_attr("datetime", datetime)
    key_fn = bu_attr("url_key", url_key)
    default_ledger = bu_attr("DAILY_LEDGER_FILE", DAILY_LEDGER_FILE)
    target_path = Path(ledger_path) if ledger_path is not None else default_ledger
    doc_date = date_str or os_mod.getenv("REPORT_DATE") or dt_cls.now().strftime("%Y-%m-%d")
    empty = {"date": doc_date, "urls": set(), "x_status_ids": set(), "entries": []}
    if not target_path.exists():
        return empty
    try:
        data = json.loads(target_path.read_text(encoding="utf-8"))
    except Exception:
        return empty
    if not isinstance(data, dict):
        return empty

    lookback = max(1, int(days))
    try:
        base_dt = dt_cls.strptime(doc_date, "%Y-%m-%d")
        target_dates = [(base_dt - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(lookback)]
    except ValueError:
        target_dates = [doc_date]

    excluded = set(exclude_bots or ())
    if exclude_bot:
        excluded.add(exclude_bot)

    urls: set[str] = set()
    x_ids: set[str] = set()
    entries: list[dict] = []
    for d in target_dates:
        day_bucket = data.get(d)
        if not isinstance(day_bucket, dict):
            continue
        for bot_name, info in day_bucket.items():
            if bot_name in excluded:
                continue
            if not isinstance(info, dict):
                continue
            b_urls = [key_fn(u) for u in (info.get("urls") or []) if isinstance(u, str) and key_fn(u)]
            b_xids = [x for x in (info.get("x_status_ids") or []) if isinstance(x, str)]
            b_heads = [h for h in (info.get("headlines") or []) if isinstance(h, str)]
            urls.update(b_urls)
            x_ids.update(b_xids)
            if d == doc_date:
                entries.append({
                    "bot": bot_name,
                    "ts": info.get("ts", ""),
                    "headlines": b_heads,
                    "urls": b_urls,
                    "x_status_ids": b_xids,
                })
    return {"date": doc_date, "urls": urls, "x_status_ids": x_ids, "entries": entries}


def format_ledger_context(
    date_str: str | None = None,
    *,
    exclude_bot: str | None = None,
    exclude_bots: set[str] | tuple[str, ...] | None = None,
    ledger_path: Path | None = None,
) -> str:
    """生成注入到后序 Bot last_context.txt 顶部的前序已播清单。"""
    ledger = bu_attr("load_daily_ledger", load_daily_ledger)(
        date_str=date_str,
        exclude_bot=exclude_bot,
        exclude_bots=exclude_bots,
        ledger_path=ledger_path,
    )
    entries = ledger.get("entries") or []
    if not entries:
        return ""
    lines = [
        "=== TODAY_LEDGER_BEGIN ===",
        f"【今日（{ledger['date']}）前序 Bot 已播账本 —— 写稿时请主动去重】",
        "说明：以下话题与链接已由今日前序 Bot 播报。若本轮素材出现同一事件：",
        "1) 若无新的核心技术增量、社区正反方交锋或评论区独到反驳，请直接跳过，优先选用其他未播素材；",
        "2) 若确有本板块独有视角（如 X 热点的正反方吵架、Builder 评论区一线交锋），只写独有增量，绝不重复复述前序已播的通稿背景。",
    ]
    for item in entries:
        heads = item.get("headlines") or []
        head_str = " ； ".join(heads) if heads else "（无标题明细）"
        lines.append(f"- [{item['bot']}] 已播 {len(heads)} 条：{head_str}")
    lines.append("=== TODAY_LEDGER_END ===")
    return "\n".join(lines)


def load_recent_bot_headlines(
    bot_name: str,
    *,
    days: int = 3,
    date_str: str | None = None,
    ledger_path: Path | None = None,
) -> list[tuple[str, list[str]]]:
    """读取本 Bot 过去 N 天（不含当日）在共享账本里已播过的标题清单，防止隔日换 URL / ICYMI 重复播报。"""
    os_mod = bu_attr("os", os)
    dt_cls = bu_attr("datetime", datetime)
    default_ledger = bu_attr("DAILY_LEDGER_FILE", DAILY_LEDGER_FILE)
    target_path = Path(ledger_path) if ledger_path is not None else default_ledger
    if not target_path.exists():
        return []
    today_iso = date_str or os_mod.getenv("REPORT_DATE") or dt_cls.now().strftime("%Y-%m-%d")
    try:
        base_dt = dt_cls.strptime(today_iso, "%Y-%m-%d")
    except ValueError:
        base_dt = dt_cls.now()
    cutoff = (base_dt - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        data = json.loads(target_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    out: list[tuple[str, list[str]]] = []
    for d in sorted(data.keys(), reverse=True):
        if not isinstance(d, str) or d >= today_iso or d < cutoff:
            continue
        bucket = data.get(d)
        if not isinstance(bucket, dict):
            continue
        info = bucket.get(bot_name)
        if isinstance(info, dict):
            heads = [h for h in (info.get("headlines") or []) if isinstance(h, str) and h.strip()]
            if heads:
                out.append((d, heads))
    return out


def format_recent_self_headlines(
    bot_name: str,
    *,
    days: int = 3,
    date_str: str | None = None,
    ledger_path: Path | None = None,
) -> str:
    """将本 Bot 过去 N 天已播标题格式化为上下文提醒块，拦截 TLDR 隔日重推与 ICYMI 冷饭。"""
    recent = bu_attr("load_recent_bot_headlines", load_recent_bot_headlines)(
        bot_name, days=days, date_str=date_str, ledger_path=ledger_path
    )
    if not recent:
        return ""
    lines = [
        "=== RECENT_SELF_HEADLINES_BEGIN ===",
        f"【本栏目过去 {days} 天已播过的话题 —— 严防换源/ICYMI 隔日自重复】",
        "规则：若本次素材与下方过去几天已播话题属于同一事件/同一开源发布（例如 TLDR 次日换媒体链接重推，或作者发 ICYMI 二次转发旧发布），且没有实质性新版本、新基准或重大进展，**直接跳过不要再报**；确有重大新进展则写独立自洽标题（禁用「后续：」前缀）并在首句半句带过前情。",
    ]
    for d, heads in recent:
        lines.append(f"- {d}：{' ； '.join(heads)}")
    lines.append("=== RECENT_SELF_HEADLINES_END ===")
    return "\n".join(lines)
