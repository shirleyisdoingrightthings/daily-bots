"""Terminal CLI renderer, section filters, on-demand drafting backends, status table, and doctor checks."""

from __future__ import annotations

import html
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from bot_registry import BOTS, load_jsonl_rows, notion_status_for_dates
from env_loader import build_bot_env, read_env_value
from market_holidays import CN_HOLIDAYS, NYSE_HOLIDAYS, holiday_coverage_warnings
from report_prefixes import strip_heading_instructions
from _notion import NOTION_VERSION
from _bot_core.exa import EXA_ALLOWED_EFFORTS, _EXA_DEFAULT_EFFORT
from _bot_core.network import proxy_ok
from _bot_core.progress import as_int, estimate_tokens
from _bot_core.runtime import bot_date_from_timestamp, bot_now, redact_secrets, resolve_bot_tz_info

SINGLE_VIEW_SPECS: dict[str, dict[str, str]] = {
    "us": {
        "bot": "us-stock",
        "part": "market",
        "prompt": "prompt_market.md",
        "label": "美股收盘 & 加密行情",
    },
    "us-news": {
        "bot": "us-stock",
        "part": "news",
        "prompt": "prompt_news.md",
        "label": "美股要闻",
    },
    "cn-pre": {
        "bot": "a-share",
        "session": "premarket",
        "prompt": "prompt_premarket.md",
        "label": "A 股开盘前瞻",
    },
    "cn-close": {
        "bot": "a-share",
        "session": "close",
        "prompt": "prompt_close.md",
        "label": "A 股收盘复盘",
    },
    "ai": {
        "bot": "ai-news",
        "prompt": "prompt.md",
        "label": "AI 产业日报",
    },
    "x": {
        "bot": "ai-builder",
        "prompt": "prompt.md",
        "label": "X 热点 & AI Builder",
    },
    "gh": {
        "bot": "github-hn",
        "section": "github",
        "prompt": "prompt.md",
        "weekly_prompt": "prompt_weekly.md",
        "label": "GitHub 今日新星榜",
    },
    "hn": {
        "bot": "github-hn",
        "section": "hn",
        "prompt": "prompt.md",
        "weekly_prompt": "prompt_weekly.md",
        "label": "Hacker News 热榜",
    },
    "gh-hn": {
        "bot": "github-hn",
        "section": "all",
        "prompt": "prompt.md",
        "weekly_prompt": "prompt_weekly.md",
        "label": "GitHub & HN 早报",
    },
}

VIEW_ALIASES: dict[str, str] = {
    "fin": "us-news",
    "builder": "x",
    "ai-news": "ai",
    "ai-builder": "x",
    "us-stock": "us",
    "a-share": "cn",
}

COMPOSITE_VIEWS: dict[str, tuple[str, ...]] = {
    "ai-daily": ("ai", "x", "gh-hn"),
    "market": ("us", "us-news", "cn"),
    "today": ("ai", "x", "gh-hn", "us", "us-news", "cn"),
}

ALL_SHORTCUT_COMMANDS = (
    set(SINGLE_VIEW_SPECS.keys())
    | set(VIEW_ALIASES.keys())
    | set(COMPOSITE_VIEWS.keys())
    | {"cn", "status", "doctor", "demo"}
)

SAMPLE_FILES: dict[str, str] = {
    "ai": "ai.txt",
    "x": "x.txt",
    "gh": "gh-hn.txt",
    "hn": "gh-hn.txt",
    "gh-hn": "gh-hn.txt",
    "us": "us.txt",
    "us-news": "us.txt",
    "cn-pre": "cn-pre.txt",
    "cn-close": "cn-close.txt",
}

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_CYAN = "\x1b[36m"
_YELLOW = "\x1b[33m"
_GREEN = "\x1b[32m"
_RED = "\x1b[31m"
_BOLD_CYAN = "\x1b[1;36m"
_BOLD_YELLOW = "\x1b[1;33m"

QUICK_COMMAND_ROWS: tuple[tuple[str, str], ...] = (
    ("dbot us", "美股收盘 & 加密行情（核心数据 + 主线 + 领涨/领跌 Top 3）"),
    ("dbot us-news", "美股要闻（30秒速览 + 4–5 星精选）"),
    ("dbot cn", "A 股开盘前瞻 / 收盘复盘（加 -pre / -close 指定）"),
    ("dbot ai", "AI 产业日报（模型 / 算力 / 投融资 / 机器人）"),
    ("dbot x", "X 热点 & AI Builder（需 TWITTERAPI_IO_KEY + X_LIST_ID）"),
    ("dbot gh / hn / gh-hn", "GitHub 新星（--all 含熟面孔）/ HN Top 8 / 完整合刊"),
    ("dbot ai-daily", "AI 三合一联播（ai + x + gh-hn，支持复合模型）"),
    ("dbot market / today", "市场联播（us + us-news + cn）/ 今日全部 5 栏目总览"),
    ("dbot demo [频道]", "0 配置离线示例预览（默认 ai；支持 us/cn/x/gh-hn/today）"),
    ("dbot status / doctor", "今日运行与归档总览 / 环境自检（--online 测连通性）"),
)


def _display_repo_path(root: Path) -> str:
    """将用户主目录前缀折叠为 ~，避免终端截图暴露本地用户名。"""
    try:
        rel = root.resolve().relative_to(Path.home().resolve())
        return "~" if str(rel) == "." else f"~/{rel.as_posix()}"
    except Exception:
        return str(root)


def format_quick_commands(*, color: bool = False) -> str:
    """生成可直接运行的 dbot 快捷指令与工作流速查表。"""
    title = "快捷指令与对应工作流（无需翻 README，可直接运行）:"
    lines = [f"{_BOLD_YELLOW}{title}{_RESET}" if color else title]
    for cmd, desc in QUICK_COMMAND_ROWS:
        padded = f"{cmd:<22}"
        cmd_disp = f"{_CYAN}{padded}{_RESET}" if color else padded
        lines.append(f"  {cmd_disp}  {desc}")
    lines.append("  常用参数: --fresh（现抓现写最新中文稿）· --full（含状态标尺/明细）· --date YYYY-MM-DD · --plain · --json")
    lines.append("  卸载 CLI: python3 -m pip uninstall daily-bots（不安装也可直接 python3 run.py <指令>）")
    return "\n".join(lines)

_A_TAG_RE = re.compile(r'<a\s+[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a\s*>', re.I | re.S)
_B_TAG_RE = re.compile(r'<\s*(b|strong)\s*>(.*?)</\s*\1\s*>', re.I | re.S)
_ANY_TAG_RE = re.compile(r"<[^>]+>")
_STANDALONE_BOLD_RE = re.compile(r"^\s*<\s*(?:b|strong)\s*>(.+?)</\s*(?:b|strong)\s*>\s*$", re.I)
_TITLE_SPLIT_RE = re.compile(r"(?m)^\s*---\s*$")
_NEWS_HEADING_RE = re.compile(r"(?m)^\s*<b>\s*📋\s*美股要闻")
_TOP_HEADING_PREFIXES = ("🔭", "🎯", "🚦", "🔥", "❄️", "⚡", "🍰", "🚀", "🔁", "📰", "📋", "📊", "🌅", "🇨🇳", "🐙")

