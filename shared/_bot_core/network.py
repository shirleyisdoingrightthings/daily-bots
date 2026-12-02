"""Thread-local HTTP sessions, bounded parallel map, RSS/article fetching, and proxy self-healing."""

from __future__ import annotations

import concurrent.futures
import html
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import feedparser
import requests
from requests.adapters import HTTPAdapter

from _bot_core import bu_attr
from _bot_core.runtime import DEFAULT_BROWSER_UA

_THREAD_LOCAL = threading.local()


def get_thread_session(
    *,
    direct: bool = False,
    proxy_url: str | None = None,
    headers: dict[str, str] | None = None,
    pool_size: int = 16,
) -> requests.Session:
    """Return a thread-local pooled requests.Session keyed by (direct, proxy_url)."""
    req_mod = bu_attr("requests", requests)
    store = getattr(_THREAD_LOCAL, "sessions", None)
    if store is None:
        store = {}
        _THREAD_LOCAL.sessions = store

    key = (bool(direct), proxy_url or "")
    sess = store.get(key)
    if sess is None:
        sess = req_mod.Session()
        adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
        sess.mount("http://", adapter)
        sess.mount("https://", adapter)
        if direct:
            sess.trust_env = False
            sess.proxies = {}
        elif proxy_url:
            sess.trust_env = False
            sess.proxies = {"http": proxy_url, "https": proxy_url}
        else:
            sess.trust_env = True
        store[key] = sess

    if headers:
        sess.headers.update(dict(headers))
    return sess


def parallel_map(
    fn,
    items,
    *,
    max_workers: int = 8,
    total_timeout: float | None = None,
    default=None,
    on_error=None,
) -> list:
    """Bounded concurrent map with hard wall-clock total_timeout and non-blocking shutdown."""
    items_list = list(items)
    if not items_list:
        return []
    workers = max(1, min(int(max_workers), len(items_list)))
    pool = ThreadPoolExecutor(max_workers=workers)
    results = [default] * len(items_list)
    try:
        fut_to_idx = {pool.submit(fn, item): (idx, item) for idx, item in enumerate(items_list)}
        done, not_done = concurrent.futures.wait(fut_to_idx.keys(), timeout=total_timeout)
        for fut in not_done:
            fut.cancel()
        ordered_futs = sorted(fut_to_idx.items(), key=lambda kv: kv[1][0])
        for fut, (idx, item) in ordered_futs:
            if fut in done:
                try:
                    results[idx] = fut.result()
                except Exception as exc:
                    if on_error is not None:
                        on_error(item, exc)
                    results[idx] = default
            else:
                if on_error is not None:
                    on_error(item, TimeoutError(f"parallel_map timed out after {total_timeout}s"))
                results[idx] = default
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results


_RSS_UA = DEFAULT_BROWSER_UA


def fetch_rss(feed_url: str, limit: int = 10, timeout: int = 30,
              retries: int = 2) -> list:
    last_exc = None
    sess_fn = bu_attr("get_thread_session", get_thread_session)
    time_mod = bu_attr("time", time)
    fp_mod = bu_attr("feedparser", feedparser)
    for attempt in range(retries + 1):
        try:
            resp = sess_fn().get(feed_url, headers={"User-Agent": _RSS_UA},
                                 timeout=timeout)
            resp.raise_for_status()
            parsed = fp_mod.parse(resp.content)
            entries = list(parsed.entries or [])
            return entries[:limit] if limit else entries
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time_mod.sleep(3 * (attempt + 1))
    print(f"[bot_utils] fetch_rss 失败：{feed_url} → {last_exc}", file=sys.stderr)
    return []


_ARTICLE_UA = _RSS_UA

_ARTICLE_BLOCK_RE = re.compile(r"(?is)<(script|style|noscript|nav|header|footer|aside|form)\b.*?</\1>")
_ARTICLE_P_RE = re.compile(r"(?is)<p[ >].*?</p>")
_ARTICLE_TAG_RE = re.compile(r"(?s)<[^>]+>")
_ARTICLE_WS_RE = re.compile(r"\s+")
_ARTICLE_JSONLD_RE = re.compile(
    r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>'
)


