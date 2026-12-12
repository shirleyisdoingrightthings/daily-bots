#!/usr/bin/env python3
"""
run.py / dbot — Daily Bots 统一跨平台入口（Windows / macOS / Linux 全兼容）。

既支持原有定时调度接口（fetch / raw-fetch / render / send / health / reconcile / prune-logs），
也支持零飞书/零 Notion 的 `dbot` 终端快捷指令与 `doctor` 环境自检：
  dbot us [--fresh|--full]           美股核心数据、定性与主线、领涨/领跌 Top 3
  dbot us-news                      美股要闻（4–5 星精选）
  dbot cn [-pre|-close]             A 股开盘前瞻 / 收盘复盘（默认隐藏状态定档与观察标尺）
  dbot ai                           AI 产业日报
  dbot x                            X 热点 & AI Builder
  dbot gh                           GitHub 今日新星榜（--all 附熟面孔）
  dbot hn                           Hacker News 热榜 Top 8
  dbot gh-hn                        GitHub & HN 完整合刊
  dbot ai-daily | market | today    AI 三合一联播 / 市场联播 / 今日全览
  dbot demo [channel]               0 配置离线预览内置中文示例（默认 ai）
  dbot status                       5 个 Bot 今日运行与归档状态总览
  dbot doctor [--online]            分层检查抓取、写稿、飞书与 Notion 配置

原有定时调度用法：
  python3 run.py list
  python3 run.py prefetch <ai-daily|morning-catchup>
  python3 run.py render <bot>
  python3 run.py draft <bot> [extra args...]
  python3 run.py auto <bot|ai-daily|morning-catchup> [--async-notion] [--local-only] [--stdout]
  python3 run.py <bot> <fetch|raw-fetch|render|draft|send|archive-only|test-list> [--async-notion] [--local-only] [--stdout]
  python3 run.py health <bot> | chain-health
  python3 run.py reconcile [--dry-run] | prune-logs [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    try:
        if hasattr(_stream, "reconfigure") and getattr(_stream, "encoding", "").lower().replace("-", "") != "utf8":
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(os.getenv("DAILY_BOTS_HOME") or Path(__file__).resolve().parent).expanduser().resolve()
SHARED_DIR = REPO_ROOT / "shared"
if not SHARED_DIR.is_dir():
    print(
        f"ERROR: 未找到共享目录 {SHARED_DIR}；请使用 editable 安装 `python3 -m pip install -e .` 或设置 `DAILY_BOTS_HOME=/path/to/daily-bots`。",
        file=sys.stderr,
    )
    raise SystemExit(1)
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

from _bot_core.progress import HurdleProgress, merge_token_usage  # noqa: E402
from _bot_core.runtime import atomic_write_text, bot_date_from_timestamp, bot_now  # noqa: E402

warnings.filterwarnings("ignore", message=r"urllib3 v2 only supports OpenSSL")
from _bot_core.terminal import (  # noqa: E402
    ALL_SHORTCUT_COMMANDS,
    SINGLE_VIEW_SPECS,
    draft_with_backend,
    filter_report_sections,
    find_report_text,
    format_agent_cmd_label,
    format_quick_commands,
    format_status_table,
    load_sample_report,
    render_html_for_terminal,
    resolve_view,
    run_doctor,
    should_use_color,
    split_agent_cmd,
)
_DEFAULT_DRAFT_WITH_BACKEND = draft_with_backend
from bot_registry import (  # noqa: E402
    AI_CHAIN_ORDER,
    BOTS,
    load_jsonl_rows,
    notion_status_for_dates,
    resolve_bot,
)
from env_loader import (  # noqa: E402
    build_bot_env,
)

_TRANSIENT_RE = re.compile(
    r"time( |d )?out|timeout|connection|connect|network|网络|proxy|代理|temporar|"
    r"rate.?limit|429|502|503|RequestException|SSLError|Max retries|ConnectionError|"
    r"ReadTimeout|getaddrinfo|Remote end closed|unreachable|EOF occurred",
    re.IGNORECASE,
)


CHAINS: dict[str, list[tuple[str, list[str]]]] = {
    "ai-daily": [("ai-news", ["fetch"]), ("ai-builder", ["raw-fetch"]), ("github-hn", ["raw-fetch"])],
    "morning-catchup": [("us-stock", ["fetch"]), ("a-share", ["raw-fetch", "premarket"])],
}

_MARKER_RE = re.compile(r"===\s*[A-Z0-9_]+\s*===")
_SKIP_EMPTY_MARKERS = ("=== SKIP_NO_NEW_SESSION ===", "=== SKIP_NON_TRADING_DAY ===", "=== SKIP_EXPIRED ===")
_NO_CONTENT_MARKERS = ("=== NO_NEWS ===", "=== NO_TWEETS ===", "=== NO_DATA ===", "=== SKIP_NO_DATA ===", "=== SKIP_NO_QUOTES ===")
_FETCH_SUCCESS_MARKERS = ("=== FETCH_OK ===", "=== WEEKLY_OK ===", "=== FETCH_PREMARKET_OK ===", "=== FETCH_CLOSE_OK ===")


def _normalize_bot_extra_args(bot_key: str, mode: str, extra: list[str]) -> list[str]:
    """兼容便捷位置参数：如 `a-share fetch premarket` / `github-hn fetch weekly`。"""
    args = list(extra)
    if bot_key == "a-share":
        if args and args[0] in ("premarket", "close"):
            args = ["--session", args[0]] + args[1:]
        elif mode in ("fetch", "raw-fetch", "render") and "--session" not in args:
            args = ["--session", "close"] + args
    elif bot_key == "github-hn":
        if args and args[0] in ("daily", "weekly"):
            args = ["--since", args[0]] + args[1:]
    return args


def _resolve_python_exe(env: dict[str, str]) -> str:
    return env.get("BOT_PYTHON", "").strip() or sys.executable


def _env_for_bot(spec: dict, repo_root: Path) -> dict[str, str]:
    return build_bot_env(repo_root / spec["dir"], spec["bot_id"], repo_root=repo_root,
                         plist_fallbacks=tuple(spec.get("plist_fallbacks") or ()))


def _prepare_bot_invocation(
    bot_key: str,
    mode: str,
    extra_args: list[str] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    extra_env: dict[str, str] | None = None,
) -> tuple[str, Path, list[str], dict[str, str]] | None:
    canon_key, spec = resolve_bot(bot_key)
    bot_dir = repo_root / spec["dir"]
    script_path = bot_dir / spec["script"]
    if not script_path.is_file():
        print(f"ERROR: 找不到脚本 {script_path}", file=sys.stderr)
        return None

    env = _env_for_bot(spec, repo_root)
    env.setdefault("PYTHONUTF8", "1")
    for k, v in (extra_env or {}).items():
        env.setdefault(k, v)
    raw_extra = list(extra_args or [])
    async_notion = False
    local_only = False
    cleaned_extra: list[str] = []
    for tok in raw_extra:
        if tok == "--async-notion":
            async_notion = True
        elif tok == "--local-only":
            local_only = True
        elif tok == "--stdout":
            continue
        else:
            cleaned_extra.append(tok)
    if async_notion:
        env["BOT_ASYNC_NOTION"] = "1"
    if local_only:
        env["BOT_LOCAL_ONLY"] = "1"
    py_exe = _resolve_python_exe(env)
    forwarded = _normalize_bot_extra_args(canon_key, mode, cleaned_extra)
    cmd = [py_exe, str(script_path), "--mode", mode, *forwarded]
    return canon_key, bot_dir, cmd, env


def _draft_paths_for_run(canon_key: str, bot_dir: Path, extra_args: list[str]) -> list[Path]:
    if canon_key == "a-share":
        sess = "premarket" if "premarket" in extra_args else "close"
        cand = bot_dir / "logs" / f"report_cn_{sess}.txt"
        plain = bot_dir / "logs" / "report_cn.txt"
        return [cand] if cand.is_file() else ([plain] if plain.is_file() else [])
    if canon_key == "us-stock":
        return [
            p for p in (bot_dir / "logs" / "report_market.txt", bot_dir / "logs" / "report_news.txt")
            if p.is_file()
        ]
    draft = bot_dir / "logs" / "report_draft.txt"
    return [draft] if draft.is_file() else []


def run_bot_mode(
    bot_key: str,
    mode: str,
    extra_args: list[str] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    extra_env: dict[str, str] | None = None,
) -> int:
    if mode == "draft":
        return run_bot_draft(bot_key, extra_args, repo_root=repo_root)
    raw_extra = list(extra_args or [])
    print_stdout = "--stdout" in raw_extra
    prepared = _prepare_bot_invocation(bot_key, mode, raw_extra, repo_root=repo_root, extra_env=extra_env)
    if prepared is None:
        return 1
    canon_key, bot_dir, cmd, env = prepared
    proc = subprocess.run(cmd, cwd=str(bot_dir), env=env)
    if mode == "send" and proc.returncode == 0:
        log_file = bot_dir / "logs" / "run.log"
        if log_file.is_file():
            non_empty = [
                ln for ln in log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip()
            ]
            if non_empty:
                print(non_empty[-1])
        if print_stdout:
            draft_paths = _draft_paths_for_run(canon_key, bot_dir, raw_extra)
            if draft_paths:
                use_color = should_use_color(False)
                rendered_parts = [
                    render_html_for_terminal(p.read_text(encoding="utf-8"), color=use_color, hyperlinks=use_color)
                    for p in draft_paths
                ]
                print("\n\n---\n\n".join(rendered_parts))
    return proc.returncode


def _run_prefetch_stages(
    chain_name: str,
    *,
    repo_root: Path = REPO_ROOT,
) -> list[tuple[str, str, int, str, str]]:
    """并发启动指定流水线链路的所有抓取阶段，返回逐成员 (bot_key, mode, rc, out, err)。"""
    chain = CHAINS[chain_name]
    t_all = time.monotonic()
    timeout_seconds = 300
    deadline = t_all + timeout_seconds
    spawned: list[tuple[str, str, float, subprocess.Popen | None]] = []
    for bot_key, mode_args in chain:
        mode = mode_args[0]
        bot_extra = mode_args[1:]
        prepared = _prepare_bot_invocation(bot_key, mode, bot_extra, repo_root=repo_root)
        if prepared is None:
            spawned.append((bot_key, mode, time.monotonic(), None))
            continue
        canon_key, bot_dir, cmd, env = prepared
        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd,
            cwd=str(bot_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        spawned.append((canon_key, mode, t0, proc))

    ok_count = 0
    stage_results: list[tuple[str, str, int, str, str]] = []
    for bot_key, mode, t0, proc in spawned:
        if proc is None:
            print(f"[prefetch] {bot_key} ({mode}): rc=1 (0.0s) | 脚本缺失")
            stage_results.append((bot_key, mode, 1, "", "脚本缺失"))
            continue
        try:
            remaining = min(float(timeout_seconds), max(0.0, deadline - time.monotonic()))
            out, err = proc.communicate(timeout=remaining)
        except subprocess.TimeoutExpired:
            if proc.poll() is None:
                proc.kill()
            out, err = proc.communicate()
            err = f"{err or ''}\nprefetch timeout ({timeout_seconds}s)"

        elapsed = time.monotonic() - t0
        rc = int(proc.returncode or 0)
        if rc == 0:
            ok_count += 1
        out_text = out or ""
        err_text = err or ""
        markers = _MARKER_RE.findall(out_text)
        marker_str = " ".join(markers) if markers else "(无状态标记)"
        print(f"[prefetch] {bot_key} ({mode}): rc={rc} ({elapsed:.1f}s) | {marker_str}")
        if "=== SOURCE_ALERT ===" in out_text:
            in_alert = False
            for ln in out_text.splitlines():
                if "=== SOURCE_ALERT ===" in ln:
                    in_alert = True
                elif in_alert and ln.startswith("==="):
                    break
                if in_alert:
                    print(f"  {ln}")
        if rc != 0:
            detail = (err_text or out_text).strip().splitlines()[-3:]
            if detail:
                print(f"  [stderr] {' | '.join(detail)}", file=sys.stderr)
        stage_results.append((bot_key, mode, rc, out_text, err_text))

    print(f"[prefetch] 链路 {chain_name} 完成：{ok_count}/{len(spawned)} 成功（总耗时 {time.monotonic() - t_all:.1f}s）")
    return stage_results


def run_prefetch(
    chain_name: str,
    *,
    extra_args: list[str] | None = None,
    repo_root: Path = REPO_ROOT,
) -> int:
    """并发启动指定流水线链路的所有抓取阶段，汇总各成员状态与耗时。"""
    if chain_name not in CHAINS:
        valid = ", ".join(CHAINS.keys())
        print(f"ERROR: 未知链路 '{chain_name}'。可选值: {valid}", file=sys.stderr)
        return 2

    if extra_args:
        print("ERROR: prefetch 不接受单个 Bot 的参数，请用 run.py <bot> <mode> 传入", file=sys.stderr)
        return 2
    results = _run_prefetch_stages(chain_name, repo_root=repo_root)
    ok_count = sum(1 for _, _, rc, _, _ in results if rc == 0)
    return 0 if ok_count > 0 else 1


def _filter_today_lines(lines: list[str], today: str, session_filter: str = "") -> list[str]:
    today_lines = [ln for ln in lines if ln.startswith(today)]
    if session_filter == "close":
        return [
            ln for ln in today_lines
            if not re.search(r"(\(premarket\)|（premarket）|开盘前瞻)", ln)
            and re.search(r"(\(close\)|（close）|收盘复盘| (1[6-9]|2[0-3]):)", ln)
        ]
    if session_filter == "premarket":
        return [
            ln for ln in today_lines
            if not re.search(r"(\(close\)|（close）|收盘复盘)", ln)
            and re.search(r"(\(premarket\)|（premarket）|开盘前瞻| (0[0-9]|1[0-5]):)", ln)
        ]
    return today_lines


def _jsonl_matches_session(row: dict, session_filter: str) -> bool:
    if not session_filter:
        return True
    row_sess = str(row.get("session") or (row.get("metrics") or {}).get("session") or "")
    if row_sess:
        return row_sess == session_filter
    msg = str(row.get("msg") or "")
    return f"({session_filter})" in msg or f"（{session_filter}）" in msg


def _read_last_jsonl_today(jsonl_path: Path, today: str, session_filter: str = "") -> dict:
    last: dict = {}
    for obj in load_jsonl_rows(jsonl_path):
        if (not obj.get("reconciled") and not obj.get("archive_only")
                and str(obj.get("ts") or "").startswith(today)
                and _jsonl_matches_session(obj, session_filter)):
            last = obj
    return last


def _check_notion_failed_today(jsonl_path: Path, today: str, session_filter: str = "") -> str:
    states = notion_status_for_dates(load_jsonl_rows(jsonl_path), {today})
    for row in reversed(list(states.values())):
        if row.get("notion_ok") is False and _jsonl_matches_session(row, session_filter):
            return str(row.get("notion_err") or "unknown")[:120]
    return ""


def _drafts_fresh(
    bot_dir: Path,
    draft_rel_paths: list[str],
    today: str,
    session_filter: str = "",
    *,
    tz_name: str | None = None,
) -> bool:
    targets = list(draft_rel_paths)
    if session_filter and "logs/report_cn.txt" in targets:
        from _bot_core.delivery import extract_report_date, select_a_share_draft, validate_a_share_draft_session

        logs = bot_dir / "logs"
        try:
            draft = select_a_share_draft(logs, logs / "report_cn.txt", session_filter)
            text = draft.read_text(encoding="utf-8")
            if not validate_a_share_draft_session(text, session_filter)[0]:
                return False
            if extract_report_date(text) not in (None, today):
                return False
            meta = logs / f"fetch_meta_{session_filter}.json"
            if not meta.is_file():
                meta = logs / "fetch_meta.json"
            if meta.is_file() and draft.stat().st_mtime + 2 < meta.stat().st_mtime:
                return False
        except (OSError, UnicodeError):
            return False
        targets = [draft.relative_to(bot_dir)]
    if not targets:
        return False
    for rel in targets:
        p = bot_dir / rel
        if not p.is_file() or p.stat().st_size == 0:
            return False
        mtime_date = bot_date_from_timestamp(p.stat().st_mtime, tz_name)
        if mtime_date != today:
            return False
    return True


def _mark_changelog(changelog_path: Path, short_err: str, mark: str) -> None:
    if not changelog_path.is_file() or not short_err:
        return
    key = short_err[:40]
    lines = changelog_path.read_text(encoding="utf-8", errors="replace").splitlines()
    out, done = [], False
    for ln in lines:
        if not done and key in ln and re.match(r"^- \[[ /]\]", ln):
            ln = re.sub(r"^- \[[ /]\]", f"- [{mark}]", ln, count=1)
            done = True
        out.append(ln)
    changelog_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _update_ok_streak(path: Path, today: str, *, reset: bool = False, tz_name: str | None = None) -> int:
    from _bot_core.runtime import atomic_json_update

    def update(state):
        if reset:
            return {"day": today, "count": 0}
        if isinstance(state, int):
            # Older versions stored only an integer; its mtime dates the last check.
            day = bot_date_from_timestamp(path.stat().st_mtime, tz_name)
            state = {"day": day, "count": state}
        if not isinstance(state, dict) or not isinstance(state.get("count"), int):
            state = {"count": 0}
        if state.get("day") == today:
            return state
        return {"day": today, "count": state["count"] + 1}

    return atomic_json_update(path, update)["count"]


def run_health_check(
    bot_key: str,
    *,
    session_filter: str = "",
    now_dt: datetime | None = None,
    missing_wait_sec: int | None = None,
    missed_lookback: int | None = None,
    repo_root: Path = REPO_ROOT,
) -> int:
    """跨平台健康巡检 + Level 1 新鲜本地草稿瞬时故障重发兜底。"""
    canon_key, spec = resolve_bot(bot_key)
    bot_dir = repo_root / spec["dir"]
    log_file = bot_dir / "logs" / "run.log"
    jsonl_file = bot_dir / "logs" / "run.jsonl"
    changelog_file = bot_dir / "changelog.md"
    ok_streak_file = bot_dir / "logs" / ".ok_streak"

    env = _env_for_bot(spec, repo_root)
    tz_name = (env.get("BOT_TZ") or "").strip() or None
    now = now_dt or bot_now(tz_name)
    today = now.strftime("%Y-%m-%d")
    hour = now.hour

    if canon_key == "a-share" and not session_filter:
        session_filter = "premarket" if hour < 16 else "close"
    catchup_from = int(env.get("CATCHUP_FROM", str(17 if session_filter == "close" else spec["catchup_from"])))
    catchup_until = int(env.get("CATCHUP_UNTIL", "20"))
    lookback = int(env.get("MISSED_LOOKBACK", "7")) if missed_lookback is None else missed_lookback
    wait_sec = int(env.get("MISSING_WAIT_SEC", "60")) if missing_wait_sec is None else missing_wait_sec
    due = hour >= catchup_from
    if canon_key == "a-share" and session_filter == "premarket" and "CATCHUP_FROM" not in env:
        due = (hour, now.minute) >= (9, 25)

    from market_holidays import CN_HOLIDAYS, NYSE_HOLIDAYS

    session_day = (now - timedelta(days=1)).date()
    market_closed = (
        canon_key == "us-stock" and (session_day.weekday() >= 5 or session_day.isoformat() in NYSE_HOLIDAYS)
        or canon_key == "a-share" and (now.weekday() >= 5 or today in CN_HOLIDAYS)
    )
    all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines() if log_file.is_file() else []

    # 1. 缺跑扫描（跨平台 timedelta，不再依赖 macOS BSD `date -v-1d`）
    if lookback > 0:
        missed = []
        for i in range(1, lookback + 1):
            d_str = (now - timedelta(days=i)).strftime("%Y-%m-%d")
            if not any(ln.startswith(d_str) for ln in all_lines):
                missed.append(d_str)
        if missed:
            print(f"[health_check] 缺跑（仅本地记录，不推送）：最近 {lookback} 天无运行记录 — {', '.join(reversed(missed))}")

    def _get_status(lines_src: list[str]) -> str:
        t_lines = _filter_today_lines(lines_src, today, session_filter)
        if any("[OK]" in ln for ln in t_lines):
            return "OK"
        if any("[FAIL]" in ln for ln in t_lines):
            return "FAIL"
        pat = spec.get("no_news_pattern") or ""
        if pat and any("[WARN]" in ln and re.search(pat, ln) for ln in t_lines):
            return "NO_NEWS"
        return "MISSING"

    status = _get_status(all_lines)
    if status == "MISSING" and wait_sec > 0 and due and not market_closed:
        print(f"[health_check] 今天暂无运行记录，等待 {wait_sec}s 后重判...")
        time.sleep(wait_sec)
        all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines() if log_file.is_file() else []
        status = _get_status(all_lines)

    if status == "FAIL":
        t_lines = _filter_today_lines(all_lines, today, session_filter)
        err_line = [ln for ln in t_lines if "[FAIL]" in ln][-1]
        err_msg = err_line.split("[FAIL]", 1)[-1].strip()
        short_err = err_msg[:120]
        ts = err_line[:16]
        if not changelog_file.is_file():
            changelog_file.write_text(
                f"# Changelog — {spec['display']}\n\n> 格式：[ ] 待处理 · [/] 修复中 · [x] 待验证（连续3次OK后自动删除）\n\n",
                encoding="utf-8",
            )
        tail_cl = changelog_file.read_text(encoding="utf-8", errors="replace").splitlines()[-10:]
        if not any(short_err in ln for ln in tail_cl):
            with changelog_file.open("a", encoding="utf-8") as fh:
                fh.write(f"- [ ] `{ts}` {short_err}\n")
        _update_ok_streak(ok_streak_file, "", reset=True)
        print(f"[health_check] FAIL — {err_line}")

        # Level 1 非 AI 重发兜底：仅当日新鲜草稿 + 瞬时网络/限流故障才重跑 send
        if catchup_from <= hour < catchup_until and _TRANSIENT_RE.search(err_msg) and _drafts_fresh(bot_dir, spec["drafts"], today, session_filter, tz_name=tz_name):
            _mark_changelog(changelog_file, short_err, "/")
            print("[health_check] 判定为瞬时故障且本地草稿新鲜 → 等待 30s 后执行 Level 1 重发...")
            time.sleep(int(env.get("REPAIR_RETRY_DELAY", "30")))
            extra = ["--session", session_filter] if (canon_key == "a-share" and session_filter) else []
            run_bot_mode(canon_key, "send", extra, repo_root=repo_root)
            refreshed = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if _get_status(refreshed) == "OK":
                _mark_changelog(changelog_file, short_err, "x")
                print("[health_check] ✅ Level 1 重发自愈成功")
                return 0
            _mark_changelog(changelog_file, short_err, " ")
        print(f"[health_check] ❌ 需人工或 Agent 介入：{short_err}")
        return 1

    if status == "MISSING":
        if market_closed or not due:
            print(f"[health_check] SKIP: {today} 当前无到期场次")
            return 0
        print(f"[health_check] FAIL: 今天（{today}）应发稿件缺少运行记录")
        return 1

    if status == "NO_NEWS":
        print(f"[health_check] NO_NEWS: 今天（{today}）{spec['no_news_msg']}，属正常终态")
        return 0

    # status == "OK"：内容质量校验 + Notion 同步核查 + 连续零产监控 + OK streak
    last_j = _read_last_jsonl_today(jsonl_file, today, session_filter=session_filter)
    if spec.get("check_spx") and last_j and str(last_j.get("spx", "未知")) == "未知":
        print("[health_check] WARN: 标普点位缺失，请检查行情接口")
    for metric_key, min_val, msg_tpl in spec.get("min_metrics", []):
        val = last_j.get(metric_key)
        if isinstance(val, int) and val < min_val:
            print(f"[health_check] WARN: {msg_tpl.format(val=val)}")

    notion_err = _check_notion_failed_today(jsonl_file, today, session_filter=session_filter)
    if notion_err:
        print(f"[health_check] WARN: notion_ok=False ({notion_err}) — Notion 归档失败，请运行 python3 run.py reconcile 补同步")

    stale_key = spec.get("stale_key") or ""
    if stale_key and isinstance(last_j.get(stale_key), dict) and last_j[stale_key]:
        stale_str = ", ".join(f"{k}({v}天)" for k, v in sorted(last_j[stale_key].items()))
        print(f"[health_check] WARN: 素材源连续零产，建议移除或更换: {stale_str}")
    zero_key = spec.get("zero_key") or ""
    if zero_key and isinstance(last_j.get(zero_key), list) and last_j[zero_key]:
        print(f"[health_check] INFO: 今日零产源（未达 3 天阈值）: {','.join(last_j[zero_key])}")

    streak = _update_ok_streak(ok_streak_file, today, tz_name=tz_name)

    ok_lines = [ln for ln in _filter_today_lines(all_lines, today, session_filter) if "[OK]" in ln]
    print(f"[health_check] OK (streak={streak}) — {ok_lines[-1] if ok_lines else today}")

    if streak >= 3 and changelog_file.is_file():
        cl_lines = changelog_file.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = [ln for ln in cl_lines if not ln.startswith("- [x]")]
        removed = len(cl_lines) - len(kept)
        if removed > 0:
            changelog_file.write_text("\n".join(kept) + "\n", encoding="utf-8")
            _update_ok_streak(ok_streak_file, today, reset=True)
            print(f"[health_check] 已核销 {removed} 条已修复条目")

    return 0


def run_chain_health(*, repo_root: Path = REPO_ROOT) -> int:
    shared_env = build_bot_env(repo_root / "shared", "", repo_root=repo_root)
    tz_name = (shared_env.get("BOT_TZ") or "").strip() or None
    print(f"===== [{bot_now(tz_name).strftime('%Y-%m-%d %H:%M:%S')}] AI 三合一健康巡检启动 =====")
    overall_rc = 0
    for idx, bot_key in enumerate(AI_CHAIN_ORDER, start=1):
        print(f"\n--- [{idx}/3] {BOTS[bot_key]['display']} ---")
        rc = run_health_check(bot_key, repo_root=repo_root)
        if rc != 0:
            print(f"[chain-health] {bot_key} 返回非零退出码 {rc}（继续巡检下一棒）", file=sys.stderr)
            overall_rc = rc
    print(f"\n===== [{bot_now(tz_name).strftime('%Y-%m-%d %H:%M:%S')}] 巡检完成（overall_rc={overall_rc}） =====")
    return overall_rc


def run_prune_logs(
    *,
    keep_days: int | None = None,
    archive_keep_days: int | None = None,
    reference_date: str | None = None,
    dry_run: bool = False,
    repo_root: Path = REPO_ROOT,
) -> int:
    """按滚动保留天数清理全部 Bot 的过期 run.log / run.jsonl（默认 15 天）与 logs/archive/*.txt（默认 7 天）。"""
    from _bot_core.runtime import (
        prune_bot_logs,
        resolve_archive_retention_days,
        resolve_log_retention_days,
    )

    mode_tag = "[DRY-RUN] " if dry_run else ""
    totals = {"run_log": 0, "run_jsonl": 0, "archive": 0}
    policies = set()
    for key, spec in BOTS.items():
        logs_dir = repo_root / spec["dir"] / "logs"
        env = _env_for_bot(spec, repo_root)
        log_days = resolve_log_retention_days(env=env) if keep_days is None else max(1, int(keep_days))
        arch_days = resolve_archive_retention_days(env=env) if archive_keep_days is None else max(1, int(archive_keep_days))
        policies.add((log_days, arch_days))
        res = prune_bot_logs(
            logs_dir,
            keep_days=log_days,
            archive_keep_days=arch_days,
            reference_date=reference_date,
            dry_run=dry_run,
        )
        cutoff_shown = str(res["cutoff"])
        arch_cutoff_shown = str(res["archive_cutoff"])
        r_log = int(res["run_log_removed"])
        r_jsonl = int(res["run_jsonl_removed"])
        r_arch = int(res["archive_removed"])
        totals["run_log"] += r_log
        totals["run_jsonl"] += r_jsonl
        totals["archive"] += r_arch
        if r_log or r_jsonl or r_arch:
            print(
                f"{mode_tag}{key:12s} (log<{cutoff_shown}, archive<{arch_cutoff_shown}): "
                f"run.log -{r_log} 行 | run.jsonl -{r_jsonl} 条 | archive -{r_arch} 个"
            )
    summary = "按各 Bot 保留期"
    if len(policies) == 1:
        log_days, arch_days = next(iter(policies))
        summary = f"日志近 {log_days} 天，归档近 {arch_days} 天"
    print(
        f"{mode_tag}日志保留清理完成（{summary}）："
        f"共清理 run.log {totals['run_log']} 行 / run.jsonl {totals['run_jsonl']} 条 / archive {totals['archive']} 个。"
    )
    return 0


def _run_mode_captured(
    bot_key: str,
    mode: str,
    extra_args: list[str] | None = None,
    *,
    force_run: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[int, str, str]:
    prepared = _prepare_bot_invocation(bot_key, mode, extra_args, repo_root=repo_root)
    if prepared is None:
        return 1, "", "找不到对应脚本"
    _, bot_dir, cmd, env = prepared
    if force_run:
        env["FORCE_RUN"] = "1"
    proc = subprocess.run(
        cmd,
        cwd=str(bot_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return int(proc.returncode or 0), (proc.stdout or ""), (proc.stderr or "")


def _run_fetch_captured(
    bot_key: str,
    extra_args: list[str] | None = None,
    *,
    force_run: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[int, str, str]:
    return _run_mode_captured(bot_key, "fetch", extra_args, force_run=force_run, repo_root=repo_root)


def _resolve_a_share_session(bot_dir: Path, extra_args: list[str], *, fallback_meta: bool = True) -> str:
    for idx, tok in enumerate(extra_args):
        if tok in ("premarket", "close"):
            return tok
        if tok == "--session" and idx + 1 < len(extra_args) and extra_args[idx + 1] in ("premarket", "close"):
            return extra_args[idx + 1]
    if fallback_meta:
        meta_p = bot_dir / "logs" / "fetch_meta.json"
        if meta_p.is_file():
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                sess = str((meta.get("metrics") or {}).get("session") or "").strip()
                if sess in ("premarket", "close"):
                    return sess
            except Exception:
                pass
    return "close"


def _draft_jobs_for_bot(
    canon_key: str,
    bot_dir: Path,
    extra_args: list[str],
    ctx_text: str,
    *,
    fetch_stdout: str = "",
) -> list[tuple[str, Path, Path]]:
    logs_dir = bot_dir / "logs"
    if canon_key == "us-stock":
        return [
            ("us-stock:market", bot_dir / "prompt_market.md", logs_dir / "report_market.txt"),
            ("us-stock:news", bot_dir / "prompt_news.md", logs_dir / "report_news.txt"),
        ]
    if canon_key == "a-share":
        sess = _resolve_a_share_session(bot_dir, extra_args)
        return [(f"a-share:{sess}", bot_dir / f"prompt_{sess}.md", logs_dir / f"report_cn_{sess}.txt")]
    if canon_key == "github-hn":
        explicit_since = ""
        for idx, tok in enumerate(extra_args):
            if tok in ("daily", "weekly"):
                explicit_since = tok
            elif tok == "--since" and idx + 1 < len(extra_args) and extra_args[idx + 1] in ("daily", "weekly"):
                explicit_since = extra_args[idx + 1]
        if explicit_since:
            use_weekly = explicit_since == "weekly"
        else:
            use_weekly = "=== WEEKLY_OK ===" in fetch_stdout or "=== WEEKLY_OK ===" in ctx_text
            if not use_weekly:
                meta_p = logs_dir / "fetch_meta.json"
                if meta_p.is_file():
                    try:
                        meta = json.loads(meta_p.read_text(encoding="utf-8"))
                        use_weekly = str((meta.get("metrics") or {}).get("since") or "").strip() == "weekly"
                    except Exception:
                        pass
        prompt_name = "prompt_weekly.md" if use_weekly else "prompt.md"
        return [("github-hn", bot_dir / prompt_name, logs_dir / "report_draft.txt")]
    return [(canon_key, bot_dir / "prompt.md", logs_dir / "report_draft.txt")]


def run_bot_draft(
    bot_key: str,
    extra_args: list[str] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    fetch_stdout: str = "",
    composite: bool = False,
) -> int:
    """读取 logs/last_context.txt 与对应 prompt*.md，调用 BOT_AGENT_CMD 或 BOT_LLM_API_KEY 原子写入草稿。"""
    canon_key, spec = resolve_bot(bot_key)
    bot_dir = repo_root / spec["dir"]
    ctx_file = bot_dir / "logs" / "last_context.txt"
    if not ctx_file.is_file():
        print(f"[draft] {canon_key}: 未找到上下文文件 {ctx_file}，请先执行 fetch 或 render", file=sys.stderr)
        return 1
    ctx_text = ctx_file.read_text(encoding="utf-8", errors="replace").strip()
    if not ctx_text:
        print(f"[draft] {canon_key}: 上下文文件为空：{ctx_file}", file=sys.stderr)
        return 1
    if "=== CONTEXT_BEGIN ===" not in ctx_text and any(
        m in ctx_text
        for m in (*_SKIP_EMPTY_MARKERS, *_NO_CONTENT_MARKERS, "=== SKIP_ALREADY_RAN ===", "=== SKIP_PROXY ===", "=== FEED_ERROR ===")
    ):
        print(f"[draft] {canon_key}: last_context.txt 仅包含跳过/错误标记，无待写稿正文", file=sys.stderr)
        return 1

    raw_extra = list(extra_args or [])
    use_composite = composite or ("--composite" in raw_extra)
    cleaned_extra = [tok for tok in raw_extra if tok != "--composite"]

    jobs = _draft_jobs_for_bot(canon_key, bot_dir, cleaned_extra, ctx_text, fetch_stdout=fetch_stdout)
    for _label, prompt_path, _target in jobs:
        if not prompt_path.is_file():
            print(f"[draft] {canon_key}: 找不到写稿规范文件 {prompt_path}", file=sys.stderr)
            return 1

    env = _env_for_bot(spec, repo_root)
    backend_label = _describe_drafter_backend(env, composite=use_composite)

    for label, prompt_path, draft_target in jobs:
        prompt_text = prompt_path.read_text(encoding="utf-8")
        view_meta: dict[str, Any] = {}
        try:
            if draft_with_backend is _DEFAULT_DRAFT_WITH_BACKEND:
                drafted = draft_with_backend(
                    prompt_text, ctx_text, env, meta_out=view_meta, composite=use_composite,
                )
            else:
                drafted = draft_with_backend(prompt_text, ctx_text, env)
        except Exception as exc:
            print(f"[draft] {label}: 写稿失败 — {exc}", file=sys.stderr)
            return 1
        atomic_write_text(draft_target, drafted.strip() + "\n")
        elapsed = view_meta.get("elapsed_s")
        used_backend = str(view_meta.get("backend") or backend_label)
        timing = f", {elapsed}s" if elapsed is not None else ""
        print(f"[draft] {label} -> {draft_target.name} ({len(drafted)} 字{timing}, {used_backend})")
    return 0


def _has_uncertain_delivery(bot_dir: Path, today_iso: str, session: str = "") -> str:
    """检查当日是否存在待核实的 in_flight 飞书卡片；存在时返回阻塞说明，严禁覆写原稿。"""
    state_path = bot_dir / "logs" / "delivery_state.json"
    if not state_path.is_file():
        return ""
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return f"投递状态文件 {state_path.name} 已损坏，请核对群内记录后清理再恢复: {exc}"
    if not isinstance(state, dict) or state.get("date") != today_iso:
        return ""
    parts = state.get("parts")
    if not isinstance(parts, dict):
        return ""
    slots = [session] if session else list(parts.keys())
    for slot in slots:
        info = parts.get(slot)
        if isinstance(info, dict) and info.get("in_flight"):
            card_num = int(info.get("confirmed") or 0) + 1
            return (
                f"飞书卡片送达结果待核实（{slot} 第 {card_num} 张），"
                "请核对群内卡片并设置 FEISHU_UNCERTAIN_ACTION 后恢复，已暂停重写草稿与发送"
            )
    return ""


def _classify_stage_output(rc: int, out: str, err: str, *, expect_raw: bool = False) -> tuple[str, str]:
    if "=== SKIP_ALREADY_RAN ===" in out:
        return "skip", "今日已运行，跳过"
    if any(m in out for m in _SKIP_EMPTY_MARKERS):
        return "skip", "今日休市或非有效场次窗口，跳过"
    if any(m in out for m in _NO_CONTENT_MARKERS):
        return "skip", "今日暂无新素材，跳过"
    if "=== SKIP_PROXY ===" in out:
        return "fail", "代理不可用"
    if rc != 0 or "=== FEED_ERROR ===" in out:
        detail = (err or out).strip().splitlines()[-1] if (err or out).strip() else f"rc={rc}"
        return "fail", detail
    if expect_raw:
        if "=== RAW_FETCH_OK ===" not in out:
            return "fail", "缺少 === RAW_FETCH_OK === 标记"
        return "ok", ""
    if not any(m in out for m in _FETCH_SUCCESS_MARKERS):
        return "fail", "缺少抓取成功标记"
    return "ok", ""


def _run_auto_stage(
    canon_key: str,
    bot_extra: list[str],
    send_flags: list[str],
    *,
    repo_root: Path,
    now_dt: datetime | None = None,
    composite: bool = False,
    prefetched: tuple[str, int, str, str] | None = None,
) -> tuple[str, str]:
    spec = BOTS[canon_key]
    bot_dir = repo_root / spec["dir"]
    env = _env_for_bot(spec, repo_root)
    tz_name = (env.get("BOT_TZ") or "").strip() or None
    cur_now = now_dt or bot_now(tz_name)
    today_iso = cur_now.strftime("%Y-%m-%d")
    sess = _resolve_a_share_session(bot_dir, bot_extra, fallback_meta=False) if canon_key == "a-share" else ""
    effective_extra = (
        ["--session", sess, *[t for t in bot_extra if t not in ("premarket", "close")]]
        if (canon_key == "a-share" and "--session" not in bot_extra)
        else list(bot_extra)
    )
    label = f"{canon_key} ({sess})" if sess else canon_key

    uncertain = _has_uncertain_delivery(bot_dir, today_iso, session=sess)
    if uncertain:
        print(f"[auto] {label}: FAIL — {uncertain}", file=sys.stderr)
        return "FAIL", uncertain

    if prefetched is None:
        rc, out, err = _run_mode_captured(canon_key, "fetch", effective_extra, repo_root=repo_root)
        kind, msg = _classify_stage_output(rc, out, err, expect_raw=False)
        stage_out = out
    else:
        pf_mode, pf_rc, pf_out, pf_err = prefetched
        if pf_mode == "fetch":
            kind, msg = _classify_stage_output(pf_rc, pf_out, pf_err, expect_raw=False)
            stage_out = pf_out
        else:
            kind, msg = _classify_stage_output(pf_rc, pf_out, pf_err, expect_raw=True)
            if kind == "ok":
                r_rc, r_out, r_err = _run_mode_captured(canon_key, "render", effective_extra, repo_root=repo_root)
                kind, msg = _classify_stage_output(r_rc, r_out, r_err, expect_raw=False)
                stage_out = r_out
            else:
                stage_out = pf_out

    if kind == "skip":
        print(f"[auto] {label}: SKIP — {msg}")
        return "SKIP", msg
    if kind == "fail":
        print(f"[auto] {label}: FAIL — {msg}", file=sys.stderr)
        return "FAIL", msg

    draft_rc = run_bot_draft(
        canon_key,
        effective_extra,
        repo_root=repo_root,
        fetch_stdout=stage_out,
        composite=composite,
    )
    if draft_rc != 0:
        return "FAIL", "写稿失败"

    if canon_key == "a-share" and sess == "premarket" and (env.get("FORCE_RUN") or "").strip() != "1":
        send_now = now_dt or bot_now(tz_name)
        if (send_now.hour, send_now.minute) < (8, 30) or (send_now.hour, send_now.minute) >= (9, 25):
            cutoff_msg = "已过盘前发送窗口（08:30–09:24），保留草稿未发送"
            print(f"[auto] {label}: SKIP — {cutoff_msg}")
            return "SKIP", cutoff_msg

    send_rc = run_bot_mode(
        canon_key,
        "send",
        [*effective_extra, *send_flags],
        repo_root=repo_root,
        extra_env={"BOT_RUN_SOURCE": "auto"},
    )
    if send_rc != 0:
        err_msg = f"发送失败 (rc={send_rc})"
        print(f"[auto] {label}: FAIL — {err_msg}", file=sys.stderr)
        return "FAIL", err_msg

    print(f"[auto] {label}: OK")
    return "OK", ""


def run_auto(
    target: str,
    extra_args: list[str] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    now_dt: datetime | None = None,
) -> int:
    """无头全流程执行单 Bot（fetch → draft → send）或链路（prefetch → 逐棒 render → draft → send）。"""
    raw_extra = list(extra_args or [])
    send_flags: list[str] = []
    bot_extra: list[str] = []
    use_composite = False
    for tok in raw_extra:
        if tok in ("--async-notion", "--local-only", "--stdout"):
            send_flags.append(tok)
        elif tok == "--composite":
            use_composite = True
        else:
            bot_extra.append(tok)

    if target in CHAINS:
        if bot_extra:
            print(
                f"ERROR: `run.py auto {target}` 仅支持 --async-notion / --local-only / --stdout / --composite 参数",
                file=sys.stderr,
            )
            return 2
        pf_results = _run_prefetch_stages(target, repo_root=repo_root)
        pf_map = {bkey: (pmode, prc, pout, perr) for bkey, pmode, prc, pout, perr in pf_results}
        summary: list[tuple[str, str, str]] = []
        for bot_key, mode_args in CHAINS[target]:
            stage_extra = mode_args[1:]
            st, reason = _run_auto_stage(
                bot_key,
                stage_extra,
                send_flags,
                repo_root=repo_root,
                now_dt=now_dt,
                composite=use_composite,
                prefetched=pf_map.get(bot_key),
            )
            summary.append((bot_key, st, reason))
        parts = ", ".join(f"{b}={st}" for b, st, _ in summary)
        print(f"[auto] 链路 {target} 完成：{parts}")
        return 1 if any(st == "FAIL" for _, st, _ in summary) else 0

    canon_key, _ = resolve_bot(target)
    st, _ = _run_auto_stage(
        canon_key,
        bot_extra,
        send_flags,
        repo_root=repo_root,
        now_dt=now_dt,
        composite=use_composite,
    )
    return 0 if st in ("OK", "SKIP") else 1


def _is_market_holiday_for_fresh(bot_key: str, now_dt: datetime) -> str:
    """检查美股/A股在当前日期是否休市；休市时返回中文原因，交易日返回空串。"""
    from market_holidays import CN_HOLIDAYS, NYSE_HOLIDAYS

    if bot_key == "us-stock":
        session_day = (now_dt - timedelta(days=1)).date()
        if session_day.weekday() >= 5 or session_day.isoformat() in NYSE_HOLIDAYS:
            return f"美股休市（上一美东日 {session_day.isoformat()} 非交易日）"
    elif bot_key == "a-share":
        today_iso = now_dt.strftime("%Y-%m-%d")
        if now_dt.weekday() >= 5 or today_iso in CN_HOLIDAYS:
            return f"A 股休市（{today_iso} 非交易日）"
    return ""


def _draft_target_for_view(bot_dir: Path, view: str) -> Path:
    if view == "us":
        return bot_dir / "logs" / "report_market.txt"
    if view == "us-news":
        return bot_dir / "logs" / "report_news.txt"
    if view == "cn-pre":
        return bot_dir / "logs" / "report_cn_premarket.txt"
    if view == "cn-close":
        return bot_dir / "logs" / "report_cn_close.txt"
    return bot_dir / "logs" / "report_draft.txt"


def _normalize_view_flags(tokens: list[str]) -> list[str]:
    out: list[str] = []
    for tok in tokens:
        if tok == "-pre":
            out.append("--pre")
        elif tok == "-close":
            out.append("--close")
        else:
            out.append(tok)
    return out


def _describe_drafter_backend(env: dict[str, str], *, composite: bool = False) -> str:
    agent_cmd = ((env.get("BOT_AGENT_CMD_COMPOSITE") or "") if composite else "").strip() or (env.get("BOT_AGENT_CMD") or "").strip()
    if agent_cmd:
        try:
            toks = split_agent_cmd(agent_cmd)
        except ValueError:
            toks = []
        if toks:
            return format_agent_cmd_label(toks)
        return "CLI"
    if (env.get("BOT_LLM_API_KEY") or "").strip():
        model = ((env.get("BOT_LLM_MODEL_COMPOSITE") or "") if composite else "").strip() or (env.get("BOT_LLM_MODEL") or "").strip()
        return model or "LLM REST"
    return "LLM"


def run_terminal_view(
    cmd: str,
    raw_flags: list[str],
    *,
    repo_root: Path = REPO_ROOT,
    now_dt: datetime | None = None,
) -> int:
    """执行 dbot 终端视图命令（支持已有归档/最新草稿秒看与 --fresh 现场中文写稿）。"""
    normalized = _normalize_view_flags(raw_flags)
    p = argparse.ArgumentParser(prog=f"dbot {cmd}")
    p.add_argument("--pre", action="store_true", help="查看或生成 A 股开盘前瞻")
    p.add_argument("--close", action="store_true", help="查看或生成 A 股收盘复盘")
    p.add_argument("--fresh", action="store_true", help="强制重新抓取并生成今日最新中文稿件（休市日自动跳过）")
    p.add_argument("--full", action="store_true", help="显示完整版（含状态定档标尺、焦点个股与自选明细）")
    p.add_argument("--all", action="store_true", help="在 dbot gh 下额外包含持续霸榜熟面孔")
    p.add_argument("--date", default=None, help="查看指定日期归档 (YYYY-MM-DD)")
    p.add_argument("--plain", action="store_true", help="关闭 ANSI 配色与 OSC 8 链接，输出纯文本")
    p.add_argument("--json", action="store_true", dest="as_json", help="输出结构化 JSON")
    ns = p.parse_args(normalized)

    if ns.pre and ns.close:
        print("ERROR: --pre (-pre) 与 --close (-close) 不能同时指定", file=sys.stderr)
        return 2

    shared_env = build_bot_env(repo_root / "shared", "", repo_root=repo_root)
    tz_name = (shared_env.get("BOT_TZ") or "").strip() or None
    now = now_dt or bot_now(tz_name)
    session_pref = "premarket" if ns.pre else ("close" if ns.close else "")
    _, views = resolve_view(cmd, session=session_pref, now_dt=now)
    use_color = should_use_color(ns.plain)
    today_str = now.strftime("%Y-%m-%d")

    records: list[dict] = []
    rendered_blocks: list[str] = []
    errors = 0
    fetch_cache: dict[tuple[str, str], tuple[int, str, str]] = {}
    all_usages: list[dict[str, Any]] = []
    used_backends: list[str] = []
    multi_view = len(views) > 1
    progress: HurdleProgress | None = None

    def _ensure_progress() -> HurdleProgress:
        nonlocal progress
        if progress is not None:
            return progress
        if multi_view:
            stages = [(v, v) for v in views]
            title = f"dbot {cmd}"
        else:
            stages = [("fetch", "1.抓数"), ("draft", "2.写稿"), ("render", "3.排版")]
            title = SINGLE_VIEW_SPECS[views[0]]["label"]
        progress = HurdleProgress(
            title,
            stages,
            stream=sys.stderr,
            animate=False if ns.plain else None,
            color=use_color,
            enabled=not ns.as_json,
        )
        return progress

    def _cached_fetch(bkey: str, sess: str, extra: list[str], *, force: bool) -> tuple[int, str, str]:
        cache_key = (bkey, sess)
        if cache_key not in fetch_cache:
            fetch_cache[cache_key] = _run_fetch_captured(bkey, extra, force_run=force, repo_root=repo_root)
        return fetch_cache[cache_key]

    try:
        for view_idx, view in enumerate(views):
            spec = SINGLE_VIEW_SPECS[view]
            bot_key = spec["bot"]
            bot_dir = repo_root / BOTS[bot_key]["dir"]
            sess_key = spec.get("session", "")
            fetch_extra = ["--session", sess_key] if sess_key else []
            ctx_file = bot_dir / "logs" / "last_context.txt"

            raw_html: str | None = None
            info: dict[str, str] = {"bot": bot_key, "view": view, "date": ns.date or today_str, "note": ""}

            if not ns.fresh:
                raw_html, info = find_report_text(repo_root, view, date_str=ns.date, now_dt=now, tz_name=tz_name)

            env = _env_for_bot(BOTS[bot_key], repo_root)
            has_drafter = bool(
                ((env.get("BOT_AGENT_CMD_COMPOSITE") or "") if multi_view else "").strip()
                or (env.get("BOT_AGENT_CMD") or "").strip()
                or (env.get("BOT_LLM_API_KEY") or "").strip()
            )
            view_meta: dict[str, Any] = {}

            will_draft = bool(ns.fresh or (raw_html is None and ns.date is None and has_drafter))
            if will_draft:
                holiday_reason = _is_market_holiday_for_fresh(bot_key, now)
                if holiday_reason:
                    if progress is not None and multi_view:
                        progress.start_stage(view_idx, f"{spec['label']} 今日休市")
                        progress.complete_stage(view_idx, status="skipped", detail=f"{spec['label']} 今日休市")
                    print(
                        f"[{view}] {holiday_reason}，跳过更新（运行 `dbot {view}` 可查看最近一交易日归档）",
                        file=sys.stderr,
                    )
                    continue
                if not has_drafter:
                    print(
                        f"[{view}] 现场生成中文稿件需要配置 BOT_AGENT_CMD 或 BOT_LLM_API_KEY。",
                        file=sys.stderr,
                    )
                    errors += 1
                    continue
                prog = _ensure_progress()
                backend_label = _describe_drafter_backend(env, composite=multi_view)
                prog.start_stage(view_idx if multi_view else 0, f"正在抓取 {spec['label']} 一手素材...")
                rc, out, err = _cached_fetch(bot_key, sess_key, fetch_extra, force=True)
                if any(m in out for m in _SKIP_EMPTY_MARKERS):
                    prog.complete_stage(view_idx if multi_view else 0, status="skipped", detail=f"{spec['label']} 今日休市")
                    print(f"[{view}] 今日休市或无新交易日场次，跳过生成", file=sys.stderr)
                    continue
                if any(m in out for m in _NO_CONTENT_MARKERS):
                    prog.complete_stage(view_idx if multi_view else 0, status="skipped", detail=f"{spec['label']} 暂无新素材")
                    print(
                        f"[{view}] 今日暂无新增素材，跳过现场生成（可直接运行 `dbot {view}` 查看已归档稿件）",
                        file=sys.stderr,
                    )
                    continue
                if "=== SKIP_PROXY ===" in out:
                    prog.complete_stage(view_idx if multi_view else 0, status="failed", detail=f"{spec['label']} 代理不可用")
                    print(f"[{view}] 代理不可用，无法抓取", file=sys.stderr)
                    errors += 1
                    continue
                if (
                    rc != 0
                    or "=== FEED_ERROR ===" in out
                    or not ctx_file.is_file()
                    or (_MARKER_RE.search(out) and not any(m in out for m in _FETCH_SUCCESS_MARKERS))
                ):
                    prog.complete_stage(view_idx if multi_view else 0, status="failed", detail=f"{spec['label']} 抓取失败")
                    msg = (err or out).strip().splitlines()[-1] if (err or out) else f"rc={rc}"
                    print(f"[{view}] 抓取失败: {msg}", file=sys.stderr)
                    errors += 1
                    continue
                if multi_view:
                    prog.update_detail(f"正在调用 {backend_label} 写稿 ({spec['label']})...")
                else:
                    prog.complete_stage(0, status="done")
                    prog.start_stage(1, f"正在调用 {backend_label} 现场写稿...")
                ctx_text = ctx_file.read_text(encoding="utf-8", errors="replace")
                use_weekly = bool(spec.get("weekly_prompt")) and (
                    "=== WEEKLY_OK ===" in out or "=== WEEKLY_OK ===" in ctx_text
                )
                prompt_p = bot_dir / (spec["weekly_prompt"] if use_weekly else spec["prompt"])
                prompt_text = prompt_p.read_text(encoding="utf-8") if prompt_p.is_file() else ""
                try:
                    if draft_with_backend is _DEFAULT_DRAFT_WITH_BACKEND:
                        drafted = draft_with_backend(prompt_text, ctx_text, env, meta_out=view_meta, composite=multi_view)
                    else:
                        drafted = draft_with_backend(prompt_text, ctx_text, env)
                except Exception as exc:
                    prog.complete_stage(view_idx if multi_view else 1, status="failed", detail=f"{spec['label']} 写稿失败")
                    print(f"[{view}] {exc}", file=sys.stderr)
                    errors += 1
                    continue
                if view_meta.get("usage"):
                    all_usages.append(view_meta["usage"])
                used_backends.append(str(view_meta.get("backend") or backend_label))
                if not multi_view:
                    prog.complete_stage(1, status="done")
                    prog.start_stage(2, "正在排版并输出终端视图...")
                draft_target = _draft_target_for_view(bot_dir, view)
                atomic_write_text(draft_target, drafted + "\n")
                raw_html = drafted
                info = {"bot": bot_key, "view": view, "date": today_str, "source_file": str(draft_target), "note": "现场生成"}
            elif progress is not None and multi_view:
                progress.start_stage(view_idx, f"读取 {spec['label']} 归档...")

            if raw_html is None:
                if progress is not None and multi_view:
                    progress.complete_stage(view_idx, status="failed")
                hint = f"日期 {ns.date}" if ns.date else "今日"
                print(
                    f"[{view}] 未找到{hint}已生成稿件；可先运行 `dbot demo {view}` 零配置预览排版，"
                    f"或配置 BOT_AGENT_CMD / BOT_LLM_API_KEY 后运行 `dbot {view} --fresh`。",
                    file=sys.stderr,
                )
                errors += 1
                continue

            filtered = filter_report_sections(
                raw_html,
                view,
                full=ns.full,
                include_familiar=ns.all,
            )
            rendered = render_html_for_terminal(filtered, color=use_color, hyperlinks=use_color)
            rec: dict[str, Any] = {
                "view": view,
                "bot": bot_key,
                "date": info.get("date", today_str),
                "note": info.get("note", ""),
                "raw_html": filtered,
                "text": rendered,
            }
            if view_meta:
                if view_meta.get("elapsed_s") is not None:
                    rec["elapsed_s"] = view_meta["elapsed_s"]
                if view_meta.get("usage"):
                    rec["usage"] = view_meta["usage"]
            records.append(rec)
            note = info.get("note") or ""
            if note and note != "今日草稿":
                prefix = f"[{spec['label']} · {note}]\n"
                rendered_blocks.append(prefix + rendered)
            else:
                rendered_blocks.append(rendered)
            if progress is not None:
                progress.complete_stage(view_idx if multi_view else 2, status="done")
    finally:
        if progress is not None:
            merged_usage = merge_token_usage(all_usages)
            backend_summary = ""
            if used_backends:
                backend_summary = ", ".join(dict.fromkeys(used_backends))
            progress.finish(
                usage=merged_usage,
                backend=backend_summary,
                failed=(errors > 0 and not records),
            )

    if ns.as_json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
    elif rendered_blocks:
        divider = "\n\n" + ("─" * 48) + "\n\n"
        print(divider.join(rendered_blocks))

    return 1 if (errors > 0 and not records) else 0


def run_demo(
    raw_args: list[str],
    *,
    repo_root: Path = REPO_ROOT,
    now_dt: datetime | None = None,
) -> int:
    """0 配置预览仓库内置脱敏中文示例（展示 ANSI 配色、OSC 8 链接与板块过滤效果）。"""
    normalized = _normalize_view_flags(raw_args)
    p = argparse.ArgumentParser(prog="dbot demo")
    p.add_argument(
        "channel",
        nargs="?",
        default=None,
        help="示例频道（默认 ai；可选 us/us-news/cn/cn-pre/cn-close/ai/x/gh/hn/gh-hn/ai-daily/market/today）",
    )
    p.add_argument("--pre", action="store_true", help="预览 A 股开盘前瞻示例")
    p.add_argument("--close", action="store_true", help="预览 A 股收盘复盘示例")
    p.add_argument("--full", action="store_true", help="显示完整版（含状态定档标尺、焦点个股与自选明细）")
    p.add_argument("--all", action="store_true", help="在 gh 视图下额外包含持续霸榜熟面孔")
    p.add_argument("--plain", action="store_true", help="关闭 ANSI 配色与 OSC 8 链接，输出纯文本")
    p.add_argument("--json", action="store_true", dest="as_json", help="输出结构化 JSON")
    ns = p.parse_args(normalized)

    if ns.pre and ns.close:
        print("ERROR: --pre (-pre) 与 --close (-close) 不能同时指定", file=sys.stderr)
        return 2

    target_channel = ns.channel or ("cn" if (ns.pre or ns.close) else "ai")
    session_pref = "premarket" if ns.pre else ("close" if ns.close else "")
    try:
        _, views = resolve_view(target_channel, session=session_pref, now_dt=now_dt)
    except ValueError:
        print(
            f"ERROR: 未知示例频道 '{target_channel}'。可选: ai, x, gh, hn, gh-hn, us, us-news, cn, cn-pre, cn-close, ai-daily, market, today",
            file=sys.stderr,
        )
        return 2

    use_color = should_use_color(ns.plain)
    records: list[dict[str, Any]] = []
    rendered_blocks: list[str] = []
    for view in views:
        spec = SINGLE_VIEW_SPECS[view]
        raw_html, info = load_sample_report(repo_root, view, now_dt=now_dt)
        if not raw_html:
            print(f"[demo:{view}] 缺少内置示例文件（{info.get('note', '未找到')}）", file=sys.stderr)
            return 1
        filtered = filter_report_sections(
            raw_html,
            view,
            full=ns.full,
            include_familiar=ns.all,
        )
        rendered = render_html_for_terminal(filtered, color=use_color, hyperlinks=use_color)
        records.append({
            "view": view,
            "bot": spec["bot"],
            "date": info.get("date", "sample"),
            "note": info.get("note", "内置示例"),
            "demo": True,
            "raw_html": filtered,
            "text": rendered,
        })
        rendered_blocks.append(f"[{spec['label']} · 内置示例（0 配置预览）]\n{rendered}")

    if ns.as_json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
    else:
        divider = "\n\n" + ("─" * 48) + "\n\n"
        print(divider.join(rendered_blocks))
        print(
            "\n提示：以上为内置脱敏示例。切换频道可试 `dbot demo us --full`、`dbot demo cn-close`、`dbot demo gh-hn`、`dbot demo today`。",
            file=sys.stderr,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        use_color = should_use_color("--plain" in args)
        print("run.py / dbot — Daily Bots 统一跨平台入口（Windows / macOS / Linux 全兼容）\n")
        print(format_quick_commands(color=use_color))
        print(
            "\n定时调度与无头执行用法:\n"
            "  python3 run.py list\n"
            "  python3 run.py prefetch <ai-daily|morning-catchup>\n"
            "  python3 run.py render <bot>\n"
            "  python3 run.py draft <bot> [extra args...]\n"
            "  python3 run.py auto <bot|ai-daily|morning-catchup> [--async-notion] [--local-only] [--stdout]\n"
            "  python3 run.py <bot> <fetch|raw-fetch|render|draft|send|archive-only|test-list> [--async-notion] [--local-only] [--stdout]\n"
            "  python3 run.py health <bot> | chain-health\n"
            "  python3 run.py reconcile [--dry-run] | prune-logs [--dry-run]"
        )
        return 0

    cmd = args[0]
    cmd_low = cmd.lower()
    if cmd_low == "demo":
        return run_demo(args[1:], repo_root=REPO_ROOT)
    is_shortcut = len(args) == 1 or args[1].startswith("-")
    if is_shortcut and cmd_low in ALL_SHORTCUT_COMMANDS:
        if cmd_low == "status":
            p = argparse.ArgumentParser(prog="dbot status")
            p.add_argument("--plain", action="store_true", help="关闭 ANSI 配色")
            ns = p.parse_args(args[1:])
            print(format_status_table(REPO_ROOT, color=should_use_color(ns.plain)))
            return 0
        if cmd_low == "doctor":
            p = argparse.ArgumentParser(prog="dbot doctor")
            p.add_argument("--online", action="store_true", help="额外执行在线代理、Notion Schema 与 X List 连通性检测")
            p.add_argument("--plain", action="store_true", help="关闭 ANSI 配色")
            ns = p.parse_args(args[1:])
            return run_doctor(REPO_ROOT, online=ns.online, color=should_use_color(ns.plain))
        return run_terminal_view(cmd_low, args[1:], repo_root=REPO_ROOT)

    if cmd == "list":
        print("Daily Bots — 5 Active Modules:")
        for key, spec in BOTS.items():
            print(f"  {key:12s} | {spec['dir']:18s} | {spec['schedule']}")
        return 0

    if cmd == "chain-health":
        return run_chain_health()

    if cmd == "prune-logs":
        p = argparse.ArgumentParser(prog="run.py prune-logs")
        p.add_argument("--days", type=int, default=None, help="保留最近 N 天 run.log/run.jsonl（默认 15 天或 BOT_LOG_RETENTION_DAYS）")
        p.add_argument("--archive-days", type=int, default=None, help="保留最近 N 天 logs/archive/*.txt（默认 7 天或 BOT_ARCHIVE_RETENTION_DAYS）")
        p.add_argument("--dry-run", action="store_true", help="仅预览待清理数量，不修改文件")
        ns = p.parse_args(args[1:])
        return run_prune_logs(keep_days=ns.days, archive_keep_days=ns.archive_days, dry_run=ns.dry_run)

    if cmd == "reconcile":
        script = SHARED_DIR / "notion_reconcile.py"
        env = build_bot_env(SHARED_DIR, "", repo_root=REPO_ROOT)
        env.setdefault("PYTHONUTF8", "1")
        return subprocess.run([_resolve_python_exe(env), str(script), *args[1:]], cwd=str(REPO_ROOT), env=env).returncode

    if cmd == "health":
        p = argparse.ArgumentParser(prog="run.py health")
        p.add_argument("bot", help="Bot key or folder name (e.g. ai-news, us-stock, a-share)")
        p.add_argument("--session", default="", choices=["", "premarket", "close"])
        ns = p.parse_args(args[1:])
        return run_health_check(ns.bot, session_filter=ns.session)

    if cmd == "prefetch":
        if len(args) < 2:
            print(f"Usage: python3 run.py prefetch <{'|'.join(CHAINS.keys())}>", file=sys.stderr)
            return 2
        return run_prefetch(args[1], extra_args=args[2:])

    if cmd == "render":
        if len(args) < 2:
            print("Usage: python3 run.py render <bot> [extra args...]", file=sys.stderr)
            return 2
        bot_key, _ = resolve_bot(args[1])
        return run_bot_mode(bot_key, "render", args[2:])

    if cmd == "draft":
        if len(args) < 2:
            print("Usage: python3 run.py draft <bot> [extra args...]", file=sys.stderr)
            return 2
        return run_bot_draft(args[1], args[2:])

    if cmd == "auto":
        if len(args) < 2:
            print(
                f"Usage: python3 run.py auto <bot|{'|'.join(CHAINS.keys())}> [--async-notion] [--local-only] [--stdout]",
                file=sys.stderr,
            )
            return 2
        return run_auto(args[1], args[2:])

    # Default: `python3 run.py <bot> <fetch|raw-fetch|render|draft|send|archive-only|test-list> [extra...]`
    if len(args) < 2 or args[1] not in ("fetch", "raw-fetch", "render", "draft", "send", "archive-only", "test-list"):
        print(
            "Usage:\n"
            "  dbot <us|us-news|cn|cn-pre|cn-close|ai|x|gh|hn|gh-hn|ai-daily|market|today> [--fresh|--full|--all|--date YYYY-MM-DD|--plain|--json]\n"
            "  dbot demo [channel] [--full|--all|--plain|--json] | dbot cn <-pre|-close> | dbot status | dbot doctor [--online]\n"
            "  python3 run.py <bot> <fetch|raw-fetch|render|draft|send|archive-only|test-list> [--async-notion] [--local-only] [--stdout]\n"
            f"  python3 run.py prefetch <{'|'.join(CHAINS.keys())}>\n"
            "  python3 run.py render <bot> [extra args...]\n"
            "  python3 run.py draft <bot> [extra args...]\n"
            f"  python3 run.py auto <bot|{'|'.join(CHAINS.keys())}> [--async-notion] [--local-only] [--stdout]\n"
            "  python3 run.py health <bot> [--session premarket|close]\n"
            "  python3 run.py chain-health\n"
            "  python3 run.py reconcile [--dry-run] [--force]\n"
            "  python3 run.py prune-logs [--days 15] [--archive-days 7] [--dry-run]\n"
            "  python3 run.py list",
            file=sys.stderr,
        )
        return 2
    bot_key, _ = resolve_bot(cmd)
    return run_bot_mode(bot_key, args[1], args[2:])


if __name__ == "__main__":
    raise SystemExit(main())