_REQUIRED_NOTION_SCHEMA: dict[str, str] = {
    "标题": "title",
    "日期": "date",
    "周次": "select",
    "信源": "select",
    "类型": "select",
    "30秒速览": "rich_text",
}


def should_use_color(plain: bool = False) -> bool:
    if plain or os.getenv("NO_COLOR", "").strip():
        return False
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


def resolve_view(name: str, *, session: str = "", now_dt: datetime | None = None) -> tuple[str, list[str]]:
    """把快捷指令解析为规范名与有序单栏目视图列表。"""
    low = (name or "").strip().lower()
    canon = VIEW_ALIASES.get(low, low)

    if canon in COMPOSITE_VIEWS:
        expanded: list[str] = []
        for item in COMPOSITE_VIEWS[canon]:
            if item == "cn":
                _, sub = resolve_view("cn", session=session, now_dt=now_dt)
                expanded.extend(sub)
            else:
                expanded.append(item)
        return canon, expanded

    if canon == "cn":
        if session == "premarket":
            return "cn-pre", ["cn-pre"]
        if session == "close":
            return "cn-close", ["cn-close"]
        now = now_dt or bot_now()
        chosen = "cn-pre" if (now.hour, now.minute) < (16, 15) else "cn-close"
        return chosen, [chosen]

    if canon in SINGLE_VIEW_SPECS:
        return canon, [canon]

    raise ValueError(f"未知终端视图 '{name}'")


def _is_top_section_heading(line: str) -> str:
    """若该行是独立顶层加粗小标题（非 1./2. 编号子标题），返回清洗后的标题纯文本，否则返回空串。"""
    m = _STANDALONE_BOLD_RE.match(line or "")
    if not m:
        return ""
    inner = html.unescape(_ANY_TAG_RE.sub("", m.group(1))).strip()
    if not inner or re.match(r"^\d+\.", inner):
        return ""
    if any(inner.startswith(p) for p in _TOP_HEADING_PREFIXES):
        return inner
    return ""


def _split_us_combined(text: str) -> tuple[str, str]:
    """将美股合刊文本拆分为 (行情部分, 要闻部分)。"""
    raw = (text or "").strip()
    m_sep = _TITLE_SPLIT_RE.search(raw)
    if m_sep:
        return raw[:m_sep.start()].strip(), raw[m_sep.end():].strip()
    m_news = _NEWS_HEADING_RE.search(raw)
    if m_news:
        return raw[:m_news.start()].strip(), raw[m_news.start():].strip()
    return raw, ""


def filter_report_sections(
    text: str,
    view: str,
    *,
    full: bool = False,
    include_familiar: bool = False,
) -> str:
    """按终端视图对成稿执行板块级精简（默认保留原稿全文，除非视图有明确裁剪规则）。"""
    raw = (text or "").strip()
    if not raw:
        return ""

    if view == "us":
        market_part, _ = _split_us_combined(raw)
        if full:
            return market_part
        return _filter_by_sections(
            market_part,
            keep_header=True,
            predicate=lambda h: ("盘面核心定性" in h or h.startswith("🔭") or "领涨" in h or h.startswith("🔥")),
        )

    if view == "us-news":
        market_part, news_part = _split_us_combined(raw)
        if news_part:
            return news_part
        if "美股要闻" in market_part:
            return market_part
        return ""

    if view in ("cn-pre", "cn-close"):
        if full:
            return raw
        return _filter_by_sections(
            raw,
            keep_header=True,
            predicate=lambda h: not (
                h.startswith(("🎯", "🚦")) or "交易台风控" in h or "T+1 执行框架" in h or "状态定档" in h
            ),
        )

    if view == "gh":
        if full:
            return _filter_by_sections(
                raw,
                keep_title_only=True,
                predicate=lambda h: (h.startswith("🚀") or h.startswith("🔁") or "GitHub" in h or "熟面孔" in h or "持续霸榜" in h),
            )
        return _filter_by_sections(
            raw,
            keep_title_only=True,
            predicate=lambda h: (
                h.startswith("🚀")
                or "GitHub" in h
                or (include_familiar and (h.startswith("🔁") or "熟面孔" in h or "持续霸榜" in h))
            ),
        )

    if view == "hn":
        return _filter_by_sections(
            raw,
            keep_title_only=True,
            predicate=lambda h: (h.startswith("📰") or "Hacker News" in h),
        )

    return raw


def _filter_by_sections(
    text: str,
    *,
    predicate,
    keep_header: bool = False,
    keep_title_only: bool = False,
) -> str:
    lines = (text or "").splitlines()
    header_lines: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    cur_heading: str | None = None
    cur_lines: list[str] = []
    seen_first_section = False

    for idx, ln in enumerate(lines):
        heading = _is_top_section_heading(ln)
        if idx > 0 and heading and not (heading.startswith(("📊", "🌅", "🇨🇳", "🐙", "📋")) and not seen_first_section):
            if cur_heading is not None:
                sections.append((cur_heading, cur_lines))
            seen_first_section = True
            cur_heading = heading
            cur_lines = [ln]
            continue

        if not seen_first_section:
            header_lines.append(ln)
        else:
            cur_lines.append(ln)

    if cur_heading is not None:
        sections.append((cur_heading, cur_lines))

    out_chunks: list[str] = []
    if keep_title_only:
        first_non_empty = next((ln for ln in header_lines if ln.strip()), "")
        if first_non_empty:
            out_chunks.append(first_non_empty.strip())
    elif keep_header:
        hdr = "\n".join(header_lines).strip()
        if hdr:
            out_chunks.append(hdr)

    for heading, sec_lines in sections:
        if predicate(heading):
            block = "\n".join(sec_lines).strip()
            if block:
                out_chunks.append(block)

    result = "\n\n".join(out_chunks).strip()
    return re.sub(r"\n{3,}", "\n\n", result)