def _article_norm(text: str) -> str:
    return _ARTICLE_WS_RE.sub(" ", html.unescape(text)).strip()


def _article_from_jsonld(raw_html: str) -> str:
    """从所有 JSON-LD 块里挖出最长的 articleBody。"""
    best = ""
    for block in _ARTICLE_JSONLD_RE.findall(raw_html):
        try:
            data = json.loads(block.strip())
        except Exception:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                body = node.get("articleBody")
                if isinstance(body, str) and len(body) > len(best):
                    best = body
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
    return _article_norm(best)


def _article_from_paragraphs(raw_html: str) -> str:
    """去掉脚本/导航等噪声后，拼接有实质长度的 <p> 文本。"""
    body = _ARTICLE_BLOCK_RE.sub(" ", raw_html)
    paras = []
    for p in _ARTICLE_P_RE.findall(body):
        t = _article_norm(_ARTICLE_TAG_RE.sub(" ", p))
        if len(t) >= 40:
            paras.append(t)
    return " ".join(paras).strip()


_ARTICLE_MAX_BYTES = 2 * 1024 * 1024
_ARTICLE_ALLOWED_CT = ("text/html", "application/xhtml+xml", "text/plain")


def _decode_http_bytes(raw_bytes: bytes, content_type: str = "", resp_encoding: str | None = None) -> str:
    """稳健解码网页字节：优先响应头显式非 ISO-8859-1 编码，其次 UTF-8，最后回退 chardet/apparent。"""
    if not raw_bytes:
        return ""
    m_cs = re.search(r"charset\s*=\s*['\"]?([A-Za-z0-9._-]+)", content_type or "", re.I)
    if m_cs:
        enc = m_cs.group(1).strip()
        try:
            return raw_bytes.decode(enc)
        except Exception:
            pass
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if resp_encoding and resp_encoding.lower() not in ("iso-8859-1", "latin-1", "latin1"):
        try:
            return raw_bytes.decode(resp_encoding, errors="replace")
        except Exception:
            pass
    return raw_bytes.decode("utf-8", errors="replace")


def fetch_article_text(url: str, timeout: int = 10,
                       max_chars: int = 1800, min_chars: int = 300) -> str:
    """best-effort 抓文章正文；失败/被墙/非 HTML/超大文件/正文过短一律返回 ""（调用方回退 RSS 摘要）。"""
    if not url:
        return ""
    time_mod = bu_attr("time", time)
    sess_fn = bu_attr("get_thread_session", get_thread_session)
    deadline = time_mod.monotonic() + max(float(timeout), 3.0)
    try:
        with sess_fn().get(
            url,
            headers={"User-Agent": _ARTICLE_UA,
                     "Accept-Language": "en-US,en;q=0.9"},
            timeout=timeout,
            stream=True,
        ) as resp:
            if resp.status_code != 200:
                return ""
            ct = (resp.headers.get("Content-Type") or "").lower()
            if ct and not any(allowed in ct for allowed in _ARTICLE_ALLOWED_CT):
                return ""
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if time_mod.monotonic() >= deadline:
                    break
                if not chunk:
                    continue
                chunks.append(chunk)
                total += len(chunk)
                if total >= _ARTICLE_MAX_BYTES:
                    break
            raw = _decode_http_bytes(b"".join(chunks), ct, resp.encoding)
    except Exception:
        return ""

    text = _article_from_jsonld(raw)
    if len(text) < min_chars:
        alt = _article_from_paragraphs(raw)
        if len(alt) > len(text):
            text = alt
    if len(text) < min_chars:
        return ""
    return text[:max_chars]


_env_proxy_cands = [p.strip() for p in os.getenv("PROXY_CANDIDATES", "").split(",") if p.strip()]
PROXY_CANDIDATES = tuple(_env_proxy_cands) if _env_proxy_cands else ("1082", "12450")
_PROBE_URL = "https://www.gstatic.com/generate_204"


