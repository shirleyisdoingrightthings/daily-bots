"""Thread-local HTTP sessions, bounded parallel map, RSS/article fetching, and proxy self-healing."""

from __future__ import annotations

import concurrent.futures
import html
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import requests
from requests.adapters import HTTPAdapter, TimeoutSauce

from _bot_core import bu_attr
from _bot_core.runtime import DEFAULT_BROWSER_UA, redact_secrets
from _bot_core.web_urls import http_url_parts

_THREAD_LOCAL = threading.local()


def remaining_timeout(timeout=None):
    """Clamp an operation to its enclosing worker's remaining wall-clock budget."""
    deadline = getattr(_THREAD_LOCAL, "deadline", None)
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("Worker deadline expired")
    return left if timeout is None else min(timeout, left)


def retry_sleep(seconds):
    if remaining_timeout(seconds) < seconds:
        raise TimeoutError("Retry would exceed the worker deadline")
    bu_attr("time", time).sleep(seconds)


class _DeadlineAdapter(HTTPAdapter):
    def send(self, request, **kwargs):
        left = remaining_timeout()
        if left is not None:
            timeout = kwargs.get("timeout")
            if isinstance(timeout, tuple):
                connect, read = timeout
            elif isinstance(timeout, TimeoutSauce):
                timeout = timeout.clone()
                timeout.start_connect()
                connect, read = timeout.connect_timeout, timeout.read_timeout
            else:
                connect = read = timeout
            kwargs["timeout"] = TimeoutSauce(
                total=left, connect=min(left, connect or left), read=min(left, read or left)
            )
        return super().send(request, **kwargs)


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
        adapter = _DeadlineAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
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
    outer_dl = getattr(_THREAD_LOCAL, "deadline", None)
    budget = remaining_timeout(total_timeout)
    if outer_dl is not None and budget is not None:
        outer_rem = outer_dl - time.monotonic()
        reserve = min(1.5, max(0.2, outer_rem * 0.15))
        if outer_rem > reserve:
            budget = min(budget, outer_rem - reserve)
    deadline = None if budget is None else time.monotonic() + budget

    def run_item(item):
        _THREAD_LOCAL.deadline = deadline
        try:
            remaining_timeout()
            return fn(item)
        finally:
            del _THREAD_LOCAL.deadline

    pool = ThreadPoolExecutor(max_workers=workers)
    results = [default] * len(items_list)
    try:
        fut_to_idx = {pool.submit(run_item, item): (idx, item) for idx, item in enumerate(items_list)}
        wait_time = None if deadline is None else max(0, deadline - time.monotonic())
        done, not_done = concurrent.futures.wait(fut_to_idx.keys(), timeout=wait_time)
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
_RSS_MAX_BYTES = 5 * 1024 * 1024


def fetch_rss(
    feed_url: str,
    limit: int = 10,
    timeout: int = 30,
    retries: int = 2,
    max_bytes: int = _RSS_MAX_BYTES,
) -> list:
    last_exc = None
    sess_fn = bu_attr("get_thread_session", get_thread_session)
    fp_mod = bu_attr("feedparser", feedparser)
    cap = max(1024, int(max_bytes))
    for attempt in range(retries + 1):
        resp = None
        try:
            resp = sess_fn().get(
                feed_url,
                headers={"User-Agent": _RSS_UA},
                timeout=remaining_timeout(timeout),
                stream=True,
            )
            resp.raise_for_status()
            headers = getattr(resp, "headers", None) or {}
            cl_raw = headers.get("Content-Length") if hasattr(headers, "get") else None
            if cl_raw is not None:
                cl_str = str(cl_raw).strip()
                if cl_str.isdigit() and int(cl_str) > cap:
                    raise ValueError(f"RSS 响应超过 {cap} 字节上限")

            raw_bytes = b""
            iter_fn = getattr(resp, "iter_content", None)
            if callable(iter_fn):
                chunks: list[bytes] = []
                total = 0
                saw_bytes = False
                for chunk in iter_fn(chunk_size=65536):
                    if not chunk:
                        continue
                    if not isinstance(chunk, (bytes, bytearray)):
                        chunks = []
                        saw_bytes = False
                        break
                    saw_bytes = True
                    total += len(chunk)
                    if total > cap:
                        raise ValueError(f"RSS 响应超过 {cap} 字节上限")
                    chunks.append(bytes(chunk))
                if saw_bytes:
                    raw_bytes = b"".join(chunks)

            if not raw_bytes:
                fallback = getattr(resp, "content", b"") or b""
                if isinstance(fallback, (bytes, bytearray)):
                    if len(fallback) > cap:
                        raise ValueError(f"RSS 响应超过 {cap} 字节上限")
                    raw_bytes = bytes(fallback)

            parsed = fp_mod.parse(raw_bytes)
            entries = list(parsed.entries or [])
            return entries[:limit] if limit else entries
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                retry_sleep(3 * (attempt + 1))
        finally:
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
    print(f"[bot_utils] fetch_rss 失败：{redact_secrets(feed_url)} → {redact_secrets(str(last_exc))}", file=sys.stderr)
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


