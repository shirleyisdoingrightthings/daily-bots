#!/usr/bin/env python3
"""
run.py — Daily Bots 统一跨平台入口（Windows / macOS / Linux 全兼容）。

取代零散的 *.sh 包装脚本，统一负责：
1. 按优先级加载凭据（Shell 环境变量 > Bot 局部 .env > 可选 macOS LaunchAgent plist > shared/.env > 根目录 .env）
2. 执行各 Bot 的 fetch / send / archive-only / test-list
3. 跨平台健康检查与 Level 1 瞬时故障重发兜底（health / chain-health）
4. Notion 漏归档补同步（reconcile）

常用示例：
  python3 run.py list
  python3 run.py ai-news fetch
  python3 run.py ai-news send
  python3 run.py ai-builder fetch
  python3 run.py github-hn fetch --since daily
  python3 run.py us-stock fetch
  python3 run.py a-share fetch --session premarket
  python3 run.py health ai-news
  python3 run.py chain-health
  python3 run.py reconcile --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        if hasattr(_stream, "reconfigure") and getattr(_stream, "encoding", "").lower().replace("-", "") != "utf8":
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent
SHARED_DIR = REPO_ROOT / "shared"

# 5 个现役 Bot 注册表（canonical key -> 配置与别名）
BOTS: dict[str, dict] = {
    "ai-news": {
        "aliases": ("ai-daily-news-bot", "AI Daily News Bot", "news"),
        "dir": "AI Daily News Bot",
        "bot_id": "ai-daily-news-bot",
        "display": "AI Daily News Bot",
        "schedule": "Daily 09:00 (AI 3-in-1 Stage 1/3)",
        "script": "daily_report.py",
        "drafts": ["logs/report_draft.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"无有效新闻",
        "no_news_msg": "今天无有效新闻，未出稿（非故障）",
        "stale_key": "rss_stale_sources",
        "zero_key": "rss_zero_sources",
        "min_metrics": [("rss_kept", 3, "本次日报仅保留 {val} 条新闻，请检查 RSS 源")],
    },
    "ai-builder": {
        "aliases": ("ai-builder-bot", "builder", "x-builder"),
        "dir": "ai-builder-bot",
        "bot_id": "ai-builder-bot",
        "display": "X Hotspots & AI Builder Bot",
        "schedule": "Daily 09:00 (AI 3-in-1 Stage 2/3)",
        "script": "builder_report.py",
        "drafts": ["logs/report_draft.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"没有可用的新推文",
        "no_news_msg": "今天 X List 窗口内没有可用新推文，未出稿（非故障）",
        "stale_key": "",
        "zero_key": "",
        "min_metrics": [("tweets", 5, "本次仅 {val} 条推文，请检查 X List 与 twitterapi.io Key 状态")],
    },
    "github-hn": {
        "aliases": ("github-hn-bot", "gh-hn", "github"),
        "dir": "github-hn-bot",
        "bot_id": "github-hn-bot",
        "display": "GitHub Trending & HN Bot",
        "schedule": "Daily 09:00 (AI 3-in-1 Stage 3/3)",
        "script": "github_hn_report.py",
        "drafts": ["logs/report_draft.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"均未抓到有效条目",
        "no_news_msg": "今天未抓到有效条目，未出稿",
        "stale_key": "",
        "zero_key": "",
        "min_metrics": [
            ("gh_count", 3, "本次 GitHub Trending 仅抓到 {val} 个项目，请检查页面结构"),
            ("hn_count", 3, "本次 Hacker News 仅抓到 {val} 条热帖，请检查 Algolia/Firebase API"),
        ],
    },
    "us-stock": {
        "aliases": ("us-stock-bot", "us stock bot", "us"),
        "dir": "us stock bot",
        "bot_id": "us-stock-bot",
        "display": "US Stock & Crypto Bot",
        "schedule": "Tue-Sat 09:05 (Market Chain Stage 1/2)",
        "script": "stock_report.py",
        "drafts": ["logs/report_market.txt", "logs/report_news.txt"],
        "catchup_from": 10,
        "no_news_pattern": r"无有效新闻|休市|无新场次|SKIP_NO_NEW_SESSION",
        "no_news_msg": "今日美股休市或无有效新场次，未出稿（非故障）",
        "stale_key": "rss_stale_sources",
        "zero_key": "rss_zero_sources",
        "min_metrics": [("rss_kept", 3, "本次仅保留 {val} 条新闻，请检查 RSS 源")],
        "check_spx": True,
    },
    "a-share": {
        "aliases": ("a-share-bot", "cn"),
        "dir": "a-share-bot",
        "bot_id": "a-share-bot",
        "plist_fallbacks": ("cn-hk-stock-bot",),  # 兼容既有本地凭据 plist 命名
        "display": "China A-Share Bot",
        "schedule": "Mon-Fri 09:05 Premarket (Stage 2/2) & 16:15 Close",
        "script": "a_share_report.py",
        "drafts": ["logs/report_cn.txt"],
        "catchup_from": 9,
        "no_news_pattern": r"周末非交易日|今日休市|未到.*开盘前瞻窗口|已过.*开盘前瞻窗口|未到.*收盘|法定节假日",
        "no_news_msg": "今日非交易日或非本场次窗口，正常跳过",
        "stale_key": "",
        "zero_key": "",
        "min_metrics": [],
    },
}

AI_CHAIN_ORDER = ("ai-news", "ai-builder", "github-hn")

_TRANSIENT_RE = re.compile(
    r"time( |d )?out|timeout|connection|connect|network|网络|proxy|代理|temporar|"
    r"rate.?limit|429|502|503|RequestException|SSLError|Max retries|ConnectionError|"
    r"ReadTimeout|getaddrinfo|Remote end closed|unreachable|EOF occurred",
    re.IGNORECASE,
)


def resolve_bot(name: str) -> tuple[str, dict]:
    low = (name or "").strip().lower()
    for key, spec in BOTS.items():
        if low == key.lower() or low in {a.lower() for a in spec["aliases"]}:
            return key, spec
    valid = ", ".join(BOTS.keys())
    raise SystemExit(f"ERROR: 未知 Bot '{name}'。可选值: {valid}")


def parse_dotenv(path: Path) -> dict[str, str]:
    """解析标准 .env 文件（支持 export 前缀、单双引号与 CRLF）。"""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
            v = v[1:-1]
        out[k] = v
    return out


def load_plist_env(plist_path: Path) -> dict[str, str]:
    """用 Python 标准库 plistlib 读取 macOS LaunchAgent EnvironmentVariables（零外部依赖）。"""
    if not plist_path.is_file():
        return {}
    try:
        with plist_path.open("rb") as fh:
            data = plistlib.load(fh)
        env_map = data.get("EnvironmentVariables") or {}
        return {str(k): str(v) for k, v in env_map.items() if isinstance(k, str) and v is not None}
    except Exception:
        return {}


def build_bot_env(
    bot_dir: Path,
    bot_id: str,
    *,
    base_env: dict[str, str] | None = None,
    repo_root: Path = REPO_ROOT,
    plist_fallbacks: tuple[str, ...] = (),
) -> dict[str, str]:
    """按固定优先级构造子进程环境变量（已有环境变量永远优先，不覆盖）：
    1. 当前进程已有环境变量（如 FORCE_RUN=1）
    2. Bot 局部 <bot_dir>/.env
    3. 可选 macOS LaunchAgent plist（BOT_PLIST 或 BOT_PLIST_PREFIX）
    4. shared/.env 与仓库根目录 .env
    """
    env = dict(os.environ if base_env is None else base_env)

    def _merge(pairs: dict[str, str]) -> None:
        for k, v in pairs.items():
            if k not in env:
                env[k] = v

    # 1. Bot 局部 .env
    _merge(parse_dotenv(bot_dir / ".env"))

    # 2. 可选 macOS LaunchAgent plist（优先主 bot_id，缺失时回退兼容旧命名）
    shared_env = parse_dotenv(repo_root / "shared" / ".env")
    root_env = parse_dotenv(repo_root / ".env")
    plist_paths: list[Path] = []
    explicit_plist = env.get("BOT_PLIST", "").strip()
    if explicit_plist:
        plist_paths.append(Path(explicit_plist).expanduser())
    else:
        prefix = (
            env.get("BOT_PLIST_PREFIX")
            or shared_env.get("BOT_PLIST_PREFIX")
            or root_env.get("BOT_PLIST_PREFIX")
            or ""
        ).strip()
        if prefix and bot_id:
            la_dir = Path.home() / "Library" / "LaunchAgents"
            for bid in (bot_id, *plist_fallbacks):
                cand = la_dir / f"{prefix}.{bid}.plist"
                if cand.is_file():
                    plist_paths.append(cand)
                    break
    for pp in plist_paths:
        _merge(load_plist_env(pp))

    # 3. 共享与根目录 .env 兜底
    _merge(shared_env)
    _merge(root_env)
    return env


def _normalize_bot_extra_args(bot_key: str, mode: str, extra: list[str]) -> list[str]:
    """兼容便捷位置参数：如 `a-share fetch premarket` / `github-hn fetch weekly`。"""
    args = list(extra)
    if bot_key == "a-share":
        if args and args[0] in ("premarket", "close"):
            args = ["--session", args[0]] + args[1:]
        elif mode == "fetch" and "--session" not in args:
            args = ["--session", "close"] + args
    elif bot_key == "github-hn":
        if args and args[0] in ("daily", "weekly"):
            args = ["--since", args[0]] + args[1:]
    return args


def _resolve_python_exe(env: dict[str, str]) -> str:
    return env.get("BOT_PYTHON", "").strip() or sys.executable


def run_bot_mode(bot_key: str, mode: str, extra_args: list[str] | None = None, *, repo_root: Path = REPO_ROOT) -> int:
    _, spec = resolve_bot(bot_key)
    bot_dir = repo_root / spec["dir"]
    script_path = bot_dir / spec["script"]
    if not script_path.is_file():
        print(f"ERROR: 找不到脚本 {script_path}", file=sys.stderr)
        return 1

    env = build_bot_env(
        bot_dir,
        spec["bot_id"],
        repo_root=repo_root,
        plist_fallbacks=tuple(spec.get("plist_fallbacks") or ()),
    )
    env.setdefault("PYTHONUTF8", "1")
    py_exe = _resolve_python_exe(env)
    forwarded = _normalize_bot_extra_args(bot_key, mode, extra_args or [])
    cmd = [py_exe, str(script_path), "--mode", mode, *forwarded]
    proc = subprocess.run(cmd, cwd=str(bot_dir), env=env)
    return proc.returncode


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
    if not jsonl_path.is_file():
        return {}
    last: dict = {}
    for raw in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if today not in raw:
            continue
        try:
            obj = json.loads(raw)
            if (
                isinstance(obj, dict)
                and str(obj.get("ts") or "").startswith(today)
                and _jsonl_matches_session(obj, session_filter)
            ):
                last = obj
        except Exception:
            continue
    return last


def _check_notion_failed_today(jsonl_path: Path, today: str, session_filter: str = "") -> str:
    if not jsonl_path.is_file():
        return ""
    failed_by_sess: dict[str, str] = {}
    for raw in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if today not in raw:
            continue
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if (
            not isinstance(d, dict)
            or not str(d.get("ts") or "").startswith(today)
            or not _jsonl_matches_session(d, session_filter)
        ):
            continue
        if d.get("status") == "OK" and "notion_ok" in d:
            sess = str(d.get("session") or (d.get("metrics") or {}).get("session") or "")
            if d.get("notion_ok") is False:
                failed_by_sess[sess] = str(d.get("notion_err") or "unknown")[:120]
            elif d.get("notion_ok") is True:
                failed_by_sess.pop(sess, None)
    return list(failed_by_sess.values())[-1] if failed_by_sess else ""


def _drafts_fresh(bot_dir: Path, draft_rel_paths: list[str], today: str, session_filter: str = "") -> bool:
    targets = list(draft_rel_paths)
    if session_filter and "logs/report_cn.txt" in targets:
        sess_path = f"logs/report_cn_{session_filter}.txt"
        sess_file = bot_dir / sess_path
        plain_file = bot_dir / "logs/report_cn.txt"
        if sess_file.is_file() and plain_file.is_file():
            targets = [sess_path if sess_file.stat().st_mtime >= plain_file.stat().st_mtime else "logs/report_cn.txt"]
        elif sess_file.is_file():
            targets = [sess_path]
    if not targets:
        return False
    for rel in targets:
        p = bot_dir / rel
        if not p.is_file() or p.stat().st_size == 0:
            return False
        mtime_date = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d")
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

    now = now_dt or datetime.now()
    today = now.strftime("%Y-%m-%d")
    hour = now.hour

    if canon_key == "a-share" and not session_filter:
        session_filter = "premarket" if hour < 16 else "close"
    catchup_from = int(os.getenv("CATCHUP_FROM", str(16 if session_filter == "close" else spec["catchup_from"])))
    catchup_until = int(os.getenv("CATCHUP_UNTIL", "20"))
    lookback = int(os.getenv("MISSED_LOOKBACK", "7")) if missed_lookback is None else missed_lookback
    wait_sec = int(os.getenv("MISSING_WAIT_SEC", "60")) if missing_wait_sec is None else missing_wait_sec

    if not log_file.is_file():
        print(f"[health_check] FAIL: {spec['display']} — run.log 不存在，脚本可能从未运行")
        return 1

    all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()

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
    if status == "MISSING" and wait_sec > 0:
        print(f"[health_check] 今天暂无运行记录，等待 {wait_sec}s 后重判...")
        time.sleep(wait_sec)
        all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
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
        ok_streak_file.parent.mkdir(parents=True, exist_ok=True)
        ok_streak_file.write_text("0\n", encoding="utf-8")
        print(f"[health_check] FAIL — {err_line}")

        # Level 1 非 AI 重发兜底：仅当日新鲜草稿 + 瞬时网络/限流故障才重跑 send
        _mark_changelog(changelog_file, short_err, "/")
        if _drafts_fresh(bot_dir, spec["drafts"], today, session_filter) and _TRANSIENT_RE.search(err_msg):
            print("[health_check] 判定为瞬时故障且本地草稿新鲜 → 等待 30s 后执行 Level 1 重发...")
            time.sleep(int(os.getenv("REPAIR_RETRY_DELAY", "30")))
            extra = ["--session", session_filter] if (canon_key == "a-share" and session_filter) else []
            run_bot_mode(canon_key, "send", extra, repo_root=repo_root)
            refreshed = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if _get_status(refreshed) == "OK":
                _mark_changelog(changelog_file, short_err, "x")
                print("[health_check] ✅ Level 1 重发自愈成功")
                return 0
        print(f"[health_check] ❌ 需人工或 Agent 介入：{short_err}")
        return 1

    if status == "MISSING":
        if hour < catchup_from or hour >= catchup_until:
            print(f"[health_check] 今天（{today}）无运行记录，当前 {hour} 点不在检查窗口 {catchup_from}-{catchup_until} 点内，跳过告警")
            return 0
        print(f"[health_check] WARN: 今天（{today}）无运行记录，等待定时调度补跑")
        return 0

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

    streak = 0
    if ok_streak_file.is_file():
        try:
            streak = int(ok_streak_file.read_text(encoding="utf-8").strip())
        except ValueError:
            streak = 0
    streak += 1
    ok_streak_file.parent.mkdir(parents=True, exist_ok=True)
    ok_streak_file.write_text(f"{streak}\n", encoding="utf-8")

    ok_lines = [ln for ln in _filter_today_lines(all_lines, today, session_filter) if "[OK]" in ln]
    print(f"[health_check] OK (streak={streak}) — {ok_lines[-1] if ok_lines else today}")

    if streak >= 3 and changelog_file.is_file():
        cl_lines = changelog_file.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = [ln for ln in cl_lines if not ln.startswith("- [x]")]
        removed = len(cl_lines) - len(kept)
        if removed > 0:
            changelog_file.write_text("\n".join(kept) + "\n", encoding="utf-8")
            ok_streak_file.write_text("0\n", encoding="utf-8")
            print(f"[health_check] 已核销 {removed} 条已修复条目")

    return 0


def run_chain_health(*, repo_root: Path = REPO_ROOT) -> int:
    print(f"===== [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] AI 三合一健康巡检启动 =====")
    overall_rc = 0
    for idx, bot_key in enumerate(AI_CHAIN_ORDER, start=1):
        print(f"\n--- [{idx}/3] {BOTS[bot_key]['display']} ---")
        rc = run_health_check(bot_key, repo_root=repo_root)
        if rc != 0:
            print(f"[chain-health] {bot_key} 返回非零退出码 {rc}（继续巡检下一棒）", file=sys.stderr)
            overall_rc = rc
    print(f"\n===== [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 巡检完成（overall_rc={overall_rc}） =====")
    return overall_rc


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0

    cmd = args[0]
    if cmd == "list":
        print("Daily Bots — 5 Active Modules:")
        for key, spec in BOTS.items():
            print(f"  {key:12s} | {spec['dir']:18s} | {spec['schedule']}")
        return 0

    if cmd == "chain-health":
        return run_chain_health()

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

    # Default: `python3 run.py <bot> <fetch|send|archive-only|test-list> [extra...]`
    if len(args) < 2 or args[1] not in ("fetch", "send", "archive-only", "test-list"):
        print(
            "Usage:\n"
            "  python3 run.py <bot> <fetch|send|archive-only|test-list> [extra args...]\n"
            "  python3 run.py health <bot> [--session premarket|close]\n"
            "  python3 run.py chain-health\n"
            "  python3 run.py reconcile [--dry-run] [--force]\n"
            "  python3 run.py list",
            file=sys.stderr,
        )
        return 2
    bot_key, _ = resolve_bot(cmd)
    return run_bot_mode(bot_key, args[1], args[2:])


if __name__ == "__main__":
    raise SystemExit(main())
