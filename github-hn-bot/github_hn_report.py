#!/usr/bin/python3
"""
GitHub Trending & Hacker News 早报

作为每日 09:00 `ai-daily` 三合一串行流水线的第 3 棒（1. AI 产业日报 → 2. X 热点 & AI Builder → 3. GitHub & HN）运行，
自动读取近 4 天跨 Bot 共享账本做去重，由 AI 写稿后推送飞书并同步归档至 Notion。
- 周一至周六（或 --since daily）：抓取 GitHub Daily 飙升榜（新星优先 + 熟面孔折叠）+ Hacker News 24h 热榜 Top 8，输出 === FETCH_OK ===
- 周日（或 --since weekly）：抓取 GitHub Weekly 周趋势榜 + Hacker News 24h 热榜 Top 8，输出 === WEEKLY_OK ===

跨天重复处理规则：
- 本地原子维护 logs/seen_history.json（记录过去 30 天**实际推送出稿**的仓库与 HN 帖子及其首次推送日期，绝不写入未发布的候选池条目）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from functools import partial
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
from bot_utils import (
    X_POST_RE,
    already_ran_today,
    archive_and_sync_notion,
    atomic_json_update,
    atomic_json_write,
    bot_now,
    validate_raw_cache,
    deliver_report,
    emit_fetch_output,
    format_ledger_context,
    load_daily_ledger,
    make_logger,
    make_pending_saver,
    parallel_map,
    proxy_ok,
    record_daily_ledger,
    redact_secrets,
    send_feishu,
)

import sources
from sources import url_key

BASE = Path(__file__).parent
LOG_FILE = BASE / "logs" / "run.log"
JSONL_FILE = BASE / "logs" / "run.jsonl"
LOG_FILE.parent.mkdir(exist_ok=True)
ARCHIVE_DIR = BASE / "logs" / "archive"
ARCHIVE_DIR.mkdir(exist_ok=True)

CACHE_FILE = BASE / "pending_messages.json"
DRAFT_FILE = BASE / "logs" / "report_draft.txt"
FETCH_META = BASE / "logs" / "fetch_meta.json"
RAW_CACHE = BASE / "logs" / "raw_cache.json"
LAST_CONTEXT = BASE / "logs" / "last_context.txt"
SEEN_HISTORY = BASE / "logs" / "seen_history.json"
HISTORY_KEEP_DAYS = 30

FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", "")

write_log = make_logger(LOG_FILE, JSONL_FILE)
save_pending = make_pending_saver(CACHE_FILE)
_PROXY = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
os.environ.setdefault("HTTP_PROXY", _PROXY or "")
os.environ.setdefault("HTTPS_PROXY", _PROXY or "")


def _proxy_ok() -> bool:
    global _PROXY
    ok, _PROXY = proxy_ok(_PROXY, None)
    return ok


def load_seen_history(path: Path) -> dict[str, str]:
    """读取历史已推送记录，返回 {url_key: 'MM月DD日'}（仅含今天之前的记录）。"""
    now = bot_now(dt_cls=datetime)
    today_iso = now.strftime("%Y-%m-%d")
    cutoff_iso = (now - timedelta(days=HISTORY_KEEP_DAYS)).strftime("%Y-%m-%d")
    result: dict[str, str] = {}
    if not path.exists():
        return result
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return result
        for k, v in data.items():
            if isinstance(v, dict):
                iso_d = v.get("iso_date", "")
                disp_d = v.get("display_date", "")
                nk = url_key(k)
                if nk and iso_d and iso_d >= cutoff_iso and iso_d < today_iso and disp_d:
                    result[nk] = disp_d
    except Exception:
        pass
    return result


def record_seen_history(path: Path, urls: list[str]) -> int:
    """将本次实际成功推送的 URL 原子加锁记录到 seen_history.json。若此前已有记录，保留最早推送日期。"""
    now = bot_now(dt_cls=datetime)
    today_iso = now.strftime("%Y-%m-%d")
    today_disp = f"{now.month}月{now.day}日"
    cutoff_iso = (now - timedelta(days=HISTORY_KEEP_DAYS)).strftime("%Y-%m-%d")

    def _mutate(raw):
        data: dict[str, dict[str, str]] = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, dict) and v.get("iso_date", "") >= cutoff_iso:
                    nk = url_key(k)
                    if nk:
                        data[nk] = v
        for u in urls:
            k = url_key(u)
            if not k:
                continue
            if k not in data:
                data[k] = {
                    "iso_date": today_iso,
                    "display_date": today_disp,
                    "last_iso_date": today_iso,
                }
            else:
                data[k]["last_iso_date"] = today_iso
        return data

    try:
        saved = atomic_json_update(path, _mutate, indent=2)
        return len(saved)
    except Exception as exc:
        print(f"  [WARN] seen_history.json 写入失败（不影响主流程）：{exc}", file=sys.stderr)
        return 0


def _resolve_since(since_override: str | None = None, now: datetime | None = None) -> str:
    cur = now or bot_now(dt_cls=datetime)
    since = (since_override or os.getenv("GH_TRENDING_SINCE", "")).strip().lower()
    if since not in ("daily", "weekly"):
        since = "weekly" if cur.weekday() == 6 else "daily"
    return since


def _collect_raw_payload(
    since: str,
    *,
    hn_limit: int = 12,
    today_ledger_urls: set[str] | None = None,
    today_ledger_x_ids: set[str] | None = None,
) -> dict:
    now = bot_now(dt_cls=datetime)
    seen = load_seen_history(SEEN_HISTORY)
    gh_limit = 10 if since == "daily" else 12
    ledger_urls = today_ledger_urls or set()
    ledger_x_ids = today_ledger_x_ids or set()

    print(
        f"📡 正在并发抓取 GitHub Trending (since={since}, 新星优先) 与 Hacker News (Best+Top) Top 8...",
        file=sys.stderr,
    )

    gh_data: dict = {
        "since": since,
        "url": f"https://github.com/trending?since={since}",
        "repos": [],
        "fresh_repos": [],
        "recurring_repos": [],
        "raw_count": 0,
    }
    hn_data: dict = {"items": [], "raw_count": 0}

    jobs = [
        partial(sources.fetch_github_trending, since=since, limit=gh_limit, seen_history=seen),
        partial(sources.fetch_hn_top8, window_h=36, limit=hn_limit, seen_history=seen,
                today_ledger_urls=ledger_urls, today_ledger_x_ids=ledger_x_ids),
    ]
    errors = {}

    def failed(job, exc):
        errors[job] = str(exc)
        label = "GitHub Trending" if job is jobs[0] else "Hacker News"
        print(f"  ⚠️ {label} 抓取异常：{exc}", file=sys.stderr)

    gh, hn = parallel_map(lambda job: job(), jobs, max_workers=2, total_timeout=45, on_error=failed)
    gh_data = gh if gh is not None else gh_data
    hn_data = hn if hn is not None else hn_data
    gh_err = errors.get(jobs[0], "")
    hn_err = errors.get(jobs[1], "")

    return {
        "date_str": now.strftime("%Y-%m-%d"),
        "fetched_at": now.isoformat(),
        "fetched_at_ts": time.time(),
        "since": since,
        "gh_data": gh_data,
        "hn_data": hn_data,
        "gh_err": gh_err,
        "hn_err": hn_err,
    }


def _render_from_payload(
    payload: dict,
    *,
    ledger: dict | None = None,
    today_ledger: dict | None = None,
    now: datetime | None = None,
) -> int:
    cur = now or bot_now(dt_cls=datetime)
    today_str = f"{cur.year}年{cur.month}月{cur.day}日"
    since = str(payload.get("since") or "daily")
    gh_data = payload.get("gh_data") or {}
    hn_data = payload.get("hn_data") or {}
    gh_err = str(payload.get("gh_err") or "")
    hn_err = str(payload.get("hn_err") or "")

    ledger_was_none = ledger is None
    if ledger is None:
        ledger = load_daily_ledger(days=4, exclude_bot="🐙 GitHub & HN")
    if today_ledger is not None:
        today_only_ledger = today_ledger
    elif ledger_was_none:
        today_only_ledger = load_daily_ledger(
            date_str=ledger.get("date"), days=1, exclude_bot="🐙 GitHub & HN"
        )
    else:
        today_only_ledger = ledger
    today_ledger_urls = ledger["urls"]
    today_ledger_x_ids = ledger["x_status_ids"]
    strict_today_urls = today_only_ledger["urls"]
    strict_today_x_ids = today_only_ledger["x_status_ids"]

    repos = gh_data.get("repos") or []
    fresh_repos = gh_data.get("fresh_repos") if "fresh_repos" in gh_data else [r for r in repos if not r.get("prev_date")]
    recurring_repos = gh_data.get("recurring_repos") if "recurring_repos" in gh_data else [r for r in repos if r.get("prev_date")]

    raw_hn_items = [dict(it) for it in (hn_data.get("items") or []) if isinstance(it, dict)]
    for item in raw_hn_items:
        ext_u = item.get("url") or ""
        hn_u = item.get("hn_url") or ""
        m_x = X_POST_RE.search(ext_u)
        x_id_hit = bool(m_x and m_x.group(2) in today_ledger_x_ids)
        strict_x_hit = bool(m_x and m_x.group(2) in strict_today_x_ids)
        uk_ext = url_key(ext_u) if ext_u else ""
        uk_hn = url_key(hn_u) if hn_u else ""
        in_strict_today = (
            (bool(uk_ext) and uk_ext in strict_today_urls)
            or (bool(uk_hn) and uk_hn in strict_today_urls)
            or strict_x_hit
        )
        orig_in_today = bool(item.get("in_today_ledger"))
        in_any_ledger = (
            orig_in_today
            or (bool(uk_ext) and uk_ext in today_ledger_urls)
            or (bool(uk_hn) and uk_hn in today_ledger_urls)
            or x_id_hit
        )
        item["in_today_ledger"] = in_any_ledger
        item["in_strict_today_ledger"] = in_strict_today or orig_in_today
    ledger_overlap_cnt = sum(1 for it in raw_hn_items[:8] if it.get("in_today_ledger"))
    hn_items = raw_hn_items[:min(8 + ledger_overlap_cnt, 12)]

    if not repos and not hn_items:
        write_log("WARN", "GitHub Trending 与 Hacker News 均未抓到有效条目")
        emit_fetch_output(["=== NO_DATA ==="], LAST_CONTEXT)
        return 0

    if not repos:
        write_log("WARN", f"GitHub Trending 单源降级为空（{gh_err or '解析0条'}），继续输出 HN")
    if not hn_items:
        write_log("WARN", f"Hacker News 单源降级为空（{hn_err or 'API返回0条'}），继续输出 GitHub")

    marker = "=== WEEKLY_OK ===" if since == "weekly" else "=== FETCH_OK ==="
    out: list[str] = [
        marker,
        "=== CONTEXT_BEGIN ===",
        f"今天日期：{today_str}",
        f"榜单模式：{'GitHub Weekly 本周趋势榜 + Hacker News (Best+Top) 热榜 Top 8' if since == 'weekly' else 'GitHub Daily 今日飙升榜（新星优先） + Hacker News (Best+Top) 热榜 Top 8'}",
        f"GitHub 源地址：{gh_data.get('url') or f'https://github.com/trending?since={since}'}",
    ]
    if not repos:
        out.append("⚠️ 【单源降级声明】今日 GitHub Trending 抓取失败/为空，写稿时请如实注明「今日 GitHub Trending 暂不可用」，严禁编造仓库。")
    if not hn_items:
        out.append("⚠️ 【单源降级声明】今日 Hacker News API 抓取失败/为空，写稿时请如实注明「今日 Hacker News 暂不可用」，严禁编造热帖。")

    ledger_block = format_ledger_context(exclude_bot="🐙 GitHub & HN")
    if ledger_block:
        out.extend(["", ledger_block])

    out.extend([
        "",
        "==========================================",
        f"【第一部分：GitHub Trending ({since.upper()}) · 今日新面孔 {len(fresh_repos)} 个 + 持续霸榜熟面孔 {len(recurring_repos)} 个】",
        "==========================================",
    ])

    repeat_repos = len(recurring_repos)
    if fresh_repos:
        out.append("\n>>> 🆕 新上榜项目（场景定位放标题括号内，删除适用建议行；正文合并为 1–2 段自然整段讲透功能与个人 Build 姿势/劝退，禁用 bullet 与固定模板标签）")
        for r in fresh_repos:
            rk = url_key(r["url"])
            in_strict = rk in strict_today_urls
            in_ledger = rk in today_ledger_urls
            tag_note = f"（来源：{r['source_tag']}）" if r.get("source_tag") else ""
            if in_strict:
                status_str = "🔁 今日 09:00 前序 AI 日报已播（建议 1 句话简述并注明详见今日前序日报）"
            elif in_ledger:
                status_str = "🔁 近 3 日前序 AI 日报已播（优先仅补充新进展，或 1 句话简述注明「详见近日 AI 日报」）"
            else:
                status_str = f"🆕 首次上榜{tag_note}"
            if in_ledger:
                repeat_repos += 1
            out.append(f"\n[GitHub 新星 #{r['rank']}] {r['repo']}")
            out.append(f"- 链接：{r['url']}")
            out.append(f"- 状态：{status_str}")
            out.append(f"- 语言：{r['language']} | 总 Star：{r['total_stars']} | Fork：{r['forks']} | 周期增量：{r['period_stars']}")
            out.append(f"- 官方简介：{r['description'] or '（无简介）'}")
            if r.get("readme_excerpt"):
                out.append(f"- README 详情摘录：{r['readme_excerpt']}")

    if recurring_repos:
        out.append("\n>>> 🔁 持续霸榜熟面孔（请统一收进「🔁 持续霸榜熟面孔」或周榜「🔥 持续霸榜」区块，每条 1 句话简述并注明首次推送日期，绝不反复写长文）")
        for r in recurring_repos:
            out.append(
                f"- {r['repo']} | {r['url']} | 语言：{r['language']} | 总 Star：{r['total_stars']} | 周期增量：{r['period_stars']} | 首次推送：{r['prev_date']} | 简介：{r['description'] or '（无简介）'}"
            )

    out.extend([
        "",
        "==========================================",
        f"【第二部分：Hacker News (Best高赞 + Top实时热议) 候选池 Top {len(hn_items)}（从中精选 Top 8，若遇今日前序已播条目优先用下方备选新帖递补或 1 句话折叠）】",
        "==========================================",
    ])

    repeat_hn = 0
    hn_url_pairs: dict[str, list[str]] = {}
    for idx, item in enumerate(hn_items, 1):
        if item.get("prev_date"):
            status_str = f"🔁 重复在榜（首次见于 {item['prev_date']} 推送）"
            repeat_hn += 1
        elif item.get("in_strict_today_ledger"):
            status_str = "🔁 今日 09:00 前序 AI 日报已播（优先用下方备选新帖替换，或 1 句话简述注明「详见今日 AI 日报」）"
            repeat_hn += 1
        elif item.get("in_today_ledger"):
            status_str = "🔁 近 3 日前序 AI 日报已播（优先用下方备选新帖替换，或 1 句话简述注明「详见近日 AI 日报」）"
            repeat_hn += 1
        else:
            status_str = "🆕 首次上榜"
        out.append(f"\n[HN #{idx}] {item['title']}")
        out.append(f"- 原文链接：{item['url']}")
        out.append(f"- HN 讨论串：{item['hn_url']}")
        out.append(f"- 榜单来源：{item.get('badge', '热榜')}")
        out.append(f"- 状态：{status_str}")
        out.append(f"- 热度：{item['points']} points | {item['num_comments']} 条评论 | 发布者：{item['author']}")
        if item.get("article_excerpt"):
            out.append(f"- 原文内容摘要：{item['article_excerpt']}")
        if item.get("top_comments"):
            out.append("- 评论区高赞观点：")
            for c in item["top_comments"]:
                out.append(f"  * {c}")
        else:
            out.append("- 评论区高赞观点：（暂未抓到实质性评论；严禁编造评论内容，也严禁写“相关讨论见 HN 评论区”等空泛套话）")
        pair = [item["hn_url"], item["url"]]
        for u in pair:
            uk = url_key(u)
            if uk:
                hn_url_pairs[uk] = pair

    out.append("=== CONTEXT_END ===")

    meta = {
        "date_str": cur.strftime("%Y-%m-%d"),
        "fetch_date": cur.strftime("%Y-%m-%d"),
        "log_summary": f"GitHub({since}) 新{len(fresh_repos)}+熟{len(recurring_repos)} + HN候选{len(hn_items)}条(含重{repeat_hn})",
        "metrics": {
            "since": since,
            "gh_count": len(repos),
            "gh_fresh": len(fresh_repos),
            "gh_repeat": repeat_repos,
            "hn_count": len(hn_items),
            "hn_repeat": repeat_hn,
            "hn_url_pairs": hn_url_pairs,
        },
    }
    atomic_json_write(FETCH_META, meta, indent=2)
    emit_fetch_output(out, LAST_CONTEXT)
    return 0


def _is_raw_cache_valid(cache_data: object, today_iso: str, expected_since: str) -> tuple[bool, str]:
    return validate_raw_cache(
        cache_data, today_iso, {"gh_data": dict, "hn_data": dict}, identity={"since": expected_since},
    )


def run_fetch(since_override: str | None = None) -> int:
    if already_ran_today(LOG_FILE):
        emit_fetch_output(["=== SKIP_ALREADY_RAN ==="], LAST_CONTEXT)
        return 0

    if not _proxy_ok():
        write_log("WARN", f"代理不可用（{_PROXY}），跳过抓取")
        emit_fetch_output(["=== SKIP_PROXY ==="], LAST_CONTEXT)
        return 0

    since = _resolve_since(since_override)
    ledger = load_daily_ledger(days=4, exclude_bot="🐙 GitHub & HN")
    payload = _collect_raw_payload(
        since,
        hn_limit=8,
        today_ledger_urls=ledger["urls"],
        today_ledger_x_ids=ledger["x_status_ids"],
    )
    return _render_from_payload(payload, ledger=ledger)


def run_raw_fetch(since_override: str | None = None) -> int:
    """仅执行网络抓取并原子落盘 raw_cache.json（预设 HN 12 条候选以备后续账本去重递补）。"""
    if already_ran_today(LOG_FILE):
        emit_fetch_output(["=== SKIP_ALREADY_RAN ==="], LAST_CONTEXT)
        return 0

    if not _proxy_ok():
        write_log("WARN", f"代理不可用（{_PROXY}），跳过抓取")
        emit_fetch_output(["=== SKIP_PROXY ==="], LAST_CONTEXT)
        return 0

    since = _resolve_since(since_override)
    payload = _collect_raw_payload(since, hn_limit=12)
    atomic_json_write(RAW_CACHE, payload, indent=2)

    repos = (payload.get("gh_data") or {}).get("repos") or []
    hn_items = (payload.get("hn_data") or {}).get("items") or []
    if not repos and not hn_items:
        write_log("WARN", "GitHub Trending 与 Hacker News 均未抓到有效条目")
        emit_fetch_output(["=== NO_DATA ==="], LAST_CONTEXT)
        return 0

    print(f"=== RAW_FETCH_OK === GitHub({since}) {len(repos)} 个 + HN 候选 {len(hn_items)} 条")
    return 0


def run_render(since_override: str | None = None) -> int:
    """读取 logs/raw_cache.json 与实时共享账本，在本地组装 last_context.txt 与 fetch_meta.json。"""
    if already_ran_today(LOG_FILE):
        emit_fetch_output(["=== SKIP_ALREADY_RAN ==="], LAST_CONTEXT)
        return 0

    now = bot_now(dt_cls=datetime)
    since = _resolve_since(since_override, now=now)
    today_iso = now.strftime("%Y-%m-%d")

    cache_data = None
    reason = "缓存文件不存在"
    if RAW_CACHE.is_file():
        try:
            cache_data = json.loads(RAW_CACHE.read_text(encoding="utf-8"))
            ok, reason = _is_raw_cache_valid(cache_data, today_iso, since)
        except Exception as exc:
            ok, reason = False, f"缓存解析失败: {exc}"
    else:
        ok = False

    if not ok or cache_data is None:
        print(f"[render] raw_cache 不可用 ({reason})，回退至完整 fetch...", file=sys.stderr)
        return run_fetch(since_override=since_override)

    return _render_from_payload(cache_data, now=now)


def run_send(since_override: str | None = None) -> int:
    def _resolve_report_type(meta: dict) -> str:
        since = (
            since_override
            or os.getenv("GH_TRENDING_SINCE", "").strip().lower()
            or str(meta.get("metrics", {}).get("since", "")).strip().lower()
        )
        if since not in ("daily", "weekly"):
            since = "weekly" if bot_now(dt_cls=datetime).weekday() == 6 else "daily"
        return "周盘点" if since == "weekly" else "日报"

    def _after_send(_report: str, hrefs: list[str], meta: dict, _doc_date: str) -> None:
        # 仅记录实际出现在成稿中的 hrefs 及其配对的 HN/外链 URL，绝不把未发布的备选池 #9-#12 污染进 seen_history.json
        hn_url_pairs = meta.get("metrics", {}).get("hn_url_pairs", {}) or {}
        published_urls: list[str] = []
        for u in hrefs:
            published_urls.append(u)
            uk = url_key(u)
            if uk in hn_url_pairs:
                published_urls.extend(hn_url_pairs[uk])

        total_seen = record_seen_history(SEEN_HISTORY, published_urls)
        print(f"  ✓ 已更新跨天在榜记忆库（仅记实发条目，档案共 {total_seen} 条 URL）", file=sys.stderr)

    return deliver_report(
        DRAFT_FILE,
        log_file=LOG_FILE,
        cache_file=CACHE_FILE,
        fetch_meta=FETCH_META,
        webhook=FEISHU_WEBHOOK,
        source_name="🐙 GitHub & HN",
        write_log=write_log,
        save_pending=save_pending,
        expected_title_markers=("GitHub", "Hacker News"),
        require_hrefs=True,
        require_x_links=False,
        report_type=_resolve_report_type,
        archive_dir=ARCHIVE_DIR,
        exclude_meta_metric_keys=("track_urls", "hn_url_pairs"),
        on_after_send=_after_send,
        already_ran_today_fn=already_ran_today,
        send_feishu_fn=lambda txt: send_feishu(txt, FEISHU_WEBHOOK),
        archive_and_sync_notion_fn=archive_and_sync_notion,
        record_daily_ledger_fn=record_daily_ledger,
        now_fn=lambda: bot_now(dt_cls=datetime),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="GitHub Trending & Hacker News 早报")
    parser.add_argument("--mode", choices=["fetch", "raw-fetch", "render", "send"], required=True)
    parser.add_argument("--since", choices=["daily", "weekly"], default=None,
                        help="强制指定 GitHub Trending 时间跨度（默认周一至周六 daily，周日 weekly）")
    args = parser.parse_args()
    if args.mode == "fetch":
        return run_fetch(since_override=args.since)
    if args.mode == "raw-fetch":
        return run_raw_fetch(since_override=args.since)
    if args.mode == "render":
        return run_render(since_override=args.since)
    return run_send(since_override=args.since)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        err = redact_secrets(traceback.format_exc().strip().splitlines()[-1])
        write_log("FAIL", err)
        raise
