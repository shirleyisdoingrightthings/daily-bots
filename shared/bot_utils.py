"""
bot_utils.py — Daily Bots Monorepo（5 个现役自动化日报 Bot）共用的共享运行时工具库。

各 bot 通过 `sys.path.insert(Path(__file__).resolve().parent.parent / "shared")`
从脚本自身位置推导本目录，因此整个仓库搬到任何位置都不需要改路径。

导出函数：
  基础
  - sanitize_html(text)            把 AI 输出清洗为受控的 HTML 中间格式
  - with_retry(...)                带退避的重试装饰器工厂
  - fetch_rss(feed_url, limit)     抓取并解析 RSS，返回 entries 列表（失败返回 []）
  - parse_entry_date(entry)        解析 RSS 条目时间，返回 UTC tz-aware datetime 或 None
  - already_ran_today(log_file)    今天是否已成功跑过（日志含当天 [OK] 记录）
  取材
  - fetch_article_text(url)        best-effort 抓文章正文全文（零依赖），失败/过短返回 ""
  跨天去重
  - url_key(url)                   URL 归一化（去 query/fragment/尾斜杠、转小写）
  - load_sent_urls(path)           读出最近 N 天已推送过的 URL 键集合
  - record_sent_urls(path, urls)   记录本次实际推送的 URL 并按保留期裁剪
  - extract_hrefs(html_text)       从稿件里抽出 <a href="..."> 的 URL
  推送与监控（飞书自定义机器人 webhook）
  - html_to_lark_md(text)          HTML 稿件 → 飞书卡片 markdown 行列表
  - paginate_feishu(lines)         按 20KB 请求体上限切分 + (n/N) 页码
  - send_feishu(text, ...)         整套推送：转换 → 分页 → POST（直连不走代理）
  - update_zero_streak(...)        RSS 源连续零产追踪，达阈值返回建议淘汰的源
  - resolve_proxy(configured)      代理端口自愈，返回 (可用代理, 是否切换)
  主脚本公共构件
  - make_logger(log, jsonl)        返回该 bot 的 write_log(status, msg, metrics)
  - make_pending_saver(cache)      返回该 bot 的 save_pending(messages)
  - proxy_ok(configured, session)  代理预检 + 端口自愈，返回 (是否放行, 生效代理)
  - emit_fetch_output(lines, path) fetch 的 stdout 一次性输出并落盘一份
"""

from __future__ import annotations

import os
import re
import sys
import hmac
import html
import json
import time
import base64
import hashlib
import subprocess
import tempfile
import functools
import threading
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    import fcntl  # type: ignore
except ImportError:  # Windows 原生环境无 fcntl
    fcntl = None  # type: ignore

try:
    import msvcrt  # type: ignore
except ImportError:
    msvcrt = None  # type: ignore

# Windows 默认控制台编码常为 cp1252/gbk，打印中文与 Emoji 时易抛 UnicodeEncodeError；
# 仅在非 UTF-8 终端上安全切为 UTF-8 + replace，保证三端零乱码零崩。
for _stream in (sys.stdout, sys.stderr):
    try:
        if hasattr(_stream, "reconfigure") and getattr(_stream, "encoding", "").lower().replace("-", "") != "utf8":
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import requests
from requests.adapters import HTTPAdapter
import feedparser

_THREAD_LOCAL = threading.local()


def get_thread_session(
    *,
    direct: bool = False,
    proxy_url: str | None = None,
    headers: dict[str, str] | None = None,
    pool_size: int = 16,
) -> requests.Session:
    """Return a thread-local pooled requests.Session keyed by (direct, proxy_url)."""
    store = getattr(_THREAD_LOCAL, "sessions", None)
    if store is None:
        store = {}
        _THREAD_LOCAL.sessions = store

    key = (bool(direct), proxy_url or "")
    sess = store.get(key)
    if sess is None:
        sess = requests.Session()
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

