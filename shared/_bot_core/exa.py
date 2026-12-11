"""Exa REST client, proxy/TLS resilience, `/contents`, and `/search` helpers."""

from __future__ import annotations

import json
import os
import re
import ssl
import sys
import time
from pathlib import Path

import requests

from _bot_core import bu_attr
from _bot_core.network import remaining_timeout
from _bot_core.runtime import redact_secrets

EXA_API_BASE = "https://api.exa.ai"
EXA_ALLOWED_EFFORTS = ("minimal", "low", "medium", "high")
_EXA_DEFAULT_EFFORT = "medium"
_EXA_MCP_CONFIG_PATH = Path.home() / ".gemini" / "config" / "mcp_config.json"
_EXA_WS_RE = re.compile(r"\s+")


def _resolve_proxy_cached(configured: str | None, timeout: int = 4):
    fn = bu_attr("resolve_proxy_cached", None)
    if fn is None:
        from _bot_core.network import resolve_proxy_cached as fn
    return fn(configured, timeout=timeout)


def _get_thread_session(**kwargs):
    fn = bu_attr("get_thread_session", None)
    if fn is None:
        from _bot_core.network import get_thread_session as fn
    return fn(**kwargs)


def _url_key(url: str) -> str:
    fn = bu_attr("url_key", None)
    if fn is None:
        from _bot_core.ledger import url_key as fn
    return fn(url)


def get_exa_api_key() -> str:
    """获取 Exa API Key：优先读环境变量 EXA_API_KEY，本地调试时回退读 mcp_config.json。"""
    os_mod = bu_attr("os", os)
    key = (os_mod.getenv("EXA_API_KEY") or "").strip()
    if key:
        return key
    cfg_path = bu_attr("_EXA_MCP_CONFIG_PATH", _EXA_MCP_CONFIG_PATH)
    try:
        if cfg_path.exists():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            exa = (cfg.get("mcpServers") or {}).get("exa") or {}
            hdr_key = ((exa.get("headers") or {}).get("x-api-key") or "").strip()
            if hdr_key:
                return hdr_key
            raw_url = exa.get("serverUrl") or exa.get("url") or ""
            m = re.search(r"[?&]exaApiKey=([^&]+)", raw_url)
            if m:
                return m.group(1).strip()
    except Exception:
        pass
    return ""


def exa_enrich_enabled(default_enabled: bool = False) -> bool:
    """判断当前运行是否启用 Exa 定向补盲（需同时满足开关开启且存在 API Key）。"""
    os_mod = bu_attr("os", os)
    flag = os_mod.getenv("ENABLE_EXA_ENRICH")
    if flag is not None:
        if flag.strip().lower() not in ("1", "true", "yes", "on"):
            return False
    elif not default_enabled:
        return False
    return bool(bu_attr("get_exa_api_key", get_exa_api_key)())


def _normalize_exa_effort(effort: str | None = None) -> str:
    """将 effort 收敛到固定预算档位，禁止定时脚本误用 auto/ultra。"""
    os_mod = bu_attr("os", os)
    raw = (effort or os_mod.getenv("EXA_AGENT_EFFORT") or _EXA_DEFAULT_EFFORT).strip().lower()
    if raw in EXA_ALLOWED_EFFORTS:
        return raw
    print(
        f"[bot_utils] Exa effort={raw!r} 不在安全固定档位 {EXA_ALLOWED_EFFORTS} 内，回退为 {_EXA_DEFAULT_EFFORT}",
        file=sys.stderr,
    )
    return _EXA_DEFAULT_EFFORT


