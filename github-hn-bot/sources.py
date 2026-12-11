#!/usr/bin/python3
"""
sources.py — GitHub Trending & Hacker News 早报的数据抓取层

包含两个核心数据源：
1. GitHub Trending（https://github.com/trending?since=daily 或 weekly）
   - 解析全页（~25 个）仓库，过滤非 owner/repo 卡片后按新鲜度优先（🆕 未在近 30 天播过的新星优先，
     全局榜新星不足时自动补抓 Python / TypeScript 趋势榜），彻底根治连续多日全员复读老面孔。
   - 仅对新上榜仓库并发拉取 README 核心段落（全量剥离 HTML 标签与实体解码），节省请求并提高信息密度。
2. Hacker News 热榜 Top 8（Firebase top/best + Algolia 36h/front_page 并发拉取 + 综合热度分）
   - 仅对命中今日前序 AI 日报账本（URL 或 x_status_ids）的条目动态扩容候选池（最多 12 条）
   - 并发抓取外链正文摘要（复用 shared/bot_utils.fetch_article_text）及按子回复热度重排的顶层评论。
"""

from __future__ import annotations

import html
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
from bot_utils import X_POST_RE, fetch_article_text, get_thread_session, parallel_map, retry_sleep, url_key


_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_HTTP_SESSION = requests.Session()
_HTTP_SESSION.headers.update({"User-Agent": _UA})
_ORIG_HTTP_SESSION = _HTTP_SESSION


def _http_session() -> requests.Session:
    if _HTTP_SESSION is not _ORIG_HTTP_SESSION or "get" in getattr(_HTTP_SESSION, "__dict__", {}):
        return _HTTP_SESSION
    return get_thread_session(headers={"User-Agent": _UA})

_ARTICLE_RE = re.compile(r'<article\s+class="Box-row"[^>]*>(.*?)</article>', re.DOTALL)
_H2_LINK_RE = re.compile(r'<h2\s+class="h3\s+lh-condensed"[^>]*>.*?<a\s+[^>]*href="(/[^"]+)"', re.DOTALL)
_DESC_RE = re.compile(r'<p\s+class="col-9[^"]*"[^>]*>(.*?)</p>', re.DOTALL)
_LANG_RE = re.compile(r'itemprop="programmingLanguage"[^>]*>(.*?)</span>', re.DOTALL)
_STARGAZERS_RE = re.compile(r'href="/[^/]+/[^/]+/stargazers"[^>]*>(.*?)</a>', re.DOTALL)
_FORKS_RE = re.compile(r'href="/[^/]+/[^/]+/forks"[^>]*>(.*?)</a>', re.DOTALL)
_PERIOD_STARS_RE = re.compile(r'class="d-inline-block\s+float-sm-right"[^>]*>(.*?)</span>', re.DOTALL)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_RETRY_STATUSES = {429, 500, 502, 503, 504}


def _get_with_retry(url: str, *, timeout: int = 25, retries: int = 2) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = _http_session().get(url, timeout=timeout)
            if resp.status_code in _RETRY_STATUSES and attempt < retries:
                retry_after = resp.headers.get("Retry-After")
                delay = int(retry_after) if (retry_after and retry_after.isdigit()) else 2 * (attempt + 1)
                retry_sleep(min(delay, 10))
                continue
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                retry_sleep(2 * (attempt + 1))
                continue
            raise
    if last_exc:
        raise last_exc
    raise RuntimeError(f"GET failed: {url}")


def _clean_text(raw: str) -> str:
    if not raw:
        return ""
    txt = _TAG_STRIP_RE.sub(" ", raw)
    return _WS_RE.sub(" ", html.unescape(txt)).strip()


