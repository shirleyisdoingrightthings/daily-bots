#!/usr/bin/python3
"""
AI Builder 日报

每天把自建 X List 中一线 AI builder（研究员 / 创始人 / 产品 / 工程）本人发的推文整理成一份
播报，**每条话题都带原推直链**，由 AI 定时任务写稿后推送到飞书并归档至 Notion。本脚本只负责取材与推送，
不含写稿用的第三方大模型 API。

五种运行模式（--mode）：
- fetch       ：通过 twitterapi.io 拉取自建 X List 过去 24h 原创与引用推文 → 落盘 logs/last_context.txt
- raw-fetch   ：仅拉取 X List 原始推文与正文并原子落盘 logs/raw_cache.json（供并行预抓取）
- render      ：基于 logs/raw_cache.json 与实时共享账本本地过滤组装 logs/last_context.txt（过期则回退 fetch）
- send        ：读取写好的稿子文件 → 清洗 HTML → 推送飞书 + 同步 Notion + 写日志
- archive-only：读取写好的稿子文件 → 清洗 HTML → 仅归档本地与 Notion + 写日志（不推飞书）
- test-list   ：只读测试 X List 与数据源连通性，不写 run.log 或 last_context.txt

写稿规范在同目录 prompt.md，由 Antigravity Sidecar 定时任务读取。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import traceback
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
from twitterapi_content import (
    _twitterapi_url_pairs,
    _expand_text_twitterapi,
    _extract_ext_urls_twitterapi,
    _has_x_article_twitterapi,
    _extract_article_text_twitterapi,
    _format_tweet_text_twitterapi,
)
from bot_utils import (already_ran_today, load_sent_urls, url_key,
                       make_logger, make_pending_saver, proxy_ok,
                       emit_fetch_output, send_x_linked_report,
                       get_thread_session, atomic_json_write, validate_raw_cache,
                       sanitize_html, extract_hrefs, X_POST_RE,
                       extract_report_date, archive_and_sync_notion,
                       record_sent_urls, fetch_article_text,
                       load_daily_ledger, record_daily_ledger,
                       format_ledger_context,
                       format_recent_self_headlines,
                       redact_secrets)
from env_loader import build_bot_env

BASE = Path(__file__).parent
LOG_FILE = BASE / "logs" / "run.log"
JSONL_FILE = BASE / "logs" / "run.jsonl"
LOG_FILE.parent.mkdir(exist_ok=True)
CACHE_FILE = BASE / "pending_messages.json"
DRAFT_FILE = BASE / "logs" / "report_draft.txt"
FETCH_META = BASE / "logs" / "fetch_meta.json"
RAW_CACHE = BASE / "logs" / "raw_cache.json"
LAST_CONTEXT = BASE / "logs" / "last_context.txt"
SENT_URLS = BASE / "logs" / "sent_urls.json"


# 每位 builder 最多进多少条，避免高频账号刷屏挤掉其他人
PER_BUILDER_CAP = int(os.getenv("BUILDER_PER_ACCOUNT_CAP", "2"))
WINDOW_H = int(os.getenv("BUILDER_WINDOW_H", "24"))
LIST_SCAN_LIMIT = int(os.getenv("BUILDER_LIST_SCAN_LIMIT", "300"))
INCLUDE_REPLIES = os.getenv("BUILDER_INCLUDE_REPLIES", "0") == "1"
MAX_CONTEXT_TWEETS = int(os.getenv("BUILDER_MAX_CONTEXT_TWEETS", "40"))
_ARTICLE_EXCERPT_CHARS = 3500
_EXT_BLOG_EXCERPT_CHARS = 1500

FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", "")

write_log = make_logger(LOG_FILE, JSONL_FILE)
save_pending = make_pending_saver(CACHE_FILE)
_PROXY = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")


def _proxy_ok() -> bool:
    """代理预检 + 端口/TUN 自愈，实现见 shared/bot_utils.proxy_ok。"""
    global _PROXY
    ok, _PROXY = proxy_ok(_PROXY, None)
    if ok and _PROXY:
        os.environ["HTTP_PROXY"] = _PROXY
        os.environ["HTTPS_PROXY"] = _PROXY
    return ok


def _load_plist_env_if_needed() -> None:
    """直接运行 test-list / archive-only 时补全环境变量，优先级与 env_loader 严格一致：
    shell env > bot/.env > plist > shared/.env > repo/.env。"""
    global _PROXY, FEISHU_WEBHOOK, PER_BUILDER_CAP, WINDOW_H, LIST_SCAN_LIMIT, INCLUDE_REPLIES, MAX_CONTEXT_TWEETS
    global _TOP_REPLY_FETCH_LIMIT, _TOP_REPLY_MIN_REPLIES
    merged = build_bot_env(BASE, "ai-builder-bot", repo_root=BASE.parent)
    for k, v in merged.items():
        if k not in os.environ:
            os.environ[k] = v
    _PROXY = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or _PROXY
    FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", FEISHU_WEBHOOK)
    PER_BUILDER_CAP = int(os.getenv("BUILDER_PER_ACCOUNT_CAP", str(PER_BUILDER_CAP)))
    WINDOW_H = int(os.getenv("BUILDER_WINDOW_H", str(WINDOW_H)))
    LIST_SCAN_LIMIT = int(os.getenv("BUILDER_LIST_SCAN_LIMIT", str(LIST_SCAN_LIMIT)))
    INCLUDE_REPLIES = os.getenv("BUILDER_INCLUDE_REPLIES", "0") == "1"
    MAX_CONTEXT_TWEETS = int(os.getenv("BUILDER_MAX_CONTEXT_TWEETS", str(MAX_CONTEXT_TWEETS)))
    _TOP_REPLY_FETCH_LIMIT = int(os.getenv("BUILDER_REPLY_THREADS", str(_TOP_REPLY_FETCH_LIMIT)))
    _TOP_REPLY_MIN_REPLIES = int(os.getenv("BUILDER_MIN_REPLIES_FOR_COMMENTS", str(_TOP_REPLY_MIN_REPLIES)))


def _iso(s: str):
    """ISO8601 或 Twitter RFC2822 时间字符串转 aware datetime；解析失败返回 None。"""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


TWITTERAPI_IO_BASE = "https://api.twitterapi.io"


def _parse_list_id(raw: str) -> int | None:
    """支持纯数字 List ID 或完整 URL（https://x.com/i/lists/<id>）。"""
    val = (raw or "").strip()
    if not val:
        return None
    if val.isdigit():
        return int(val)
    m = re.search(r"/lists/(\d+)", val)
    return int(m.group(1)) if m else None


def _twitterapi_proxies() -> dict[str, str] | None:
    if not _PROXY:
        return None
    return {"http": _PROXY, "https": _PROXY}


_TWITTERAPI_RETRY_STATUSES = {429, 500, 502, 503, 504}