def render_html_for_terminal(text: str, *, color: bool = True, hyperlinks: bool = True) -> str:
    """将受控 HTML 稿件渲染为带 ANSI 样式与 OSC 8 可点击链接的终端文本（或 --plain 纯文本）。"""
    if not text:
        return ""

    def _replace_anchor(m: re.Match) -> str:
        href = re.sub(r"[\x00-\x1f\x7f]+", "", html.unescape((m.group(1) or "").strip()))
        inner_raw = m.group(2) or ""
        had_bold = bool(_B_TAG_RE.search(inner_raw))
        label = html.unescape(_ANY_TAG_RE.sub("", inner_raw)).strip() or href
        if hyperlinks:
            styled = f"{_BOLD_CYAN}{label}{_RESET}" if (color and had_bold) else (f"{_CYAN}{label}{_RESET}" if color else label)
            return f"\x1b]8;;{href}\x1b\\{styled}\x1b]8;;\x1b\\"
        if href in label:
            return label
        return f"{label} ({href})"

    out = _A_TAG_RE.sub(_replace_anchor, text)

    lines_out: list[str] = []
    for ln in out.splitlines():
        m_sec = _STANDALONE_BOLD_RE.match(ln)
        if m_sec and _is_top_section_heading(ln):
            inner = strip_heading_instructions(html.unescape(_ANY_TAG_RE.sub("", m_sec.group(1))).strip())
            lines_out.append(f"{_BOLD_YELLOW}{inner}{_RESET}" if color else inner)
            continue

        def _replace_bold(bm: re.Match) -> str:
            b_inner = bm.group(2) or ""
            return f"{_BOLD}{b_inner}{_RESET}" if color else b_inner

        cleaned = _B_TAG_RE.sub(_replace_bold, ln)
        cleaned = _ANY_TAG_RE.sub("", cleaned)
        lines_out.append(html.unescape(cleaned))

    joined = "\n".join(lines_out).strip()
    return re.sub(r"\n{3,}", "\n\n", joined)


def _latest_matching_archive(archive_dir: Path, suffix: str = ".txt") -> tuple[str, Path] | None:
    if not archive_dir.is_dir():
        return None
    cands: list[tuple[str, Path]] = []
    for p in archive_dir.glob(f"*{suffix}"):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", p.name)
        if m:
            cands.append((m.group(1), p))
    if not cands:
        return None
    cands.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    return cands[0]


def _read_fresh_draft_with_mtime(
    path: Path,
    today_str: str,
    *,
    tz_name: str | None = None,
) -> tuple[str, float] | None:
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        st = path.stat()
        mdate = bot_date_from_timestamp(st.st_mtime, tz_name)
        if mdate != today_str:
            return None
        txt = path.read_text(encoding="utf-8").strip()
        return (txt, st.st_mtime) if txt else None
    except OSError:
        return None


def find_report_text(
    repo_root: Path,
    view: str,
    *,
    date_str: str | None = None,
    now_dt: datetime | None = None,
    tz_name: str | None = None,
) -> tuple[str | None, dict[str, str]]:
    """查找指定视图与日期的已成稿内容；未指定日期时同日内按修改时间 mtime 取最新稿，否则回退最近归档。"""
    resolved_now = now_dt or bot_now(tz_name)
    resolved_view, _ = resolve_view(view, now_dt=resolved_now)
    spec = SINGLE_VIEW_SPECS[resolved_view]
    bot_key = spec["bot"]
    bot_dir = Path(repo_root) / BOTS[bot_key]["dir"]
    logs_dir = bot_dir / "logs"
    archive_dir = logs_dir / "archive"
    today_str = resolved_now.strftime("%Y-%m-%d")
    target_date = (date_str or today_str).strip()

    if resolved_view in ("us", "us-news"):
        archive_suffix = ".txt"
        draft_candidates = ("report_market.txt" if resolved_view == "us" else "report_news.txt",)
        draft_validator = None
    elif resolved_view in ("cn-pre", "cn-close"):
        sess = spec["session"]
        archive_suffix = f"_{sess}.txt"
        draft_candidates = (f"report_cn_{sess}.txt", "report_cn.txt")
        expected_kw = "开盘前瞻" if sess == "premarket" else "收盘复盘"
        draft_validator = lambda txt: expected_kw in txt[:200]
    else:
        archive_suffix = ".txt"
        draft_candidates = ("report_draft.txt",)
        draft_validator = None

    exact = archive_dir / f"{target_date}{archive_suffix}"
    if date_str is not None:
        if exact.is_file():
            return exact.read_text(encoding="utf-8"), {
                "bot": bot_key,
                "view": resolved_view,
                "date": target_date,
                "source_file": str(exact),
                "note": "" if target_date == today_str else f"指定日期归档 ({target_date})",
            }
        return None, {"bot": bot_key, "view": resolved_view, "date": target_date, "source_file": "", "note": "未找到"}

    best_draft: tuple[str, float, Path] | None = None
    for cand_name in draft_candidates:
        cand_path = logs_dir / cand_name
        res = _read_fresh_draft_with_mtime(cand_path, today_str, tz_name=tz_name)
        if res and (draft_validator is None or draft_validator(res[0])):
            if best_draft is None or res[1] > best_draft[1]:
                best_draft = (res[0], res[1], cand_path)

    archive_cand: tuple[str, Path, float, str] | None = None
    if exact.is_file():
        try:
            archive_cand = (today_str, exact, exact.stat().st_mtime, "")
        except OSError:
            archive_cand = None
    else:
        latest = _latest_matching_archive(archive_dir, archive_suffix)
        if latest:
            ldate, lpath = latest
            try:
                lmtime = lpath.stat().st_mtime
                archive_cand = (ldate, lpath, lmtime, "" if ldate == today_str else f"最近归档 ({ldate})")
            except OSError:
                archive_cand = None

    if best_draft is not None:
        draft_txt, draft_mtime, draft_path = best_draft
        if archive_cand is not None:
            adate, apath, amtime, anote = archive_cand
            archive_written_today = (adate == today_str) or (
                bot_date_from_timestamp(amtime, tz_name) == today_str
            )
            if archive_written_today and amtime >= draft_mtime:
                return apath.read_text(encoding="utf-8"), {
                    "bot": bot_key,
                    "view": resolved_view,
                    "date": adate,
                    "source_file": str(apath),
                    "note": anote,
                }
        return draft_txt, {
            "bot": bot_key,
            "view": resolved_view,
            "date": today_str,
            "source_file": str(draft_path),
            "note": "今日草稿",
        }

    if archive_cand is not None:
        adate, apath, _amtime, anote = archive_cand
        return apath.read_text(encoding="utf-8"), {
            "bot": bot_key,
            "view": resolved_view,
            "date": adate,
            "source_file": str(apath),
            "note": anote,
        }

    return None, {"bot": bot_key, "view": resolved_view, "date": target_date, "source_file": "", "note": "未找到"}


