"""Core runtime utilities: atomic file writes, locking, secret redaction, logging, and retry."""

from __future__ import annotations

import functools
import json
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _bot_core import bu_attr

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

_SECRET_URL_RE = re.compile(r"(/open-apis/bot/v2/hook/)[A-Za-z0-9_-]+")
_SECRET_USERINFO_RE = re.compile(r"((?:https?|socks(?:4a?|5h?))://)([^/\s:@]+):([^/\s@]+)@", re.IGNORECASE)
_SECRET_BEARER_RE = re.compile(
    r"(Authorization\s*:\s*Bearer\s+|Bearer\s+)[A-Za-z0-9._~+/-]+=*",
    re.IGNORECASE,
)
_SECRET_HEADER_RE = re.compile(r"""(\bx-api-key['"]?\s*[:=]\s*['"]?)[^,\s'";}]+""", re.IGNORECASE)
_NOTION_TOKEN_RE = re.compile(r"\b(?:ntn_|secret_)[A-Za-z0-9_-]+")
_SECRET_QUERY_RE = re.compile(
    r"([?&](?:exaApiKey|api_key|apikey|token)=)[^&\s'\"]+",
    re.IGNORECASE,
)

DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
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
    s = _SECRET_HEADER_RE.sub(r"\1***", s)
    return _NOTION_TOKEN_RE.sub("***", s)