def _resolve_exa_proxy_candidates() -> list[str | None]:
    """返回访问海外 api.exa.ai 的候选链路列表（按优先级排序：优先可用代理，次选直连互备）。

    背景：macOS 系统 Python 3.9（LibreSSL 2.8.3）在国内直连 Cloudflare/api.exa.ai 时易遇
    SSLEOFError(8, EOF occurred in violation of protocol)；优先走稳定本地代理并在 SSL/连接异常时
    自动切换备选链路重试，可根治单次握手抖动导致的补盲丢失。"""
    os_mod = bu_attr("os", os)
    candidates: list[str | None] = []
    configured = (os_mod.getenv("HTTPS_PROXY") or os_mod.getenv("HTTP_PROXY") or "").strip()
    if configured:
        resolved, _ = _resolve_proxy_cached(configured, timeout=4)
        if resolved:
            candidates.append(resolved)
        candidates.append(None)
    else:
        candidates.append(None)

    dedup: list[str | None] = []
    for c in candidates:
        if c not in dedup:
            dedup.append(c)
    return dedup


def _exa_headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "x-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


_PRE_SEND_EXC_NAMES = frozenset({
    "ConnectTimeoutError",
    "NewConnectionError",
    "NameResolutionError",
    "ProxyError",
})
_TLS_HANDSHAKE_FRAMES = frozenset({
    "do_handshake",
    "wrap_socket",
    "ssl_wrap_socket",
    "_ssl_wrap_socket_impl",
    "_ssl_wrap_socket_and_match_hostname",
    "_validate_conn",
    "connect",
})
_POST_SEND_FRAMES = frozenset({
    "getresponse",
    "_read_status",
    "read",
    "read1",
    "readinto",
    "readline",
    "recv",
    "recv_into",
    "sendall",
    "putrequest",
    "_send_request",
    "_send_output",
})


def _walk_exception_chain(exc: BaseException) -> list[BaseException]:
    """Traverse linked exceptions (__cause__ / __context__ / .reason / .args) without cycles."""
    out: list[BaseException] = []
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        cid = id(cur)
        if cid in seen:
            continue
        seen.add(cid)
        out.append(cur)
        for nxt in (
            getattr(cur, "__cause__", None),
            getattr(cur, "__context__", None),
            getattr(cur, "reason", None),
        ):
            if isinstance(nxt, BaseException):
                stack.append(nxt)
        for arg in getattr(cur, "args", ()) or ():
            if isinstance(arg, BaseException):
                stack.append(arg)
    return out


def _tb_frame_names(tb) -> list[str]:
    names: list[str] = []
    while tb is not None:
        names.append(tb.tb_frame.f_code.co_name)
        tb = tb.tb_next
    return names


def _is_pre_send_network_error(exc: BaseException) -> bool:
    """Return True only when the failure is proven to happen before HTTP request bytes are sent.

    Fail-closed for non-idempotent paid calls (e.g. POST /agent/runs): ReadTimeout,
    generic Timeout, post-send ConnectionError/SSLError, or ambiguous errors return False.
    """
    req_mod = bu_attr("requests", requests)
    if isinstance(exc, (req_mod.exceptions.ConnectTimeout, req_mod.exceptions.ProxyError)):
        return True

    chain = _walk_exception_chain(exc)
    for item in chain:
        if type(item).__name__ in _PRE_SEND_EXC_NAMES:
            return True

    if isinstance(exc, req_mod.exceptions.SSLError):
        for item in chain:
            if isinstance(item, ssl.SSLError):
                frames = _tb_frame_names(item.__traceback__)
                if (
                    frames
                    and any(f in _TLS_HANDSHAKE_FRAMES for f in frames)
                    and not any(f in _POST_SEND_FRAMES for f in frames)
                ):
                    return True
    return False