def load_sample_report(
    repo_root: Path,
    view: str,
    *,
    now_dt: datetime | None = None,
) -> tuple[str | None, dict[str, str]]:
    """读取仓库内置的脱敏中文示例归档（供 `dbot demo` 零配置体验终端排版）。"""
    resolved_view, _ = resolve_view(view, now_dt=now_dt)
    spec = SINGLE_VIEW_SPECS[resolved_view]
    bot_key = spec["bot"]
    fname = SAMPLE_FILES.get(resolved_view, "")
    if not fname:
        return None, {"bot": bot_key, "view": resolved_view, "date": "", "source_file": "", "note": "未找到示例"}
    sample_path = Path(repo_root) / "shared" / "samples" / fname
    if not sample_path.is_file():
        return None, {"bot": bot_key, "view": resolved_view, "date": "", "source_file": "", "note": "示例文件缺失"}
    text = sample_path.read_text(encoding="utf-8").strip()
    m_date = re.search(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", text[:200])
    sample_date = m_date.group(1) if m_date else "sample"
    return text, {
        "bot": bot_key,
        "view": resolved_view,
        "date": sample_date,
        "source_file": str(sample_path),
        "note": "内置示例",
    }


def _strip_outer_code_fence(text: str) -> str:
    s = (text or "").strip()
    m = re.match(r"^```[a-zA-Z0-9_-]*\n(.*)\n```$", s, re.DOTALL)
    return m.group(1).strip() if m else s


def _resolve_draft_timeout(env: dict[str, str], explicit: int | None) -> int:
    if explicit is not None:
        return max(1, int(explicit))
    raw = (env.get("BOT_DRAFT_TIMEOUT") or "").strip()
    if raw:
        try:
            return max(30, min(900, int(raw)))
        except ValueError:
            pass
    return 300


def _try_parse_json_envelope(raw_stdout: str) -> dict[str, Any] | None:
    s = (raw_stdout or "").strip()
    if not s:
        return None
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    for line in reversed(s.splitlines()):
        cand = line.strip()
        if cand.startswith("{") and cand.endswith("}"):
            try:
                obj = json.loads(cand)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return None


def _parse_agent_cli_output(
    raw_stdout: str,
    *,
    combined_input: str,
) -> tuple[str, dict[str, Any]]:
    """Parse structured JSON envelopes (agy / claude / gemini) or fall back to plain text."""
    obj = _try_parse_json_envelope(raw_stdout)
    if obj is not None:
        # 1. Antigravity CLI (`agy --output-format json`)
        if ("usage" in obj or "status" in obj) and ("response" in obj or "error" in obj):
            if str(obj.get("status") or "").upper() == "ERROR" or obj.get("error"):
                detail = str(obj.get("error") or obj.get("status") or "ERROR")
                raise RuntimeError(f"BOT_AGENT_CMD 执行失败: {redact_secrets(detail)}")
            text = _strip_outer_code_fence(str(obj.get("response") or ""))
            u = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            inp = as_int(u.get("input_tokens"))
            out = as_int(u.get("output_tokens"))
            think = as_int(u.get("thinking_tokens"))
            cache = as_int(u.get("cache_read_tokens"))
            total = as_int(u.get("total_tokens")) or (inp + out + think)
            if total > 0 or inp > 0 or out > 0:
                return text, {
                    "input_tokens": inp,
                    "output_tokens": out,
                    "thinking_tokens": think,
                    "cache_read_tokens": cache,
                    "total_tokens": total,
                    "estimated": False,
                }
            return text, {
                "input_tokens": estimate_tokens(combined_input),
                "output_tokens": estimate_tokens(text),
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "total_tokens": estimate_tokens(combined_input) + estimate_tokens(text),
                "estimated": True,
            }

        # 2. Claude Code CLI (`claude -p --output-format json`)
        if "result" in obj and ("usage" in obj or "is_error" in obj):
            if obj.get("is_error"):
                detail = str(obj.get("result") or obj.get("error") or "ERROR")
                raise RuntimeError(f"BOT_AGENT_CMD 执行失败: {redact_secrets(detail)}")
            text = _strip_outer_code_fence(str(obj.get("result") or ""))
            u = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            inp = as_int(u.get("input_tokens"))
            out = as_int(u.get("output_tokens"))
            cache = as_int(u.get("cache_read_input_tokens") or u.get("cache_read_tokens"))
            total = as_int(u.get("total_tokens")) or (inp + out)
            usage: dict[str, Any] = {
                "input_tokens": inp,
                "output_tokens": out,
                "thinking_tokens": 0,
                "cache_read_tokens": cache,
                "total_tokens": total,
                "estimated": not bool(total > 0 or inp > 0 or out > 0),
            }
            if usage["estimated"]:
                e_in = estimate_tokens(combined_input)
                e_out = estimate_tokens(text)
                usage.update({"input_tokens": e_in, "output_tokens": e_out, "total_tokens": e_in + e_out})
            if obj.get("total_cost_usd") is not None:
                try:
                    usage["cost_usd"] = round(float(obj["total_cost_usd"]), 6)
                except (TypeError, ValueError):
                    pass
            return text, usage

        # 3. Gemini CLI (`gemini -p "..." --output-format json`)
        if "response" in obj and "stats" in obj:
            text = _strip_outer_code_fence(str(obj.get("response") or ""))
            stats = obj.get("stats") if isinstance(obj.get("stats"), dict) else {}
            models = stats.get("models") if isinstance(stats.get("models"), dict) else {}
            inp = out = think = cache = total = 0
            for m_info in models.values():
                if not isinstance(m_info, dict):
                    continue
                toks = m_info.get("tokens") if isinstance(m_info.get("tokens"), dict) else {}
                inp += as_int(toks.get("prompt") or toks.get("input"))
                out += as_int(toks.get("candidates") or toks.get("output"))
                think += as_int(toks.get("thoughts"))
                cache += as_int(toks.get("cached"))
                total += as_int(toks.get("total"))
            if total <= 0:
                total = inp + out + think
            if total > 0 or inp > 0 or out > 0:
                return text, {
                    "input_tokens": inp,
                    "output_tokens": out,
                    "thinking_tokens": think,
                    "cache_read_tokens": cache,
                    "total_tokens": total,
                    "estimated": False,
                }

    # Plain-text CLI output fallback
    text = _strip_outer_code_fence(raw_stdout)
    e_in = estimate_tokens(combined_input)
    e_out = estimate_tokens(text)
    return text, {
        "input_tokens": e_in,
        "output_tokens": e_out,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": e_in + e_out,
        "estimated": True,
    }


def _extract_gemini_rest_usage(
    payload: dict[str, Any],
    prompt_text: str,
    context_text: str,
    text_out: str,
) -> dict[str, Any]:
    um = payload.get("usageMetadata") if isinstance(payload.get("usageMetadata"), dict) else {}
    if um:
        inp = as_int(um.get("promptTokenCount"))
        out = as_int(um.get("candidatesTokenCount"))
        think = as_int(um.get("thoughtsTokenCount"))
        cache = as_int(um.get("cachedContentTokenCount"))
        total = as_int(um.get("totalTokenCount")) or (inp + out + think)
        if total > 0 or inp > 0 or out > 0:
            return {
                "input_tokens": inp,
                "output_tokens": out,
                "thinking_tokens": think,
                "cache_read_tokens": cache,
                "total_tokens": total,
                "estimated": False,
            }
    e_in = estimate_tokens(prompt_text) + estimate_tokens(context_text)
    e_out = estimate_tokens(text_out)
    return {
        "input_tokens": e_in,
        "output_tokens": e_out,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": e_in + e_out,
        "estimated": True,
    }


def _extract_openai_rest_usage(
    payload: dict[str, Any],
    prompt_text: str,
    context_text: str,
    text_out: str,
) -> dict[str, Any]:
    u = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    if u:
        inp = as_int(u.get("prompt_tokens"))
        out = as_int(u.get("completion_tokens"))
        c_det = u.get("completion_tokens_details") if isinstance(u.get("completion_tokens_details"), dict) else {}
        p_det = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
        think = as_int(c_det.get("reasoning_tokens"))
        cache = as_int(p_det.get("cached_tokens"))
        total = as_int(u.get("total_tokens")) or (inp + out)
        if total > 0 or inp > 0 or out > 0:
            return {
                "input_tokens": inp,
                "output_tokens": out,
                "thinking_tokens": think,
                "cache_read_tokens": cache,
                "total_tokens": total,
                "estimated": False,
            }
    e_in = estimate_tokens(prompt_text) + estimate_tokens(context_text)
    e_out = estimate_tokens(text_out)
    return {
        "input_tokens": e_in,
        "output_tokens": e_out,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": e_in + e_out,
        "estimated": True,
    }


def split_agent_cmd(agent_cmd: str) -> list[str]:
    """Split BOT_AGENT_CMD safely across POSIX and Windows paths."""
    posix = os.name != "nt"
    tokens = shlex.split(agent_cmd, posix=posix)
    if posix:
        return tokens
    cleaned: list[str] = []
    for tok in tokens:
        if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
            tok = tok[1:-1]
        cleaned.append(tok)
    return cleaned


def format_agent_cmd_label(argv: list[str]) -> str:
    """提取 Agent CLI 可执行文件名与可选 --model/-m 标识，绝不暴露路径或提示词内容。"""
    if not argv:
        return "CLI"
    cmd_bin = Path(argv[0]).name if ("/" in argv[0] or "\\" in argv[0]) else argv[0]
    model_name = ""
    i = 1
    while i < len(argv):
        tok = argv[i]
        cand = ""
        if tok in ("--model", "-m") and i + 1 < len(argv):
            cand = argv[i + 1].strip()
            i += 2
        elif tok.startswith("--model="):
            cand = tok.split("=", 1)[1].strip()
            i += 1
        elif tok.startswith("-m="):
            cand = tok.split("=", 1)[1].strip()
            i += 1
        else:
            i += 1
            continue
        if (
            cand
            and cand != "{prompt}"
            and not cand.startswith("-")
            and re.match(r"^[A-Za-z0-9._:/-]{1,48}$", cand)
        ):
            model_name = cand
            break
    return f"{cmd_bin} ({model_name})" if model_name else cmd_bin


def draft_with_backend(
    prompt_text: str,
    context_text: str,
    env: dict[str, str],
    *,
    timeout: int | None = None,
    meta_out: dict[str, Any] | None = None,
    composite: bool = False,
) -> str:
    """调用可选的本机 Agent CLI（BOT_AGENT_CMD / BOT_AGENT_CMD_COMPOSITE）或自带 Key 的纯 requests REST 完成现场写稿。"""
    t0 = time.monotonic()
    resolved_timeout = _resolve_draft_timeout(env, timeout)
    agent_cmd = ((env.get("BOT_AGENT_CMD_COMPOSITE") or "") if composite else "").strip() or (env.get("BOT_AGENT_CMD") or "").strip()
    api_key = (env.get("BOT_LLM_API_KEY") or "").strip()

    if agent_cmd:
        try:
            argv = split_agent_cmd(agent_cmd)
        except ValueError as exc:
            raise RuntimeError(f"BOT_AGENT_CMD 语法无效: {exc}") from None
        if not argv:
            raise RuntimeError("BOT_AGENT_CMD 不能为空")
        if composite:
            instruction = (
                "请严格按上述写稿规范，基于以下今日原始素材直接输出最终 HTML 报告正文"
                "（可按需在内部自主编排子代理/子模型辅助梳理与核校，但禁止修改本地文件、禁止执行推送命令，"
                "最终仅直接输出最终 HTML 正文文本，禁止输出额外说明或 Markdown 代码块围栏）："
            )
        else:
            instruction = (
                "请严格按上述写稿规范，基于以下今日原始素材直接输出最终 HTML 报告正文"
                "（仅直接输出最终 HTML 正文文本，禁止调用工具、禁止读写文件、禁止输出额外说明或 Markdown 代码块围栏）："
            )
        combined = f"{prompt_text.strip()}\n\n---\n\n{instruction}\n\n{context_text.strip()}\n"
        uses_placeholder = any("{prompt}" in tok for tok in argv)
        run_argv = [tok.replace("{prompt}", combined) for tok in argv] if uses_placeholder else argv
        stdin_payload = "" if uses_placeholder else combined
        try:
            proc = subprocess.run(
                run_argv,
                input=stdin_payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=resolved_timeout,
                env=env,
            )
        except FileNotFoundError:
            raise RuntimeError(f"找不到 BOT_AGENT_CMD 可执行文件: {argv[0]}") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"BOT_AGENT_CMD 执行超时 ({resolved_timeout}s): {format_agent_cmd_label(argv)}") from None
        except OSError as exc:
            raise RuntimeError(f"BOT_AGENT_CMD 启动失败: {redact_secrets(str(exc))}") from None
        if proc.returncode != 0:
            err_tail = redact_secrets((proc.stderr or proc.stdout or "").strip()[-240:])
            raise RuntimeError(f"BOT_AGENT_CMD 执行失败 (rc={proc.returncode}): {err_tail}")
        out, usage = _parse_agent_cli_output(proc.stdout, combined_input=combined)
        if not out:
            raise RuntimeError("BOT_AGENT_CMD 返回空输出")
        if meta_out is not None:
            meta_out.update({
                "backend": format_agent_cmd_label(argv),
                "elapsed_s": round(time.monotonic() - t0, 2),
                "usage": usage,
            })
        return out

    if not api_key:
        raise RuntimeError(
            "现场写稿需要配置 BOT_AGENT_CMD（如 'claude -p' / 'codex exec' / "
            "'gemini -p \"按输入规范输出\"' / 'agy --disable-slash-commands --output-format json -p {prompt}'）"
            "或 BOT_LLM_API_KEY。"
        )

    provider = (env.get("BOT_LLM_PROVIDER") or "").strip().lower()
    base_url = (env.get("BOT_LLM_BASE_URL") or "").strip().rstrip("/")
    model = ((env.get("BOT_LLM_MODEL_COMPOSITE") or "") if composite else "").strip() or (env.get("BOT_LLM_MODEL") or "").strip()
    proxy_url = (env.get("HTTPS_PROXY") or env.get("HTTP_PROXY") or "").strip()
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    is_gemini = (
        provider == "gemini"
        or "generativelanguage.googleapis.com" in base_url
        or (not provider and not base_url and model.lower().startswith("gemini-"))
    )

    try:
        if is_gemini:
            resolved_model = model or "gemini-2.5-flash"
            base = base_url or "https://generativelanguage.googleapis.com/v1beta"
            url = f"{base}/models/{resolved_model}:generateContent"
            resp = requests.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json={
                    "systemInstruction": {"parts": [{"text": prompt_text}]},
                    "contents": [{"role": "user", "parts": [{"text": context_text}]}],
                },
                proxies=proxies,
                timeout=resolved_timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
            candidates = payload.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            usage = _extract_gemini_rest_usage(payload, prompt_text, context_text, text_out)
        else:
            resolved_model = model or "gpt-4.1-mini"
            base = base_url or "https://api.openai.com/v1"
            url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
            resp = requests.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                json={
                    "model": resolved_model,
                    "messages": [
                        {"role": "system", "content": prompt_text},
                        {"role": "user", "content": context_text},
                    ],
                },
                proxies=proxies,
                timeout=resolved_timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
            choices = payload.get("choices") or []
            msg = choices[0].get("message") if choices else {}
            text_out = str((msg or {}).get("content") or "")
            usage = _extract_openai_rest_usage(payload, prompt_text, context_text, text_out)
    except Exception as exc:
        raise RuntimeError(f"LLM REST 请求失败: {redact_secrets(str(exc))}") from None

    cleaned = _strip_outer_code_fence(text_out)
    if not cleaned:
        raise RuntimeError("LLM REST 返回内容为空")
    if meta_out is not None:
        meta_out.update({
            "backend": resolved_model,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "usage": usage,
        })
    return cleaned