def _probe(proxy_url: str | None, timeout: int = 5) -> bool:
    req_mod = bu_attr("requests", requests)
    probe_url = bu_attr("_PROBE_URL", _PROBE_URL)
    try:
        with req_mod.Session() as s:
            s.trust_env = False
            s.proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
            resp = s.get(probe_url, timeout=timeout)
            return resp.status_code in (200, 204)
    except Exception:
        return False


def resolve_proxy(configured: str | None, candidates=PROXY_CANDIDATES,
                  timeout: int = 5) -> tuple[str | None, bool]:
    """返回 (可用代理 URL, 是否发生了端口切换)。"""
    if not configured or not configured.strip():
        return None, False

    probe_fn = bu_attr("_probe", _probe)
    raw = configured.strip()
    m = re.match(r"^(https?://)([^:/]+)(?::(\d+))?", raw)
    if not m:
        return (raw, False) if probe_fn(raw, timeout) else (("", True) if probe_fn(None, timeout) else (None, False))

    scheme, host, cur_port = m.group(1), m.group(2), m.group(3)
    is_local = host.lower() in ("127.0.0.1", "localhost", "::1")

    ports_to_try: list[str] = []
    if cur_port:
        ports_to_try.append(cur_port)
    if is_local:
        for p in candidates:
            if p not in ports_to_try:
                ports_to_try.append(p)

    for port in ports_to_try:
        alt = f"{scheme}{host}:{port}"
        if probe_fn(alt, timeout):
            switched = (port != cur_port)
            if switched:
                print(f"[bot_utils] 已自动切换至可用本地代理 {alt}（原配置 {configured}）", file=sys.stderr)
            return alt, switched

    if probe_fn(None, timeout):
        print(f"[bot_utils] 代理端口（{', '.join(ports_to_try)}）均不通，但直连(TUN模式)可达，已自动切换为直连", file=sys.stderr)
        return "", True

    return None, False


_ORIG_RESOLVE_PROXY = resolve_proxy
_PROXY_CACHE_LOCK = threading.Lock()
_PROXY_CACHE: dict[str, tuple[float, tuple[str | None, bool]]] = {}


def clear_proxy_cache() -> None:
    """Clear cached proxy resolution results."""
    with _PROXY_CACHE_LOCK:
        _PROXY_CACHE.clear()


def resolve_proxy_cached(
    configured: str | None,
    timeout: int = 4,
    *,
    ttl: float = 300.0,
) -> tuple[str | None, bool]:
    """Thread-safe TTL cache around resolve_proxy(configured, timeout=timeout)."""
    cur_resolve = bu_attr("resolve_proxy", resolve_proxy)
    orig_resolve = bu_attr("_ORIG_RESOLVE_PROXY", _ORIG_RESOLVE_PROXY)
    if cur_resolve is not orig_resolve:
        return cur_resolve(configured, timeout=timeout)

    time_mod = bu_attr("time", time)
    key = (configured or "").strip()
    now = time_mod.monotonic()
    with _PROXY_CACHE_LOCK:
        entry = _PROXY_CACHE.get(key)
        if entry is not None:
            expires_at, val = entry
            if now < expires_at:
                return val

    res = cur_resolve(configured, timeout=timeout)
    with _PROXY_CACHE_LOCK:
        _PROXY_CACHE[key] = (time_mod.monotonic() + ttl, res)
    return res


def proxy_ok(configured: str | None, session=None) -> tuple[bool, str | None]:
    """代理预检 + 端口自愈，返回 (是否放行, 此后应使用的代理)。"""
    os_mod = bu_attr("os", os)
    resolved, switched = bu_attr("resolve_proxy", resolve_proxy)(configured)
    if resolved is None:
        return (not configured), configured
    if switched:
        if resolved == "":
            if session is not None:
                session.proxies = {}
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
                os_mod.environ.pop(k, None)
            return True, None
        if session is not None:
            session.proxies = {"http": resolved, "https": resolved}
        os_mod.environ["HTTP_PROXY"] = resolved
        os_mod.environ["HTTPS_PROXY"] = resolved
        os_mod.environ["http_proxy"] = resolved
        os_mod.environ["https_proxy"] = resolved
    return True, resolved
