"""Top-level Notion HTTP client with proxy/curl fallback, retry guard, and session lifecycle."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

import requests

from _notion import NOTION_MARKDOWN_VERSION, NOTION_VERSION, na_attr
from _notion.tables import _build_fit_width_updates

_UNSET = object()


def _curl_escape(value: str) -> str:
    """Quote a value for a double-quoted curl config entry."""
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Invalid control character in curl config value")
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _safe_json(resp, default=None):
    """安全解析 HTTP 响应 JSON，避免截断或非法响应体抛出 JSONDecodeError。"""
    if resp is None:
        return default
    try:
        return resp.json()
    except (ValueError, TypeError):
        return default


class _TokenBucket:
    """线程安全的令牌桶限流器（默认 ~3 req/s，突发容量 3）。"""

    def __init__(self, rate: float = 3.0, capacity: float = 3.0):
        self._rate = max(float(rate), 0.1)
        self._capacity = max(float(capacity), 1.0)
        self._tokens = self._capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        time_mod = na_attr("time", time)
        with self._lock:
            now = time_mod.monotonic()
            elapsed = max(0.0, now - self._last)
            self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
            self._last = now
            self._tokens -= 1.0
            wait_s = max(0.0, -self._tokens / self._rate) if self._tokens < 0.0 else 0.0
        if wait_s > 0.0:
            time_mod.sleep(wait_s)


class _HeaderDict(dict):
    def __init__(self, mapping=None):
        super().__init__({str(k).lower(): str(v) for k, v in (mapping or {}).items()})

    def get(self, key, default=None):
        return super().get(str(key).lower(), default)

    def __contains__(self, key):
        return super().__contains__(str(key).lower())

    def __getitem__(self, key):
        return super().__getitem__(str(key).lower())


class _CurlResp:
    def __init__(self, status_code: int, text: str, headers: dict[str, str] | None = None):
        self.status_code, self.text, self.headers = status_code, text, _HeaderDict(headers)

    def json(self):
        return json.loads(self.text)


class NotionClient:
    """Resilient Notion API client with proxy/curl fallback and deterministic session cleanup."""

    def __init__(
        self, api_key: str, *, configured_proxy: str | None = None,
        resolved_proxy: str | None = None, notion_version: str = NOTION_VERSION,
    ):
        self.api_key = api_key
        self.configured_proxy = configured_proxy or ""
        self.resolved_proxy = resolved_proxy or None
        self.notion_version = notion_version
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Notion-Version": notion_version,
        }
        self._session_lock = threading.Lock()
        self._tracked_sessions: dict[int, requests.Session] = {}
        self._closed_session_ids: set[int] = set()
        self._active_proxy: str | None = resolved_proxy if resolved_proxy else None
        self._prefer_curl = False
        self._session = self._make_session(self._active_proxy)

    def __enter__(self) -> NotionClient:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        """Close all tracked requests.Session instances cleanly (idempotent)."""
        with self._session_lock:
            remaining = list(self._tracked_sessions.values())
        for sess_obj in remaining:
            self._close_session(sess_obj)

    def _track_session(self, s: requests.Session) -> requests.Session:
        sid = id(s)
        with self._session_lock:
            self._tracked_sessions[sid] = s
            self._closed_session_ids.discard(sid)
        return s

    def _close_session(self, s: requests.Session | None) -> None:
        if s is None:
            return
        sid = id(s)
        with self._session_lock:
            if sid in self._closed_session_ids:
                return
            self._closed_session_ids.add(sid)
            self._tracked_sessions.pop(sid, None)
        try:
            s.close()
        except Exception:
            pass

    def _make_session(self, proxy_url: str | None) -> requests.Session:
        req_mod = na_attr("requests", requests)
        s = req_mod.Session()
        s.trust_env = False
        s.proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
        return self._track_session(s)

    @staticmethod
    def _parse_curl_headers(raw_hdrs: str) -> dict[str, str]:
        parsed: dict[str, str] = {}
        for raw_line in raw_hdrs.splitlines():
            line = raw_line.rstrip("\r\n")
            if line.startswith("HTTP/"):
                parsed = {}
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                parsed[k.lower().strip()] = v.strip()
        return parsed

    def _curl_request(
        self, method: str, url: str, body_dict: dict | None = None,
        timeout: int = 35, *, notion_version: str = NOTION_VERSION, retry_on_ambiguous: bool = True,
    ):
        """LibreSSL 2.8.3 等系统 Python 对 Notion TLS 偶发 EOF 时，回退系统 /usr/bin/curl。"""
        os_mod = na_attr("os", os)
        sub_mod = na_attr("subprocess", subprocess)
        candidates: list[str | None] = []
        for p in (self.resolved_proxy, self.configured_proxy or None, None):
            p = None if p == "" else p
            if p not in candidates:
                candidates.append(p)

        tmp_path = hdr_tmp_path = None
        try:
            if body_dict is not None:
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as tf:
                    json.dump(body_dict, tf, ensure_ascii=False)
                    tmp_path = tf.name
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".hdr", delete=False) as hf:
                hdr_tmp_path = hf.name

            last_exc = None
            for px in candidates:
                Path(hdr_tmp_path).write_text("", encoding="utf-8")
                cmd = ["/usr/bin/curl", "-q", "-sS", "--globoff", "--max-time", str(timeout), "-X", method,
                       "-H", f"Notion-Version: {notion_version}", "-K", "-", "-D", hdr_tmp_path, "-w", "\n%{http_code}"]
                if tmp_path is not None:
                    cmd += ["-H", "Content-Type: application/json", "--data-binary", f"@{tmp_path}"]
                cmd.extend(["--", url])
                curl_cfg = f'header = "Authorization: Bearer {_curl_escape(self.api_key)}"\n'
                if px:
                    curl_cfg += f'proxy = "{_curl_escape(px)}"\n'
                r = sub_mod.run(cmd, input=curl_cfg, encoding="utf-8", capture_output=True, timeout=timeout + 5)
                if r.returncode != 0:
                    last_exc = RuntimeError(f"curl exit {r.returncode}: {r.stderr.strip()}")
                    if not retry_on_ambiguous and r.returncode == 28:
                        raise last_exc
                    continue
                body, _, code_str = r.stdout.rpartition("\n")
                try:
                    status_code = int(code_str.strip())
                except ValueError:
                    last_exc = RuntimeError(f"curl bad status output: {r.stdout[-120:]}")
                    if not retry_on_ambiguous:
                        raise last_exc
                    continue
                raw_hdrs = Path(hdr_tmp_path).read_text(encoding="utf-8", errors="replace") if os_mod.path.exists(hdr_tmp_path) else ""
                return _CurlResp(status_code, body, self._parse_curl_headers(raw_hdrs))
            raise last_exc or RuntimeError("curl fallback failed")
        finally:
            for p in (tmp_path, hdr_tmp_path):
                if p and os_mod.path.exists(p):
                    os_mod.unlink(p)

    def _get_active_session(self, worker_tls) -> tuple[requests.Session, str | None, bool]:
        with self._session_lock:
            use_curl, cur_proxy, main_sess = self._prefer_curl, self._active_proxy, self._session
        if use_curl or worker_tls is None:
            return main_sess, cur_proxy, use_curl
        ws = getattr(worker_tls, "session", None)
        wp = getattr(worker_tls, "proxy", _UNSET)
        if ws is None or wp != cur_proxy:
            new_ws = self._make_session(cur_proxy)
            if ws is not None and ws is not new_ws and ws is not main_sess:
                self._close_session(ws)
            worker_tls.session, worker_tls.proxy, ws = new_ws, cur_proxy, new_ws
        return ws, cur_proxy, False

    def _swap_session(self, alt_sess: requests.Session, alt_proxy: str | None, worker_tls) -> None:
        old_to_close = None
        with self._session_lock:
            self._active_proxy = alt_proxy
            if worker_tls is None:
                old_to_close = self._session if self._session is not alt_sess else None
                self._session = alt_sess
            else:
                old_ws = getattr(worker_tls, "session", None)
                if old_ws is not None and old_ws is not alt_sess and old_ws is not self._session:
                    old_to_close = old_ws
                worker_tls.session, worker_tls.proxy = alt_sess, alt_proxy
        if old_to_close is not None:
            self._close_session(old_to_close)

    def _req_with_fallback(self, method: str, url: str, *, worker_tls=None, retry_on_ambiguous: bool = True, **kwargs):
        os_mod = na_attr("os", os)
        req_mod = na_attr("requests", requests)
        body_dict = kwargs.get("json")
        notion_version = kwargs.pop("notion_version", self.notion_version)
        timeout_val = int(kwargs.get("timeout", 30))

        def _curl():
            return self._curl_request(
                method, url, body_dict, timeout=timeout_val,
                notion_version=notion_version, retry_on_ambiguous=retry_on_ambiguous,
            )

        cur_sess, cur_proxy, use_curl = self._get_active_session(worker_tls)
        if use_curl:
            return _curl()
        try:
            return cur_sess.request(method, url, **kwargs)
        except req_mod.RequestException as exc:
            if not retry_on_ambiguous and not isinstance(exc, req_mod.exceptions.ConnectionError):
                raise
            with self._session_lock:
                already_curl = self._prefer_curl
            if already_curl:
                return _curl()
            alt_proxy = None if cur_proxy else (self.configured_proxy or None)
            if alt_proxy != cur_proxy:
                alt_sess = self._make_session(alt_proxy)
                try:
                    resp_alt = alt_sess.request(method, url, **kwargs)
                    self._swap_session(alt_sess, alt_proxy, worker_tls)
                    return resp_alt
                except req_mod.RequestException:
                    if alt_sess is not cur_sess and alt_sess is not self._session:
                        self._close_session(alt_sess)
            if os_mod.path.exists("/usr/bin/curl"):
                with self._session_lock:
                    self._prefer_curl = True
                return _curl()
            raise

    @staticmethod
    def _parse_retry_after(resp_obj, attempt: int) -> float:
        hdrs = getattr(resp_obj, "headers", None)
        ra = hdrs.get("Retry-After") or hdrs.get("retry-after") if hasattr(hdrs, "get") else None
        if ra is None and hasattr(hdrs, "items"):
            ra = next((v for k, v in hdrs.items() if str(k).lower() == "retry-after"), None)
        if ra is not None:
            try:
                return min(max(float(str(ra).strip()), 1.0), 30.0)
            except (TypeError, ValueError):
                pass
        return float(min(2 ** attempt, 16))

    def request_with_retry(
        self, method: str, url: str, *, json_body: dict | None = None,
        timeout: int = 30, max_attempts: int = 4, notion_version: str = NOTION_VERSION,
        retry_on_ambiguous: bool = True, worker_tls=None,
    ):
        time_mod = na_attr("time", time)
        req_mod = na_attr("requests", requests)
        last_err = None
        if json_body is not None and notion_version == self.notion_version:
            req_headers = self.headers
        else:
            req_headers = dict(self.headers)
            req_headers["Notion-Version"] = notion_version
            if json_body is None:
                req_headers.pop("Content-Type", None)
        for attempt in range(max_attempts):
            try:
                req_kwargs = {"headers": req_headers, "timeout": timeout, "notion_version": notion_version, "worker_tls": worker_tls, "retry_on_ambiguous": retry_on_ambiguous}
                if json_body is not None:
                    req_kwargs["json"] = json_body
                resp_obj = self._req_with_fallback(method, url, **req_kwargs)
                if resp_obj.status_code == 429 and attempt + 1 < max_attempts:
                    time_mod.sleep(self._parse_retry_after(resp_obj, attempt))
                    continue
                if resp_obj.status_code >= 500 and retry_on_ambiguous and attempt + 1 < max_attempts:
                    time_mod.sleep(min(2 ** attempt, 8))
                    continue
                return resp_obj, None
            except Exception as exc:
                last_err = exc
                if not retry_on_ambiguous and not isinstance(exc, req_mod.exceptions.ConnectionError):
                    return None, last_err
                if attempt + 1 < max_attempts:
                    time_mod.sleep(min(2 ** attempt, 8))
        return None, last_err

    @staticmethod
    def _expect_json_dict(resp, err, action: str) -> tuple[dict | None, str]:
        if resp is None:
            return None, f"{action}异常: {err}"
        if resp.status_code >= 400:
            return None, f"{action}失败 HTTP {resp.status_code}: {resp.text}"
        data = _safe_json(resp)
        if not isinstance(data, dict):
            return None, f"{action}响应 JSON 解析失败: {getattr(resp, 'text', '')[:200]}"
        return data, ""

    def apply_table_fit_width(self, target_page_id: str, *, has_tables: bool) -> None:
        if not has_tables or not target_page_id:
            return
        time_mod = na_attr("time", time)
        try:
            updates: list[dict] = []
            for idx in range(2):
                time_mod.sleep(0.35 if idx == 0 else 0.7)
                m_resp, m_err = self.request_with_retry(
                    "GET", f"https://api.notion.com/v1/pages/{quote(target_page_id, safe='')}/markdown",
                    timeout=30, notion_version=NOTION_MARKDOWN_VERSION,
                )
                m_data, m_err_msg = self._expect_json_dict(m_resp, m_err, f"Notion 读取表格 Markdown ({target_page_id})")
                if m_data is None:
                    print(f"  [WARN] {m_err_msg}", file=sys.stderr)
                    return
                md = m_data.get("markdown") or ""
                updates = _build_fit_width_updates(md)
                if "<table" in md:
                    break
            if not updates:
                return
            time_mod.sleep(0.35)
            u_resp, u_err = self.request_with_retry(
                "PATCH", f"https://api.notion.com/v1/pages/{quote(target_page_id, safe='')}/markdown",
                json_body={"type": "update_content", "update_content": {"content_updates": updates}},
                timeout=30, notion_version=NOTION_MARKDOWN_VERSION,
            )
            if u_resp is None or u_resp.status_code >= 400:
                print(f"  [WARN] Notion 表格自适应宽度设置未生效 ({target_page_id}): {u_err or getattr(u_resp, 'text', '')[:200]}", file=sys.stderr)
        except Exception as exc:
            print(f"  [WARN] Notion 表格自适应宽度异常 ({target_page_id}): {exc}", file=sys.stderr)

    def append_chunk_list(self, target_page_id: str, chunks: list[list[dict]]) -> tuple[bool, list[str], str]:
        time_mod = na_attr("time", time)
        created_ids: list[str] = []
        for idx, chunk in enumerate(chunks):
            app_resp, app_err = self.request_with_retry(
                "PATCH", f"https://api.notion.com/v1/blocks/{quote(target_page_id, safe='')}/children",
                json_body={"children": chunk}, timeout=35,
            )
            app_data, err_msg = self._expect_json_dict(app_resp, app_err, "追加区块")
            if app_data is None:
                return False, created_ids, err_msg
            created_ids.extend(blk["id"] for blk in (app_data.get("results") or []) if blk.get("id"))
            if idx + 1 < len(chunks):
                time_mod.sleep(0.35)
        return True, created_ids, ""

    def query_matching_pages(self, database_id: str, query_body: dict) -> tuple[bool, list[dict], str]:
        q_resp, q_err = self.request_with_retry(
            "POST", f"https://api.notion.com/v1/databases/{quote(database_id, safe='')}/query",
            json_body=query_body, timeout=30,
        )
        q_data, err_msg = self._expect_json_dict(q_resp, q_err, "Notion API 查询")
        if q_data is None:
            return False, [], err_msg
        found = [m for m in (q_data.get("results") or []) if isinstance(m, dict) and not m.get("archived")]
        return True, found, ""

    def delete_blocks_concurrent(self, block_ids: list[str], page_url: str) -> str | None:
        if not block_ids:
            return None
        delete_bucket = _TokenBucket(rate=3.0, capacity=3.0)
        delete_tls = threading.local()

        def _delete_old_block(oid: str) -> str | None:
            delete_bucket.acquire()
            d_resp, d_err = self.request_with_retry("DELETE", f"https://api.notion.com/v1/blocks/{quote(oid, safe='')}", timeout=30, worker_tls=delete_tls)
            if d_resp is None:
                return f"Notion 删除旧区块异常 ({page_url}, block={oid}): {d_err}"
            if d_resp.status_code >= 400:
                err_txt = getattr(d_resp, "text", "") or ""
                if d_resp.status_code == 404 or "object_not_found" in err_txt or "archived" in err_txt.lower():
                    return None
                return f"Notion 删除旧区块失败 ({page_url}, block={oid}) HTTP {d_resp.status_code}: {err_txt}"
            return None

        first_del_err: str | None = None
        with ThreadPoolExecutor(max_workers=min(3, len(block_ids))) as pool:
            delete_futs = [(oid, pool.submit(_delete_old_block, oid)) for oid in block_ids]
            for oid, fut in delete_futs:
                try:
                    del_err = fut.result()
                except Exception as exc:
                    del_err = f"Notion 删除旧区块异常 ({page_url}, block={oid}): {exc}"
                if del_err and first_del_err is None:
                    first_del_err = del_err
                    for _, pending in delete_futs:
                        pending.cancel()
                    break
        return first_del_err

    def _create_page_with_guard(self, database_id: str, query_body: dict, payload: dict, rest_chunks: list[list[dict]], has_tables: bool) -> tuple[bool, str]:
        time_mod = na_attr("time", time)
        resp, last_err = self.request_with_retry("POST", "https://api.notion.com/v1/pages", json_body=payload, timeout=35, retry_on_ambiguous=False)
        page_id, page_url = None, ""
        if resp is None or resp.status_code >= 500:
            orig_err = f"Notion 同步异常: {last_err}" if resp is None else f"Notion API HTTP {resp.status_code}: {getattr(resp, 'text', '')}"
            rq_ok, rq_matches, rq_err_msg = self.query_matching_pages(database_id, query_body)
            if not rq_ok:
                return False, f"{orig_err}（补查失败: {rq_err_msg}）"
            if rq_matches:
                reused = rq_matches[0]
                page_id = reused.get("id")
                if not page_id:
                    return False, f"{orig_err}（补查命中记录缺少 page_id）"
                page_url = reused.get("url") or f"https://notion.so/{page_id.replace('-', '')}"
            else:
                resp, last_err = self.request_with_retry("POST", "https://api.notion.com/v1/pages", json_body=payload, timeout=35, max_attempts=2, retry_on_ambiguous=False)
        if not page_id:
            data, err_msg = self._expect_json_dict(resp, last_err, "Notion 创建页面")
            if data is None:
                return False, err_msg
            page_id = data.get("id")
            page_url = data.get("url") or (f"https://notion.so/{page_id.replace('-', '')}" if page_id else "")

        if rest_chunks and page_id:
            time_mod.sleep(0.35)
            app_ok, _, app_err = self.append_chunk_list(page_id, rest_chunks)
            if not app_ok:
                return False, f"Notion 后续区块追加失败 ({page_url}): {app_err}"
        self.apply_table_fit_width(page_id, has_tables=has_tables)
        return True, page_url

    def _list_block_ids(self, page_id: str, page_url: str) -> tuple[bool, list[str], str]:
        time_mod = na_attr("time", time)
        old_ids: list[str] = []
        cursor: str | None = None
        while True:
            params = {"page_size": "100"}
            if cursor:
                params["start_cursor"] = cursor
            list_url = f"https://api.notion.com/v1/blocks/{quote(page_id, safe='')}/children?{urlencode(params)}"
            l_resp, l_err = self.request_with_retry("GET", list_url, timeout=30)
            l_data, err_msg = self._expect_json_dict(l_resp, l_err, f"Notion 读取旧区块 ({page_url})")
            if l_data is None:
                return False, [], err_msg
            old_ids.extend(blk["id"] for blk in (l_data.get("results") or []) if blk.get("id"))
            cursor = l_data.get("next_cursor")
            if not l_data.get("has_more") or not cursor:
                break
            time_mod.sleep(0.35)
        return True, old_ids, ""

    def upsert_page(
        self, *, database_id: str, source: str, date_str: str, report_type: str,
        payload: dict, block_chunks: list[list[dict]], has_tables: bool,
    ) -> tuple[bool, str]:
        """Idempotent create-or-update Notion page workflow with rollback & table fit-width."""
        time_mod = na_attr("time", time)
        query_body = {
            "filter": {"and": [{"property": "日期", "date": {"equals": date_str}}, {"property": "信源", "select": {"equals": source}}, {"property": "类型", "select": {"equals": report_type}}]},
            "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}],
        }
        q_ok, matches, q_err_msg = self.query_matching_pages(database_id, query_body)
        if not q_ok:
            return False, q_err_msg
        if not matches:
            return self._create_page_with_guard(database_id, query_body, payload, block_chunks[1:], has_tables)

        target = matches[0]
        page_id = target.get("id", "")
        page_url = target.get("url") or (f"https://notion.so/{page_id.replace('-', '')}" if page_id else "")

        l_ok, old_ids, l_err_msg = self._list_block_ids(page_id, page_url)
        if not l_ok:
            return False, l_err_msg

        p_resp, p_err = self.request_with_retry("PATCH", f"https://api.notion.com/v1/pages/{quote(page_id, safe='')}", json_body={"icon": payload["icon"], "properties": dict(payload["properties"])}, timeout=30)
        if p_resp is None or p_resp.status_code >= 400:
            err_detail = f"异常 ({page_url}): {p_err}" if p_resp is None else f"失败 ({page_url}) HTTP {p_resp.status_code}: {p_resp.text}"
            return False, f"Notion 页面属性更新{err_detail}"

        if block_chunks:
            time_mod.sleep(0.35)
            app_ok, created_ids, app_err = self.append_chunk_list(page_id, block_chunks)
            if not app_ok:
                for cid in created_ids:
                    time_mod.sleep(0.35)
                    try:
                        self.request_with_retry("DELETE", f"https://api.notion.com/v1/blocks/{quote(cid, safe='')}", timeout=30)
                    except Exception:
                        pass
                return False, f"Notion 页面更新追加区块失败 ({page_url}): {app_err}"

        del_err = self.delete_blocks_concurrent(old_ids, page_url)
        if del_err:
            return False, del_err

        for dup in matches[1:]:
            if not dup.get("id"):
                continue
            time_mod.sleep(0.35)
            arch_resp, arch_err = self.request_with_retry("PATCH", f"https://api.notion.com/v1/pages/{quote(dup['id'], safe='')}", json_body={"archived": True}, timeout=30)
            if arch_resp is None or arch_resp.status_code >= 400:
                print(f"  [WARN] 归档重复页 {dup['id']} 失败: {arch_err or getattr(arch_resp, 'text', '')}", file=sys.stderr)

        self.apply_table_fit_width(page_id, has_tables=has_tables)
        return True, page_url