_SECRET_URL_RE = re.compile(r"(/open-apis/bot/v2/hook/)[A-Za-z0-9_-]+")
_SECRET_USERINFO_RE = re.compile(r"(https?://)([^/\s:@]+):([^/\s@]+)@", re.IGNORECASE)
_SECRET_BEARER_RE = re.compile(
    r"(Authorization\s*:\s*Bearer\s+|Bearer\s+)[A-Za-z0-9._~+/-]+=*",
    re.IGNORECASE,
)
_SECRET_QUERY_RE = re.compile(
    r"([?&](?:exaApiKey|api_key|apikey|token)=)[^&\s'\"]+",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """脱敏飞书 Webhook token、代理凭据、Bearer 与 URL key 等敏感串，防止写入日志或 changelog。"""
    if not text:
        return ""
    s = str(text)
    s = _SECRET_URL_RE.sub(r"\1***", s)
    s = _SECRET_USERINFO_RE.sub(r"\1***:***@", s)
    s = _SECRET_BEARER_RE.sub(r"\1***", s)
    s = _SECRET_QUERY_RE.sub(r"\1***", s)
    return s


DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def atomic_write_text(path, text: str) -> Path:
    """通过同目录临时文件 + os.replace 原子写入文本，失败时自动清理临时文件。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
            tmp_fh.write(text)
            tmp_fh.flush()
            os.fsync(tmp_fh.fileno())
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return p


def atomic_json_write(path, data, *, indent=2) -> Path:
    """将对象序列化为 JSON 并通过 atomic_write_text 原子写入目标路径。"""
    payload = json.dumps(data, ensure_ascii=False, indent=indent)
    return atomic_write_text(path, payload)


def atomic_json_update(path, mutator, *, indent=None):
    """使用独立 .lock 文件锁 + 临时文件 os.replace 原子更新 JSON 状态文件。

    mutator(data) 接收已读取的 JSON 对象（不存在/损坏时为 {}），返回待写回的新对象。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lock_path = p.parent / f".{p.name}.lock"
    with open(lock_path, "a+", encoding="utf-8") as lock_fh:
        if fcntl is not None:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        elif msvcrt is not None:
            try:
                msvcrt.locking(lock_fh.fileno(), msvcrt.LK_LOCK, 1)
            except OSError:
                pass
        try:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            new_data = mutator(data)
            atomic_json_write(p, new_data, indent=indent)
            return new_data
        finally:
            if fcntl is not None:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            elif msvcrt is not None:
                try:
                    lock_fh.seek(0)
                    msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass


# ───────────────────────────────────────────────
# 1) sanitize_html — HTML 中间格式的安全清洗
# ───────────────────────────────────────────────
# 稿件用一小撮 HTML 标签（实际只有 <b> 和 <a href>）承载格式，正文里出现的裸
# < > & 必须转义，否则会被后面的标签解析吃掉——"市值 < 10 亿" 这种写法会连着
# 后面一大段一起被当成标签。策略：先把白名单标签原样暂存，转义其余文本，
# 再把标签还原回去。send_feishu 那边做的 unescape 正好是本函数的逆运算。

_ALLOWED_TAGS = r"(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|tg-spoiler|blockquote)"
# 匹配白名单的开/闭标签（属性中不含尖括号，足以覆盖 <a href="...">）
_TAG_RE = re.compile(rf"</?\s*{_ALLOWED_TAGS}(?:\s+[^<>]*?)?>", re.IGNORECASE)
_SENTINEL_RE = re.compile("\x00(\\d+)\x00")
_UNESCAPED_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")


def sanitize_html(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\x00", "")

    stash: list[str] = []

    def _hold(m: re.Match) -> str:
        stash.append(m.group(0))
        return f"\x00{len(stash) - 1}\x00"

    # 1. 暂存白名单标签
    tmp = _TAG_RE.sub(_hold, text)
    # 2. 转义剩余文本中的裸 & < >（保留已合法存在的 HTML 实体，避免 &amp; 被二次转义为 &amp;amp;）
    tmp = _UNESCAPED_AMP_RE.sub("&amp;", tmp).replace("<", "&lt;").replace(">", "&gt;")
    # 3. 还原标签
    tmp = _SENTINEL_RE.sub(lambda m: stash[int(m.group(1))], tmp)
    return tmp


# ───────────────────────────────────────────────
# 2) with_retry — 重试装饰器工厂
# ───────────────────────────────────────────────
# 用法：@with_retry(max_retries=2, base_delay=5, exceptions=(Exception,))
# 首次调用失败后最多再重试 max_retries 次，第 n 次重试前 sleep(base_delay * n)。
# 全部失败则抛出最后一次异常。

def with_retry(max_retries: int = 3, base_delay: float = 5,
               exceptions: tuple = (Exception,)):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            attempt = 0
            while True:
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:  # noqa: F841
                    attempt += 1
                    if attempt > max_retries:
                        raise
                    time.sleep(base_delay * attempt)
        return wrapper
    return decorator


# ───────────────────────────────────────────────
# 3) fetch_rss — 抓取并解析 RSS
# ───────────────────────────────────────────────
# requests 默认 trust_env=True，会自动读取 HTTP_PROXY / HTTPS_PROXY 环境变量，
# 因此代理由调用方（脚本/launchd plist）通过环境变量注入即可。
# 单个源失败时返回 []，避免一个坏源拖垮整次运行。

_RSS_UA = DEFAULT_BROWSER_UA


def fetch_rss(feed_url: str, limit: int = 10, timeout: int = 30,
              retries: int = 2) -> list:
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = get_thread_session().get(feed_url, headers={"User-Agent": _RSS_UA},
                                            timeout=timeout)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            entries = list(parsed.entries or [])
            return entries[:limit] if limit else entries
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
    print(f"[bot_utils] fetch_rss 失败：{feed_url} → {last_exc}", file=sys.stderr)
    return []


# ───────────────────────────────────────────────
# 4) parse_entry_date — 解析条目时间为 UTC datetime
# ───────────────────────────────────────────────
# feedparser 的 *_parsed 字段是 UTC 的 time.struct_time。调用方用
# datetime.now(timezone.utc) 做比较，故这里返回 tz-aware（UTC）datetime。

def parse_entry_date(entry) -> datetime | None:
    for attr in ("published_parsed", "updated_parsed", "created_parsed"):
        t = getattr(entry, attr, None)
        if t:
            try:
                return datetime(*t[:6], tzinfo=timezone.utc)
            except Exception:
                continue
    return None


# ───────────────────────────────────────────────
# 5) already_ran_today — 当天幂等检查
# ───────────────────────────────────────────────
# write_log 写入格式为 "{%Y-%m-%d %H:%M}  [{status}]  {message}"，
# 因此「今天已成功」= 日志中存在以今天日期开头且含 [OK] 的行。
# 环境变量 FORCE_RUN=1 可强制绕过（始终返回 False）。

def already_ran_today(log_file, ok_marker: str = "[OK]") -> bool:
    if os.getenv("FORCE_RUN") == "1":
        return False
    try:
        path = Path(log_file)
        if not path.exists():
            return False
        today = datetime.now().strftime("%Y-%m-%d")
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith(today) and ok_marker in line:
                    return True
    except Exception:
        return False
    return False


# ───────────────────────────────────────────────
# 6) fetch_article_text — best-effort 抓正文全文（零依赖）
# ───────────────────────────────────────────────
# 供 build context 用：给写稿提供比 RSS 摘要更丰富的原料。
# 策略：requests 抓 HTML（trust_env 自动走代理 + 浏览器 UA）→ 优先取 JSON-LD 的
# articleBody（最干净），退而用 <p> 标签启发式。任何失败/正文过短都返回 ""，
# 由调用方回退到 RSS 摘要。纯标准库 + requests，不引入 lxml/bs4/trafilatura
# （系统 python 3.9 装不动，且会增加维护面）。

_ARTICLE_UA = _RSS_UA  # 复用上面的浏览器 UA

_ARTICLE_BLOCK_RE  = re.compile(r"(?is)<(script|style|noscript|nav|header|footer|aside|form)\b.*?</\1>")
_ARTICLE_P_RE      = re.compile(r"(?is)<p[ >].*?</p>")
_ARTICLE_TAG_RE    = re.compile(r"(?s)<[^>]+>")
_ARTICLE_WS_RE     = re.compile(r"\s+")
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
        if len(t) >= 40:          # 滤掉导航/版权行等短碎片
            paras.append(t)
    return " ".join(paras).strip()


_ARTICLE_MAX_BYTES = 2 * 1024 * 1024  # 2MB 上限，避免下载巨型 PDF/二进制文件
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
    deadline = time.monotonic() + max(float(timeout), 3.0)
    try:
        with get_thread_session().get(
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
                if time.monotonic() >= deadline:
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


# ───────────────────────────────────────────────
# 7) 跨天去重 — 记住"真正推送过"的 URL
# ───────────────────────────────────────────────
# 背景：各 bot 的时间窗口（AI 24h / 美股 48h 等）都可能让同一条新闻在连续
# 多天进入 context——各脚本内的 seen_urls 只在单次运行内有效，拦不住跨天重复。
# 策略：send 成功后，从稿件里抽出实际用到的 <a href> 记进 logs/sent_urls.json；
# 下次 fetch 时据此排除。记录点选在 send 成功之后而不是 fetch 时，这样发送失败
# 的那一批不会被误标成"已播"。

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


def url_key(url: str) -> str:
    """归一化 URL 作为跨源/跨天去重键：
    - 统一 http → https、小写 host、剥离 www./old./mobile.；
    - twitter.com ↔ x.com status 统一为 https://x.com/<user>/status/<id>；
    - Reddit 帖子归一至 https://reddit.com/r/<sub>/comments/<id>；
    - 保留 HN ?id= 与 YouTube ?v= 等身份参数，其余剥离 query/fragment/尾斜杠。"""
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
    return {url_key(k) for k, d in data.items() if isinstance(d, str) and d >= cutoff and url_key(k)}


def record_sent_urls(path, urls, keep_days: int = SENT_URLS_KEEP_DAYS) -> int:
    """把本次实际推送的 URL 记入档案并裁掉过期条目，返回归档总量（加锁原子写入）。

    写档失败只告警不抛错——去重是增强项，不能让它把已经发成功的流程带崩。"""
    p = Path(path)
    today = datetime.now().strftime("%Y-%m-%d")
    cutoff = _days_ago_str(keep_days)

    def _mutate(data):
        if not isinstance(data, dict):
            data = {}
        cleaned = {}
        for k, d in data.items():
            if isinstance(d, str) and d >= cutoff:
                nk = url_key(k)
                if nk:
                    cleaned[nk] = max(cleaned.get(nk, ""), d)
        for u in urls:
            k = url_key(u)
            if k:
                cleaned[k] = today
        return cleaned

    try:
        saved = atomic_json_update(p, _mutate, indent=0)
        return len(saved)
    except Exception as e:
        print(f"[WARN] sent_urls 写入失败: {e}", file=sys.stderr)
        return 0


def _days_ago_str(days: int) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")


def extract_hrefs(html_text: str) -> list[str]:
    """从稿件中抽出所有 <a href="..."> 的 URL（只要 http/https）。"""
    if not html_text:
        return []
    return [u for u in _HREF_RE.findall(html_text) if u.lower().startswith("http")]


# 原帖链接的唯一权威定义：只认 x.com / twitter.com 的 /<user>/status/<id>。
# 必须是完整帖子链接——x.com/home、x.com/explore 这类导航页，以及路径里恰好
# 含 "x.com/" 的第三方 URL 都不算。ai-builder-bot 的出稿硬闸门使用它：
# 一份没有原帖直链的播报等于二手转述，宁可不发。
X_POST_RE = re.compile(
    r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)")


# ───────────────────────────────────────────────
# 8) 飞书推送 — HTML 稿件 → 卡片 markdown → 自定义机器人 webhook
# ───────────────────────────────────────────────
# 2026-08 从 Telegram 迁过来时踩的坑，按顺序记下来，别再走回头路：
#
#   ① 先选了「富文本 post」，理由是文档写着 text/a 标签支持 style:["bold"]，
#      正好对上稿件里 <a href><b>标题</b></a> 的加粗超链接。真机一发就被拒：
#      code=19002 "unknown content value"。style 那套是**应用发消息 API** 的能力，
#      自定义机器人 webhook 不认。post 里的 md 标签同样不认（code=10002）。
#   ② post 发得出去，但只能出纯文本 + 不加粗的链接，章节标题会全部失去层次。
#   ③ 最终用「卡片 2.0 + markdown 元素」。真机实测两种嵌套写法只有一种有效：
#        **[文字](url)**  → 又蓝又粗 ✅   ← 加粗超链接只能这么写
#        [**文字**](url)  → 不生效 ❌
#      顺序反了就白写，改这里之前先在真群里发一条对照消息确认。
#
# 关于转义：飞书文档说命中 markdown 语法的字符要转成 &#42; 这类实体。真机实测裸
# 星号、下划线、尖括号、& 全都原样显示；又扫了 14 份真实存档共 8 万字正文，唯一
# 命中的是 5 处 [#159] 这种方括号（CommonMark 里不跟 (url) 的方括号是字面量，无害）。
# 加上 prompt 本来就禁止稿件出现 Markdown 符号，所以这里**不做转义**——盲目转义有
# 反向风险：万一实体不被解码，群里就会出现一串字面的 &#42;。哪天稿件风格真变了，
# 在 _md_plain 里加一层即可。

# 自定义机器人 webhook 的请求体上限 20KB（比应用发消息的 30KB 更严）。
# 按 UTF-8 字节算，且 body 用 ensure_ascii=False 序列化后手动编码发送：
# requests 的 json= 参数默认 ensure_ascii=True，一个汉字会膨胀成 \uXXXX 六个 ASCII
# 字节，同一份稿子要多切一倍的消息。
FEISHU_BODY_LIMIT = 20 * 1024
# 给卡片外壳、页码行和 JSON 转义留的余量
_FEISHU_ENVELOPE_BUDGET = 2048

FEISHU_WEBHOOK_ENV = "FEISHU_WEBHOOK"
# 飞书限频 5 次/秒；页与页之间歇一下，顺便躲开整点前后突发的 11232 限流
_FEISHU_PAGE_GAP_S = 0.5

_A_RE          = re.compile(r'<a\s+[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a\s*>', re.I | re.S)
_B_RE          = re.compile(r'<\s*(b|strong)\s*>(.*?)</\s*\1\s*>', re.I | re.S)
_STRIP_TAGS_RE = re.compile(r"<[^>]+>")


def _md_plain(fragment: str) -> str:
    """去掉残留标签、还原实体，得到可直接进 markdown 的文本。

    sanitize_html 把白名单之外的裸 < > & 转成了实体，这里 unescape 回来，
    二者互为逆运算——"市值 < 10 亿" 这类正文不会被当成标签吃掉。"""
    return html.unescape(_STRIP_TAGS_RE.sub("", fragment))


def _md_wrap(inner: str, left: str, right: str) -> str:
    """用 markdown 标记包住文本，但把首尾空白留在标记外面。

    CommonMark 要求标记必须紧贴非空白字符：`** 文字 **` 不会加粗，`**文字**` 才会。
    稿件里出现 <b> 文字 </b> 这种带空格的写法时，靠这一步救回来。"""
    core = inner.strip()
    if not core:
        return inner
    lead  = inner[:len(inner) - len(inner.lstrip())]
    trail = inner[len(inner.rstrip()):]
    return f"{lead}{left}{core}{right}{trail}"


def _md_bold_runs(fragment: str) -> str:
    """把不含链接的片段转成 markdown：<b>x</b> → **x**，其余原样。"""
    out, pos = [], 0
    for m in _B_RE.finditer(fragment):
        if m.start() > pos:
            out.append(_md_plain(fragment[pos:m.start()]))
        out.append(_md_wrap(_md_plain(m.group(2)), "**", "**"))
        pos = m.end()
    if pos < len(fragment):
        out.append(_md_plain(fragment[pos:]))
    return "".join(out)


_LARK_SECTION_HEADERS = (
    "🔥 今日领涨", "🔥 领涨", "🔥 持续霸榜", "🔁 持续霸榜",
    "❄️ 今日领跌", "❄️ 领跌",
    "⚡ 焦点异动", "⚡ 短讯雷达", "🔧 工程快讯",
    "🔭 盘面核心叙事", "🔭 盘面核心定性", "🔭 盘前核心定性", "🔭 核心叙事",
    "🎯 决策仪表盘", "🎯 交易台风控", "🎯 早盘交易台风控", "🎯 早盘决策仪表盘",
    "🍰 AI 自选股明细",
    "⚡ 30秒速览", "📋 30秒速览",
    "🚀 一、", "🚀 二、", "🔥 一、", "🔥 二、", "📰 一、", "📰 二、", "▍",
    "⚡ 开盘前瞻三大", "⚡ 盘外题材补充",
)
_LARK_HEADER_METRICS = (
    "📊 核心指数", "📈 核心指数",
    "📊 前日 A 股收盘", "📊 前日A股收盘",
    "🧭 市场宽度", "🧭 宽度与信用", "🧭 宽度与情绪",
    "📐 趋势与乖离", "📐 趋势与波动", "📐 量化技术锚点",
    "💰 两市量能", "💰 量能与资金",
    "🌍 海外市场映射", "🌍 外围与流动性", "🌍 隔夜外围",
    "📐 前日收盘",
    "🇺🇸 隔夜中概",
    "🌡 宏观指标",
    "🪙 加密",
    "🧭 加密情绪",
    "📅 Financial Events", "📅 盘前宏观与事件", "📅 近期宏观与日程", "📅 宏观与日程",
    "🍰 AI 自选股",
)
_LARK_ITEM_INTERNAL_PREFIXES = (
    "🏷️", "🛠️", "👤", "Original:", "⭐",
    "它是干嘛的", "个人 Build", "个人 build",
    "这帖在聊啥", "评论区交锋", "评论区热议", "评论区在吵啥", "评论区亮点", "工程落地启发", "核心要点",
    "板块内领涨", "板块内涨幅", "板块内领跌", "板块内跌幅",
    "领涨原因", "领跌原因", "领涨 Top", "领跌 Top", "驱动催化", "催化分层",
    "信号灯状态", "信号灯与 Regime", "早盘信号灯",
    "⚖️", "📏", "👀", "🚨", "💡 分析师", "💡 策略师",
)
_LARK_BREAK_PREFIXES = (
    "原帖：", "原推：", "长文：", "**素材**：", "📄 The Details",
)


def _strip_md_stars(s: str) -> str:
    return re.sub(r"\*{2,}", "", s).lstrip("# ").strip()


def html_to_lark_md(text: str) -> list:
    """把 <b>/<a href> 方言的稿件转成飞书卡片 markdown 的行列表（一行一个元素）。

    href 只认 http/https，其余（javascript: 之类）连同标签一起降级成纯文本。"""
    lines = []
    for line in (text or "").split("\n"):
        # 预处理 1：修复 <b>1. <a href="...">repo</a></b> 结构，避免 <b> 与 <a> 嵌套时链接失去加粗
        line = re.sub(
            r"<b>(\d+\.)\s*(<a\s+[^>]+>)(?:<b>)?(.*?)(?:</b>)?</a>\s*</b>",
            r"<b>\1</b> \2<b>\3</b></a>",
            line,
            flags=re.I,
        )
        # 预处理 2：修复无编号的 <b><a href="...">Title</a></b> 结构，保留加粗
        line = re.sub(
            r"<b>\s*(<a\s+[^>]+>)(?:<b>)?(.*?)(?:</b>)?</a>\s*</b>",
            r"\1<b>\2</b></a>",
            line,
            flags=re.I,
        )
        # 预处理 3：修复 <b>1. <a href="...">repo</a> — note</b>，确保链接本身与后续说明均保留加粗
        line = re.sub(
            r"<b>(\d+\.)\s*(<a\s+[^>]+>)(?:<b>)?(.*?)(?:</b>)?</a>",
            r"<b>\1</b> \2<b>\3</b></a><b>",
            line,
            flags=re.I,
        )
        buf, pos = [], 0
        for m in _A_RE.finditer(line):
            if m.start() > pos:
                buf.append(_md_bold_runs(line[pos:m.start()]))
            href  = html.unescape(m.group(1)).strip()
            inner = m.group(2)
            label = _md_plain(inner).strip()
            if label and href.lower().startswith(("http://", "https://")):
                safe_href = href.replace("(", "%28").replace(")", "%29").replace(" ", "%20")
                safe_label = label.replace("[", "\\[").replace("]", "\\]")
                link = f"[{safe_label}]({safe_href})"
                # 加粗超链接只有 **[文字](url)** 这一种写法有效，见本节开头
                buf.append(f"**{link}**" if _B_RE.search(inner) else link)
            elif label:
                buf.append(_md_bold_runs(inner))
            pos = m.end()
        if pos < len(line):
            buf.append(_md_bold_runs(line[pos:]))
        res_line = "".join(buf)
        # 关键防护 1：如果行首为 '1. ' 等纯数字编号，转为 '**1.** '，防止飞书 Card 2.0 识别为有序列表进而吞掉后续提行
        res_line = re.sub(r"^(\d+\.)\s+", r"**\1** ", res_line)
        # 关键防护 2：如果行首为 '· '、'• ' 等 unicode 点状符号，转为 markdown 标准列表符 '- '，确保飞书渲染为独立无序列表项
        res_line = re.sub(r"^[·•●▪]\s*", "- ", res_line)

        clean_curr = _strip_md_stars(res_line)
        clean_bullet_curr = _strip_md_stars(res_line.lstrip("-•· \t"))
        curr_is_sec_header = any(clean_curr.startswith(h) for h in _LARK_SECTION_HEADERS)
        curr_is_metric = any(clean_curr.startswith(m) for m in _LARK_HEADER_METRICS)
        curr_is_internal = any(clean_bullet_curr.startswith(p) for p in _LARK_ITEM_INTERNAL_PREFIXES)

        # 检查上一非空行是否为大标题或指标项
        prev_non_empty = ""
        for prev in reversed(lines):
            if prev.strip():
                prev_non_empty = prev.strip()
                break
        clean_prev = _strip_md_stars(prev_non_empty)
        prev_is_sec_header = any(clean_prev.startswith(h) for h in _LARK_SECTION_HEADERS)
        prev_is_metric = any(clean_prev.startswith(m) for m in _LARK_HEADER_METRICS)

        # 处理空行输入
        if not res_line:
            if lines and lines[-1].strip() and not prev_is_sec_header:
                lines.append("")
            continue

        # 规则 1：大板块标题上方必须有且仅有一个空行（拉开大板块之间的距离）
        if curr_is_sec_header:
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(res_line)
            continue

        # 规则 2：紧跟大标题之后的第一行内容，坚决不留空行，紧贴大标题
        if prev_is_sec_header:
            if lines and not lines[-1].strip():
                lines.pop()
            lines.append(res_line)
            continue

        # 规则 3：条目内部细项（场景定位、适用建议、Original、它是干嘛的、评论区交锋等），紧凑提行
        if curr_is_internal:
            if lines and not lines[-1].strip():
                lines.pop()
            lines.append(res_line)
            continue

        # 规则 4：顶部核心指标卡各行之间紧凑提行
        if curr_is_metric and prev_is_metric:
            if lines and not lines[-1].strip():
                lines.pop()
            lines.append(res_line)
            continue

        # 规则 5：独立条目编号（如 **2.**, **3.** 等后续项目/帖子/板块），上方空一行隔开
        if re.match(r"^\*\*(?:[2-9]|\d{2,})\.", res_line):
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(res_line)
            continue

        # 规则 6：其余特殊前缀（原帖、原推等）
        if any(res_line.startswith(p) for p in _LARK_BREAK_PREFIXES) and lines and lines[-1].strip():
            lines.append("")

        lines.append(res_line)
    return lines


FEISHU_SECRET_ENV = "FEISHU_SECRET"


def _feishu_sign(secret: str, timestamp: str | None = None) -> tuple[str, str]:
    """按飞书自定义机器人加签规范生成 (timestamp, base64(HMAC-SHA256(f'{ts}\\n{secret}', b'')))。"""
    ts = timestamp if timestamp is not None else str(int(time.time()))
    string_to_sign = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return ts, base64.b64encode(digest).decode("utf-8")


def _card_payload(md: str, secret: str = "", timestamp: str | None = None) -> dict:
    payload: dict = {
        "msg_type": "interactive",
        "card": {
            "schema": "2.0",
            "config": {"update_multi": True},
            "body": {"elements": [{"tag": "markdown", "content": md}]},
        },
    }
    if secret:
        ts, sign = _feishu_sign(secret, timestamp=timestamp)
        payload["timestamp"] = ts
        payload["sign"] = sign
    return payload


def _payload_bytes(md: str, secret: str = "") -> int:
    """整条请求体的实际字节数（启用加签时计入 timestamp + sign 字节开销）。"""
    return len(json.dumps(_card_payload(md, secret=secret), ensure_ascii=False).encode("utf-8"))


def _line_cost(line: str) -> int:
    """单行进 JSON 后的字节数。json.dumps 带的两个引号正好抵掉换行转义成 \\n 的开销。"""
    return len(json.dumps(line, ensure_ascii=False).encode("utf-8"))


def _greedy_pages(lines: list, budget: int) -> list:
    """按预算顺序塞行；切分点只落在行边界，保证单条新闻不会被腰斩。

    单行本身就超预算时不再细分，让它单独成页——宁可让飞书退这一条，
    也不要把一条新闻从中间劈开。"""
    pages, current, size = [], [], 0
    for line in lines:
        cost = _line_cost(line)
        if current and size + cost > budget:
            pages.append(current)
            current, size = [line], cost
        else:
            current.append(line)
            size += cost
    if current:
        pages.append(current)
    return pages


def paginate_feishu(lines: list, max_bytes: int = 0, secret: str = "") -> list:
    """把 markdown 行切成若干条消息，返回每条的 markdown 正文。

    超过一条时每条顶部加加粗的 (n/N) 页码。分页做二次均衡：直接贪心塞满会留下一个
    很短的尾页（实测某天的 AI 日报切成 18.8KB + 0.5KB，第二条只有两行），所以先用
    上限求出最少页数 n，再从 总量/n 起步收紧预算，找出仍能装进 n 页的最小预算。
    最后按真实请求体大小复核一遍，超了就收紧重切——估算口径出偏差也不会发到飞书才发现。"""
    if not lines:
        return []
    if max_bytes <= 0:
        max_bytes = FEISHU_BODY_LIMIT - _FEISHU_ENVELOPE_BUDGET

    for _ in range(6):
        pages = _greedy_pages(lines, max_bytes)

        if len(pages) > 1:
            target = -(-sum(_line_cost(x) for x in lines) // len(pages))   # 向上取整
            while target <= max_bytes:
                balanced = _greedy_pages(lines, target)
                if len(balanced) <= len(pages):
                    pages = balanced
                    break
                target = int(target * 1.05) + 1   # 均分装不下（长行挤兑），放宽再试

        total = len(pages)
        out = ["\n".join(pg) for pg in pages] if total == 1 else \
              [f"**（{i}/{total}）**\n\n" + "\n".join(pg) for i, pg in enumerate(pages, 1)]

        if all(_payload_bytes(md, secret=secret) <= FEISHU_BODY_LIMIT for md in out):
            return out
        max_bytes = int(max_bytes * 0.9)          # 复核没过，收紧 10% 重来

    raise ValueError("分页失败：单行内容超出飞书 20KB 请求体上限，无法再切分")


# 发送走独立 Session 并显式关掉 trust_env：各 bot 为了抓墙外 RSS 会把
# HTTP_PROXY/HTTPS_PROXY 写进 os.environ，而飞书本来就直连可达，绕代理只是
# 平白多一个故障点——代理挂掉的日子不该连播报一起停摆。
_FEISHU_SESSION = requests.Session()
_FEISHU_SESSION.trust_env = False
_FEISHU_SESSION.proxies = {}


@with_retry(max_retries=3, base_delay=5, exceptions=(requests.RequestException,))
def _feishu_send_card(webhook: str, md: str, secret: str = "") -> None:
    # 手动序列化：ensure_ascii=False 让汉字按 UTF-8 占 3 字节而不是 \uXXXX 的 6 字节，
    # 与分页的字节预算保持同一口径
    body = json.dumps(_card_payload(md, secret=secret), ensure_ascii=False).encode("utf-8")
    try:
        resp = _FEISHU_SESSION.post(
            webhook, data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=30,
        )
    except requests.RequestException as exc:
        raise requests.RequestException(redact_secrets(str(exc))) from None
    if not resp.ok:
        msg = redact_secrets(f"飞书 HTTP {resp.status_code}: {resp.text[:300]}")
        # 仅 429 / 5xx 属于瞬时可重试错误；其余 4xx 直接抛 ValueError 避免空耗 30s 重试
        if resp.status_code == 429 or resp.status_code >= 500:
            raise requests.RequestException(msg)
        raise ValueError(msg)
    # 飞书失败时照样返回 HTTP 200，成败只看响应体里的 code/StatusCode
    try:
        data = resp.json()
    except Exception:
        raise requests.RequestException(redact_secrets(f"飞书返回非 JSON：{resp.text[:300]}"))
    code = data.get("code", data.get("StatusCode", 0))
    if code not in (0, "0"):
        msg = redact_secrets(data.get("msg") or data.get("StatusMessage") or resp.text[:300])
        # 飞书限流（11232 / 9499）以 HTTP 200 返回，必须抛 RequestException 触发退避重试
        if str(code) in ("11232", "9499"):
            raise requests.RequestException(f"飞书限流 code={code}：{msg}")
        raise ValueError(f"飞书返回错误 code={code}：{msg}")


def send_feishu(text: str, webhook: str = "", secret: str | None = None) -> int:
    """把一份（已 sanitize_html 的）稿件推送到飞书自定义机器人，返回实际发出的条数。

    - webhook 缺省从环境变量 FEISHU_WEBHOOK 读取；
    - secret 为 None 时，仅当目标为默认 FEISHU_WEBHOOK 才回退读取 FEISHU_SECRET，
      防止传入独立群 webhook（如 FEISHU_WEBHOOK_CN）时误用主群密钥引发 code=19021 验签失败。
    - 没配 webhook 直接抛错、绝不静默吞掉。"""
    if not (text or "").strip():
        return 0

    default_hook = os.getenv(FEISHU_WEBHOOK_ENV, "")
    hook = webhook or default_hook
    if not hook.startswith("http"):
        raise ValueError(
            f"未配置飞书 webhook（环境变量 {FEISHU_WEBHOOK_ENV}）——"
            "请在飞书群「设置 → 群机器人 → 添加机器人 → 自定义机器人」里取得地址")

    if secret is not None:
        sign_secret = secret.strip()
    elif not default_hook or hook == default_hook:
        sign_secret = os.getenv(FEISHU_SECRET_ENV, "").strip()
    else:
        sign_secret = ""

    pages = paginate_feishu(html_to_lark_md(text), secret=sign_secret)
    for i, md in enumerate(pages):
        if i:
            time.sleep(_FEISHU_PAGE_GAP_S)
        _feishu_send_card(hook, md, secret=sign_secret)
    return len(pages)


# ───────────────────────────────────────────────
# 10) update_zero_streak — RSS 源连续零产追踪
# ───────────────────────────────────────────────
# "零产" = 该源当天抓到了条目、但过滤后一条都没进正文（过期/重复/已播/不相关）。
# 单日零产是慢更新源的常态，连续多日零产才说明这个源该换掉了。
# 本函数是 .zero_streak.json 的唯一写入方（fetch 阶段调用），health_check 只读不写，
# 避免两处各加一次导致天数翻倍。

def update_zero_streak(path, zero_sources, all_sources, threshold: int = 3) -> dict:
    """更新各源连续零产天数，返回达到阈值的 {源: 天数}（建议移除的源，加锁原子写）。

    zero_sources 里的源天数 +1；本次有产出的源清零并移出档案。"""
    p = Path(path)
    zero = set(zero_sources)

    def _mutate(streak):
        if not isinstance(streak, dict):
            streak = {}
        for s in zero:
            streak[s] = int(streak.get(s, 0)) + 1
        return {s: n for s, n in streak.items() if s in zero}

    try:
        streak = atomic_json_update(p, _mutate)
    except Exception as e:
        print(f"[WARN] zero_streak 写入失败: {e}", file=sys.stderr)
        streak = {s: 1 for s in zero}

    return {s: n for s, n in sorted(streak.items()) if n >= threshold}


# ───────────────────────────────────────────────
# 11) resolve_proxy — 代理端口自愈
# ───────────────────────────────────────────────
# 背景：代理端口写死在 plist 里，用户换代理软件（Shadowrocket / Clash 等）
# 端口就变。历史上发生过三次（7897 → 7892 → 1082 → 12450），最近一次让两个 bot
# 静默停摆 3 天——脚本只知道"配置的端口不通"，不会尝试任何替代。
#
# 策略：先试配置端口；不通则依次探测候选端口，命中即改用并告警。
# 探测用 gstatic 的 204 端点（轻量、无内容、境外可达性可靠）。

# 探测顺序即优先级：优先读取 PROXY_CANDIDATES 环境变量（逗号分隔端口），缺省 1082 → 12450。
_env_proxy_cands = [p.strip() for p in os.getenv("PROXY_CANDIDATES", "").split(",") if p.strip()]
PROXY_CANDIDATES = tuple(_env_proxy_cands) if _env_proxy_cands else ("1082", "12450")
_PROBE_URL = "https://www.gstatic.com/generate_204"


def _probe(proxy_url: str | None, timeout: int = 5) -> bool:
    try:
        with requests.Session() as s:
            s.trust_env = False
            s.proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
            resp = s.get(_PROBE_URL, timeout=timeout)
            return resp.status_code in (200, 204)
    except Exception:
        return False


def resolve_proxy(configured: str | None, candidates=PROXY_CANDIDATES,
                  timeout: int = 5) -> tuple[str | None, bool]:
    """返回 (可用代理 URL, 是否发生了端口切换)。

    - configured 为空 → (None, False)，调用方视为直连放行
    - 优先尝试用户配置的端口；若为本机地址且不通，再依次探测候选端口
    - 本地端口全不通但 TUN/直连可达 → ("", True)，调用方清空代理环境变量改走直连
    - 全都不通 → (None, False)，调用方按代理不可用处理"""
    if not configured or not configured.strip():
        return None, False

    raw = configured.strip()
    m = re.match(r"^(https?://)([^:/]+)(?::(\d+))?", raw)
    if not m:
        return (raw, False) if _probe(raw, timeout) else (("", True) if _probe(None, timeout) else (None, False))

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
        if _probe(alt, timeout):
            switched = (port != cur_port)
            if switched:
                print(f"[bot_utils] 已自动切换至可用本地代理 {alt}（原配置 {configured}）", file=sys.stderr)
            return alt, switched

    # 代理端口均不通时，尝试 TUN 模式 / 全局直连兜底
    if _probe(None, timeout):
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
    if resolve_proxy is not _ORIG_RESOLVE_PROXY:
        return resolve_proxy(configured, timeout=timeout)

    key = (configured or "").strip()
    now = time.monotonic()
    with _PROXY_CACHE_LOCK:
        entry = _PROXY_CACHE.get(key)
        if entry is not None:
            expires_at, val = entry
            if now < expires_at:
                return val

    res = resolve_proxy(configured, timeout=timeout)
    with _PROXY_CACHE_LOCK:
        _PROXY_CACHE[key] = (time.monotonic() + ttl, res)
    return res


# ───────────────────────────────────────────────
# 13) 主脚本公共构件
# ───────────────────────────────────────────────
# 背景：write_log / save_pending / _proxy_ok 原先在各 bot 脚本间逐字重复，
# run_fetch 的收尾也是同构的。这里把它们收进共享层，各 bot 只留一行绑定。
#
# 用工厂函数而不是"多传两个路径参数"，是为了让各 bot 的调用点一个字都不用改。

def make_logger(log_file, jsonl_file):
    """返回绑定到指定路径的 write_log(status, message, metrics=None)。

    行格式 "{%Y-%m-%d %H:%M}  [{status}]  {message}"，与 already_ran_today 的
    当天幂等判断相互约定，不要改。metrics 非空时额外追加一行 JSONL 供 health_check 读。
    注意 print(line) 走 stdout：fetch 模式下这会混进 marker 流，属既有行为，
    routine 靠 marker 解析不受影响，这里保持原样不动。"""
    log_file, jsonl_file = Path(log_file), Path(jsonl_file)

    def write_log(status: str, message: str, metrics: dict = None) -> None:
        safe_msg = redact_secrets(message)
        ts   = datetime.now().strftime("%Y-%m-%d %H:%M")
        line = f"{ts}  [{status}]  {safe_msg}\n"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(line)
        print(line, end="")
        if metrics:
            jsonl_file.parent.mkdir(parents=True, exist_ok=True)
            record = {"ts": ts, "status": status, "msg": safe_msg, **metrics}
            with open(jsonl_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    return write_log


def make_pending_saver(cache_file):
    """返回绑定到指定路径的 save_pending(messages)。

    推送失败时的兜底副本，**不做自动重发**——跨天重发旧稿比丢一次更糟，
    当天补救由 health_check → claude_catchup 重走完整流程负责。"""
    cache_file = Path(cache_file)

    def save_pending(messages: list) -> None:
        atomic_json_write(
            cache_file,
            {"ts": datetime.now().isoformat(), "messages": messages},
            indent=None,
        )

    return save_pending


def proxy_ok(configured: str | None, session=None) -> tuple[bool, str | None]:
    """代理预检 + 端口自愈，返回 (是否放行, 此后应使用的代理)。

    - 没配代理 → (True, None)，视为直连放行
    - 配了且通 → (True, 该代理)
    - 配了不通但候选端口通 → 就地改写环境变量与 session.proxies，返回 (True, 新代理)
    - 本地端口均不通但 TUN/直连可达 → 清空环境变量与 session.proxies，返回 (True, None)
    - 全都不通 → (False, 原配置值)，保留原值是为了让调用方能打进 SKIP_PROXY 的报错里

    session 传 requests.Session 时一并改其 proxies；AI bot 不持有自己的 Session，
    传 None 即可（抓取侧走 bot_utils 的 requests + feedparser，两者都只认环境变量）。

    ⚠️ 未来若加国内数据源的 bot（如 A 股），不要照抄这个前置闸门：
    国内接口不需要代理，代理挂了反而会让 bot 误判为"不可用"而整体跳过。"""
    resolved, switched = resolve_proxy(configured)
    if resolved is None:
        return (not configured), configured
    if switched:
        if resolved == "":
            if session is not None:
                session.proxies = {}
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
                os.environ.pop(k, None)
            return True, None
        if session is not None:
            session.proxies = {"http": resolved, "https": resolved}
        # feedparser 走 urllib，必须同步环境变量（用赋值而非 setdefault）
        os.environ["HTTP_PROXY"]  = resolved
        os.environ["HTTPS_PROXY"] = resolved
        os.environ["http_proxy"]  = resolved
        os.environ["https_proxy"] = resolved
    return True, resolved


def emit_fetch_output(lines, save_to=None, *, print_full: bool | None = None) -> str:
    """把 fetch 阶段内容落盘到 save_to，并向 stdout 输出精简摘要或完整内容。

    当 save_to 落盘成功且 payload 包含 ``=== CONTEXT_BEGIN ===`` 时，默认只向 stdout
    打印 ``=== CONTEXT_BEGIN ===`` 之前的全部状态行、任意 ``=== SOURCE_ALERT ===`` 块，
    以及一行 ``=== CONTEXT_SAVED ===`` 指针；由调用方用 read_file 读取完整上下文，避免
    40–122 KB 原文在 stdout 重复打印与截断。

    若 print_full=True、环境变量 BOT_PRINT_FULL_CONTEXT=1、未传/落盘失败或不含
    ``=== CONTEXT_BEGIN ===``（如 SKIP/NO_NEWS 等短标记），则原样打印完整 payload。"""
    payload = "\n".join(str(x) for x in lines)
    saved_ok = False
    path = None
    if save_to:
        try:
            path = Path(save_to)
            path.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            path.write_text(f"# fetch 生成于 {stamp}\n{payload}\n", encoding="utf-8")
            saved_ok = True
        except Exception as e:
            print(f"  ⚠️ context 落盘失败（不影响本次输出）：{e}", file=sys.stderr)

    if (
        print_full is True
        or os.getenv("BOT_PRINT_FULL_CONTEXT") == "1"
        or not saved_ok
        or "=== CONTEXT_BEGIN ===" not in payload
    ):
        print(payload)
        return payload

    payload_lines = payload.splitlines()
    ctx_begin_idx = next(
        (i for i, line in enumerate(payload_lines) if line.strip() == "=== CONTEXT_BEGIN ==="),
        None,
    )
    if ctx_begin_idx is None:
        print(payload)
        return payload

    summary_lines: list[str] = list(payload_lines[:ctx_begin_idx])

    # 若在 === CONTEXT_END === 之后还附带 === SOURCE_ALERT ===，一并透传到 stdout
    ctx_end_idx = next(
        (i for i in range(ctx_begin_idx + 1, len(payload_lines)) if payload_lines[i].strip() == "=== CONTEXT_END ==="),
        len(payload_lines) - 1,
    )
    in_alert = False
    for line in payload_lines[ctx_end_idx + 1 :]:
        stripped = line.strip()
        if stripped.startswith("=== SOURCE_ALERT ==="):
            in_alert = True
            summary_lines.append(line)
            continue
        if in_alert:
            if stripped == "=== SOURCE_ALERT_END ===":
                summary_lines.append(line)
                in_alert = False
            elif stripped.startswith("==="):
                in_alert = False
            else:
                summary_lines.append(line)

    n_bytes = len(payload.encode("utf-8"))
    n_lines = payload.count("\n") + 1
    summary_lines.append(f"=== CONTEXT_SAVED === {path} ({n_bytes} bytes, {n_lines} lines)")
    print("\n".join(summary_lines))
    return payload


# ───────────────────────────────────────────────
# 13) 单条稿件 + 原帖闸门的通用 send（服务 ai-builder-bot）
# ───────────────────────────────────────────────
# 统一使用 X_POST_RE 校验 x.com/<user>/status/<id> 原帖直链闸门，
# 拒绝把 x.com/home 这类导航页当原帖放行。
# 仅服务「一条消息 + 必须带原帖直链」这一种形态。

def extract_report_date(report_text: str, default: str | None = None) -> str | None:
    """从稿件标题/开头提取 YYYY-MM-DD 业务日期（跳过 AI Builder 正文 UTC 范围行）"""
    if not report_text:
        return default
    non_empty = [line.strip() for line in report_text.splitlines() if line.strip()]
    date_re = re.compile(
        r"(?P<y1>(?<!\d)\d{4})-(?P<m1>\d{1,2})-(?P<d1>\d{1,2})(?!\d)"
        r"|(?P<y2>\d{4})年(?P<m2>\d{1,2})月(?P<d2>\d{1,2})日"
    )
    for idx, raw_line in enumerate(non_empty[:3]):
        plain = html.unescape(re.sub(r"<[^>]+>", "", raw_line)).strip()
        if idx > 0 and plain.startswith("这批推文"):
            continue
        for m in date_re.finditer(plain):
            y = int(m.group("y1") or m.group("y2"))
            mo = int(m.group("m1") or m.group("m2"))
            d = int(m.group("d1") or m.group("d2"))
            try:
                return datetime(y, mo, d).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return default


def archive_and_sync_notion(
    report_text: str,
    source: str,
    *,
    date_str: str,
    archive_dir: Path | None = None,
    archive_filename: str | None = None,
    report_type: str = "日报",
    title_override: str | None = None,
    async_notion: bool | None = None,
) -> dict:
    """落盘本地归档并同步至 Notion 数据库，返回可合入 run.jsonl 的状态指标。"""
    archive_path: Path | None = None
    if archive_dir is not None:
        try:
            adir = Path(archive_dir)
            adir.mkdir(parents=True, exist_ok=True)
            fname = archive_filename or f"{date_str}.txt"
            candidate = adir / fname
            candidate.write_text(report_text, encoding="utf-8")
            archive_path = candidate
        except Exception as e:
            print(f"  [WARN] 本地归档写入失败: {e}", file=sys.stderr)

    use_async = (os.getenv("BOT_ASYNC_NOTION") == "1") if async_notion is None else bool(async_notion)
    if use_async and archive_path is not None:
        try:
            from notion_archive import get_notion_api_key, get_notion_database_id
            has_creds = bool(get_notion_api_key() and get_notion_database_id())
        except Exception:
            has_creds = False
        if has_creds:
            py_exe = (os.getenv("BOT_PYTHON") or "").strip() or sys.executable or "/usr/bin/python3"
            cmd = [
                py_exe,
                str(Path(__file__).resolve().parent / "notion_archive.py"),
                "--draft",
                str(archive_path),
                "--source",
                source,
                "--date",
                date_str,
                "--type",
                report_type,
            ]
            if title_override:
                cmd.extend(["--title", title_override])
            try:
                subprocess.Popen(
                    cmd,
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                print(f"  ⏳ 已后台异步触发 Notion 归档 ({archive_path.name})", file=sys.stderr)
                return {
                    "archive_path": str(archive_path),
                    "notion_ok": True,
                    "notion_async": True,
                    "notion_url": "",
                    "notion_date": date_str,
                    "notion_err": "",
                }
            except Exception as e:
                print(f"  [WARN] 后台启动 Notion 归档失败，回退同步: {e}", file=sys.stderr)

    try:
        from notion_archive import archive_to_notion
        ok, res = archive_to_notion(
            report_text,
            source,
            date_str=date_str,
            report_type=report_type,
            title_override=title_override,
        )
        if ok:
            print(f"  ✓ 已同步归档至 Notion: {res}", file=sys.stderr)
        else:
            print(f"  [WARN] Notion 归档未完成: {res}", file=sys.stderr)
    except Exception as e:
        ok, res = False, str(e)
        print(f"  [WARN] Notion 归档调用失败: {e}", file=sys.stderr)

    meta = {
        "notion_ok": bool(ok),
        "notion_url": res if ok else "",
        "notion_date": date_str,
    }
    if not ok:
        meta["notion_err"] = str(res)[:200]
    return meta


def validate_draft_freshness_and_identity(
    draft_path: Path,
    report_text: str,
    *,
    fetch_meta_path: Path | None = None,
    webhook: str = "",
    expected_title_markers: tuple[str, ...] = (),
    expected_date: str | None = None,
    require_hrefs: bool = True,
) -> tuple[bool, str]:
    """发稿前硬闸门：校验 webhook 非空、草稿新鲜度（mtime >= fetch_meta 且日期匹配）、标题身份与基础链接。

    FORCE_RUN=1 时跳过 mtime 与跨日日期拦截（允许人工重发历史稿），但仍校验 webhook 与内容结构。
    """
    hook = (webhook or os.getenv(FEISHU_WEBHOOK_ENV, "")).strip()
    if not hook.startswith("http"):
        return False, f"未配置飞书 webhook（环境变量 {FEISHU_WEBHOOK_ENV}），拒绝发送"

    force = os.getenv("FORCE_RUN", "").strip() == "1"
    today_iso = datetime.now().strftime("%Y-%m-%d")
    meta_date = ""

    if fetch_meta_path and Path(fetch_meta_path).exists():
        meta_p = Path(fetch_meta_path)
        try:
            meta_obj = json.loads(meta_p.read_text(encoding="utf-8"))
            meta_date = str(
                meta_obj.get("fetch_date") or meta_obj.get("date_str") or meta_obj.get("session") or ""
            ).strip()
        except Exception:
            meta_obj = {}
        if not force:
            try:
                draft_mtime = Path(draft_path).stat().st_mtime
                meta_mtime = meta_p.stat().st_mtime
                if draft_mtime + 2.0 < meta_mtime:
                    return False, (
                        f"草稿文件未更新（mtime 早于本次 fetch_meta.json），疑似残留旧稿，拒绝重发"
                    )
            except OSError:
                pass

    if not force:
        doc_date = extract_report_date(report_text)
        target_date = (expected_date or meta_date or today_iso).strip()
        if doc_date and target_date and doc_date != target_date:
            return False, f"草稿标题日期（{doc_date}）与本次抓取日期（{target_date}）不符，疑似旧稿，拒绝发送"
        if not (expected_date or meta_date):
            try:
                draft_day = datetime.fromtimestamp(Path(draft_path).stat().st_mtime).strftime("%Y-%m-%d")
                if draft_day != today_iso:
                    return False, f"草稿修改日期为 {draft_day}（非今日 {today_iso}），疑似旧稿，拒绝发送"
            except OSError:
                pass

    if expected_title_markers:
        first_chunk = "\n".join((report_text or "").splitlines()[:5])
        if not any(m in first_chunk for m in expected_title_markers):
            return False, f"草稿首部缺少目标栏目身份标识（期望包含 {' / '.join(expected_title_markers)}），拒绝发送"

    if require_hrefs and not extract_hrefs(report_text):
        return False, "稿件里没有任何 <a href> 链接，拒绝发送"

    return True, ""


def deliver_report(
    draft_path,
    *,
    log_file,
    cache_file,
    fetch_meta,
    webhook: str,
    source_name: str,
    write_log,
    save_pending,
    expected_title_markers: tuple[str, ...] = (),
    require_hrefs: bool = True,
    require_x_links: bool = False,
    link_label: str = "原帖",
    report_type: str | Callable[[dict], str] = "日报",
    archive_dir: Path | None = None,
    date_str: str | None = None,
    sent_urls=None,
    record_all_hrefs: bool = False,
    extra_metrics: dict | None = None,
    exclude_meta_metric_keys: tuple[str, ...] = (),
    on_after_send: Callable[[str, list[str], dict, str], None] | None = None,
    already_ran_today_fn=None,
    validate_draft_fn=None,
    send_feishu_fn=None,
    archive_and_sync_notion_fn=None,
    record_daily_ledger_fn=None,
    record_sent_urls_fn=None,
    now_fn=None,
) -> int:
    """单份稿件统一发稿流水线：幂等检查 → 新鲜度与链接闸门 → 推飞书 → 去重/账本/钩子 → 归档 Notion → 写日志。"""
    t0 = time.time()

    _already_ran = already_ran_today_fn or already_ran_today
    if _already_ran(log_file):
        print("今天已成功运行过，跳过发送。如需强制请设置 FORCE_RUN=1。", file=sys.stderr)
        return 0

    draft_path = Path(draft_path)
    if not draft_path.exists():
        write_log("FAIL", f"稿子文件不存在：{draft_path}")
        return 1
    report = draft_path.read_text(encoding="utf-8").strip()
    if not report:
        write_log("FAIL", f"稿子文件为空：{draft_path}")
        return 1

    report = sanitize_html(report)

    _validate = validate_draft_fn or validate_draft_freshness_and_identity
    ok_gate, gate_err = _validate(
        draft_path,
        report,
        fetch_meta_path=Path(fetch_meta),
        webhook=webhook,
        expected_title_markers=expected_title_markers,
        require_hrefs=require_hrefs,
    )
    if not ok_gate:
        write_log("FAIL", gate_err)
        return 1

    hrefs = extract_hrefs(report)
    x_links = [u for u in hrefs if X_POST_RE.search(u)]
    if require_x_links and not x_links:
        write_log(
            "FAIL",
            f"稿件里没有任何 x.com {link_label}链接，拒绝发送（见 prompt.md 的硬性要求）",
        )
        return 1

    save_pending([report])
    print("📨 推送到飞书...", file=sys.stderr)
    _send = send_feishu_fn or (lambda txt: send_feishu(txt, webhook))
    try:
        sent = _send(report)
    except Exception as exc:
        err = redact_secrets(f"飞书推送失败：{exc}")
        write_log("FAIL", err)
        print(f"  ✗ {err}", file=sys.stderr)
        return 1
    print(f"  ✓ 推送成功（{sent} 条）", file=sys.stderr)
    Path(cache_file).unlink(missing_ok=True)

    try:
        meta = json.loads(Path(fetch_meta).read_text(encoding="utf-8"))
    except Exception:
        meta = {"log_summary": "", "metrics": {}}

    _now = now_fn or datetime.now
    doc_date = (
        date_str
        or extract_report_date(report)
        or meta.get("fetch_date")
        or meta.get("date_str")
        or _now().strftime("%Y-%m-%d")
    )

    _record_sent = record_sent_urls_fn or record_sent_urls
    _record_ledger = record_daily_ledger_fn or record_daily_ledger

    if sent_urls is not None:
        urls_to_record = list(hrefs) if (record_all_hrefs or not require_x_links) else list(x_links)
        if urls_to_record:
            total = _record_sent(sent_urls, urls_to_record)
            if require_x_links:
                print(
                    f"  ✓ 已归档 {len(x_links)} 条{link_label}链接用于跨天去重（档案共 {total} 条）",
                    file=sys.stderr,
                )
            else:
                print(
                    f"  ✓ 已归档 {len(urls_to_record)} 条链接用于跨天去重（档案共 {total} 条）",
                    file=sys.stderr,
                )

    if on_after_send is not None:
        on_after_send(report, hrefs, meta, doc_date)

    _record_ledger(source_name, report, hrefs, date_str=doc_date)

    resolved_type = report_type(meta) if callable(report_type) else report_type
    _archive = archive_and_sync_notion_fn or archive_and_sync_notion
    notion_meta = _archive(
        report,
        source_name,
        date_str=doc_date,
        archive_dir=archive_dir or (draft_path.parent / "archive"),
        archive_filename=f"{doc_date}.txt",
        report_type=resolved_type,
    )
    notion_tag = " | Notion ✓" if notion_meta.get("notion_ok") else " | Notion ⚠️"

    duration = round(time.time() - t0, 1)
    raw_meta_metrics = meta.get("metrics", {}) or {}
    if exclude_meta_metric_keys:
        base_metrics = {
            k: v for k, v in raw_meta_metrics.items() if k not in exclude_meta_metric_keys
        }
    else:
        base_metrics = dict(raw_meta_metrics)
    final_metrics = {
        **base_metrics,
        **notion_meta,
        **(extra_metrics or {}),
        "duration_s": duration,
        "report_chars": len(report),
    }
    if require_x_links:
        final_metrics["x_links"] = len(x_links)

    x_part = f" / {len(x_links)} 条{link_label}" if require_x_links else ""
    write_log(
        "OK",
        f"AI写稿 → {meta.get('log_summary', '')} → 飞书推送成功"
        f"（{sent} 条 / {len(report)}字{x_part}）{notion_tag}",
        metrics=final_metrics,
    )
    return 0


def send_x_linked_report(draft_path, *, log_file, cache_file, fetch_meta, sent_urls,
                         webhook, write_log, save_pending,
                         link_label: str = "原帖",
                         source_name: str | None = None,
                         expected_title_markers: tuple[str, ...] = (),
                         record_all_hrefs: bool = False,
                         date_str: str | None = None) -> int:
    """读取写好的单份稿件 → 新鲜度与原帖闸门 → 推飞书 → 归档去重 → 写日志。

    source_name 显式指定 Notion 信源与账本键名；留空时兼容旧调用回退 link_label。
    返回值即进程退出码：0 成功或当天已跑过，1 失败。
    """
    return deliver_report(
        draft_path,
        log_file=log_file,
        cache_file=cache_file,
        fetch_meta=fetch_meta,
        webhook=webhook,
        source_name=source_name or "🔥 X 热点 & AI Builder",
        write_log=write_log,
        save_pending=save_pending,
        expected_title_markers=expected_title_markers,
        require_hrefs=True,
        require_x_links=True,
        link_label=link_label,
        sent_urls=sent_urls,
        record_all_hrefs=record_all_hrefs,
        date_str=date_str,
        extra_metrics={"ai_calls": 0, "source": "antigravity"},
    )


# ───────────────────────────────────────────────
# 14) 跨 Bot 当日去重账本 (daily_topic_ledger.json)
# ───────────────────────────────────────────────
# 服务于 09:00 三合一串行流水线（1. AI 产业日报 → 2. X 热点 & AI Builder → 3. GitHub & HN）：
# 前序 Bot 在 send / archive-only 成功后将当日已播标题、外链 URL、x.com status ID
# 原子加锁写入 shared/logs/daily_topic_ledger.json；后序 Bot 在 fetch 阶段自动读取，
# 实现 URL/推文级硬过滤与标题级上下文提醒。

DAILY_LEDGER_FILE = Path(__file__).resolve().parent / "logs" / "daily_topic_ledger.json"
DAILY_LEDGER_KEEP_DAYS = 7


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
    target_path = Path(ledger_path) if ledger_path is not None else DAILY_LEDGER_FILE
    try:
        doc_date = (
            date_str
            or extract_report_date(report_text)
            or datetime.now().strftime("%Y-%m-%d")
        )
        all_hrefs = list(extract_hrefs(report_text)) + list(urls or [])
        norm_urls: set[str] = set()
        x_ids: set[str] = set()
        for u in all_hrefs:
            k = url_key(u)
            if k:
                norm_urls.add(k)
            m = X_POST_RE.search(u or "")
            if m:
                x_ids.add(m.group(2))

        headlines = extract_report_headlines(report_text)
        cutoff = _days_ago_str(DAILY_LEDGER_KEEP_DAYS)

        def _mutate(data):
            if not isinstance(data, dict):
                data = {}
            cleaned = {d: v for d, v in data.items() if isinstance(d, str) and d >= cutoff and isinstance(v, dict)}
            day_bucket = cleaned.setdefault(doc_date, {})
            day_bucket[bot_name] = {
                "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "headlines": headlines,
                "urls": sorted(norm_urls),
                "x_status_ids": sorted(x_ids),
            }
            return cleaned

        atomic_json_update(target_path, _mutate, indent=2)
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
    target_path = Path(ledger_path) if ledger_path is not None else DAILY_LEDGER_FILE
    doc_date = date_str or os.getenv("REPORT_DATE") or datetime.now().strftime("%Y-%m-%d")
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
        base_dt = datetime.strptime(doc_date, "%Y-%m-%d")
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
            b_urls = [url_key(u) for u in (info.get("urls") or []) if isinstance(u, str) and url_key(u)]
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
    ledger = load_daily_ledger(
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
    target_path = Path(ledger_path) if ledger_path is not None else DAILY_LEDGER_FILE
    if not target_path.exists():
        return []
    today_iso = date_str or os.getenv("REPORT_DATE") or datetime.now().strftime("%Y-%m-%d")
    try:
        base_dt = datetime.strptime(today_iso, "%Y-%m-%d")
    except ValueError:
        base_dt = datetime.now()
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
    recent = load_recent_bot_headlines(bot_name, days=days, date_str=date_str, ledger_path=ledger_path)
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


# ───────────────────────────────────────────────
# 15) Exa 定向补盲层（Exa Agent 结构化归因 + 轻量 Search/Contents）
# ───────────────────────────────────────────────
# 设计原则：
# - 零新增依赖：全部基于 requests 直调 https://api.exa.ai REST 接口；
# - 成本护栏：强制限制在固定档位 (minimal / low / medium / high)，默认 medium，
#   严禁在定时 Bot 中放行 auto / ultra（防止 $5-$20 失控账单）；
# - 防幻觉护栏：Exa Agent 的 outputSchema 强制采用 verified/absent/cannot_verify
#   三态枚举 + 可空字段，只向 last_context.txt 注入 confirmed 的真实催化；
# - 平滑降级：超时/网络异常/额度异常全部只打 stderr 告警并回退空结果，绝不阻断发稿。

EXA_API_BASE = "https://api.exa.ai"
EXA_ALLOWED_EFFORTS = ("minimal", "low", "medium", "high")
_EXA_DEFAULT_EFFORT = "medium"
_EXA_MCP_CONFIG_PATH = Path.home() / ".gemini" / "config" / "mcp_config.json"


def get_exa_api_key() -> str:
    """获取 Exa API Key：优先读环境变量 EXA_API_KEY，本地调试时回退读 mcp_config.json。"""
    key = (os.getenv("EXA_API_KEY") or "").strip()
    if key:
        return key
    try:
        if _EXA_MCP_CONFIG_PATH.exists():
            cfg = json.loads(_EXA_MCP_CONFIG_PATH.read_text(encoding="utf-8"))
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


def exa_enrich_enabled(default_enabled: bool = True) -> bool:
    """判断当前运行是否启用 Exa 定向补盲（需同时满足开关开启且存在 API Key）。"""
    flag = os.getenv("ENABLE_EXA_ENRICH")
    if flag is not None:
        if flag.strip().lower() in ("0", "false", "no", "off", ""):
            return False
    elif not default_enabled:
        return False
    return bool(get_exa_api_key())


def _normalize_exa_effort(effort: str | None = None) -> str:
    """将 effort 收敛到固定预算档位，禁止定时脚本误用 auto/ultra。"""
    raw = (effort or os.getenv("EXA_AGENT_EFFORT") or _EXA_DEFAULT_EFFORT).strip().lower()
    if raw in EXA_ALLOWED_EFFORTS:
        return raw
    print(
        f"[bot_utils] Exa effort={raw!r} 不在安全固定档位 {EXA_ALLOWED_EFFORTS} 内，回退为 {_EXA_DEFAULT_EFFORT}",
        file=sys.stderr,
    )
    return _EXA_DEFAULT_EFFORT


def _build_session_for_proxy(proxy_url: str | None) -> requests.Session:
    """按指定代理构建独立 Session（不继承环境变量残留，避免污染连接池）。"""
    s = requests.Session()
    s.trust_env = False
    if proxy_url:
        s.proxies = {"http": proxy_url, "https": proxy_url}
    else:
        s.proxies = {}
    return s


def _resolve_exa_proxy_candidates() -> list[str | None]:
    """返回访问海外 api.exa.ai 的候选链路列表（按优先级排序：优先可用代理，次选直连互备）。

    背景：macOS 系统 Python 3.9（LibreSSL 2.8.3）在国内直连 Cloudflare/api.exa.ai 时易遇
    SSLEOFError(8, EOF occurred in violation of protocol)；优先走稳定本地代理并在 SSL/连接异常时
    自动切换备选链路重试，可根治单次握手抖动导致的补盲丢失。"""
    candidates: list[str | None] = []
    configured = (os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or "").strip()
    if configured:
        resolved, _ = resolve_proxy_cached(configured, timeout=4)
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


def _exa_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict | None = None,
    timeout: int = 25,
    session: requests.Session | None = None,
    retries: int = 2,
    op_name: str = "Exa",
) -> requests.Response | None:
    """统一执行 Exa HTTP 请求：自动处理 SSLEOFError / 网络抖动重试与代理↔直连互切，
    并对 401/402/400/429 给出明确分类告警（非可恢复错误不盲目重试）。"""
    if session is not None:
        proxy_cands: list[str | None] = [
            session.proxies.get("https") or session.proxies.get("http") or None
        ]
        # 若调用方传入的是固定 Session，仅在配置了代理环境变量时追加备选链路兜底
        env_proxy = (os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or "").strip()
        fallback = None if proxy_cands[0] else (
            (resolve_proxy_cached(env_proxy, timeout=3)[0] or None) if env_proxy else None
        )
        if fallback != proxy_cands[0]:
            proxy_cands.append(fallback)
    else:
        proxy_cands = _resolve_exa_proxy_candidates()

    cur_idx = 0
    if session is not None:
        cur_sess = session
    else:
        px = proxy_cands[0]
        cur_sess = get_thread_session(direct=(px is None), proxy_url=px)
    last_exc: Exception | None = None

    for attempt in range(retries + 1):
        try:
            resp = cur_sess.request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=timeout,
            )
        except (requests.exceptions.SSLError, requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last_exc = exc
            if attempt < retries:
                # 发生 SSL/连接异常时切换线程本地 Session，并在代理与直连间切换一次
                cur_idx = (cur_idx + 1) % len(proxy_cands)
                px_next = proxy_cands[cur_idx]
                cur_sess = get_thread_session(direct=(px_next is None), proxy_url=px_next)
                wait_s = 1.5 * (attempt + 1)
                via = px_next or "直连"
                print(
                    f"[WARN] {op_name} 第 {attempt + 1} 次连接异常 ({type(exc).__name__})，"
                    f"{wait_s:.1f}s 后切至 {via} 重试...",
                    file=sys.stderr,
                )
                time.sleep(wait_s)
                continue
            print(f"[WARN] {op_name} 请求失败（已重试 {retries} 次）: {exc}", file=sys.stderr)
            return None
        except Exception as exc:
            print(f"[WARN] {op_name} 请求异常: {exc}", file=sys.stderr)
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
                time.sleep(wait_s)
                continue
            print(
                f"[WARN] {op_name} 服务端错误 (HTTP {code}，已重试 {retries} 次): {resp.text[:180]}",
                file=sys.stderr,
            )
            return None

        print(f"[WARN] {op_name} 返回异常状态 (HTTP {code}): {resp.text[:180]}", file=sys.stderr)
        return None

    if last_exc:
        print(f"[WARN] {op_name} 最终失败: {last_exc}", file=sys.stderr)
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
    api_key = get_exa_api_key()
    clean_urls = [u.strip() for u in (urls or []) if isinstance(u, str) and u.strip().startswith("http")]
    clean_urls = list(dict.fromkeys(clean_urls))
    if not api_key or not clean_urls:
        return {}

    payload = {
        "urls": clean_urls,
        "text": {"maxCharacters": int(max_chars)},
    }
    resp = _exa_request(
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
        txt = _ARTICLE_WS_RE.sub(" ", (row.get("text") or "").strip())
        if raw_url and len(txt) >= 120:
            out[url_key(raw_url)] = txt[:max_chars]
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
    api_key = get_exa_api_key()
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
    resp = _exa_request(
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
        txt = _ARTICLE_WS_RE.sub(" ", (row.get("text") or "").strip())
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


def _build_catalyst_output_schema(max_items: int) -> dict:
    """构建带三态 verdict 与可空字段的防幻觉 JSON Schema（遵循 Exa Agent 官方验证规范）。"""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "maxItems": max(1, int(max_items)),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["symbol", "name", "verdict"],
                    "properties": {
                        "symbol": {"type": "string"},
                        "name": {"type": "string"},
                        "verdict": {
                            "type": "string",
                            "enum": ["confirmed", "absent", "cannot_verify"],
                        },
                        "catalyst_type": {
                            "type": ["string", "null"],
                            "enum": [
                                "earnings",
                                "guidance",
                                "rating",
                                "m_and_a",
                                "regulation",
                                "product_or_deal",
                                "filing_or_offering",
                                "macro_or_sector",
                                "other",
                                None,
                            ],
                        },
                        "catalyst_summary": {
                            "type": ["string", "null"],
                            "maxLength": 280,
                        },
                        "source_title": {"type": ["string", "null"]},
                        "source_url": {"type": ["string", "null"]},
                    },
                },
            }
        },
    }


def exa_agent_verify_catalysts(
    entities: list[dict],
    *,
    market_label: str,
    session_date: str,
    effort: str | None = None,
    max_entities: int = 6,
    timeout_sec: int = 180,
    poll_interval: float = 3.0,
    session: requests.Session | None = None,
) -> list[dict]:
    """调用 Exa Agent 批量核查无新闻覆盖的异动股真实催化，仅返回 verdict == 'confirmed' 的条目。

    entities 每项建议含: {"symbol": "...", "name": "...", "pct_change": "...", "sector": "..."}。
    超时或接口错误时静默降级返回 []，绝不阻断 fetch 主流程。
    """
    api_key = get_exa_api_key()
    batch = [e for e in (entities or []) if isinstance(e, dict) and (e.get("symbol") or e.get("name"))][:max_entities]
    if not api_key or not batch:
        return []

    eff = _normalize_exa_effort(effort)
    headers = _exa_headers(api_key)

    entity_desc = ", ".join(
        f"{e.get('name', '')}({e.get('symbol', '')} {e.get('pct_change', '')})"
        for e in batch
    )
    is_a_share_market = ("A股" in market_label or "中国" in market_label)
    if is_a_share_market:
        query = (
            f"Verify whether there is a concrete, verifiable company-specific announcement or authoritative news catalyst "
            f"explaining the China A-share stock price movement for each listed company in input.data around trading date "
            f"{session_date} ({market_label}, within +/- 36 hours). Companies to check: {entity_desc}. "
            f"Prioritize ONLY official exchange filings (cninfo.com.cn / sse.com.cn / szse.cn), official investor Q&A platforms "
            f"(irm.cninfo.com.cn / sns.sseinfo.com), and tier-1 licensed Chinese financial media "
            f"(cls.cn, stcn.com, cs.com.cn, cnstock.com, yicai.com, caixin.com, eastmoney.com official notices). "
            f"STRICTLY IGNORE unofficial third-party scraper/Q&A mirror sites (e.g. igu888.com, stockask, guba, xueqiu user posts, baijiahao, sohu) "
            f"and generic broad-market sector moves."
        )
        system_prompt = (
            "You are a strict China A-share financial fact-verification agent. Evaluate ONLY the companies in input.data "
            f"for authoritative filings or tier-1 media reports published around {session_date} (within 36 hours). "
            "Use verdict='confirmed' ONLY when an official exchange filing (CNINFO/SSE/SZSE), official irm/sseinfo disclosure, "
            "or tier-1 Chinese financial outlet (CLS, STCN, CS, CNStock, Yicai, Caixin) directly explains the SPECIFIC company's move, "
            "and write catalyst_summary in concise Simplified Chinese (<= 110 Chinese characters) with concrete numbers/dates/entities. "
            "NEVER cite third-party Q&A scraper sites (igu888, stockask), retail forums (guba, xueqiu), or unverified social posts — return verdict='absent' if only those exist. "
            "Use verdict='absent' for generic sector/index moves without company-specific news. "
            "Use verdict='cannot_verify' when sources are inaccessible or inconclusive. Leave optional fields null when verdict != 'confirmed'."
        )
    else:
        query = (
            f"Verify whether there is a concrete, verifiable company-specific news catalyst explaining the stock price movement "
            f"for each listed company in input.data around trading date {session_date} ({market_label}, within +/- 36 hours). "
            f"Companies to check: {entity_desc}. "
            f"Prioritize authoritative financial reports, earnings releases & earnings call transcripts, "
            f"SEC/exchange filings (8-K/6-K/10-Q), credit rating agency actions (S&P/Moody's/Fitch CreditWatch) or CDS spread spikes / bond debt concerns, "
            f"guidance revisions, analyst upgrades/downgrades, M&A/divestitures, share offerings/buybacks, regulatory/legal actions, "
            f"or major contracts/product launches. Ignore routine small 10b5-1 insider sales (<$5M for mega-caps) and generic broad-market sector selloffs."
        )
        system_prompt = (
            "You are a strict financial fact-verification agent. Evaluate ONLY the companies in input.data "
            f"for news published around {session_date} (within 36 hours). "
            "Use verdict='confirmed' ONLY when an authoritative financial news report, exchange filing (SEC/SSE/SZSE), "
            "credit rating/CDS alert, earnings release/transcript, or broker research report directly explains the SPECIFIC company's move, "
            "and write catalyst_summary in concise Simplified Chinese (<= 110 Chinese characters) including concrete "
            "numbers/dates/entities from the source. "
            "Use verdict='absent' when you found ONLY broad-market or generic sector moves (e.g., 'tech stocks fell on inflation/AI worries' with no company-specific news) "
            "or routine immaterial 10b5-1 executive sales. "
            "Use verdict='cannot_verify' when sources are inaccessible or inconclusive. "
            "NEVER fabricate numbers, rumors, or outdated news from prior weeks. Leave optional fields null when verdict != 'confirmed'."
        )

    payload = {
        "query": query,
        "systemPrompt": system_prompt,
        "effort": eff,
        "input": {"data": batch},
        "outputSchema": _build_catalyst_output_schema(len(batch)),
    }

    create_resp = _exa_request(
        "POST",
        f"{EXA_API_BASE}/agent/runs",
        headers=headers,
        json_body=payload,
        timeout=30,
        session=session,
        retries=2,
        op_name="Exa Agent 创建任务",
    )
    if create_resp is None:
        return []
    try:
        run_obj = create_resp.json() or {}
    except Exception as exc:
        print(f"[WARN] Exa Agent 创建响应 JSON 解析失败: {exc}", file=sys.stderr)
        return []

    run_id = run_obj.get("id")
    status = run_obj.get("status")
    if not run_id:
        print(f"[WARN] Exa Agent 未返回 run id: {str(run_obj)[:200]}", file=sys.stderr)
        return []

    print(
        f"  🤖 Exa Agent 已启动 (id={run_id}, effort={eff}, 标的={len(batch)} 只)...",
        file=sys.stderr,
    )

    deadline = time.monotonic() + max(20, int(timeout_sec))
    consecutive_poll_errs = 0
    while status not in ("completed", "failed", "cancelled"):
        if time.monotonic() >= deadline:
            print(f"[WARN] Exa Agent 轮询超时 ({timeout_sec}s, id={run_id})，平滑降级跳过", file=sys.stderr)
            return []
        time.sleep(poll_interval)
        poll_resp = _exa_request(
            "GET",
            f"{EXA_API_BASE}/agent/runs/{run_id}",
            headers=headers,
            timeout=20,
            session=session,
            retries=1,
            op_name=f"Exa Agent 轮询({run_id[:8]})",
        )
        if poll_resp is None:
            consecutive_poll_errs += 1
            if consecutive_poll_errs >= 3:
                print(f"[WARN] Exa Agent 连续 3 次轮询失败 (id={run_id})，平滑降级跳过", file=sys.stderr)
                return []
            continue
        try:
            run_obj = poll_resp.json() or {}
            status = run_obj.get("status")
            consecutive_poll_errs = 0
        except Exception as exc:
            consecutive_poll_errs += 1
            print(f"[WARN] Exa Agent 轮询 JSON 解析异常 (id={run_id}): {exc}", file=sys.stderr)
            if consecutive_poll_errs >= 3:
                return []

    cost = run_obj.get("costDollars")
    cost_str = ""
    if isinstance(cost, dict) and cost.get("total") is not None:
        cost_str = f", cost=${cost['total']}"
    elif isinstance(cost, (int, float)):
        cost_str = f", cost=${cost:.4f}"

    if status != "completed":
        err = run_obj.get("error") or {}
        print(f"[WARN] Exa Agent 未完成 (status={status}{cost_str}): {err}", file=sys.stderr)
        return []

    output = run_obj.get("output") or {}
    structured = output.get("structured") or {}
    raw_items = structured.get("items") if isinstance(structured, dict) else []
    if not isinstance(raw_items, list):
        return []

    meta_by_sym = {
        str(e.get("symbol") or "").upper(): e for e in batch if e.get("symbol")
    }
    _UNTRUSTED_EXA_URL_RE = re.compile(
        r"(?:igu888\.com|stockask|guba\.eastmoney\.com|xueqiu\.com|baijiahao\.baidu\.com|"
        r"sohu\.com|163\.com/dy/|analystmarkets\.com|newser\.ai|newser\.com)",
        re.IGNORECASE,
    )
    confirmed: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        if item.get("verdict") != "confirmed":
            continue
        src_url = str(item.get("source_url") or "").strip()
        if src_url and _UNTRUSTED_EXA_URL_RE.search(src_url):
            continue
        summary = _ARTICLE_WS_RE.sub(" ", str(item.get("catalyst_summary") or "").strip())
        if len(summary) < 8:
            continue
        ctype_raw = str(item.get("catalyst_type") or "other").strip()
        # 过滤假阳性：摘要自身承认无公司个别公告/纯属板块跟随的 macro_or_sector 条目直接丢弃
        if ctype_raw == "macro_or_sector" and re.search(
            r"未指向(?:当日)?公司个别公告|无公司(?:独立|个别)(?:消息|公告)|仅属(?:大盘|板块)(?:抛售|跟随|轮动)",
            summary,
        ):
            continue
        sym = str(item.get("symbol") or "").strip()
        orig = meta_by_sym.get(sym.upper(), {})
        confirmed.append({
            "symbol": sym or orig.get("symbol", ""),
            "name": str(item.get("name") or orig.get("name") or "").strip(),
            "pct_change": str(orig.get("pct_change") or "").strip(),
            "sector": str(orig.get("sector") or "").strip(),
            "catalyst_type": str(item.get("catalyst_type") or "other").strip(),
            "catalyst_summary": summary,
            "source_title": str(item.get("source_title") or "").strip(),
            "source_url": src_url,
        })

    print(
        f"  ✓ Exa Agent 核查完成 (id={run_id}{cost_str})：核查 {len(batch)} 只 → 确认真实催化 {len(confirmed)} 只",
        file=sys.stderr,
    )
    return confirmed


_CATALYST_TYPE_CN = {
    "earnings": "财报业绩",
    "guidance": "业绩指引",
    "rating": "评级/目标价",
    "m_and_a": "并购/剥离",
    "regulation": "监管/诉讼",
    "product_or_deal": "产品/订单",
    "filing_or_offering": "公告/增发回购",
    "macro_or_sector": "宏观/大宗催化",
    "other": "公司动态",
}


def format_exa_catalyst_block(
    items: list[dict],
    title: str = "【🔍 Exa Agent 异动个股定向催化核查（仅保留经交叉验证的真实催化）】",
) -> str:
    """将 Exa Agent 核实后的异动催化格式化为可注入 last_context.txt 的文本块。"""
    if not items:
        return ""
    lines = [
        title,
        "（写稿说明：以下条目由 Exa Agent 定向交叉核实并确认，可直接作为对应板块与焦点异动股的催化归因；未列于此且 RSS/电报亦无提及的个股，继续按规范写「未见明确催化」。）",
    ]
    for it in items:
        sym = it.get("symbol", "")
        name = it.get("name", "")
        pct = it.get("pct_change", "")
        ctype = _CATALYST_TYPE_CN.get(it.get("catalyst_type", ""), "公司动态")
        summary = it.get("catalyst_summary", "")
        src_title = it.get("source_title", "")
        src_url = it.get("source_url", "")
        head = f"{name}({sym} {pct})" if pct else f"{name}({sym})"
        src_part = ""
        if src_title and src_url:
            src_part = f" [来源: {src_title} | {src_url}]"
        elif src_url:
            src_part = f" [来源: {src_url}]"
        elif src_title:
            src_part = f" [来源: {src_title}]"
        lines.append(f"· {head} [{ctype}]：{summary}{src_part}")
    return "\n".join(lines)
