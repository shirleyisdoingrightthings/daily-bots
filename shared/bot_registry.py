"""
bot_registry.py — Daily Bots 统一注册表与 run.jsonl 解析器。

由 run.py 与 shared/notion_reconcile.py 共用，作为 5 个现役 Bot 元数据、别名与 Notion 信源映射的唯一真相源。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

BOTS: dict[str, dict] = {
    "ai-news": {
        "aliases": ("ai-daily-news-bot", "AI Daily News Bot", "news", "ai-daily"),
        "dir": "AI Daily News Bot",
        "bot_id": "ai-daily-news-bot",
        "notion_source": "🤖 AI 产业日报",
        "display": "AI Daily News Bot",
        "schedule": "Daily 09:00 (AI 3-in-1 Stage 1/3)",
        "script": "daily_report.py",
        "drafts": ["logs/report_draft.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"无有效新闻",
        "no_news_msg": "今天无有效新闻，未出稿（非故障）",
        "stale_key": "rss_stale_sources",
        "zero_key": "rss_zero_sources",
        "min_metrics": [("rss_kept", 3, "本次日报仅保留 {val} 条新闻，请检查 RSS 源")],
    },
    "ai-builder": {
        "aliases": ("ai-builder-bot", "builder", "x-builder"),
        "dir": "ai-builder-bot",
        "bot_id": "ai-builder-bot",
        "notion_source": "🔥 X 热点 & AI Builder",
        "display": "X Hotspots & AI Builder Bot",
        "schedule": "Daily 09:00 (AI 3-in-1 Stage 2/3)",
        "script": "builder_report.py",
        "drafts": ["logs/report_draft.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"没有可用的新推文",
        "no_news_msg": "今天 X List 窗口内没有可用新推文，未出稿（非故障）",
        "stale_key": "",
        "zero_key": "",
        "min_metrics": [("tweets", 5, "本次仅 {val} 条推文，请检查 X List 与 twitterapi.io Key 状态")],
    },
    "github-hn": {
        "aliases": ("github-hn-bot", "gh-hn", "github"),
        "dir": "github-hn-bot",
        "bot_id": "github-hn-bot",
        "notion_source": "🐙 GitHub & HN",
        "display": "GitHub Trending & HN Bot",
        "schedule": "Daily 09:00 (AI 3-in-1 Stage 3/3)",
        "script": "github_hn_report.py",
        "drafts": ["logs/report_draft.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"均未抓到有效条目",
        "no_news_msg": "今天未抓到有效条目，未出稿",
        "stale_key": "",
        "zero_key": "",
        "min_metrics": [
            ("gh_count", 3, "本次 GitHub Trending 仅抓到 {val} 个项目，请检查页面结构"),
            ("hn_count", 3, "本次 Hacker News 仅抓到 {val} 条热帖，请检查 Algolia/Firebase API"),
        ],
    },
    "us-stock": {
        "aliases": ("us-stock-bot", "us stock bot", "us"),
        "dir": "us stock bot",
        "bot_id": "us-stock-bot",
        "notion_source": "🗽 美股与加密",
        "display": "US Stock & Crypto Bot",
        "schedule": "Tue-Sat 09:05 (Market Chain Stage 1/2)",
        "script": "stock_report.py",
        "drafts": ["logs/report_market.txt", "logs/report_news.txt"],
        "catchup_from": 10,
        "no_news_pattern": r"无有效新闻|休市|无新场次|SKIP_NO_NEW_SESSION",
        "no_news_msg": "今日美股休市或无有效新场次，未出稿（非故障）",
        "stale_key": "rss_stale_sources",
        "zero_key": "rss_zero_sources",
        "min_metrics": [("rss_kept", 3, "本次仅保留 {val} 条新闻，请检查 RSS 源")],
        "check_spx": True,
    },
    "a-share": {
        "aliases": ("a-share-bot", "cn"),
        "dir": "a-share-bot",
        "bot_id": "a-share-bot",
        "plist_fallbacks": ("cn-hk-stock-bot",),  # 兼容既有本地凭据 plist 命名
        "notion_source": "🇨🇳 A股",
        "display": "China A-Share Bot",
        "schedule": "Mon-Fri 09:05 Premarket (Stage 2/2) & 16:15 Close",
        "script": "a_share_report.py",
        "drafts": ["logs/report_cn.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"周末非交易日|今日休市|法定节假日",
        "no_news_msg": "今日非交易日或非本场次窗口，正常跳过",
        "stale_key": "",
        "zero_key": "",
        "min_metrics": [],
    },
}

AI_CHAIN_ORDER = ("ai-news", "ai-builder", "github-hn")

# 派生映射（供 notion_reconcile.py 按目录名与短别名查表）
BOT_SPECS: dict[str, dict[str, str]] = {
    spec["dir"]: {"source": spec["notion_source"]}
    for spec in BOTS.values()
}

BOT_ALIASES: dict[str, str] = {}
for _key, _spec in BOTS.items():
    BOT_ALIASES[_key.lower()] = _spec["dir"]
    for _alias in _spec["aliases"]:
        if _alias != _spec["dir"]:
            BOT_ALIASES[_alias.lower()] = _spec["dir"]


def resolve_bot(name: str) -> tuple[str, dict]:
    low = (name or "").strip().lower()
    for key, spec in BOTS.items():
        if low == key.lower() or low in {a.lower() for a in spec["aliases"]}:
            return key, spec
    valid = ", ".join(BOTS.keys())
    raise SystemExit(f"ERROR: 未知 Bot '{name}'。可选值: {valid}")


def resolve_bot_filter(raw: str | None) -> str | None:
    if not raw:
        return None
    if raw in BOT_SPECS:
        return raw
    low = raw.strip().lower()
    if low in BOT_ALIASES:
        return BOT_ALIASES[low]
    for k in BOT_SPECS:
        if k.lower() == low:
            return k
    return raw


def load_jsonl_rows(jsonl_path: Path | str) -> list[dict]:
    p = Path(jsonl_path)
    if not p.is_file():
        return []
    rows: list[dict] = []
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except Exception:
            continue
    # The detached child may finish before the parent logs the Feishu delivery.
    # Resolve by attempt, retaining the parent row's business date and session.
    completed = {row["notion_attempt"]: row for row in rows
                 if row.get("status") == "ARCHIVE" and isinstance(row.get("notion_attempt"), str)
                 and isinstance(row.get("notion_ok"), bool)}
    parent_attempts = {
        row["notion_attempt"] for row in rows
        if row.get("status") == "OK" and isinstance(row.get("notion_attempt"), str)
    }
    deliveries = []
    now = time.time()
    for row in rows:
        if row.get("status") == "ARCHIVE":
            continue
        if row.get("status") == "ARCHIVE_PENDING":
            if row.get("notion_attempt") in parent_attempts:
                continue
            row["status"] = "OK"
            row["archive_only"] = True
        if row.get("notion_async"):
            attempt = row.get("notion_attempt")
            result = completed.get(attempt) if isinstance(attempt, str) else None
            started = row.get("notion_started_at")
            if result:
                for key in ("notion_ok", "notion_err", "notion_url"):
                    row[key] = result.get(key)
            elif (not isinstance(attempt, str) or not isinstance(started, (int, float))
                  or not 0 < started <= now + 60 or now - started >= 30 * 60):
                # A worker killed before logging (or an optimistic legacy row)
                # has no confirmed result. Reconcile can replay the local archive.
                row.update(notion_ok=False, notion_err="后台归档缺少完成记录")
        deliveries.append(row)
    return deliveries


def notion_status_for_dates(rows: list[dict], dates: set[str]) -> dict:
    """Latest result for each report delivered or dated within the window."""
    states = {}
    for row in rows:
        if row.get("status") != "OK" or "notion_ok" not in row:
            continue
        delivery_day = str(row.get("ts") or "")[:10]
        report_day = str(row.get("notion_date") or delivery_day)[:10]
        key = (report_day, str(row.get("session") or ""))
        if report_day in dates or key in states or (delivery_day in dates and not row.get("reconciled")):
            states[key] = row
    return states
