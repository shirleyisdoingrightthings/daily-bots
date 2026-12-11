"""Report date extraction, draft freshness gate, Notion archival sync, and unified delivery."""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from _bot_core import bu_attr
from _bot_core.delivery_state import serialize_delivery
from _bot_core.feishu import FEISHU_WEBHOOK_ENV, sanitize_html, send_feishu
from _bot_core.ledger import X_POST_RE, extract_hrefs, record_daily_ledger, record_sent_urls
from _bot_core.runtime import append_jsonl_record, already_ran_today, atomic_write_text, prune_bot_logs, redact_secrets


def extract_report_date(report_text: str, default: str | None = None) -> str | None:
    """从稿件标题/开头提取 YYYY-MM-DD 业务日期（跳过 AI Builder 正文 UTC 范围行）"""
    if not report_text:
        return default
    dt_cls = bu_attr("datetime", datetime)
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
                return dt_cls(y, mo, d).strftime("%Y-%m-%d")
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
    skip_notion_if_unconfigured: bool = False,
) -> dict:
    """落盘本地归档并同步至 Notion 数据库，返回可合入 run.jsonl 的状态指标。"""
    os_mod = bu_attr("os", os)
    sub_mod = bu_attr("subprocess", subprocess)
    shared_dir = Path(bu_attr("__file__", str(Path(__file__).resolve().parent.parent / "bot_utils.py"))).resolve().parent

    archive_path: Path | None = None
    if archive_dir is not None:
        try:
            adir = Path(archive_dir)
            adir.mkdir(parents=True, exist_ok=True)
            fname = archive_filename or f"{date_str}.txt"
            candidate = adir / fname
            atomic_write_text(candidate, report_text)
            archive_path = candidate
            try:
                bu_attr("prune_bot_logs", prune_bot_logs)(
                    adir.parent,
                    reference_date=date_str,
                    exclude_paths={archive_path},
                )
            except Exception as e:
                print(f"  [WARN] 过期日志/归档清理失败（不影响发稿）: {e}", file=sys.stderr)
        except Exception as e:
            print(f"  [WARN] 本地归档写入失败: {e}", file=sys.stderr)

    if skip_notion_if_unconfigured:
        try:
            from notion_archive import get_notion_api_key, get_notion_database_id
            has_notion_cfg = bool(get_notion_api_key() and get_notion_database_id())
        except Exception:
            has_notion_cfg = False
        if not has_notion_cfg:
            return {
                "archive_path": str(archive_path) if archive_path else "",
                "notion_ok": None,
                "notion_skipped": True,
                "notion_date": date_str,
            }

    attempt = uuid.uuid4().hex
    if archive_path is not None:
        jsonl_path = archive_path.parent.parent / "run.jsonl"
        session = {"开盘前瞻": "premarket", "收盘复盘": "close"}.get(report_type, "")
        append_jsonl_record(jsonl_path, {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "status": "ARCHIVE_PENDING", "notion_attempt": attempt,
            "notion_async": True, "notion_started_at": time.time(),
            "notion_ok": None, "notion_date": date_str, "session": session,
            "since": {"周盘点": "weekly", "日报": "daily"}.get(report_type, ""),
        })

    use_async = (os_mod.getenv("BOT_ASYNC_NOTION") == "1") if async_notion is None else bool(async_notion)
    if use_async and archive_path is not None:
        try:
            from notion_archive import get_notion_api_key, get_notion_database_id
            has_creds = bool(get_notion_api_key() and get_notion_database_id())
        except Exception:
            has_creds = False
        if has_creds:
            py_exe = (os_mod.getenv("BOT_PYTHON") or "").strip() or sys.executable or "/usr/bin/python3"
            cmd = [
                py_exe, str(shared_dir / "notion_archive.py"), "--draft", str(archive_path.resolve()),
                "--source", source, "--date", date_str, "--type", report_type, "--attempt", attempt,
            ]
            if title_override:
                cmd.extend(["--title", title_override])
            try:
                detach = (
                    {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                    if sys.platform == "win32" else {"start_new_session": True}
                )
                sub_mod.Popen(cmd, stdin=sub_mod.DEVNULL, stdout=sub_mod.DEVNULL,
                              stderr=sub_mod.DEVNULL, **detach)
                print(f"  ⏳ 已后台异步触发 Notion 归档 ({archive_path.name})", file=sys.stderr)
                return {
                    "archive_path": str(archive_path),
                    "notion_ok": None,
                    "notion_attempt": attempt,
                    "notion_started_at": time.time(),
                    "notion_async": True,
                    "notion_url": "",
                    "notion_date": date_str,
                    "notion_err": "",
                }
            except Exception as e:
                print(f"  [WARN] 后台启动 Notion 归档失败，回退同步: {redact_secrets(str(e))}", file=sys.stderr)

    try:
        from notion_archive import archive_to_notion
        ok, res = archive_to_notion(
            report_text,
            source,
            date_str=date_str,
            report_type=report_type,
            title_override=title_override,
        )
        res = redact_secrets(res)
        if ok:
            print(f"  ✓ 已同步归档至 Notion: {res}", file=sys.stderr)
        else:
            print(f"  [WARN] Notion 归档未完成: {res}", file=sys.stderr)
    except Exception as e:
        ok, res = False, redact_secrets(str(e))
        print(f"  [WARN] Notion 归档调用失败: {res}", file=sys.stderr)

    meta = {
        "notion_ok": bool(ok),
        "notion_url": res if ok else "",
        "notion_date": date_str,
    }
    if not ok:
        meta["notion_err"] = str(res)[:200]
    if archive_path is not None:
        append_jsonl_record(jsonl_path, {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "status": "ARCHIVE", "notion_attempt": attempt, **meta,
        })
    return meta


def notion_log_tag(meta: dict) -> str:
    if meta.get("notion_skipped"):
        return " | 本地归档"
    if meta.get("notion_attempt"):
        return " | Notion ⏳"
    return " | Notion ✓" if meta.get("notion_ok") else " | Notion ⚠️"


def validate_draft_freshness_and_identity(
    draft_path: Path,
    report_text: str,
    *,
    fetch_meta_path: Path | None = None,
    webhook: str = "",
    expected_title_markers: tuple[str, ...] = (),
    expected_date: str | None = None,
    require_hrefs: bool = True,
    require_webhook: bool = True,
) -> tuple[bool, str]:
    """发稿前硬闸门：校验 webhook 非空、草稿新鲜度（mtime >= fetch_meta 且日期匹配）、标题身份与基础链接。"""
    os_mod = bu_attr("os", os)
    dt_cls = bu_attr("datetime", datetime)
    if require_webhook:
        hook = (webhook or os_mod.getenv(FEISHU_WEBHOOK_ENV, "")).strip()
        if not hook.startswith("http"):
            return False, f"未配置飞书 webhook（环境变量 {FEISHU_WEBHOOK_ENV}），拒绝发送"

    if expected_title_markers:
        first_chunk = "\n".join((report_text or "").splitlines()[:5])
        if not any(m in first_chunk for m in expected_title_markers):
            return False, f"草稿首部缺少目标栏目身份标识（期望包含 {' / '.join(expected_title_markers)}），拒绝发送"

    force = os_mod.getenv("FORCE_RUN", "").strip() == "1"
    today_iso = dt_cls.now().strftime("%Y-%m-%d")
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
            if meta_obj.get("fetch_date") and meta_obj["fetch_date"] != today_iso:
                return False, f"抓取日期为 {meta_obj['fetch_date']}（非今日 {today_iso}），疑似旧稿，拒绝发送"
            try:
                draft_mtime = Path(draft_path).stat().st_mtime
                fetch_time = meta_obj.get("fetch_completed_at", meta_p.stat().st_mtime)
                # A pre-upgrade checkpoint overwrote fetch_meta without preserving
                # fetch time. Its mtime is the first Feishu send, after both gates.
                legacy_resume = (
                    expected_date and expected_date == meta_obj.get("market_sent_session")
                    and expected_date == meta_obj.get("session") and "fetch_completed_at" not in meta_obj
                )
                if dt_cls.fromtimestamp(fetch_time).strftime("%Y-%m-%d") != today_iso:
                    return False, "本次 fetch 不是今日执行，疑似旧稿，拒绝发送"
                if not legacy_resume and draft_mtime + 2.0 < fetch_time:
                    return False, (
                        "草稿文件未更新（mtime 早于本次 fetch_meta.json），疑似残留旧稿，拒绝重发"
                    )
            except (OSError, TypeError, ValueError, OverflowError):
                return False, "无法核实抓取或草稿时间，拒绝发送"

    if not force:
        doc_date = bu_attr("extract_report_date", extract_report_date)(report_text)
        target_date = (expected_date or meta_date or today_iso).strip()
        if doc_date and target_date and doc_date != target_date:
            return False, f"草稿标题日期（{doc_date}）与本次抓取日期（{target_date}）不符，疑似旧稿，拒绝发送"
        try:
            draft_day = dt_cls.fromtimestamp(Path(draft_path).stat().st_mtime).strftime("%Y-%m-%d")
            if draft_day != today_iso:
                return False, f"草稿修改日期为 {draft_day}（非今日 {today_iso}），疑似旧稿，拒绝发送"
        except OSError:
            return False, "无法核实草稿修改日期，拒绝发送"

    if require_hrefs and not bu_attr("extract_hrefs", extract_hrefs)(report_text):
        return False, "稿件里没有任何 <a href> 链接，拒绝发送"

    return True, ""


def validate_a_share_draft_session(text_cn: str, sess_mode: str) -> tuple[bool, str]:
    """硬闸门：校验草稿标题与目标场次严格匹配，杜绝晚盘重发早盘稿污染飞书与 Notion。"""
    head = next((line for line in text_cn.splitlines() if line.strip()), "")
    if sess_mode == "premarket":
        if "收盘复盘" in head and "开盘前瞻" not in head:
            return False, "草稿标题为《收盘复盘》，与目标场次 premarket 不匹配，已拦截发送"
        if "开盘前瞻" not in head:
            return False, "premarket 草稿缺少《开盘前瞻》标题，已拦截发送"
    elif sess_mode == "close":
        if "开盘前瞻" in head and "收盘复盘" not in head:
            return False, "草稿标题为《开盘前瞻》，与目标场次 close 不匹配，已拦截发送"
        if "收盘复盘" not in head:
            return False, "close 草稿缺少《收盘复盘》标题，已拦截发送"
    return True, ""



def select_a_share_draft(logs: Path, legacy: Path, session: str) -> Path:
    candidates = [p for p in (logs / f"report_cn_{session}.txt", legacy) if p.is_file()]
    if not candidates:
        return legacy
    # A newer legacy draft may belong to the other session.
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        if validate_a_share_draft_session(path.read_text(encoding="utf-8"), session)[0]:
            return path
    return candidates[0]
def send_with_pending(report, *, save_pending, send, cache_file, on_error):
    """Persist the retry draft until Feishu confirms delivery."""
    save_pending([report])
    try:
        sent = send(report)
    except Exception as exc:
        on_error(bu_attr("redact_secrets", redact_secrets)(f"飞书推送失败：{exc}"))
        return None
    Path(cache_file).unlink(missing_ok=True)
    return sent


def finalize_notion_and_log(
    report_text: str,
    *,
    source_name: str,
    date_str: str,
    archive_dir: Path,
    archive_filename: str,
    report_type: str = "日报",
    skip_notion_if_unconfigured: bool | None = None,
    archive_and_sync_notion_fn=None,
    write_log,
    log_prefix: str,
    base_metrics: dict | None = None,
    extra_metrics: dict | None = None,
    started_at: float,
    local_only: bool = False,
    time_fn=None,
) -> dict:
    """Archive report, sync Notion, compute duration/metrics, and write the OK journal entry."""
    _archive = archive_and_sync_notion_fn or bu_attr("archive_and_sync_notion", archive_and_sync_notion)
    archive_kwargs = {
        "date_str": date_str,
        "archive_dir": archive_dir,
        "archive_filename": archive_filename,
        "report_type": report_type,
    }
    if skip_notion_if_unconfigured is not None:
        archive_kwargs["skip_notion_if_unconfigured"] = skip_notion_if_unconfigured
    notion_meta = _archive(
        report_text,
        source_name,
        **archive_kwargs,
    )
    notion_tag = notion_log_tag(notion_meta)
    duration = round((time_fn or bu_attr("time", time).time)() - started_at, 1)
    final_metrics = {
        **(base_metrics or {}),
        **notion_meta,
        **(extra_metrics or {}),
        "duration_s": duration,
    }
    if local_only:
        final_metrics["local_only"] = True
    write_log("OK", f"{log_prefix}{notion_tag}", metrics=final_metrics)
    return final_metrics


@serialize_delivery(lambda *args, log_file, **kwargs: log_file)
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
    os_mod = bu_attr("os", os)
    time_mod = bu_attr("time", time)
    dt_cls = bu_attr("datetime", datetime)
    t0 = time_mod.time()

    _already_ran = already_ran_today_fn or bu_attr("already_ran_today", already_ran_today)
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

    report = bu_attr("sanitize_html", sanitize_html)(report)

    local_only = os_mod.getenv("BOT_LOCAL_ONLY", "").strip() == "1"

    _validate = validate_draft_fn or bu_attr(
        "validate_draft_freshness_and_identity", validate_draft_freshness_and_identity
    )
    validate_kwargs = {
        "fetch_meta_path": Path(fetch_meta),
        "webhook": webhook,
        "expected_title_markers": expected_title_markers,
        "require_hrefs": require_hrefs,
    }
    if local_only and validate_draft_fn is None:
        validate_kwargs["require_webhook"] = False
    ok_gate, gate_err = _validate(
        draft_path,
        report,
        **validate_kwargs,
    )
    if not ok_gate:
        write_log("FAIL", gate_err)
        return 1

    hrefs = bu_attr("extract_hrefs", extract_hrefs)(report)
    x_re = bu_attr("X_POST_RE", X_POST_RE)
    x_links = [u for u in hrefs if x_re.search(u)]
    if require_x_links and not x_links:
        write_log(
            "FAIL",
            f"稿件里没有任何 x.com {link_label}链接，拒绝发送（见 prompt.md 的硬性要求）",
        )
        return 1

    if local_only:
        print("📄 本地归档模式（--local-only），跳过飞书推送...", file=sys.stderr)
        sent = 0
    else:
        print("📨 推送到飞书...", file=sys.stderr)
        _send_feishu = bu_attr("send_feishu", send_feishu)
        _send = send_feishu_fn or (lambda txt: _send_feishu(txt, webhook))

        def log_send_error(err: str) -> None:
            write_log("FAIL", err)
            print(f"  ✗ {err}", file=sys.stderr)

        sent = send_with_pending(
            report, save_pending=save_pending, send=_send, cache_file=cache_file, on_error=log_send_error,
        )
        if sent is None:
            return 1
        print(f"  ✓ 推送成功（{sent} 条）", file=sys.stderr)

    try:
        meta = json.loads(Path(fetch_meta).read_text(encoding="utf-8"))
    except Exception:
        meta = {"log_summary": "", "metrics": {}}

    _now = now_fn or dt_cls.now
    doc_date = (
        date_str
        or bu_attr("extract_report_date", extract_report_date)(report)
        or meta.get("fetch_date")
        or meta.get("date_str")
        or _now().strftime("%Y-%m-%d")
    )

    _record_sent = record_sent_urls_fn or bu_attr("record_sent_urls", record_sent_urls)
    _record_ledger = record_daily_ledger_fn or bu_attr("record_daily_ledger", record_daily_ledger)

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
    raw_meta_metrics = meta.get("metrics", {}) or {}
    if exclude_meta_metric_keys:
        base_metrics = {
            k: v for k, v in raw_meta_metrics.items() if k not in exclude_meta_metric_keys
        }
    else:
        base_metrics = dict(raw_meta_metrics)
    merged_extra = {**(extra_metrics or {}), "report_chars": len(report)}
    if require_x_links:
        merged_extra["x_links"] = len(x_links)

    x_part = f" / {len(x_links)} 条{link_label}" if require_x_links else ""
    delivery_status = "本地归档成功（--local-only，跳过飞书" if local_only else f"飞书推送成功（{sent} 条"
    finalize_notion_and_log(
        report,
        source_name=source_name,
        date_str=doc_date,
        archive_dir=archive_dir or (draft_path.parent / "archive"),
        archive_filename=f"{doc_date}.txt",
        report_type=resolved_type,
        skip_notion_if_unconfigured=True if (local_only and archive_and_sync_notion_fn is None) else None,
        archive_and_sync_notion_fn=archive_and_sync_notion_fn,
        write_log=write_log,
        log_prefix=f"AI写稿 → {meta.get('log_summary', '')} → {delivery_status} / {len(report)}字{x_part}）",
        base_metrics=base_metrics,
        extra_metrics=merged_extra,
        started_at=t0,
        local_only=local_only,
        time_fn=time_mod.time,
    )
    return 0


def send_x_linked_report(draft_path, *, log_file, cache_file, fetch_meta, sent_urls,
                         webhook, write_log, save_pending,
                         link_label: str = "原帖",
                         source_name: str | None = None,
                         expected_title_markers: tuple[str, ...] = (),
                         record_all_hrefs: bool = False,
                         date_str: str | None = None) -> int:
    """读取写好的单份稿件 → 新鲜度与原帖闸门 → 推飞书 → 归档去重 → 写日志。"""
    return bu_attr("deliver_report", deliver_report)(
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