def _safe_metric(value):
    if isinstance(value, dict):
        return {
            key: "***" if str(key).lower() in {"x-api-key", "authorization", "api_key", "token", "password"}
            else _safe_metric(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_safe_metric(item) for item in value]
    return redact_secrets(value) if isinstance(value, str) else value


def atomic_write_text(path, text: str) -> Path:
    """通过同目录临时文件 + os.replace 原子写入文本，失败时自动清理临时文件。"""
    os_mod = bu_attr("os", os)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os_mod.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
            tmp_fh.write(text)
            tmp_fh.flush()
            os_mod.fsync(tmp_fh.fileno())
        os_mod.replace(tmp_name, p)
    except Exception:
        try:
            os_mod.unlink(tmp_name)
        except OSError:
            pass
        raise
    return p


def atomic_json_write(path, data, *, indent=2) -> Path:
    """将对象序列化为 JSON 并通过 atomic_write_text 原子写入目标路径。"""
    payload = json.dumps(data, ensure_ascii=False, indent=indent)
    return bu_attr("atomic_write_text", atomic_write_text)(path, payload)


@contextmanager
def _file_lock(path: Path):
    """Lock a stable companion file, shared by writers even when path is replaced."""
    fcntl_mod = bu_attr("fcntl", fcntl)
    msvcrt_mod = bu_attr("msvcrt", msvcrt)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_name = f"{path.name}.lock" if path.name.startswith(".") else f".{path.name}.lock"
    with path.with_name(lock_name).open("a+b") as lock_fh:
        if fcntl_mod is not None:
            fcntl_mod.flock(lock_fh.fileno(), fcntl_mod.LOCK_EX)
        elif msvcrt_mod is not None:
            lock_fh.seek(0)
            msvcrt_mod.locking(lock_fh.fileno(), msvcrt_mod.LK_LOCK, 1)
        try:
            yield
        finally:
            if fcntl_mod is not None:
                fcntl_mod.flock(lock_fh.fileno(), fcntl_mod.LOCK_UN)
            elif msvcrt_mod is not None:
                lock_fh.seek(0)
                msvcrt_mod.locking(lock_fh.fileno(), msvcrt_mod.LK_UNLCK, 1)


def atomic_json_update(path, mutator, *, indent=None):
    """Read, mutate and atomically replace a state file under one cross-process lock."""
    p = Path(path)
    with _file_lock(p):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            data = {}
        new_data = mutator(data)
        bu_attr("atomic_json_write", atomic_json_write)(p, new_data, indent=indent)
        return new_data


def with_retry(max_retries: int = 3, base_delay: float = 5,
               exceptions: tuple = (Exception,)):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            time_mod = bu_attr("time", time)
            attempt = 0
            while True:
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:  # noqa: F841
                    attempt += 1
                    if attempt > max_retries:
                        raise
                    time_mod.sleep(base_delay * attempt)
        return wrapper
    return decorator


def parse_entry_date(entry) -> datetime | None:
    dt_cls = bu_attr("datetime", datetime)
    for attr in ("published_parsed", "updated_parsed", "created_parsed"):
        t = getattr(entry, attr, None)
        if t:
            try:
                return dt_cls(*t[:6], tzinfo=timezone.utc)
            except Exception:
                continue
    return None


def already_ran_today(log_file, ok_marker: str = "[OK]") -> bool:
    os_mod = bu_attr("os", os)
    dt_cls = bu_attr("datetime", datetime)
    if os_mod.getenv("FORCE_RUN") == "1":
        return False
    try:
        path = Path(log_file)
        if not path.exists():
            return False
        today = dt_cls.now().strftime("%Y-%m-%d")
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith(today) and ok_marker in line:
                    return True
    except Exception:
        return False
    return False


def append_jsonl_record(path: Path, record: dict) -> None:
    with _file_lock(path), path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(_safe_metric(record), ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def make_logger(log_file, jsonl_file):
    """返回绑定到指定路径的 write_log(status, message, metrics=None)。

    行格式 "{%Y-%m-%d %H:%M}  [{status}]  {message}"，与 already_ran_today 的
    当天幂等判断相互约定，不要改。metrics 非空时额外追加一行 JSONL 供 health_check 读。
    注意 print(line) 走 stdout：fetch 模式下这会混进 marker 流，属既有行为，
    routine 靠 marker 解析不受影响，这里保持原样不动。"""
    log_file, jsonl_file = Path(log_file), Path(jsonl_file)

    def write_log(status: str, message: str, metrics: dict = None) -> None:
        redact_fn = bu_attr("redact_secrets", redact_secrets)
        dt_cls = bu_attr("datetime", datetime)
        safe_msg = redact_fn(message)
        ts = dt_cls.now().strftime("%Y-%m-%d %H:%M")
        line = f"{ts}  [{status}]  {safe_msg}\n"
        with _file_lock(log_file), log_file.open("a", encoding="utf-8") as f:
            f.write(line)
        print(line, end="")
        if metrics:
            record = {"ts": ts, "status": status, "msg": safe_msg, **metrics}
            append_jsonl_record(jsonl_file, record)

    return write_log


def make_pending_saver(cache_file):
    """返回绑定到指定路径的 save_pending(messages)。

    推送失败时的兜底副本，**不做自动重发**——跨天重发旧稿比丢一次更糟，
    当天补救由 health_check → claude_catchup 重走完整流程负责。"""
    cache_file = Path(cache_file)

    def save_pending(messages: list) -> None:
        dt_cls = bu_attr("datetime", datetime)
        json_write_fn = bu_attr("atomic_json_write", atomic_json_write)
        json_write_fn(
            cache_file,
            {"ts": dt_cls.now().isoformat(), "messages": messages},
            indent=None,
        )

    return save_pending


def emit_fetch_output(lines, save_to=None, *, print_full: bool | None = None) -> str:
    """把 fetch 阶段内容落盘到 save_to，并向 stdout 输出精简摘要或完整内容。

    当 save_to 落盘成功且 payload 包含 ``=== CONTEXT_BEGIN ===`` 时，默认只向 stdout
    打印 ``=== CONTEXT_BEGIN ===`` 之前的全部状态行、任意 ``=== SOURCE_ALERT ===`` 块，
    以及一行 ``=== CONTEXT_SAVED ===`` 指针；由调用方用 read_file 读取完整上下文，避免
    40–122 KB 原文在 stdout 重复打印与截断。

    若 print_full=True、环境变量 BOT_PRINT_FULL_CONTEXT=1、未传/落盘失败或不含
    ``=== CONTEXT_BEGIN ===``（如 SKIP/NO_NEWS 等短标记），则原样打印完整 payload。"""
    os_mod = bu_attr("os", os)
    dt_cls = bu_attr("datetime", datetime)
    payload = "\n".join(str(x) for x in lines)
    saved_ok = False
    path = None
    if save_to:
        try:
            path = Path(save_to)
            path.parent.mkdir(parents=True, exist_ok=True)
            stamp = dt_cls.now().strftime("%Y-%m-%d %H:%M:%S")
            path.write_text(f"# fetch 生成于 {stamp}\n{payload}\n", encoding="utf-8")
            saved_ok = True
        except Exception as e:
            print(f"  ⚠️ context 落盘失败（不影响本次输出）：{e}", file=sys.stderr)

    if (
        print_full is True
        or os_mod.getenv("BOT_PRINT_FULL_CONTEXT") == "1"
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


LOG_RETENTION_DAYS = 15
ARCHIVE_RETENTION_DAYS = 7
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?!\d)")


def _resolve_retention_days(env_name: str, default: int, env: dict[str, str] | None) -> int:
    os_mod = bu_attr("os", os)
    raw = ((os_mod.environ if env is None else env).get(env_name) or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return max(1, int(default))


def resolve_log_retention_days(default: int = LOG_RETENTION_DAYS, *, env: dict[str, str] | None = None) -> int:
    """解析 run.log / run.jsonl 保留天数（读取 BOT_LOG_RETENTION_DAYS，默认 15 天，最小 1 天）。"""
    return _resolve_retention_days("BOT_LOG_RETENTION_DAYS", default, env)


def resolve_archive_retention_days(default: int = ARCHIVE_RETENTION_DAYS, *, env: dict[str, str] | None = None) -> int:
    """解析 logs/archive/*.txt 本地归档保留天数（读取 BOT_ARCHIVE_RETENTION_DAYS，默认 7 天，最小 1 天）。"""
    return _resolve_retention_days("BOT_ARCHIVE_RETENTION_DAYS", default, env)


def prune_bot_logs(
    logs_dir,
    *,
    keep_days: int | None = None,
    archive_keep_days: int | None = None,
    reference_date: str | None = None,
    exclude_paths: set[Path] | None = None,
    dry_run: bool = False,
) -> dict[str, object]:
    """按各自滚动保留天数裁剪 run.log / run.jsonl（默认 15 天）与 archive/*.txt（默认 7 天）。"""
    dt_cls = bu_attr("datetime", datetime)
    write_text_fn = bu_attr("atomic_write_text", atomic_write_text)
    log_days = resolve_log_retention_days() if keep_days is None else max(1, int(keep_days))
    arch_days = (
        resolve_archive_retention_days() if archive_keep_days is None else max(1, int(archive_keep_days))
    )

    base_dt = None
    if reference_date:
        try:
            base_dt = datetime.strptime(str(reference_date).strip(), "%Y-%m-%d")
        except ValueError:
            base_dt = None
    if base_dt is None:
        base_dt = dt_cls.now()

    cutoff_str = (base_dt - timedelta(days=log_days)).strftime("%Y-%m-%d")
    archive_cutoff_str = (base_dt - timedelta(days=arch_days)).strftime("%Y-%m-%d")
    excluded = {Path(p).resolve() for p in (exclude_paths or ())}
    ldir = Path(logs_dir)

    run_log_removed = 0
    run_log = ldir / "run.log"
    if run_log.is_file():
        with nullcontext() if dry_run else _file_lock(run_log):
            lines = run_log.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            kept_lines: list[str] = []
            keep_current = True
            for line in lines:
                m = _ISO_DATE_PREFIX_RE.match(line)
                if m:
                    keep_current = m.group(1) >= cutoff_str
                if keep_current:
                    kept_lines.append(line)
                else:
                    run_log_removed += 1
            if run_log_removed > 0 and not dry_run:
                body = "".join(kept_lines)
                if body and not body.endswith("\n"):
                    body += "\n"
                write_text_fn(run_log, body)

    run_jsonl_removed = 0
    run_jsonl = ldir / "run.jsonl"
    if run_jsonl.is_file():
        with nullcontext() if dry_run else _file_lock(run_jsonl):
            kept_jsonl: list[str] = []
            for raw_line in run_jsonl.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = raw_line.strip()
                if not stripped:
                    continue
                row_date = ""
                try:
                    obj = json.loads(stripped)
                except Exception:
                    obj = None
                if isinstance(obj, dict):
                    for key in ("ts", "notion_date"):
                        cand = str(obj.get(key) or "").strip()
                        m = _ISO_DATE_PREFIX_RE.match(cand)
                        if m:
                            row_date = m.group(1)
                            break
                if row_date and row_date < cutoff_str:
                    run_jsonl_removed += 1
                else:
                    kept_jsonl.append(stripped)
            if run_jsonl_removed > 0 and not dry_run:
                write_text_fn(run_jsonl, ("\n".join(kept_jsonl) + "\n") if kept_jsonl else "")

    archive_removed = 0
    archive_dir = ldir / "archive"
    if archive_dir.is_dir():
        for txt_path in sorted(archive_dir.glob("*.txt")):
            if not txt_path.is_file():
                continue
            try:
                if txt_path.resolve() in excluded:
                    continue
            except OSError:
                pass
            m = _ISO_DATE_PREFIX_RE.match(txt_path.stem)
            if m:
                file_date = m.group(1)
            else:
                try:
                    file_date = dt_cls.fromtimestamp(txt_path.stat().st_mtime).strftime("%Y-%m-%d")
                except OSError:
                    continue
            if file_date < archive_cutoff_str:
                archive_removed += 1
                if not dry_run:
                    txt_path.unlink(missing_ok=True)

    return {
        "cutoff": cutoff_str,
        "archive_cutoff": archive_cutoff_str,
        "run_log_removed": run_log_removed,
        "run_jsonl_removed": run_jsonl_removed,
        "archive_removed": archive_removed,
    }