def _exa_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict | None = None,
    timeout: int = 25,
    session: requests.Session | None = None,
    retries: int = 2,
    connect_retries: int = 0,
    allow_redirects: bool = True,
    op_name: str = "Exa",
) -> requests.Response | None:
    """统一执行 Exa HTTP 请求：自动处理 SSLEOFError / 网络抖动重试与代理↔直连互切，
    并对 401/402/400/429 给出明确分类告警（非可恢复错误不盲目重试）。

    connect_retries 允许在 retries=0 的付费请求上，仅对确认发生在发包前的建连/TLS 握手失败
    安全切链路重试，绝不重放已发出的请求。"""
    os_mod = bu_attr("os", os)
    time_mod = bu_attr("time", time)
    req_mod = bu_attr("requests", requests)

    if session is not None:
        proxy_cands: list[str | None] = [
            session.proxies.get("https") or session.proxies.get("http") or None
        ]
        # 若调用方传入的是固定 Session，仅在配置了代理环境变量时追加备选链路兜底
        env_proxy = (os_mod.getenv("HTTPS_PROXY") or os_mod.getenv("HTTP_PROXY") or "").strip()
        fallback = None if proxy_cands[0] else (
            (_resolve_proxy_cached(env_proxy, timeout=3)[0] or None) if env_proxy else None
        )
        if fallback != proxy_cands[0]:
            proxy_cands.append(fallback)
    else:
        proxy_cands = bu_attr("_resolve_exa_proxy_candidates", _resolve_exa_proxy_candidates)()

    cur_idx = 0
    if session is not None:
        cur_sess = session
    else:
        px = proxy_cands[0]
        cur_sess = _get_thread_session(direct=(px is None), proxy_url=px)
    last_exc: Exception | None = None
    max_attempts = max(int(retries), int(connect_retries)) + 1

    for attempt in range(max_attempts):
        try:
            resp = cur_sess.request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=remaining_timeout(timeout),
                allow_redirects=allow_redirects,
            )
        except (req_mod.exceptions.SSLError, req_mod.exceptions.ConnectionError, req_mod.exceptions.Timeout) as exc:
            last_exc = exc
            is_pre_send = (
                attempt < connect_retries
                and bu_attr("_is_pre_send_network_error", _is_pre_send_network_error)(exc)
            )
            if attempt < retries or is_pre_send:
                # 发生 SSL/连接异常时切换线程本地 Session，并在代理与直连间切换一次
                cur_idx = (cur_idx + 1) % len(proxy_cands)
                px_next = proxy_cands[cur_idx]
                cur_sess = _get_thread_session(direct=(px_next is None), proxy_url=px_next)
                wait_s = 1.5 * (attempt + 1)
                via = redact_secrets(px_next) if px_next else "直连"
                stage = "建连/握手阶段异常" if (attempt >= retries and is_pre_send) else "连接异常"
                print(
                    f"[WARN] {op_name} 第 {attempt + 1} 次{stage} ({type(exc).__name__})，"
                    f"{wait_s:.1f}s 后切至 {via} 重试...",
                    file=sys.stderr,
                )
                time_mod.sleep(remaining_timeout(wait_s))
                continue
            print(f"[WARN] {op_name} 请求失败（已重试 {attempt} 次）: {redact_secrets(str(exc))}", file=sys.stderr)
            return None
        except Exception as exc:
            print(f"[WARN] {op_name} 请求异常: {redact_secrets(str(exc))}", file=sys.stderr)
            return None

        code = resp.status_code
        if 200 <= code < 300:
            return resp
        if code in (401, 403):
            print(
                f"[ERR] {op_name} 鉴权失败 (HTTP {code})：请检查 EXA_API_KEY 是否有效 — {resp.text[:180]}",
                file=sys.stderr,
            )
            return None
        if code == 402:
            print(
                f"[ERR] {op_name} 额度/余额不足 (HTTP 402)：请检查 Exa 账户余额 — {resp.text[:180]}",
                file=sys.stderr,
            )
            return None
        if code == 400:
            print(
                f"[WARN] {op_name} 参数或 Schema 校验失败 (HTTP 400): {resp.text[:240]}",
                file=sys.stderr,
            )
            return None
        if code in (429, 500, 502, 503, 504):
            if attempt < retries:
                wait_s = 2.0 * (attempt + 1)
                print(
                    f"[WARN] {op_name} 服务端限流/临时错误 (HTTP {code})，{wait_s:.1f}s 后重试...",
                    file=sys.stderr,
                )
                time_mod.sleep(remaining_timeout(wait_s))
                continue
            print(
                f"[WARN] {op_name} 服务端错误 (HTTP {code}，已重试 {retries} 次): {resp.text[:180]}",
                file=sys.stderr,
            )
            return None

        print(f"[WARN] {op_name} 返回异常状态 (HTTP {code}): {resp.text[:180]}", file=sys.stderr)
        return None

    if last_exc:
        print(f"[WARN] {op_name} 最终失败: {redact_secrets(str(last_exc))}", file=sys.stderr)
    return None