def _public_article_addresses(host, port):
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(ipaddress.ip_address(record[4][0]) for record in records))
    for ip in addresses:
        # IPv6 transition mechanisms can embed destinations of a different scope.
        if (not ip.is_global or ip.is_multicast or ip.is_reserved or
            (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
            raise ValueError("Article host must resolve exclusively to public addresses")
    return addresses


class _ArticleAdapter(HTTPAdapter):
    """Connect to a verified address while authenticating TLS for the original DNS name."""

    def __init__(self, tls_host):
        self.tls_options = {"server_hostname": tls_host, "assert_hostname": tls_host} if tls_host else {}
        super().__init__()

    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        super().init_poolmanager(connections, maxsize, block, **self.tls_options, **kwargs)

    def proxy_manager_for(self, proxy, **kwargs):
        return super().proxy_manager_for(proxy, **self.tls_options, **kwargs)


@contextmanager
def _open_article(url, deadline, clock):
    http_url_parts(url)
    req = requests.Request("GET", url, headers={
        "User-Agent": _ARTICLE_UA, "Accept-Language": "en-US,en;q=0.9",
    }).prepare()
    parts = http_url_parts(req.url)
    req.headers["Host"] = parts.netloc
    port = parts.port or (443 if parts.scheme == "https" else 80)
    addresses = _public_article_addresses(parts.hostname, port)
    session = bu_attr("get_thread_session", get_thread_session)()
    settings = session.merge_environment_settings(req.url, {}, True, None, None)
    # Select the proxy for the original hostname, before pinning the wire destination.
    proxy = requests.utils.select_proxy(req.url, settings["proxies"])
    settings["proxies"] = {parts.scheme: proxy} if proxy else {}
    adapter = _ArticleAdapter(parts.hostname if parts.scheme == "https" else None)
    try:
        for ip in addresses:
            remaining = deadline - clock()
            if remaining <= 0:
                break
            netloc = f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}"
            req.url = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
            try:
                response = adapter.send(req, timeout=remaining, **settings)
            except requests.ConnectionError:
                continue
            with response:
                yield response
            return
        raise OSError("No public address could be reached before the deadline")
    finally:
        adapter.close()


def fetch_article_text(url: str, timeout: int = 10,
                       max_chars: int = 1800, min_chars: int = 300) -> str:
    """Best-effort public article fetch. Return empty text to fall back to the RSS summary."""
    clock = bu_attr("time", time).monotonic
    try:
        deadline = clock() + remaining_timeout(timeout)
        for _ in range(6):  # Initial request and at most five independently validated redirects.
            with _open_article(url, deadline, clock) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers["Location"])
                    continue
                if resp.status_code != 200:
                    return ""
                ct = (resp.headers.get("Content-Type") or "").lower()
                mime = ct.partition(";")[0].strip()
                if mime and mime not in _ARTICLE_ALLOWED_CT:
                    return ""
                body = bytearray()
                for chunk in resp.iter_content(chunk_size=65536):
                    if clock() >= deadline:
                        break
                    body.extend(chunk[:_ARTICLE_MAX_BYTES - len(body)])
                    if len(body) == _ARTICLE_MAX_BYTES:
                        break
                raw = _decode_http_bytes(bytes(body), ct, resp.encoding)
                break
        else:
            return ""
    except Exception:
        return ""

    if mime == "text/plain":
        text = _ARTICLE_WS_RE.sub(" ", raw).strip()
    else:
        text = _article_from_jsonld(raw)
        if len(text) < min_chars:
            alt = _article_from_paragraphs(raw)
            if len(alt) > len(text):
                text = alt
    if len(text) < min_chars:
        return ""
    return text[:max_chars]


_env_proxy_cands = [p.strip() for p in os.getenv("PROXY_CANDIDATES", "").split(",") if p.strip()]
PROXY_CANDIDATES: tuple[str, ...] = tuple(_env_proxy_cands)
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


def resolve_proxy(configured: str | None, candidates=None,
                  timeout: int = 5) -> tuple[str | None, bool]:
    """返回 (可用代理 URL, 是否发生了端口切换)。"""
    if not configured or not configured.strip():
        return None, False

    if candidates is None:
        default_cands = bu_attr("PROXY_CANDIDATES", PROXY_CANDIDATES)
        if default_cands:
            resolved_candidates = tuple(default_cands)
        else:
            raw_env = bu_attr("os", os).getenv("PROXY_CANDIDATES", "")
            resolved_candidates = tuple(p.strip() for p in raw_env.split(",") if p.strip())
    else:
        resolved_candidates = tuple(candidates)

    probe_fn = bu_attr("_probe", _probe)
    raw = configured.strip()
    if probe_fn(raw, timeout):
        return raw, False

    try:
        parts = urlsplit(raw)
        host, current_port = parts.hostname, parts.port
    except ValueError:
        host, current_port = None, None
    if host in ("127.0.0.1", "localhost", "::1") and parts.scheme in ("http", "https"):
        userinfo, sep, _ = parts.netloc.rpartition("@")
        authority = f"{userinfo}{sep}" + (f"[{host}]" if ":" in host else host)
        for port in resolved_candidates:
            if not re.fullmatch(r"[0-9]{1,5}", str(port)):
                continue
            if not 1 <= int(port) <= 65535 or int(port) == current_port:
                continue
            alt = parts._replace(netloc=f"{authority}:{port}").geturl()
            if probe_fn(alt, timeout):
                print(f"[bot_utils] 已自动切换至本地代理端口 {port}", file=sys.stderr)
                return alt, True

    if probe_fn(None, timeout):
        print("[bot_utils] 配置代理不可用，已自动切换为直连", file=sys.stderr)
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