def _latest_status_for_bot(
    bot_dir: Path,
    bot_key: str,
    *,
    today: str,
    now_dt: datetime,
    session_filter: str = "",
) -> dict[str, Any]:
    log_path = bot_dir / "logs" / "run.log"
    jsonl_path = bot_dir / "logs" / "run.jsonl"
    arch_dir = bot_dir / "logs" / "archive"
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines() if log_path.is_file() else []

    today_lines = [ln for ln in lines if ln.startswith(today)]
    if session_filter == "premarket":
        today_lines = [ln for ln in today_lines if "premarket" in ln or "开盘前瞻" in ln]
    elif session_filter == "close":
        today_lines = [ln for ln in today_lines if "close" in ln or "收盘复盘" in ln]

    status = "PENDING"
    no_news_pat = BOTS[bot_key].get("no_news_pattern") or ""
    if any("[OK]" in ln for ln in today_lines):
        status = "OK"
    elif any("[FAIL]" in ln for ln in today_lines):
        status = "FAIL"
    elif no_news_pat and any("[WARN]" in ln and re.search(no_news_pat, ln) for ln in today_lines):
        status = "NO_NEWS"
    elif any("[WARN]" in ln for ln in today_lines):
        status = "WARN"
    else:
        session_day = (now_dt - timedelta(days=1)).date()
        if (
            (bot_key == "us-stock" and (session_day.weekday() >= 5 or session_day.isoformat() in NYSE_HOLIDAYS))
            or (bot_key == "a-share" and (now_dt.weekday() >= 5 or today in CN_HOLIDAYS))
        ):
            status = "CLOSED"

    suffix = f"_{session_filter}.txt" if session_filter else ".txt"
    latest_arch = _latest_matching_archive(arch_dir, suffix)
    arch_label = latest_arch[1].name if latest_arch else "-"

    notion_tag = "-"
    rows = load_jsonl_rows(jsonl_path)
    states = notion_status_for_dates(rows, {today})
    matched = [
        r for r in states.values()
        if not session_filter or str(r.get("session") or "") == session_filter
    ]
    if matched:
        last_r = matched[-1]
        if last_r.get("notion_ok") is True:
            notion_tag = "✓"
        elif last_r.get("notion_ok") is False:
            notion_tag = "✗"
        elif last_r.get("notion_skipped"):
            notion_tag = "本地"
        elif last_r.get("notion_async"):
            notion_tag = "⏳"

    stale = ""
    if rows:
        latest_ok = [r for r in rows if r.get("status") == "OK"]
        if latest_ok and isinstance(latest_ok[-1].get("rss_stale_sources"), dict) and latest_ok[-1]["rss_stale_sources"]:
            stale = ",".join(f"{k}({v}d)" for k, v in latest_ok[-1]["rss_stale_sources"].items())

    return {"status": status, "archive": arch_label, "notion": notion_tag, "stale": stale}


