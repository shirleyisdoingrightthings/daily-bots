"""Normalize X post and article content returned by twitterapi.io."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from bot_utils import url_key


_TCO_RE = re.compile(r"https?://t\.co/[A-Za-z0-9]+")


_X_ARTICLE_URL_RE = re.compile(r"https?://(?:www\.)?(?:x|twitter)\.com/i/article/\d+\S*", re.IGNORECASE)


_SKIP_EXT_HOSTS = (
    "x.com", "twitter.com", "t.co", "twimg.com",
    "youtube.com", "youtu.be", "instagram.com", "tiktok.com",
)


_SKIP_EXT_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mov", ".pdf", ".zip")


def _twitterapi_url_pairs(tweet_obj: dict) -> list[tuple[str, str]]:
    """提取 twitterapi.io 推文 entities.urls 中的 (tco_url, expanded_url) 对。"""
    entities = tweet_obj.get("entities") or {}
    urls = entities.get("urls") or []
    pairs: list[tuple[str, str]] = []
    for u in urls:
        if not isinstance(u, dict):
            continue
        tco = (u.get("url") or "").strip()
        dest = (u.get("expanded_url") or u.get("expandedUrl") or "").strip()
        if tco or dest:
            pairs.append((tco, dest))
    return pairs


def _expand_text_twitterapi(raw_text: str, url_pairs: list[tuple[str, str]], *, strip_x_article: bool = False) -> str:
    text = (raw_text or "").strip()
    for tco, dest in url_pairs:
        if tco and dest and tco in text:
            text = text.replace(tco, dest)
    text = _TCO_RE.sub("", text)
    if strip_x_article:
        text = _X_ARTICLE_URL_RE.sub("", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return "\n".join(ln.rstrip() for ln in text.splitlines()).strip()


def _extract_ext_urls_twitterapi(tweet_obj: dict) -> list[str]:
    sources = [tweet_obj]
    qt = tweet_obj.get("quoted_tweet") or tweet_obj.get("quotedTweet")
    if isinstance(qt, dict):
        sources.append(qt)

    seen: set[str] = set()
    out: list[str] = []
    for obj in sources:
        for _, dest in _twitterapi_url_pairs(obj):
            if not dest.startswith(("http://", "https://")):
                continue
            try:
                sp = urlsplit(dest)
                host = (sp.hostname or "").lower()
                path_low = (sp.path or "").lower()
            except Exception:
                continue
            if not host or any(host == h or host.endswith("." + h) for h in _SKIP_EXT_HOSTS):
                continue
            if path_low.endswith(_SKIP_EXT_SUFFIXES):
                continue
            uk = url_key(dest)
            if uk and uk not in seen:
                seen.add(uk)
                out.append(dest)
    return out


def _has_x_article_twitterapi(tweet_obj: dict) -> bool:
    if isinstance(tweet_obj.get("article"), dict) and tweet_obj["article"]:
        return True
    for _, dest in _twitterapi_url_pairs(tweet_obj):
        if _X_ARTICLE_URL_RE.search(dest):
            return True
    return False


def _extract_article_text_twitterapi(article_obj: dict | None) -> tuple[str, str]:
    """从 twitterapi.io 的 article 对象提取 (title, full_text)。"""
    if not isinstance(article_obj, dict):
        return "", ""
    title = (article_obj.get("title") or "").strip()
    paras: list[str] = []
    contents = article_obj.get("contents")
    if isinstance(contents, list):
        for blk in contents:
            if isinstance(blk, dict):
                t = (blk.get("text") or "").strip()
                if t:
                    paras.append(t)
            elif isinstance(blk, str) and blk.strip():
                paras.append(blk.strip())
    if not paras:
        cs = article_obj.get("contentState") or article_obj.get("content_state")
        blocks = cs.get("blocks") if isinstance(cs, dict) else None
        if isinstance(blocks, list):
            for blk in blocks:
                if isinstance(blk, dict):
                    t = (blk.get("text") or "").strip()
                    if t:
                        paras.append(t)
    if paras:
        return title, "\n".join(paras)
    fallback = (
        article_obj.get("body")
        or article_obj.get("text")
        or article_obj.get("preview_text")
        or article_obj.get("previewText")
        or ""
    )
    return title, str(fallback).strip()


def _format_tweet_text_twitterapi(tweet_obj: dict) -> str:
    has_art = _has_x_article_twitterapi(tweet_obj)
    art = tweet_obj.get("article") if isinstance(tweet_obj.get("article"), dict) else None
    text = _expand_text_twitterapi(
        tweet_obj.get("text") or tweet_obj.get("fullText") or "",
        _twitterapi_url_pairs(tweet_obj),
        strip_x_article=has_art,
    )
    if art:
        a_title = (art.get("title") or "").strip()
        a_preview = (art.get("preview_text") or art.get("previewText") or "").strip()
        header = f"[X Article: {a_title}]" if a_title else "[X Article]"
        if a_preview and a_preview not in text:
            preview_snip = a_preview.replace("\n", " ")[:240]
            if text:
                text = f"{header} {text} | 导语：{preview_snip}".strip()
            else:
                text = f"{header} 导语：{preview_snip}".strip()
        elif a_title:
            text = f"{header} {text}".strip()

    qt = tweet_obj.get("quoted_tweet") or tweet_obj.get("quotedTweet")
    if isinstance(qt, dict):
        q_author = qt.get("author") or {}
        q_user = (q_author.get("userName") or q_author.get("username") or "").lstrip("@") or "unknown"
        q_id = str(qt.get("id") or "").strip()
        q_url = (qt.get("url") or qt.get("twitterUrl") or "").strip()
        if not q_url and q_user != "unknown" and q_id:
            q_url = f"https://x.com/{q_user}/status/{q_id}"
        q_text = _expand_text_twitterapi(
            qt.get("text") or qt.get("fullText") or "",
            _twitterapi_url_pairs(qt),
            strip_x_article=_has_x_article_twitterapi(qt),
        ).replace("\n", " ").strip()[:280]
        if q_text or q_url:
            text = f"{text}\n[引用 @{q_user} ({q_url})]: {q_text}".strip()
    return text