def _twitterapi_get(
    path: str,
    *,
    params: dict,
    api_key: str,
    timeout: int = 25,
    max_attempts: int = 4,
) -> requests.Response:
    """带短暂重试的 twitterapi.io GET 请求，应对上游瞬时 503/429（不计费）。"""
    url = f"{TWITTERAPI_IO_BASE}{path}"
    headers = {"X-API-Key": api_key}
    proxies = _twitterapi_proxies()
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = get_thread_session().get(
                url,
                params=params,
                headers=headers,
                proxies=proxies,
                timeout=timeout,
            )
            if resp.status_code in _TWITTERAPI_RETRY_STATUSES and attempt < max_attempts:
                delay = 2 * (2 ** (attempt - 1))
                print(
                    f"  [WARN] twitterapi.io HTTP {resp.status_code}（第 {attempt}/{max_attempts} 次），{delay}s 后重试...",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_attempts:
                delay = 2 * (2 ** (attempt - 1))
                print(
                    f"  [WARN] twitterapi.io 网络异常（第 {attempt}/{max_attempts} 次）：{exc}，{delay}s 后重试...",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
            raise
    if last_exc:
        raise last_exc
    raise RuntimeError("twitterapi.io 请求失败")


_ICYMI_RE = re.compile(
    r"\b(?:icymi|in case you missed it|resurfacing|reposting|bumping this)\b",
    re.IGNORECASE,
)
_TOP_REPLY_FETCH_LIMIT = int(os.getenv("BUILDER_REPLY_THREADS", "12"))
_TOP_REPLY_MIN_REPLIES = int(os.getenv("BUILDER_MIN_REPLIES_FOR_COMMENTS", "5"))
_MAX_AUTHOR_SELF_REPLIES = 1  # 单帖作者自评最多占 1 席，强制把其余席位留给外部高赞社区回复


def _discussion_rank(row: dict) -> tuple[int, int]:
    return (-row["heat_score"], -int(row.get("likes") or 0))


def _calc_discussion_heat(row: dict) -> int:
    """参照 Hacker News 综合热度分，兼顾点赞量与评论区讨论激烈度。

    replies 权重 x12，quotes x8，retweets x3：让高赞高讨论的 builder 讨论帖自然浮到最前；
    同时对 ICYMI / 7 天内已播外链二次转发做 0.25 折降权，杜绝冷饭霸榜。"""
    likes = int(row.get("likes") or 0)
    replies = int(row.get("replies") or 0)
    retweets = int(row.get("retweets") or 0)
    quotes = int(row.get("quotes") or 0)
    score = likes + replies * 12 + retweets * 3 + quotes * 8
    if row.get("has_article"):
        score += 180
    if row.get("is_repeat_ext") or row.get("is_icymi"):
        score = int(score * 0.25)
    return score


_CROSS_AUTHOR_TARGET_CAP = 2
_QUOTE_BLOCK_SPLIT_RE = re.compile(r"\s*\[引用\s+")
_URL_STRIP_RE = re.compile(r"https?://\S+")
_MENTION_STRIP_RE = re.compile(r"(?:^|\s)\.?@[A-Za-z0-9_]+")
_ALNUM_CJK_RE = re.compile(r"[A-Za-z0-9\u4e00-\u9fff]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_REACTION_QT_RE = re.compile(
    r"^(?:agree|agreed|this is (?:incredible|amazing|huge|wild|insane|great|awesome|cool|true|so good)|"
    r"cool|nice|wow|wild|huge|true|exactly|indeed|based|interesting|congrats|congratulations|"
    r"100%|same|yep|yes|lol|lmao|great thread|must read|worth reading|check this out|"
    r"very cool|love this|so true|big if true|spot on|well said)[!.,\s:)\U00010000-\U0010ffff]*$",
    re.IGNORECASE,
)


def _strip_own_tweet_text(text: str) -> str:
    """剥除末尾拼接的 `[引用 ...]`、URL 与 @mention，提取作者自身有效表达。"""
    own = _QUOTE_BLOCK_SPLIT_RE.split(text or "", maxsplit=1)[0]
    own = _URL_STRIP_RE.sub(" ", own)
    own = _MENTION_STRIP_RE.sub(" ", own)
    return re.sub(r"\s+", " ", own).strip()


def _is_low_signal_tweet(row: dict) -> bool:
    """第一道漏斗：识别并过滤低质/纯情绪水帖，为后续硬核一手帖腾出名额。"""
    if row.get("has_article") or row.get("ext_urls"):
        return False
    own = _strip_own_tweet_text(str(row.get("text") or ""))
    cjk_cnt = len(_CJK_RE.findall(own))
    alnum_cjk_len = sum(len(m) for m in _ALNUM_CJK_RE.findall(own))
    wc = cjk_cnt + len(_WORD_RE.findall(own))
    likes = int(row.get("likes") or 0)
    replies = int(row.get("replies") or 0)

    if row.get("isQuote"):
        if cjk_cnt < 6 and alnum_cjk_len < 12 and likes < 500 and replies < 40:
            return True
        if _REACTION_QT_RE.match(own) and likes < 300 and replies < 30:
            return True
        return False

    if cjk_cnt >= 12:
        return False
    return (alnum_cjk_len < 30 or wc < 6) and likes < 1500 and replies < 100


def _is_specific_ext_url(url: str) -> bool:
    """判断外链是否指向具体文章/播客单页，避免仅共享域名首页（如 https://vercel.com）误折叠。"""
    try:
        parts = urlsplit((url or "").strip())
    except Exception:
        return False
    return len((parts.path or "").strip("/")) >= 4 or bool(parts.query)


def _apply_quality_funnel(
    raw_rows: list[dict],
    *,
    per_builder_cap: int | None = None,
    cross_author_target_cap: int = _CROSS_AUTHOR_TARGET_CAP,
) -> tuple[list[dict], dict[str, int]]:
    """四阶段低噪与多样性漏斗：低质水帖过滤 → 同作者/跨作者同源刷屏折叠 → 单作者配额限制。"""
    cap = PER_BUILDER_CAP if per_builder_cap is None else max(1, int(per_builder_cap))

    stage1: list[dict] = []
    dropped_low_signal = 0
    for r in raw_rows:
        if _is_low_signal_tweet(r):
            dropped_low_signal += 1
        else:
            stage1.append(r)

    stage1.sort(key=_discussion_rank)

    author_seen: dict[str, set[str]] = {}
    global_target_authors: dict[str, set[str]] = {}
    stage2: list[dict] = []
    dropped_cluster = 0
    for r in stage1:
        handle_l = (r.get("handle") or "").strip().lower()
        my_uk = url_key(r.get("url") or "")
        qt_uk = url_key(r.get("qt_url") or "")
        a_keys: set[str] = set()
        shared_keys: set[str] = set()
        if my_uk:
            a_keys.add(f"self:{my_uk}")
        if qt_uk:
            a_keys.add(f"qt:{qt_uk}")
            shared_keys.add(f"qt:{qt_uk}")
            if handle_l and f"/{handle_l}/status/" in qt_uk.lower():
                a_keys.add(f"self:{qt_uk}")
        for eu in (r.get("ext_urls") or []):
            if _is_specific_ext_url(eu):
                e_uk = url_key(eu)
                if e_uk:
                    a_keys.add(f"ext:{e_uk}")
                    shared_keys.add(f"ext:{e_uk}")

        seen_a = author_seen.setdefault(handle_l, set())
        if not r.get("has_article"):
            if a_keys & seen_a:
                dropped_cluster += 1
                continue
            if cross_author_target_cap > 0 and any(
                len(global_target_authors.get(tk, set()) - {handle_l}) >= cross_author_target_cap
                for tk in shared_keys
            ):
                dropped_cluster += 1
                continue

        seen_a.update(a_keys)
        for tk in shared_keys:
            global_target_authors.setdefault(tk, set()).add(handle_l)
        stage2.append(r)

    by_author_cnt: dict[str, int] = {}
    kept: list[dict] = []
    dropped_cap = 0
    for r in stage2:
        handle_l = (r.get("handle") or "").strip().lower()
        cnt = by_author_cnt.get(handle_l, 0)
        if cnt >= cap:
            dropped_cap += 1
            continue
        by_author_cnt[handle_l] = cnt + 1
        kept.append(r)

    return kept, {
        "dropped_low_signal": dropped_low_signal,
        "dropped_cluster": dropped_cluster,
        "dropped_cap": dropped_cap,
    }


def _select_diverse_context_rows(rows: list[dict], *, limit: int | None = None) -> list[dict]:
    """二波次广度优先入围：先保障每位活跃 builder 至少 1 条非冷饭高热帖，再补第 2 条与冷饭帖。"""
    max_n = MAX_CONTEXT_TWEETS if limit is None else max(0, int(limit))
    if max_n <= 0:
        return []
    if len(rows) <= max_n:
        return list(rows)

    ranked = sorted(enumerate(rows), key=lambda pair: _discussion_rank(pair[1]))
    picked_indices: set[int] = set()
    picked: list[dict] = []
    seen_handles: set[str] = set()

    for idx, r in ranked:
        if r.get("is_repeat_ext") or r.get("is_icymi"):
            continue
        hl = (r.get("handle") or "").strip().lower()
        if hl and hl in seen_handles:
            continue
        if hl:
            seen_handles.add(hl)
        picked.append(r)
        picked_indices.add(idx)
        if len(picked) >= max_n:
            break

    if len(picked) < max_n:
        for idx, r in ranked:
            if idx in picked_indices or r.get("is_repeat_ext") or r.get("is_icymi"):
                continue
            picked.append(r)
            picked_indices.add(idx)
            if len(picked) >= max_n:
                break

    if len(picked) < max_n:
        for idx, r in ranked:
            if idx in picked_indices:
                continue
            picked.append(r)
            picked_indices.add(idx)
            if len(picked) >= max_n:
                break

    picked.sort(key=_discussion_rank)
    return picked


def _pick_diverse_reply_candidates(
    rows: list[dict],
    *,
    limit: int | None = None,
    min_replies: int | None = None,
) -> list[dict]:
    """广度优先挑选深抓评论区的高讨论帖：第 1 轮每人至多 1 槽，余量在第 2 轮补第 2 槽。"""
    eff_limit = _TOP_REPLY_FETCH_LIMIT if limit is None else int(limit)
    eff_min = _TOP_REPLY_MIN_REPLIES if min_replies is None else int(min_replies)
    eligible = [
        r for r in rows
        if r.get("replies", 0) >= eff_min and not r.get("is_repeat_ext") and not r.get("is_icymi")
    ]
    picked: list[dict] = []
    picked_ids: set[int] = set()
    author_cnt: dict[str, int] = {}

    for idx, r in enumerate(eligible):
        ah = (r.get("handle") or "").lower()
        if author_cnt.get(ah, 0) >= 1:
            continue
        author_cnt[ah] = 1
        picked.append(r)
        picked_ids.add(idx)
        if len(picked) >= eff_limit:
            return picked

    for idx, r in enumerate(eligible):
        if idx in picked_ids:
            continue
        ah = (r.get("handle") or "").lower()
        if author_cnt.get(ah, 0) >= 2:
            continue
        author_cnt[ah] = author_cnt.get(ah, 0) + 1
        picked.append(r)
        if len(picked) >= eff_limit:
            break

    return picked


def _fetch_tweet_top_replies(
    tweet_id: str,
    root_handle: str,
    api_key: str,
    *,
    max_replies: int = 4,
    conversation_id: str | None = None,
) -> list[dict]:
    """通过 twitterapi.io /twitter/tweet/replies/v2 (Relevance) 拉取高赞/高价值评论区交锋。"""
    resp = _twitterapi_get(
        "/twitter/tweet/replies/v2",
        params={"tweetId": str(tweet_id), "queryType": "Relevance"},
        api_key=api_key,
        timeout=18,
        max_attempts=2,
    )
    if resp.status_code >= 400:
        return []
    payload = resp.json()
    raw_replies = (payload.get("tweets") or payload.get("replies") or []) if isinstance(payload, dict) else []
    cleaned: list[dict] = []
    seen_ids: set[str] = {str(tweet_id)}
    for item in raw_replies:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or "").strip()
        if not rid or rid in seen_ids:
            continue
        # 严格拦截 X replies/v2 混入的推广广告与“猜你喜欢”无关推文（它们 isReply=False 或 conversationId 不同）
        if not item.get("isReply") and not item.get("inReplyToId"):
            continue
        conv_id = str(item.get("conversationId") or "").strip()
        expected_conv = str(conversation_id or tweet_id).strip()
        if conv_id and conv_id not in (str(tweet_id), expected_conv):
            continue
        seen_ids.add(rid)
        author = item.get("author") or {}
        handle = (author.get("userName") or author.get("username") or "").lstrip("@").strip()
        if not handle:
            continue
        txt = _expand_text_twitterapi(
            item.get("text") or item.get("fullText") or "",
            _twitterapi_url_pairs(item),
        )
        # 剥掉开头的连续 @mention，衡量真实评论信息量
        body_no_mentions = re.sub(r"^(?:@[A-Za-z0-9_]+\s+)+", "", txt).strip()
        if len(body_no_mentions) < 20:
            continue
        likes = int(item.get("likeCount") or item.get("favoriteCount") or 0)
        reps = int(item.get("replyCount") or 0)
        is_author_self = handle.lower() == (root_handle or "").lower()
        r_score = likes * 3 + reps * 5 + (60 if is_author_self else 0) + min(len(body_no_mentions), 160) // 4
        cleaned.append({
            "handle": handle,
            "name": (author.get("name") or handle).strip(),
            "likes": likes,
            "replies": reps,
            "is_author": is_author_self,
            "text": body_no_mentions.replace("\n", " ")[:320],
            "url": f"https://x.com/{handle}/status/{rid}",
            "_score": r_score,
        })
    cleaned.sort(key=lambda d: (-d["_score"], -d["likes"]))
    # 防止作者连续自评把 4 个席位全占满（如 274 评热帖被作者自评挤空外部声音）：
    # 作者追评最多保留 _MAX_AUTHOR_SELF_REPLIES 条，其余强制优先分配给外部高赞回复
    author_reps = [d for d in cleaned if d["is_author"]][:_MAX_AUTHOR_SELF_REPLIES]
    other_reps = [d for d in cleaned if not d["is_author"]]
    picked = author_reps + other_reps[: max(0, max_replies - len(author_reps))]
    if len(picked) < max_replies:
        used_urls = {d["url"] for d in picked}
        for d in cleaned:
            if d["url"] not in used_urls:
                picked.append(d)
                used_urls.add(d["url"])
            if len(picked) >= max_replies:
                break
    picked.sort(key=lambda d: (-d["_score"], -d["likes"]))
    return [{k: v for k, v in d.items() if k != "_score"} for d in picked[:max_replies]]


def _fetch_twitterapi_article(tweet_id: str, api_key: str) -> tuple[str, str]:
    resp = _twitterapi_get(
        "/twitter/article",
        params={"tweet_id": str(tweet_id)},
        api_key=api_key,
        timeout=20,
        max_attempts=3,
    )
    resp.raise_for_status()
    payload = resp.json()
    art = payload.get("article") if isinstance(payload, dict) else None
    if not isinstance(art, dict) and isinstance(payload, dict) and (payload.get("contents") or payload.get("title")):
        art = payload
    return _extract_article_text_twitterapi(art)


def _fetch_x_list_twitterapi(
    list_id: int,
    sent_before: set,
    *,
    api_key: str,
    ledger_x_ids: set | None = None,
    enrich_details: bool = True,
    per_builder_cap: int | None = None,
) -> tuple[list, dict]:
    """通过 twitterapi.io /twitter/list/tweets 抓取公开 X List 过去 WINDOW_H 小时推文（零封号风险）。"""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=WINDOW_H)
    since_ts = int(cutoff.timestamp())

    by_author: dict[str, list[dict]] = {}
    seen_in_run: set[str] = set()
    seen_cursors: set[str] = set()
    dropped_rt = dropped_reply = dropped_old = dropped_dup = 0
    old_streak = 0
    scanned = 0
    cursor = ""
    max_pages = max(1, (LIST_SCAN_LIMIT + 19) // 20)

    for _ in range(max_pages):
        params: dict[str, str | int] = {
            "listId": str(list_id),
            "sinceTime": since_ts,
            "includeReplies": "true" if INCLUDE_REPLIES else "false",
        }
        if cursor:
            params["cursor"] = cursor

        resp = _twitterapi_get(
            "/twitter/list/tweets",
            params=params,
            api_key=api_key,
            timeout=25,
            max_attempts=4,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"twitterapi.io HTTP {resp.status_code}: {resp.text[:240]}")
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError(f"twitterapi.io 返回非 JSON 对象: {str(data)[:200]}")
        if str(data.get("status", "")).lower() == "error":
            raise RuntimeError(f"twitterapi.io 错误: {data.get('msg') or data.get('message') or data}")

        tweets = data.get("tweets") or []
        if not tweets:
            break

        stop_early = False
        for t in tweets:
            if not isinstance(t, dict):
                continue
            scanned += 1
            if scanned > LIST_SCAN_LIMIT:
                stop_early = True
                break

            t_date = _iso(str(t.get("createdAt") or ""))
            if t_date is not None and t_date < cutoff:
                dropped_old += 1
                old_streak += 1
                if old_streak >= 8:
                    stop_early = True
                    break
                continue
            old_streak = 0

            raw_text = (t.get("text") or t.get("fullText") or "").strip()
            if t.get("retweeted_tweet") or t.get("retweetedTweet") or raw_text.startswith("RT @"):
                dropped_rt += 1
                continue

            author = t.get("author") or {}
            handle = (author.get("userName") or author.get("username") or "").lstrip("@").strip()
            if not handle:
                continue

            is_reply = bool(t.get("isReply") or t.get("inReplyToId"))
            if not INCLUDE_REPLIES and is_reply:
                reply_user = (t.get("inReplyToUsername") or "").lstrip("@").strip()
                if reply_user.lower() != handle.lower():
                    dropped_reply += 1
                    continue

            t_id = str(t.get("id") or "").strip()
            if not t_id:
                continue
            url = f"https://x.com/{handle}/status/{t_id}"
            uk = url_key(url)
            if (
                uk in sent_before
                or uk in seen_in_run
                or (ledger_x_ids and t_id in ledger_x_ids)
            ):
                dropped_dup += 1
                continue
            seen_in_run.add(uk)

            has_art = _has_x_article_twitterapi(t)
            art_obj = t.get("article") if isinstance(t.get("article"), dict) else None
            art_title = (art_obj.get("title") or "").strip() if art_obj else ""
            art_cs = art_obj.get("contentState") if isinstance(art_obj, dict) else None
            if not isinstance(art_cs, dict) and isinstance(art_obj, dict):
                art_cs = art_obj.get("content_state")
            art_has_blocks = bool(art_obj and (art_obj.get("contents") or (isinstance(art_cs, dict) and art_cs.get("blocks"))))
            _, initial_full = _extract_article_text_twitterapi(art_obj) if art_has_blocks else ("", "")

            formatted_text = _format_tweet_text_twitterapi(t)
            ext_urls = _extract_ext_urls_twitterapi(t)
            qt_obj = t.get("quoted_tweet") or t.get("quotedTweet")
            qt_url = ""
            if isinstance(qt_obj, dict):
                q_au = (qt_obj.get("author") or {})
                q_u = (q_au.get("userName") or q_au.get("username") or "").lstrip("@").strip()
                q_id = str(qt_obj.get("id") or "").strip()
                qt_url = (qt_obj.get("url") or qt_obj.get("twitterUrl") or "").strip()
                if not qt_url and q_u and q_id:
                    qt_url = f"https://x.com/{q_u}/status/{q_id}"
            is_repeat_ext = any(url_key(u) in sent_before for u in ext_urls) or bool(
                qt_url and url_key(qt_url) in sent_before
            )
            is_icymi = bool(_ICYMI_RE.search(formatted_text))

            row_obj = {
                "id": int(t_id) if t_id.isdigit() else t_id,
                "conversation_id": str(t.get("conversationId") or t_id).strip(),
                "handle": handle,
                "name": (author.get("name") or handle).strip(),
                "bio": (author.get("description") or "").replace("\n", " ").strip()[:80],
                "url": url,
                "text": formatted_text,
                "createdAt": (t_date or now).astimezone(timezone.utc).isoformat(),
                "likes": int(t.get("likeCount") or t.get("favoriteCount") or 0),
                "retweets": int(t.get("retweetCount") or 0),
                "replies": int(t.get("replyCount") or 0),
                "quotes": int(t.get("quoteCount") or 0),
                "isQuote": bool(t.get("quoted_tweet") or t.get("quotedTweet")),
                "has_article": has_art,
                "article_title": art_title,
                "article_full_text": initial_full[:_ARTICLE_EXCERPT_CHARS] if art_has_blocks else "",
                "ext_urls": ext_urls,
                "qt_url": qt_url,
                "ext_excerpts": [],
                "top_replies": [],
                "is_repeat_ext": is_repeat_ext,
                "is_icymi": is_icymi,
            }
            row_obj["heat_score"] = _calc_discussion_heat(row_obj)
            by_author.setdefault(handle, []).append(row_obj)

        if stop_early:
            break

        next_cursor = (data.get("next_cursor") or data.get("nextCursor") or "").strip()
        has_next = bool(data.get("has_next_page", data.get("hasNextPage", bool(next_cursor))))
        if not has_next or not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    candidates: list[dict] = []
    for handle_rows in by_author.values():
        candidates.extend(handle_rows)
    rows, funnel_drops = _apply_quality_funnel(
        candidates,
        per_builder_cap=(PER_BUILDER_CAP if per_builder_cap is None else per_builder_cap),
    )
    dropped_low_signal = funnel_drops["dropped_low_signal"]
    dropped_cluster = funnel_drops["dropped_cluster"]
    dropped_cap = funnel_drops["dropped_cap"]

    enriched_articles = 0
    enriched_blogs = 0
    enriched_replies = 0
    if enrich_details and rows:
        article_rows = [r for r in rows if r.get("has_article") and not r.get("article_full_text")][:6]

        # 参照 HN 抓取评论区高赞回复：广度优先保障每位活跃 builder 先占 1 槽，余量再补第 2 槽
        reply_candidates = _pick_diverse_reply_candidates(
            rows,
            limit=_TOP_REPLY_FETCH_LIMIT,
            min_replies=_TOP_REPLY_MIN_REPLIES,
        )

        ext_tasks: list[tuple[dict, str]] = []
        seen_ext: set[str] = set()
        for r in rows:
            if r.get("is_repeat_ext"):
                continue
            for u in r.get("ext_urls") or []:
                uk = url_key(u)
                if uk and uk not in seen_ext:
                    seen_ext.add(uk)
                    ext_tasks.append((r, u))
                if len(ext_tasks) >= 8:
                    break
            if len(ext_tasks) >= 8:
                break

        if article_rows or reply_candidates or ext_tasks:
            twitter_sem = threading.Semaphore(5)

            def _fetch_article_limited(row_obj: dict):
                with twitter_sem:
                    return _fetch_twitterapi_article(str(row_obj["id"]), api_key)

            def _fetch_replies_limited(row_obj: dict):
                with twitter_sem:
                    return _fetch_tweet_top_replies(
                        str(row_obj["id"]),
                        row_obj["handle"],
                        api_key,
                        conversation_id=str(row_obj.get("conversation_id") or row_obj["id"]),
                    )

            def _fetch_ext_blog(ext_u: str):
                return fetch_article_text(ext_u, 10, _EXT_BLOG_EXCERPT_CHARS, 180)

            pool = ThreadPoolExecutor(max_workers=8)
            try:
                art_futs = [(r, pool.submit(_fetch_article_limited, r)) for r in article_rows]
                rep_futs = [(r, pool.submit(_fetch_replies_limited, r)) for r in reply_candidates]
                ext_futs = [(r, u, pool.submit(_fetch_ext_blog, u)) for r, u in ext_tasks]
                all_futs = [f for _, f in art_futs] + [f for _, f in rep_futs] + [f for _, _, f in ext_futs]
                done, not_done = concurrent.futures.wait(all_futs, timeout=45)
                for fut in not_done:
                    fut.cancel()

                for r, fut in art_futs:
                    if fut not in done:
                        print(f"  [WARN] 拉取 X Article 详情超时 ({r['url']})", file=sys.stderr)
                        continue
                    try:
                        a_title, full_art = fut.result()
                        if full_art:
                            r["article_full_text"] = full_art[:_ARTICLE_EXCERPT_CHARS]
                            if a_title and not r.get("article_title"):
                                r["article_title"] = a_title
                            enriched_articles += 1
                    except Exception as exc:
                        print(f"  [WARN] 拉取 X Article 详情失败 ({r['url']}): {exc}", file=sys.stderr)

                for r, fut in rep_futs:
                    if fut not in done:
                        print(f"  [WARN] 拉取高赞评论超时 ({r['url']})", file=sys.stderr)
                        continue
                    try:
                        reps = fut.result() or []
                        if reps:
                            r["top_replies"] = reps
                            enriched_replies += 1
                    except Exception as exc:
                        print(f"  [WARN] 拉取高赞评论失败 ({r['url']}): {exc}", file=sys.stderr)

                for r, u, fut in ext_futs:
                    if fut not in done:
                        continue
                    try:
                        txt = (fut.result() or "").strip()
                        if txt:
                            r["ext_excerpts"].append((u, txt))
                            enriched_blogs += 1
                    except Exception:
                        pass
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

    stats = {
        "backend": "twitterapi.io",
        "list_id": list_id,
        "scanned": scanned,
        "builders": len({(r.get("handle") or "").lower() for r in rows if r.get("handle")}),
        "dropped_rt": dropped_rt,
        "dropped_reply": dropped_reply,
        "dropped_old": dropped_old,
        "dropped_dup": dropped_dup,
        "dropped_low_signal": dropped_low_signal,
        "dropped_cluster": dropped_cluster,
        "dropped_cap": dropped_cap,
        "enriched_articles": enriched_articles,
        "enriched_blogs": enriched_blogs,
        "enriched_replies": enriched_replies,
        "fetched_at": now,
    }
    return rows, stats


def _fetch_x_list(
    list_id: int,
    sent_before: set,
    *,
    ledger_x_ids: set | None = None,
    enrich_details: bool = True,
    per_builder_cap: int | None = None,
) -> tuple[list, dict]:
    """通过 twitterapi.io 抓取自建 X List 过去 WINDOW_H 小时推文。"""
    api_key = (os.getenv("TWITTERAPI_IO_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "未配置 TWITTERAPI_IO_KEY：请在环境变量、.env 或 LaunchAgent plist 中填入 TWITTERAPI_IO_KEY"
        )
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "ledger_x_ids": ledger_x_ids,
        "enrich_details": enrich_details,
    }
    if per_builder_cap is not None:
        kwargs["per_builder_cap"] = per_builder_cap
    return _fetch_x_list_twitterapi(
        list_id,
        sent_before,
        **kwargs,
    )


def _format_context(rows: list[dict], stats: dict) -> str:
    """格式化输出给写稿模型的 X List 素材上下文。"""
    times = [_iso(x["createdAt"]) for x in rows]
    times = [t for t in times if t]
    span = (
        f"{min(times).strftime('%Y-%m-%d %H:%M')} ~ "
        f"{max(times).strftime('%Y-%m-%d %H:%M')} UTC"
    ) if times else "无"

    fetched_at = stats["fetched_at"]
    backend_label = stats.get("backend") or "x_list"
    shown_rows = _select_diverse_context_rows(rows, limit=MAX_CONTEXT_TWEETS)
    omitted = len(rows) - len(shown_rows)
    lines = [
        f"【抓取模式】X List 直连 / {backend_label}（List ID: {stats['list_id']}，回看窗口 {WINDOW_H}h，抓取时间 {fetched_at.strftime('%Y-%m-%d %H:%M')} UTC）",
        f"【推文实际时间区间】{span}",
        f"【本次可用推文】{len(rows)} 条（活跃 {stats['builders']} 位 builder｜"
        f"共扫描 {stats['scanned']} 条，过滤转推 {stats['dropped_rt']}、回复 {stats['dropped_reply']}、"
        f"超窗 {stats['dropped_old']}、已播/前序去重 {stats['dropped_dup']}、"
        f"低质水帖 {stats.get('dropped_low_signal', 0)}、同源刷屏 {stats.get('dropped_cluster', 0)}、单人上限 {stats.get('dropped_cap', 0)}｜"
        f"深抓评论区 {stats.get('enriched_replies', 0)} 帖、X 长文 {stats.get('enriched_articles', 0)} 篇、外链正文 {stats.get('enriched_blogs', 0)} 篇）",
        "",
        "排序规则：按综合讨论热度分（赞 + 评×12 + 转×3 + 引×8，参照 HN 高赞高讨论逻辑）由高到低排列（超额时优先保障每位活跃 builder 至少 1 条非冷饭帖入围）；互动量仅用于选题与排序，正文按写稿规范默认省略赞、评、转、引数字。",
    ]
    if omitted > 0:
        lines.append(f"（已按热度分截取前 {len(shown_rows)} 条输出，其余 {omitted} 条低热度推文已省略）")
    lines.append("")

    for i, x in enumerate(shown_rows, 1):
        when = _iso(x["createdAt"])
        when_s = when.strftime("%m-%d %H:%M UTC") if when else x["createdAt"]
        flags = []
        if x["isQuote"]:
            flags.append("[引用推]")
        if x.get("has_article"):
            flags.append("[X长文]")
        if x.get("is_repeat_ext") or x.get("is_icymi"):
            flags.append("[⚠️ 疑似 ICYMI 二次转发/外链7天内已播，无新版本或新指标请跳过]")
        flag_str = ("　" + "　".join(flags)) if flags else ""
        lines.append(f"--- {i}. @{x['handle']}（{x['name']}｜{x['bio']}）")
        lines.append(
            f"[时间] {when_s}"
            f"　[热度分] {x.get('heat_score', x['likes'])}"
            f"　[赞] {x['likes']}　[评] {x['replies']}　[转] {x['retweets']}　[引] {x.get('quotes', 0)}"
            + flag_str
        )
        lines.append(f"[原推] {x['url']}")
        lines.append(f"[正文] {x['text']}")
        if x.get("top_replies"):
            lines.append("[评论区高赞回复与交锋（按 Relevance 精选）]:")
            for rep in x["top_replies"]:
                role_tag = " [作者追评]" if rep.get("is_author") else ""
                lines.append(
                    f"  * @{rep['handle']}{role_tag}（{rep['likes']} 赞 · {rep['replies']} 评）：{rep['text']}"
                )
        if x.get("article_full_text"):
            a_title = x.get("article_title") or "X Article"
            lines.append(f"[X Article 全文摘录（《{a_title}》，直接归属上面的 [原推] 链接，正文勿另挂 x.com/i/article 链接）]:")
            lines.append(str(x["article_full_text"])[:_ARTICLE_EXCERPT_CHARS])
        for ext_u, ext_txt in x.get("ext_excerpts") or []:
            lines.append(f"[外链技术博客/文档链接] {ext_u}")
            lines.append(f"[外链正文摘录]:\n{str(ext_txt)[:_EXT_BLOG_EXCERPT_CHARS]}")
        lines.append("")

    return "\n".join(lines)


_BUILDER_LEDGER_EXCLUDE = ("🔥 X 热点 & AI Builder", "🛠️ AI Builder", "🐙 GitHub & HN")


def _assemble_context_and_metrics(rows: list[dict], stats: dict) -> tuple[str, dict]:
    """将已抓取的推文列表与统计信息组装为上下文文本及 metrics 字典。"""
    stats_norm = dict(stats)
    fetched_at = stats_norm.get("fetched_at")
    if isinstance(fetched_at, str):
        fetched_at = _iso(fetched_at)
    if not isinstance(fetched_at, datetime):
        fetched_at = datetime.now(timezone.utc)
    stats_norm["fetched_at"] = fetched_at

    context = _format_context(rows, stats_norm)
    prefix_blocks = []
    ledger_block = format_ledger_context(exclude_bots=_BUILDER_LEDGER_EXCLUDE)
    if ledger_block:
        prefix_blocks.append(ledger_block)
    recent_self = format_recent_self_headlines("🔥 X 热点 & AI Builder", days=5)
    if recent_self:
        prefix_blocks.append(recent_self)
    if prefix_blocks:
        context = "\n\n".join(prefix_blocks) + "\n\n" + context
    metrics = {
        "source_mode": "x_list",
        "list_id": stats_norm["list_id"],
        "tweets": len(rows),
        "builders": stats_norm["builders"],
        "dropped_rt": stats_norm["dropped_rt"],
        "dropped_reply": stats_norm["dropped_reply"],
        "dropped_old": stats_norm["dropped_old"],
        "dropped_dup": stats_norm["dropped_dup"],
        "dropped_low_signal": stats_norm.get("dropped_low_signal", 0),
        "dropped_cluster": stats_norm.get("dropped_cluster", 0),
        "dropped_cap": stats_norm["dropped_cap"],
        "enriched_articles": stats_norm.get("enriched_articles", 0),
        "enriched_blogs": stats_norm.get("enriched_blogs", 0),
        "enriched_replies": stats_norm.get("enriched_replies", 0),
        "feed_lag_h": 0.0,
        "feed_generated_at": fetched_at.isoformat(),
    }
    return context, metrics


def _emit_fetch_success(context: str, metrics: dict) -> int:
    if metrics["tweets"] == 0:
        print("=== NO_TWEETS ===")
        write_log("WARN", "X List 窗口内没有可用的新推文，未发送")
        return 0

    atomic_json_write(
        FETCH_META,
        {"log_summary": f"builder {metrics['builders']} 位 / 推文 {metrics['tweets']} 条（X List 直连）",
         "fetch_date": datetime.now().strftime("%Y-%m-%d"),
         "metrics": metrics},
        indent=None,
    )

    out = [
        "=== FETCH_OK ===",
        f"今天日期：{datetime.now().strftime('%Y-%m-%d')}",
        "=== CONTEXT_BEGIN ===",
        context,
        "=== CONTEXT_END ===",
    ]
    emit_fetch_output(out, LAST_CONTEXT)
    return 0


def _is_raw_cache_valid(cache_data: object, today_str: str) -> tuple[bool, str]:
    return validate_raw_cache(
        cache_data, today_str, {"rows": list, "stats": dict}, legacy_builder_date=_iso,
    )


def gather() -> tuple[str, dict]:
    """拉取自建 X List 过去 WINDOW_H 小时推文，返回 (context, metrics)。"""
    list_id = _parse_list_id(os.getenv("X_LIST_ID", ""))
    if list_id is None:
        raise RuntimeError(
            "未配置 X_LIST_ID：请在环境变量、.env 或 LaunchAgent plist 中填入 X_LIST_ID"
        )

    # 显式排除本栏目与 GitHub & HN（防止手动乱序跑时反向污染第 3 棒）
    ledger = load_daily_ledger(exclude_bots=_BUILDER_LEDGER_EXCLUDE)
    sent_before = load_sent_urls(SENT_URLS) | ledger["urls"]
    rows, stats = _fetch_x_list(
        list_id,
        sent_before,
        ledger_x_ids=ledger["x_status_ids"],
        enrich_details=True,
    )
    return _assemble_context_and_metrics(rows, stats)


# ===== 模式 1：fetch / raw-fetch / render =====

def run_fetch() -> int:
    if already_ran_today(LOG_FILE):
        print("=== SKIP_ALREADY_RAN ===")
        return 0

    if not _proxy_ok():
        print(f"=== SKIP_PROXY === {redact_secrets(_PROXY)}")
        return 0

    try:
        context, metrics = gather()
    except Exception as e:
        safe_err = redact_secrets(str(e))
        print("=== FEED_ERROR ===")
        print(f"拉取 X List 失败：{safe_err}")
        write_log("FAIL", f"X List 拉取失败，未发送：{safe_err}")
        return 1

    return _emit_fetch_success(context, metrics)


def run_raw_fetch() -> int:
    """仅执行网络抓取并原子落盘 raw_cache.json（不读当日跨 Bot 账本）。"""
    if already_ran_today(LOG_FILE):
        print("=== SKIP_ALREADY_RAN ===")
        return 0

    if not _proxy_ok():
        print(f"=== SKIP_PROXY === {redact_secrets(_PROXY)}")
        return 0

    try:
        list_id = _parse_list_id(os.getenv("X_LIST_ID", ""))
        if list_id is None:
            raise RuntimeError(
                "未配置 X_LIST_ID：请在环境变量、.env 或 LaunchAgent plist 中填入 X_LIST_ID"
            )
        sent_before = load_sent_urls(SENT_URLS)
        rows, stats = _fetch_x_list(
            list_id,
            sent_before,
            ledger_x_ids=None,
            enrich_details=True,
            per_builder_cap=PER_BUILDER_CAP + 2,
        )
    except Exception as e:
        safe_err = redact_secrets(str(e))
        print("=== FEED_ERROR ===")
        print(f"拉取 X List 失败：{safe_err}")
        write_log("FAIL", f"X List 拉取失败，未发送：{safe_err}")
        return 1

    if len(rows) == 0:
        RAW_CACHE.unlink(missing_ok=True)
        print("=== NO_TWEETS ===")
        write_log("WARN", "X List 窗口内没有可用的新推文，未发送")
        return 0

    now_local = datetime.now()
    stats_serial = dict(stats)
    if isinstance(stats_serial.get("fetched_at"), datetime):
        stats_serial["fetched_at"] = stats_serial["fetched_at"].isoformat()

    atomic_json_write(
        RAW_CACHE,
        {
            "date_str": now_local.strftime("%Y-%m-%d"),
            "fetched_at": now_local.isoformat(),
            "fetched_at_ts": time.time(),
            "rows": rows,
            "stats": stats_serial,
        },
        indent=2,
    )

    print(f"=== RAW_FETCH_OK === builder {stats['builders']} 位 / 推文 {len(rows)} 条（X List 直连）")
    return 0


def run_render() -> int:
    """读取 logs/raw_cache.json 与实时共享账本，在本地组装 last_context.txt 与 fetch_meta.json。"""
    if already_ran_today(LOG_FILE):
        print("=== SKIP_ALREADY_RAN ===")
        return 0

    today_str = datetime.now().strftime("%Y-%m-%d")
    cache_data = None
    reason = "缓存文件不存在"
    if RAW_CACHE.is_file():
        try:
            cache_data = json.loads(RAW_CACHE.read_text(encoding="utf-8"))
            ok, reason = _is_raw_cache_valid(cache_data, today_str)
        except Exception as exc:
            ok, reason = False, f"缓存解析失败: {exc}"
    else:
        ok = False

    if not ok or cache_data is None:
        print(f"[render] raw_cache 不可用 ({reason})，回退至完整 fetch...", file=sys.stderr)
        return run_fetch()

    ledger = load_daily_ledger(exclude_bots=_BUILDER_LEDGER_EXCLUDE)
    sent_before = load_sent_urls(SENT_URLS) | ledger["urls"]
    ledger_x_ids = ledger["x_status_ids"]

    raw_rows = cache_data["rows"]
    filtered_rows: list[dict] = []
    dropped_extra = 0
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        r = dict(row)
        r_id = str(r.get("id") or "")
        uk = url_key(r.get("url") or "")
        if (uk and uk in sent_before) or (r_id and r_id in ledger_x_ids):
            dropped_extra += 1
            continue
        qt_u = r.get("qt_url") or ""
        r["is_repeat_ext"] = (
            bool(r.get("is_repeat_ext"))
            or any(url_key(u) in sent_before for u in (r.get("ext_urls") or []))
            or bool(qt_u and url_key(qt_u) in sent_before)
        )
        r["heat_score"] = _calc_discussion_heat(r)
        filtered_rows.append(r)
    filtered_rows.sort(key=_discussion_rank)

    capped_rows: list[dict] = []
    author_cnt: dict[str, int] = {}
    dropped_cap_extra = 0
    for r in filtered_rows:
        hl = str(r.get("handle") or "").strip().lower()
        if author_cnt.get(hl, 0) >= PER_BUILDER_CAP:
            dropped_cap_extra += 1
            continue
        author_cnt[hl] = author_cnt.get(hl, 0) + 1
        capped_rows.append(r)

    stats = dict(cache_data["stats"])
    stats["dropped_dup"] = int(stats.get("dropped_dup", 0)) + dropped_extra
    stats["dropped_cap"] = int(stats.get("dropped_cap", 0)) + dropped_cap_extra
    stats["builders"] = len({str(r.get("handle") or "").lower() for r in capped_rows if r.get("handle")})
    stats["enriched_articles"] = sum(1 for r in capped_rows if r.get("has_article") and r.get("article_full_text"))
    stats["enriched_blogs"] = sum(len(r.get("ext_excerpts") or []) for r in capped_rows)
    stats["enriched_replies"] = sum(1 for r in capped_rows if r.get("top_replies"))

    context, metrics = _assemble_context_and_metrics(capped_rows, stats)
    return _emit_fetch_success(context, metrics)


# ===== 模式 2：test-list =====

def run_test_list() -> int:
    """只读测试 twitterapi.io API Key 与 X List 连通性，不写日志也不改去重记录。"""
    _load_plist_env_if_needed()
    list_id = _parse_list_id(os.getenv("X_LIST_ID", ""))
    if list_id is None:
        print("ERROR: 未检测到有效的 X_LIST_ID（请在环境变量或 LaunchAgent plist 中设置）", file=sys.stderr)
        return 2
    if not _proxy_ok():
        print(f"ERROR: 代理不可用：{redact_secrets(_PROXY)}", file=sys.stderr)
        return 2

    rows, stats = _fetch_x_list(list_id, set(), enrich_details=False)
    print(
        f"✓ X List {list_id} 测试成功（{stats.get('backend', 'x_list')}）：扫描 {stats['scanned']} 条，"
        f"近 {WINDOW_H}h 命中 {stats['builders']} 位 builder 共 {len(rows)} 条可用推文"
        f"（过滤转推 {stats['dropped_rt']}、回复 {stats['dropped_reply']}、超窗 {stats['dropped_old']}）"
    )
    for idx, r in enumerate(rows[:5], 1):
        snippet = r["text"].replace("\n", " ")[:110]
        print(f"  {idx}. @{r['handle']} ({r['likes']}赞) {r['url']} -> {snippet}")
    return 0


# ===== 模式 3：send =====

def run_send(draft_path: Path) -> int:
    return send_x_linked_report(
        draft_path,
        log_file=LOG_FILE, cache_file=CACHE_FILE, fetch_meta=FETCH_META,
        sent_urls=SENT_URLS, webhook=FEISHU_WEBHOOK,
        write_log=write_log, save_pending=save_pending,
        link_label="原推",
        source_name="🔥 X 热点 & AI Builder",
        expected_title_markers=("X 热点 & AI Builder", "AI Builder"),
        record_all_hrefs=True)


# ===== 模式 4：archive-only =====

def run_archive_only(draft_path: Path) -> int:
    """只读取并清洗草稿，写入本地归档 + 同步 Notion + 记录去重，不推送飞书。"""
    if not draft_path.exists():
        print(f"ERROR: 找不到草稿文件：{draft_path}", file=sys.stderr)
        return 1
    raw = draft_path.read_text(encoding="utf-8")
    report = sanitize_html(raw).strip()
    if not report:
        print("ERROR: 草稿内容为空", file=sys.stderr)
        return 1

    hrefs = extract_hrefs(report)
    x_links = [u for u in hrefs if X_POST_RE.search(u)]
    if not x_links:
        msg = "稿件里没有任何 x.com 原帖链接（格式须为 x.com/<user>/status/<id>），拒绝归档"
        print(f"=== ARCHIVE_FAIL === {msg}", file=sys.stderr)
        write_log("FAIL", msg)
        return 1

    doc_date = extract_report_date(report) or datetime.now().strftime("%Y-%m-%d")
    meta_summary = ""
    if FETCH_META.exists():
        try:
            meta = json.loads(FETCH_META.read_text(encoding="utf-8"))
            if meta.get("fetch_date") == doc_date:
                meta_summary = (meta.get("log_summary") or "").strip()
        except Exception:
            pass

    _proxy_ok()
    arch = archive_and_sync_notion(
        report,
        "🔥 X 热点 & AI Builder",
        date_str=doc_date,
        archive_dir=LOG_FILE.parent / "archive",
        archive_filename=f"{doc_date}.txt",
        async_notion=False,
    )
    arch_json = json.dumps(arch, ensure_ascii=False, default=str) if isinstance(arch, dict) else str(arch)
    print(f"ARCHIVE_RESULT: {arch_json}")

    notion_ok = bool(arch.get("notion_ok")) if isinstance(arch, dict) else False
    notion_detail = (
        str(arch.get("notion_url") or arch.get("notion_err") or "")
        if isinstance(arch, dict)
        else ""
    )

    if not notion_ok:
        prefix = f"{meta_summary} | " if meta_summary else ""
        err_msg = f"{prefix}Notion 单独归档失败 | Notion ✗ ({notion_detail or arch_json})"
        write_log("WARN", err_msg)
        print(f"=== ARCHIVE_FAIL === {err_msg}", file=sys.stderr)
        return 1

    record_sent_urls(SENT_URLS, hrefs)
    record_daily_ledger("🔥 X 热点 & AI Builder", report, hrefs, date_str=doc_date)
    prefix = f"{meta_summary} | " if meta_summary else ""
    status_line = f"{prefix}Notion 单独归档成功 | Notion ✓ {notion_detail}".strip()
    # 使用 [ARCHIVE] 而非 [OK]，防止凌晨手动补归档误锁次日 09:00 正常 fetch 的 already_ran_today 判定
    write_log("ARCHIVE", status_line)
    print(f"=== ARCHIVE_OK === {status_line}")
    return 0


if __name__ == "__main__":
    _load_plist_env_if_needed()
    parser = argparse.ArgumentParser(description="AI Builder 日报")
    parser.add_argument("--mode", choices=["fetch", "raw-fetch", "render", "send", "test-list", "archive-only"], required=True)
    parser.add_argument("--draft", default=str(DRAFT_FILE))
    args = parser.parse_args()
    try:
        if args.mode == "fetch":
            sys.exit(run_fetch())
        if args.mode == "raw-fetch":
            sys.exit(run_raw_fetch())
        if args.mode == "render":
            sys.exit(run_render())
        if args.mode == "test-list":
            sys.exit(run_test_list())
        if args.mode == "archive-only":
            sys.exit(run_archive_only(Path(args.draft)))
        sys.exit(run_send(Path(args.draft)))
    except Exception:
        err = redact_secrets(traceback.format_exc().strip().splitlines()[-1])
        write_log("FAIL", err)
        raise