def _clean_readme(md: str, max_chars: int = 1000) -> str:
    """清洗 README.md，全量剥离 HTML 标签与注释、解码 HTML 实体、去掉徽章与空行。"""
    if not md:
        return ""
    md = re.sub(r"<!--.*?-->", " ", md, flags=re.DOTALL)
    md = re.sub(r"(?is)<(script|style).*?</\1>", " ", md)
    md = _TAG_STRIP_RE.sub(" ", md)
    md = html.unescape(md)
    lines = []
    for raw_line in md.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[![") or line.startswith("!["):
            continue
        if re.match(r"^[\-\=\|\:\s]+$", line):
            continue
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        line = _WS_RE.sub(" ", line).strip()
        if len(line) >= 8:
            lines.append(line)
        if sum(len(x) for x in lines) >= max_chars * 1.3:
            break
    joined = " / ".join(lines)
    return joined[:max_chars].strip()


def _fetch_repo_readme(repo: str, timeout: int = 8) -> str:
    """尝试拉取仓库的 README 摘要（依次尝试 HEAD/README.md 与 HEAD/readme.md）。"""
    for filename in ("README.md", "readme.md", "README.rst"):
        url = f"https://raw.githubusercontent.com/{repo}/HEAD/{filename}"
        try:
            resp = _http_session().get(url, timeout=timeout)
            if resp.status_code == 200 and resp.text:
                cleaned = _clean_readme(resp.text)
                if cleaned:
                    return cleaned
        except Exception:
            continue
    return ""


def _parse_trending_html(
    raw_html: str,
    seen_history: dict[str, str],
    *,
    source_tag: str = "",
) -> list[dict[str, Any]]:
    """解析单页 GitHub Trending HTML，先过滤非 owner/repo 卡片再连续编号。"""
    articles = _ARTICLE_RE.findall(raw_html or "")
    parsed: list[dict[str, Any]] = []
    rank = 0
    for block in articles:
        m_link = _H2_LINK_RE.search(block)
        if not m_link:
            continue
        rel_path = m_link.group(1).strip().strip("/")
        parts = [p.strip() for p in rel_path.split("/") if p.strip()]
        if len(parts) != 2 or parts[0].lower() in ("sponsors", "topics", "collections", "orgs", "marketplace", "apps", "features"):
            continue
        rank += 1
        repo_name = f"{parts[0]}/{parts[1]}"
        repo_url = f"https://github.com/{repo_name}"

        m_desc = _DESC_RE.search(block)
        desc = _clean_text(m_desc.group(1)) if m_desc else ""

        m_lang = _LANG_RE.search(block)
        lang = _clean_text(m_lang.group(1)) if m_lang else "Unknown"

        m_stars = _STARGAZERS_RE.search(block)
        total_stars = _clean_text(m_stars.group(1)) if m_stars else ""

        m_forks = _FORKS_RE.search(block)
        forks = _clean_text(m_forks.group(1)) if m_forks else ""

        m_period = _PERIOD_STARS_RE.search(block)
        period_stars = _clean_text(m_period.group(1)) if m_period else ""

        prev_date = seen_history.get(url_key(repo_url))

        parsed.append({
            "rank": rank,
            "repo": repo_name,
            "url": repo_url,
            "description": desc,
            "language": lang,
            "total_stars": total_stars,
            "forks": forks,
            "period_stars": period_stars,
            "prev_date": prev_date,
            "source_tag": source_tag,
            "readme_excerpt": "",
        })
    return parsed


def fetch_github_trending(
    since: str = "daily",
    limit: int = 10,
    seen_history: dict[str, str] | None = None,
    *,
    min_fresh: int = 5,
    max_fresh: int = 8,
) -> dict[str, Any]:
    """抓取 GitHub Trending（daily 或 weekly）：全页解析 + 新星优先 + 语种分榜自动补盲。

    1) 解析全局 Trending 全部 ~25 个仓库（不再截断前 10）；
    2) 若全局榜中未在 seen_history 出现的新面孔不足 min_fresh，自动补抓 python / typescript 趋势榜；
    3) 仅对新上榜仓库并发抓 README，避免浪费带宽重复拉取持续霸榜老面孔。"""
    seen_history = seen_history or {}
    url = f"https://github.com/trending?since={since}"
    resp = _get_with_retry(url, timeout=25, retries=2)
    main_repos = _parse_trending_html(resp.text, seen_history, source_tag="")

    if not main_repos:
        print(f"  ⚠️ GitHub Trending 解析到 0 个仓库（疑似反爬或 DOM 改版）：{url}", file=sys.stderr)
        return {
            "since": since,
            "url": url,
            "repos": [],
            "fresh_repos": [],
            "recurring_repos": [],
            "raw_count": 0,
        }

    seen_repo_names = {r["repo"].lower() for r in main_repos}
    fresh_repos = [r for r in main_repos if not r.get("prev_date")]
    recurring_repos = [r for r in main_repos[:limit] if r.get("prev_date")]

    # 全局榜新星不足时，自动补抓 Python / TypeScript 趋势榜挖掘新面孔
    if len(fresh_repos) < min_fresh:
        lang_specs = (("python", "Python 趋势补盲"), ("typescript", "TypeScript 趋势补盲"))

        def _fetch_lang_sub(spec: tuple[str, str]) -> list[dict[str, Any]]:
            lang_slug, tag = spec
            sub_url = f"https://github.com/trending/{lang_slug}?since={since}"
            sub_resp = _get_with_retry(sub_url, timeout=20, retries=1)
            return _parse_trending_html(sub_resp.text, seen_history, source_tag=tag)

        lang_results = parallel_map(
            _fetch_lang_sub,
            lang_specs,
            max_workers=2,
            total_timeout=25,
            default=[],
            on_error=lambda spec, exc: print(
                f"  [WARN] GitHub 补盲分榜 {spec[0]} 抓取失败：{exc}", file=sys.stderr
            ),
        )
        for sub_repos in lang_results:
            for sr in (sub_repos or []):
                rk = sr["repo"].lower()
                if rk in seen_repo_names or sr.get("prev_date"):
                    continue
                seen_repo_names.add(rk)
                fresh_repos.append(sr)
                if len(fresh_repos) >= max_fresh:
                    break
            if len(fresh_repos) >= max_fresh:
                break

    fresh_repos = fresh_repos[:max_fresh]
    for idx, r in enumerate(fresh_repos, 1):
        r["rank"] = idx

    # 仅对新面孔并发拉取 README（若当天实在一个新面孔都没有，才兜底拉取前 3 个熟面孔）
    readme_targets = fresh_repos if fresh_repos else recurring_repos[:3]
    if readme_targets:
        readmes = parallel_map(
            lambda r: _fetch_repo_readme(r["repo"]),
            readme_targets,
            max_workers=5,
            total_timeout=25,
            default="",
        )
        for r, txt in zip(readme_targets, readmes):
            r["readme_excerpt"] = txt or ""

    combined = fresh_repos + recurring_repos
    return {
        "since": since,
        "url": url,
        "repos": combined,
        "fresh_repos": fresh_repos,
        "recurring_repos": recurring_repos,
        "raw_count": len(main_repos),
    }


def _score_and_format_hn_comments(raw_comments: list[dict[str, Any]], *, limit: int = 5) -> list[str]:
    scored_comments: list[tuple[int, int, str]] = []
    for idx, ch in enumerate(raw_comments):
        if not isinstance(ch, dict) or ch.get("deleted") or ch.get("dead"):
            continue
        c_text = _clean_text(ch.get("text") or ch.get("comment_text") or "")
        if len(c_text) < 50:
            continue
        author = ch.get("author") or ch.get("by") or "anon"
        sub_replies = len(ch.get("kids") or ch.get("children") or [])
        points = ch.get("points")
        pts_bonus = int(points) * 5 if isinstance(points, (int, float)) and points > 0 else 0
        reply_tag = f"（{sub_replies} 条追评）" if sub_replies else ""
        # 综合排序：有追评/高赞的争议与高互动评论优先，其次保持原始靠前位置
        weight = sub_replies * 100 + pts_bonus + min(len(c_text), 300) // 10 - idx * 3
        scored_comments.append((weight, idx, f"@{author}{reply_tag}：{c_text[:360]}"))
    scored_comments.sort(key=lambda x: (-x[0], x[1]))
    return [c[2] for c in scored_comments[:limit]]


def _fetch_hn_comments_firebase(oid: str, max_kids: int = 10) -> tuple[str, list[str]]:
    """通过官方 Firebase API 并发拉取单帖前 max_kids 条高排顶层评论，避免 Algolia 全树超时。"""
    try:
        resp = _http_session().get(
            f"https://hacker-news.firebaseio.com/v0/item/{oid}.json",
            timeout=6,
        )
        if resp.status_code != 200:
            return "", []
        story = resp.json()
        if not isinstance(story, dict):
            return "", []
    except Exception:
        return "", []

    story_text = _clean_text(story.get("text") or "")[:1000]
    kids = [str(k) for k in (story.get("kids") or [])[:max_kids] if k]
    if not kids:
        return story_text, []

    def _fetch_kid(kid: str) -> dict[str, Any] | None:
        r = _http_session().get(
            f"https://hacker-news.firebaseio.com/v0/item/{kid}.json",
            timeout=6,
        )
        if r.status_code == 200:
            obj = r.json()
            return obj if isinstance(obj, dict) else None
        return None

    kid_items = parallel_map(
        _fetch_kid,
        kids,
        max_workers=5,
        total_timeout=8,
        default=None,
    )
    return story_text, _score_and_format_hn_comments(kid_items, limit=5)


def _fetch_hn_comments_algolia_search(oid: str) -> list[str]:
    """轻量级 Algolia 扁平评论检索兜底（避免 /items/{oid} 全树动辄数 MB 超时）。"""
    try:
        resp = _http_session().get(
            f"https://hn.algolia.com/api/v1/search?tags=comment,story_{oid}&hitsPerPage=15",
            timeout=8,
        )
        if resp.status_code != 200:
            return []
        data = resp.json()
        hits = data.get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            return []
        return _score_and_format_hn_comments(hits, limit=5)
    except Exception:
        return []


def _fetch_hn_comments_algolia_tree(oid: str) -> tuple[str, list[str]]:
    """最终兜底：拉取 Algolia 单帖全树 JSON。"""
    try:
        resp = _http_session().get(
            f"https://hn.algolia.com/api/v1/items/{oid}",
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                st = _clean_text(data.get("text") or "")[:1000]
                return st, _score_and_format_hn_comments(data.get("children") or [], limit=5)
    except Exception:
        pass
    return "", []


def _fetch_hn_item_details(item: dict[str, Any]) -> None:
    """补充单条 HN 帖子的外链正文摘要 + Firebase 主路径/Algolia 扁平兜底的前 5 条核心评论。"""
    oid = str(item["id"])
    ext_url = item.get("url", "")
    need_article = bool(ext_url and not ext_url.startswith("https://news.ycombinator.com"))

    def _get_article() -> str:
        try:
            return fetch_article_text(ext_url, timeout=8, max_chars=1000, min_chars=120)
        except Exception:
            return ""

    def _get_comments() -> tuple[str, list[str]]:
        story_text, comments = _fetch_hn_comments_firebase(oid, max_kids=10)
        if len(comments) < 2:
            fallback_flat = _fetch_hn_comments_algolia_search(oid)
            if len(fallback_flat) > len(comments):
                comments = fallback_flat
        if not comments:
            tree_text, tree_comments = _fetch_hn_comments_algolia_tree(oid)
            if not story_text and tree_text:
                story_text = tree_text
            comments = tree_comments
        return story_text, comments[:5]

    story_text = ""
    comments: list[str] = []
    if need_article:
        article, discussion = parallel_map(
            lambda job: job(), [_get_article, _get_comments], max_workers=2, total_timeout=16
        )
        item["article_excerpt"] = article or ""
        story_text, comments = discussion or ("", [])
    else:
        story_text, comments = _get_comments()

    if not item.get("article_excerpt") and story_text:
        item["article_excerpt"] = story_text
    if comments:
        item["top_comments"] = comments[:5]


def fetch_hn_top8(
    window_h: int = 36,
    limit: int = 8,
    seen_history: dict[str, str] | None = None,
    today_ledger_urls: set[str] | None = None,
    today_ledger_x_ids: set[str] | None = None,
) -> dict[str, Any]:
    """并发融合 Hacker News 的 Best（高分精选榜）与 Top（实时首页高讨论热榜），取综合热度前 8 名。"""
    seen_history = seen_history or {}
    today_ledger_urls = today_ledger_urls or set()
    today_ledger_x_ids = today_ledger_x_ids or set()
    cutoff = int(time.time()) - window_h * 3600

    top_ids: set[str] = set()
    best_ids: set[str] = set()
    algolia_hits: list[dict[str, Any]] = []

    def _get_json(u: str, to: int):
        r = _http_session().get(u, timeout=to)
        r.raise_for_status()
        return r.json()

    api_tasks = [
        ("top", "https://hacker-news.firebaseio.com/v0/topstories.json", 8),
        ("best", "https://hacker-news.firebaseio.com/v0/beststories.json", 8),
        ("story", f"https://hn.algolia.com/api/v1/search?tags=story&numericFilters=created_at_i>{cutoff}&hitsPerPage=30", 15),
        ("front", "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30", 15),
    ]

    api_results = parallel_map(
        lambda t: _get_json(t[1], t[2]),
        api_tasks,
        max_workers=4,
        total_timeout=25,
        default=None,
        on_error=lambda t, exc: print(f"[sources] HN API 请求异常 ({t[0]}): {exc}", file=sys.stderr),
    )
    top_ids_list: list[str] = []
    best_ids_list: list[str] = []
    for (k, _u, _to), data in zip(api_tasks, api_results):
        if data is None:
            continue
        if k == "top" and isinstance(data, list):
            top_ids_list = [str(x) for x in data[:25]]
            top_ids = set(top_ids_list)
        elif k == "best" and isinstance(data, list):
            best_ids_list = [str(x) for x in data[:25]]
            best_ids = set(best_ids_list)
        elif isinstance(data, dict):
            algolia_hits.extend(data.get("hits") or [])

    if not algolia_hits and (top_ids_list or best_ids_list):
        fallback_ids: list[str] = []
        for oid in best_ids_list[:12] + top_ids_list[:12]:
            if oid not in fallback_ids:
                fallback_ids.append(oid)
        fb_items = parallel_map(
            lambda oid: _get_json(f"https://hacker-news.firebaseio.com/v0/item/{oid}.json", 6),
            fallback_ids[:20],
            max_workers=6,
            total_timeout=15,
            default=None,
        )
        for item_obj in fb_items:
            if not isinstance(item_obj, dict) or item_obj.get("type") not in (None, "story"):
                continue
            algolia_hits.append({
                "objectID": str(item_obj.get("id") or ""),
                "title": item_obj.get("title") or "",
                "url": item_obj.get("url") or "",
                "points": item_obj.get("score") or 0,
                "num_comments": item_obj.get("descendants") or 0,
                "author": item_obj.get("by") or "",
                "created_at_i": item_obj.get("time") or 0,
            })

    by_id: dict[str, dict[str, Any]] = {}
    for h in algolia_hits:
        oid = str(h.get("objectID") or "")
        if not oid:
            continue
        created_i = int(h.get("created_at_i") or 0)
        if created_i and created_i < int(time.time()) - 48 * 3600:
            continue
        pts = int(h.get("points") or 0)
        n_comments = int(h.get("num_comments") or 0)
        if oid not in by_id or pts > by_id[oid]["points"]:
            hn_url = f"https://news.ycombinator.com/item?id={oid}"
            ext_url = h.get("url") or hn_url
            prev_date = (
                seen_history.get(url_key(hn_url))
                or seen_history.get(url_key(ext_url))
            )
            m_x = X_POST_RE.search(ext_url or "")
            x_id_hit = bool(m_x and m_x.group(2) in today_ledger_x_ids)
            in_today_ledger = (
                url_key(ext_url) in today_ledger_urls
                or url_key(hn_url) in today_ledger_urls
                or x_id_hit
            )
            badges = []
            if oid in best_ids:
                badges.append("Best高赞")
            if oid in top_ids:
                badges.append("Top实时热议")
            badge_str = "/".join(badges) if badges else "24h热榜"

            heat_score = pts + int(n_comments * 1.2) + (80 if oid in top_ids else 0) + (60 if oid in best_ids else 0)

            by_id[oid] = {
                "id": oid,
                "title": (h.get("title") or "").strip(),
                "url": ext_url,
                "hn_url": hn_url,
                "points": pts,
                "num_comments": n_comments,
                "badge": badge_str,
                "heat_score": heat_score,
                "author": h.get("author") or "",
                "created_at": h.get("created_at") or "",
                "prev_date": prev_date,
                "in_today_ledger": in_today_ledger,
                "article_excerpt": "",
                "top_comments": [],
            }

    # 外链去重：同一篇文章被二次提交上 HN 时只保留热度最高的那一条讨论串
    deduped: list[dict[str, Any]] = []
    seen_ext_keys: set[str] = set()
    for it in sorted(by_id.values(), key=lambda x: x["heat_score"], reverse=True):
        ek = url_key(it["url"])
        if ek and not ek.startswith("https://news.ycombinator.com/item") and ek in seen_ext_keys:
            continue
        if ek:
            seen_ext_keys.add(ek)
        deduped.append(it)

    # 仅对命中今日前序 AI 账本的条目扩容递补候选池（跨天重复项保留名次不递补）
    ledger_overlap_cnt = sum(1 for it in deduped[:limit] if it.get("in_today_ledger"))
    fetch_cap = min(limit + ledger_overlap_cnt, 12)
    top_items = deduped[:fetch_cap]

    if top_items:
        def enrich(item):
            enriched = item.copy()
            _fetch_hn_item_details(enriched)
            return enriched

        details = parallel_map(enrich, top_items, max_workers=6, total_timeout=30)
        top_items = [detail or item for item, detail in zip(top_items, details)]

    return {
        "items": top_items,
        "raw_count": len(by_id),
    }