def format_status_table(repo_root: Path, *, now_dt: datetime | None = None, color: bool = True) -> str:
    """汇总 5 个 Bot 今日运行状态、最近归档、Notion 同步与零产告警。"""
    shared_env = build_bot_env(Path(repo_root) / "shared", "", repo_root=repo_root)
    tz_name = (shared_env.get("BOT_TZ") or "").strip() or None
    now = now_dt or bot_now(tz_name)
    today = now.strftime("%Y-%m-%d")
    header = f"Daily Bots 运行概览 ({today})"
    out: list[str] = [f"{_BOLD_YELLOW}{header}{_RESET}" if color else header, ""]

    entries: list[tuple[str, str, str]] = [
        ("ai", "ai-news", ""),
        ("x", "ai-builder", ""),
        ("gh-hn", "github-hn", ""),
        ("us", "us-stock", ""),
        ("cn-pre", "a-share", "premarket"),
        ("cn-close", "a-share", "close"),
    ]
    for cmd, bot_key, sess in entries:
        spec = BOTS[bot_key]
        info = _latest_status_for_bot(Path(repo_root) / spec["dir"], bot_key, today=today, now_dt=now, session_filter=sess)
        st = info["status"]
        if color:
            if st == "OK":
                st_disp = f"{_GREEN}{st:7s}{_RESET}"
            elif st == "FAIL":
                st_disp = f"{_RED}{st:7s}{_RESET}"
            else:
                st_disp = f"{_YELLOW}{st:7s}{_RESET}"
        else:
            st_disp = f"{st:7s}"
        stale_note = f" | ⚠️ 零产:{info['stale']}" if info["stale"] else ""
        label = spec["display"] + (f" ({sess})" if sess else "")
        out.append(f"  {cmd:9s} | {st_disp} | Notion:{info['notion']:3s} | 归档:{info['archive']:22s} | {label}{stale_note}")
    return "\n".join(out)


def _check_notion_schema_online(api_key: str, db_id: str, proxies: dict[str, str] | None) -> tuple[bool, str]:
    resp = requests.get(
        f"https://api.notion.com/v1/databases/{db_id}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Notion-Version": NOTION_VERSION,
        },
        proxies=proxies,
        timeout=15,
    )
    if resp.status_code >= 400:
        return False, f"HTTP {resp.status_code}"
    props = (resp.json() or {}).get("properties") or {}
    missing_or_mismatch = []
    for pname, expected_type in _REQUIRED_NOTION_SCHEMA.items():
        got = (props.get(pname) or {}).get("type")
        if got != expected_type:
            missing_or_mismatch.append(f"{pname}(期望 {expected_type}, 实际 {got or '缺失'})")
    if missing_or_mismatch:
        return False, "字段不匹配: " + ", ".join(missing_or_mismatch)
    return True, "6 属性 Schema 校验通过"