def exa_fetch_contents(
    urls: list[str],
    *,
    max_chars: int = 1600,
    timeout: int = 25,
    session: requests.Session | None = None,
) -> dict[str, str]:
    """批量调用 Exa /contents 补全抓不到正文的 URL（如短摘要/反爬页）。

    返回 {url_key(url): 正文文本}，任意异常返回 {}，不中断主流程。"""
    api_key = bu_attr("get_exa_api_key", get_exa_api_key)()
    clean_urls = [u.strip() for u in (urls or []) if isinstance(u, str) and u.strip().startswith("http")]
    clean_urls = list(dict.fromkeys(clean_urls))
    if not api_key or not clean_urls:
        return {}

    payload = {
        "urls": clean_urls,
        "text": {"maxCharacters": int(max_chars)},
    }
    resp = bu_attr("_exa_request", _exa_request)(
        "POST",
        f"{EXA_API_BASE}/contents",
        headers=_exa_headers(api_key),
        json_body=payload,
        timeout=timeout,
        session=session,
        retries=2,
        op_name="Exa /contents",
    )
    if resp is None:
        return {}
    try:
        data = resp.json() or {}
    except Exception as exc:
        print(f"[WARN] Exa /contents JSON 解析失败: {exc}", file=sys.stderr)
        return {}

    out: dict[str, str] = {}
    for row in (data.get("results") or []):
        if not isinstance(row, dict):
            continue
        raw_url = (row.get("url") or row.get("id") or "").strip()
        txt = _EXA_WS_RE.sub(" ", (row.get("text") or "").strip())
        if raw_url and len(txt) >= 120:
            out[_url_key(raw_url)] = txt[:max_chars]
    return out


def exa_search_fallback(
    query: str,
    *,
    num_results: int = 3,
    max_chars: int = 1000,
    category: str | None = None,
    start_published_date: str | None = None,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    timeout: int = 20,
    session: requests.Session | None = None,
) -> list[dict]:
    """轻量调用 Exa /search（含正文摘录），用于补齐付费墙短摘要、财报/公告原文或缺失的当日宏观日程结果。

    支持可选 category（如 Exa Financial Markets 的 'financial report' 或 'news'）与 exclude_domains。"""
    api_key = bu_attr("get_exa_api_key", get_exa_api_key)()
    q = (query or "").strip()
    if not api_key or not q:
        return []

    payload: dict = {
        "query": q,
        "numResults": max(1, min(int(num_results), 5)),
        "type": "auto",
        "contents": {"text": {"maxCharacters": int(max_chars)}},
    }
    if category:
        payload["category"] = str(category).strip()
    if start_published_date:
        payload["startPublishedDate"] = start_published_date
    if include_domains:
        payload["includeDomains"] = list(include_domains)
    if exclude_domains:
        payload["excludeDomains"] = list(exclude_domains)

    op = f"Exa /search[{category}]" if category else "Exa /search"
    resp = bu_attr("_exa_request", _exa_request)(
        "POST",
        f"{EXA_API_BASE}/search",
        headers=_exa_headers(api_key),
        json_body=payload,
        timeout=timeout,
        session=session,
        retries=2,
        op_name=f"{op}({q[:32]})",
    )
    if resp is None:
        return []
    try:
        data = resp.json() or {}
    except Exception as exc:
        print(f"[WARN] {op} JSON 解析失败 ({q[:40]}): {exc}", file=sys.stderr)
        return []

    results: list[dict] = []
    for row in (data.get("results") or []):
        if not isinstance(row, dict):
            continue
        txt = _EXA_WS_RE.sub(" ", (row.get("text") or "").strip())
        title = (row.get("title") or "").strip()
        url = (row.get("url") or "").strip()
        if txt or title:
            results.append({
                "title": title,
                "url": url,
                "published_date": (row.get("publishedDate") or "").strip(),
                "text": txt[:max_chars],
            })
    return results