def run_doctor(
    repo_root: Path,
    *,
    online: bool = False,
    color: bool | None = None,
    now_dt: datetime | None = None,
) -> int:
    """检查运行环境、分层 API 配置与可选在线连通性（绝不打印任何凭据明文）。"""
    root = Path(repo_root)
    use_color = should_use_color(False) if color is None else color

    def _tag(kind: str) -> str:
        if not use_color:
            return f"[{kind}]"
        palette = {"OK": _GREEN, "FAIL": _RED, "WARN": _YELLOW, "OPTIONAL": _YELLOW, "INFO": _CYAN}
        tone = palette.get(kind, "")
        return f"{tone}[{kind}]{_RESET}" if tone else f"[{kind}]"

    def _section(title: str) -> str:
        return f"{_BOLD_YELLOW}{title}{_RESET}" if use_color else title

    header = f"Daily Bots Doctor ({_display_repo_path(root)})"
    print(f"{_BOLD_YELLOW}{header}{_RESET}" if use_color else header)
    hard_fail = False

    py_ver = sys.version_info
    py_str = f"{py_ver.major}.{py_ver.minor}.{py_ver.micro}"
    if py_ver >= (3, 9):
        rec = "" if py_ver >= (3, 12) else "（建议升级至 3.12+）"
        print(f"  {_tag('OK')} Python {py_str}{rec}")
    else:
        print(f"  {_tag('FAIL')} Python {py_str} < 3.9")
        hard_fail = True

    for pkg in ("requests", "feedparser"):
        try:
            mod = __import__(pkg)
            ver = getattr(mod, "__version__", "")
            print(f"  {_tag('OK')} 依赖 {pkg} {ver}".rstrip())
        except Exception as exc:
            print(f"  {_tag('FAIL')} 缺少依赖 {pkg}: {exc}")
            hard_fail = True

    env_files = []
    if (root / ".env").is_file():
        env_files.append(".env")
    if (root / "shared" / ".env").is_file():
        env_files.append("shared/.env")
    for spec in BOTS.values():
        if (root / spec["dir"] / ".env").is_file():
            env_files.append(f"{spec['dir']}/.env")
    print(f"  {_tag('INFO')} 已发现环境文件: {', '.join(env_files) if env_files else '无（仅读取进程环境变量）'}")

    # 分层配置状态（只输出是否已配，不输出密钥）
    shared_env = build_bot_env(root / "shared", "", repo_root=root)
    tz_raw = (shared_env.get("BOT_TZ") or "").strip()
    _, tz_label, tz_valid = resolve_bot_tz_info(tz_raw or None)
    if tz_valid:
        print(f"  {_tag('INFO')} 运行时区 (BOT_TZ): {tz_label}")
    else:
        print(f"  {_tag('WARN')} BOT_TZ={tz_raw!r} 无效或不可用，已回退默认 {tz_label}")
    doctor_now = now_dt or bot_now(tz_raw or None)
    for h_warn in holiday_coverage_warnings(doctor_now):
        print(f"  {_tag('WARN')} {h_warn}")
    builder_env = build_bot_env(root / "ai-builder-bot", "ai-builder-bot", repo_root=root)
    a_share_env = build_bot_env(
        root / "a-share-bot", "a-share-bot", repo_root=root,
        plist_fallbacks=tuple(BOTS["a-share"].get("plist_fallbacks") or ()),
    )

    print(f"\n{_section('[1] 数据抓取层（Fetch）:')}")
    print(f"  {_tag('OK')} ai-news / github-hn / us-stock / a-share: 4/5 模块免费直抓，无需 API Key")
    x_key_ok = bool((builder_env.get("TWITTERAPI_IO_KEY") or "").strip())
    x_list_ok = bool((builder_env.get("X_LIST_ID") or "").strip())
    if x_key_ok and x_list_ok:
        print(f"  {_tag('OK')} ai-builder (X List): TWITTERAPI_IO_KEY 与 X_LIST_ID 已配置")
    else:
        print(f"  {_tag('OPTIONAL')} ai-builder (dbot x): 未配置 TWITTERAPI_IO_KEY / X_LIST_ID（不影响其余 4 个 Bot）")
    exa_env_paths = (root / "us stock bot" / ".env", root / "a-share-bot" / ".env", root / "shared" / ".env", root / ".env")
    exa_key_ok = bool(read_env_value("EXA_API_KEY", env=shared_env, dotenv_paths=exa_env_paths))
    exa_flag = read_env_value("ENABLE_EXA_ENRICH", env=shared_env, dotenv_paths=exa_env_paths).strip().lower()
    exa_eff_raw = read_env_value("EXA_AGENT_EFFORT", env=shared_env, dotenv_paths=exa_env_paths).strip().lower()
    exa_eff = exa_eff_raw if exa_eff_raw in EXA_ALLOWED_EFFORTS else _EXA_DEFAULT_EFFORT
    if exa_key_ok and exa_flag in ("1", "true", "yes", "on"):
        print(f"  {_tag('OK')} Exa 异动核查: 已启用 (effort={exa_eff})")
    elif exa_key_ok:
        print(f"  {_tag('OPTIONAL')} Exa 异动核查: 已配 Key 但未启用 (ENABLE_EXA_ENRICH={exa_flag or '0'}, effort={exa_eff})")
    else:
        print(f"  {_tag('OPTIONAL')} Exa 异动核查: 未配置（可选配 EXA_API_KEY + ENABLE_EXA_ENRICH=1）")

    print(f"\n{_section('[2] 终端写稿层（方案 1 · 读已有归档无需配置，--fresh 需配置以下二选一）:')}")
    agent_cmd = (shared_env.get("BOT_AGENT_CMD") or "").strip()
    composite_cmd = (shared_env.get("BOT_AGENT_CMD_COMPOSITE") or "").strip()
    llm_key = (shared_env.get("BOT_LLM_API_KEY") or "").strip()
    llm_composite = (shared_env.get("BOT_LLM_MODEL_COMPOSITE") or "").strip()
    if agent_cmd or composite_cmd:
        if agent_cmd:
            try:
                argv = split_agent_cmd(agent_cmd)
            except ValueError as exc:
                print(f"  {_tag('FAIL')} BOT_AGENT_CMD 语法无效: {redact_secrets(str(exc))}")
                hard_fail = True
                argv = []
            if argv:
                print(f"  {_tag('OK')} 本机 Agent CLI 钩子已配置 (BOT_AGENT_CMD -> {format_agent_cmd_label(argv)})")
            elif not hard_fail:
                print(f"  {_tag('FAIL')} BOT_AGENT_CMD 为空")
                hard_fail = True
        if composite_cmd:
            try:
                comp_argv = split_agent_cmd(composite_cmd)
            except ValueError as exc:
                print(f"  {_tag('FAIL')} BOT_AGENT_CMD_COMPOSITE 语法无效: {redact_secrets(str(exc))}")
                hard_fail = True
                comp_argv = []
            if comp_argv:
                print(f"  {_tag('OK')} 复合栏目 Agent CLI 已配置 (BOT_AGENT_CMD_COMPOSITE -> {format_agent_cmd_label(comp_argv)})")
            elif not hard_fail:
                print(f"  {_tag('FAIL')} BOT_AGENT_CMD_COMPOSITE 为空")
                hard_fail = True
    elif llm_key:
        model = (shared_env.get("BOT_LLM_MODEL") or "默认模型").strip()
        comp_note = f", composite={llm_composite}" if llm_composite else ""
        print(f"  {_tag('OK')} 外部 LLM REST 已配置 (BOT_LLM_API_KEY, model={model}{comp_note})")
    else:
        print(f"  {_tag('OPTIONAL')} 未配置 BOT_AGENT_CMD 或 BOT_LLM_API_KEY（可正常读已有归档；运行 --fresh 需配置其一）")

    print(f"\n{_section('[3] 推送与归档层（方案 2 · 纯终端使用可全部留空）:')}")
    feishu_bots = ("ai-news", "ai-builder", "github-hn", "us-stock")
    configured_feishu_bots: list[str] = []
    bot_envs: list[dict[str, str]] = []
    for bkey in feishu_bots:
        bspec = BOTS[bkey]
        benv = build_bot_env(
            root / bspec["dir"],
            bspec["bot_id"],
            repo_root=root,
            plist_fallbacks=tuple(bspec.get("plist_fallbacks") or ()),
        )
        bot_envs.append(benv)
        if (benv.get("FEISHU_WEBHOOK") or "").strip():
            configured_feishu_bots.append(bkey)
    feishu_shared_ok = bool((shared_env.get("FEISHU_WEBHOOK") or "").strip())
    feishu_ok = feishu_shared_ok or bool(configured_feishu_bots)
    if feishu_shared_ok:
        feishu_desc = "已配置（共享环境变量 / .env）"
    elif len(configured_feishu_bots) == len(feishu_bots):
        feishu_desc = f"已配置（全部 {len(feishu_bots)}/{len(feishu_bots)} 个 Bot 独立配置）"
    elif configured_feishu_bots:
        feishu_desc = f"部分已配置（{len(configured_feishu_bots)}/{len(feishu_bots)}: {', '.join(configured_feishu_bots)}）"
    else:
        feishu_desc = "未配置（可用 --local-only）"
    feishu_cn_ok = bool((a_share_env.get("FEISHU_WEBHOOK_CN") or "").strip())
    notion_key = read_env_value("NOTION_ARCHIVE_API_KEY", env=shared_env, dotenv_paths=(root / "shared" / ".env", root / ".env"))
    notion_db = read_env_value("NOTION_ARCHIVE_DATABASE_ID", env=shared_env, dotenv_paths=(root / "shared" / ".env", root / ".env"))
    us_embed = read_env_value(
        "US_STOCK_NOTION_EMBED_URL",
        env=shared_env,
        dotenv_paths=(root / "shared" / ".env", root / ".env", root / "us stock bot" / ".env"),
    )
    cn_embed = read_env_value(
        "A_SHARE_NOTION_EMBED_URL",
        env=shared_env,
        dotenv_paths=(root / "shared" / ".env", root / ".env", root / "a-share-bot" / ".env"),
    )
    print(f"  {_tag('OK' if feishu_ok else 'OPTIONAL')} FEISHU_WEBHOOK: {feishu_desc}")
    print(f"  {_tag('OK' if feishu_cn_ok else 'OPTIONAL')} FEISHU_WEBHOOK_CN (A股): {'已配置' if feishu_cn_ok else '未配置'}")
    print(f"  {_tag('OK' if (notion_key and notion_db) else 'OPTIONAL')} Notion 归档: {'Token 与 Database ID 已配置' if (notion_key and notion_db) else '未配置'}")
    if notion_key and notion_db:
        embed_parts = [
            f"美股{'已配置' if us_embed.lower().startswith(('http://', 'https://')) else '未配置'}",
            f"A股{'已配置' if cn_embed.lower().startswith(('http://', 'https://')) else '未配置'}",
        ]
        all_embeds = all("已配置" in p for p in embed_parts)
        print(f"  {_tag('OK' if all_embeds else 'OPTIONAL')} Notion 交互看板: {' / '.join(embed_parts)}")

    proxy_cfg = ""
    for candidate_env in (shared_env, builder_env, a_share_env, *bot_envs):
        val = (candidate_env.get("HTTPS_PROXY") or candidate_env.get("HTTP_PROXY") or "").strip()
        if val:
            proxy_cfg = val
            break
    if proxy_cfg:
        print(f"  {_tag('INFO')} 代理已设置 ({redact_secrets(proxy_cfg)})")

    if online:
        print(f"\n{_section('[4] 在线连通性检测 (--online):')}")
        proxies = None
        if proxy_cfg:
            ok_p, resolved_p = proxy_ok(proxy_cfg, None)
            if ok_p:
                print(f"  {_tag('OK')} 本地代理连通")
                if resolved_p:
                    proxies = {"http": resolved_p, "https": resolved_p}
            else:
                print(f"  {_tag('FAIL')} 本地代理不可达")
                hard_fail = True

        if notion_key and notion_db:
            try:
                ok_n, msg_n = _check_notion_schema_online(notion_key, notion_db, proxies)
                print(f"  {_tag('OK' if ok_n else 'FAIL')} Notion 数据库校验: {msg_n}")
                if not ok_n:
                    hard_fail = True
            except Exception as exc:
                print(f"  {_tag('FAIL')} Notion 数据库校验异常: {redact_secrets(str(exc))}")
                hard_fail = True

        if x_key_ok and x_list_ok:
            env_copy = dict(os.environ)
            env_copy.update(builder_env)
            py_exe = (builder_env.get("BOT_PYTHON") or shared_env.get("BOT_PYTHON") or "").strip() or sys.executable
            try:
                proc = subprocess.run(
                    [py_exe, str(root / "ai-builder-bot" / "builder_report.py"), "--mode", "test-list"],
                    cwd=str(root / "ai-builder-bot"),
                    env=env_copy,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=35,
                )
            except (subprocess.TimeoutExpired, OSError) as exc:
                print(f"  {_tag('FAIL')} X List (twitterapi.io): {redact_secrets(str(exc))}")
                hard_fail = True
            else:
                if proc.returncode == 0:
                    summary_line = next((ln.strip() for ln in proc.stdout.splitlines() if ln.strip()), "连通成功")
                    print(f"  {_tag('OK')} X List (twitterapi.io): {summary_line}")
                else:
                    err_line = redact_secrets((proc.stderr or proc.stdout or "").strip().splitlines()[-1] if (proc.stderr or proc.stdout) else "连接失败")
                    print(f"  {_tag('FAIL')} X List (twitterapi.io): {err_line}")
                    hard_fail = True

    print(f"\n{format_quick_commands(color=use_color)}")
    return 1 if hard_fail else 0
