#!/usr/bin/env python3
"""
notion_archive.py — 定时 Bot 每日内容同步归档至 Notion 数据库。

配置方式（环境变量或仓库根目录 / shared/.env）：
- NOTION_ARCHIVE_API_KEY      Notion Internal Integration Token
- NOTION_ARCHIVE_DATABASE_ID  目标 Notion Database ID

本文件作为 100% 向后兼容的薄门面（facade）与 CLI 入口，
将 Markdown/HTML 块解析与 resilient HTTP 客户端委托给 `shared/_notion/`。
"""

from __future__ import annotations

import argparse
import io
from contextlib import nullcontext, redirect_stderr
import os
import subprocess  # noqa: F401
import sys
import time  # noqa: F401
from datetime import datetime
from pathlib import Path

import requests  # noqa: F401

_SHARED_DIR = Path(__file__).resolve().parent
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from _bot_core.runtime import append_jsonl_record, redact_secrets  # noqa: E402
from env_loader import read_env_value  # noqa: E402
from _notion import (  # noqa: E402, F401
    DEFAULT_DATABASE_ID, NOTION_MARKDOWN_VERSION, NOTION_VERSION, TABLE_PAGE_WIDTH_PX, TEXT_LIMIT,
)
from _notion.blocks import (  # noqa: E402, F401
    _extract_numbered_body, _format_a_share_heading, _is_news_headline_line,
    _is_standalone_headline_link, _is_x_builder_topic_heading, convert_to_blocks,
)
from _notion.client import (  # noqa: E402, F401
    NotionClient, _CurlResp, _HeaderDict, _TokenBucket, _safe_json,
)
from _notion.rich_text import (  # noqa: E402, F401
    INLINE_RE, _CIRCLED_NUMS, _KNOWN_HTML_TAG_RE, _RESIDUAL_TAG_RE,
    _bullet_block, _chunk_blocks_by_count, _circled, _clean_text,
    _count_blocks_recursive, _earliest_mmdd, _embed_block, _h_block,
    _join_clauses, _merge_same_day_events, _num_block, _p_block,
    _sort_dated_events, _strip_tags_plain, _table_block, _text_items,
    _toggle_block, _toggle_heading_block, _valid_http_url,
    add_cjk_spacing, rich_text,
)
from _notion.summary import (  # noqa: E402, F401
    _classify_signal_line, _extract_summary_bullets, _extract_us_market_brief,
    build_clean_title, extract_market_signal, extract_summary,
)
from _notion.tables import (  # noqa: E402, F401
    _META_PREFIXES, _METRIC_PREFIXES, _WATCHLIST_LAYER_PREFIXES,
    _bold_watchlist_tickers, _build_fit_width_updates, _compute_table_col_widths,
    _display_units, _format_a_share_metric_cell, _format_us_metric_cell,
    _is_metadata_line, _is_star_line, _split_metric_row, _split_watchlist_row,
)


def _read_dotenv_value(var_name: str, extra_paths: tuple[Path, ...] = ()) -> str:
    """按环境变量 -> shared/.env -> 仓库根目录 .env -> extra_paths 顺序读取配置值。"""
    shared_dir = Path(__file__).resolve().parent
    return read_env_value(
        var_name,
        dotenv_paths=(shared_dir / ".env", shared_dir.parent / ".env", *extra_paths),
    )


def get_notion_api_key() -> str:
    return _read_dotenv_value("NOTION_ARCHIVE_API_KEY")


def get_notion_database_id() -> str:
    return _read_dotenv_value("NOTION_ARCHIVE_DATABASE_ID") or DEFAULT_DATABASE_ID


def get_us_embed_url() -> str:
    """获取美股日报可选的交互式行情看板嵌入 URL（来自环境变量或本地私有 .env）。"""
    repo_root = Path(__file__).resolve().parent.parent
    u = _read_dotenv_value("US_STOCK_NOTION_EMBED_URL", extra_paths=(repo_root / "us stock bot" / ".env",))
    return u if u.lower().startswith(("http://", "https://")) else ""


def get_cn_embed_url() -> str:
    """获取 A 股日报可选的交互式行情看板嵌入 URL（来自环境变量或本地私有 .env）。"""
    repo_root = Path(__file__).resolve().parent.parent
    u = _read_dotenv_value("A_SHARE_NOTION_EMBED_URL", extra_paths=(repo_root / "a-share-bot" / ".env",))
    return u if u.lower().startswith(("http://", "https://")) else ""


def archive_to_notion(
    report_text: str,
    source: str,
    date_str: str | None = None,
    report_type: str = "日报",
    title_override: str | None = None,
    database_id: str | None = None,
) -> tuple[bool, str]:
    """将成稿归档上传到 Notion 数据库。返回 (成功标志, 页面URL或错误信息)。"""
    api_key = get_notion_api_key()
    if not api_key:
        return False, "未找到有效的 NOTION_ARCHIVE_API_KEY（请检查环境变量或 .env）"

    resolved_db_id = (database_id if database_id is not None else get_notion_database_id()).strip()
    if not resolved_db_id:
        return False, "未找到有效的 NOTION_ARCHIVE_DATABASE_ID（请检查环境变量或 .env）"
    database_id = resolved_db_id

    if not date_str:
        date_str = datetime.now().strftime("%Y-%m-%d")

    dt = datetime.strptime(date_str, "%Y-%m-%d")
    year, week, _ = dt.isocalendar()
    week_str = f"{year}-W{week:02d}"

    icon_map = {
        "🐙 GitHub & HN": "🐙",
        "🗽 美股与加密": "🗽",
        "🇨🇳 A股": "🇨🇳",
        "🤖 AI 产业日报": "🤖",
        "🔥 X 热点 & AI Builder": "🔥",
    }
    icon = icon_map.get(source, "📑")
    title = title_override or build_clean_title(source, date_str, report_type=report_type)

    summary = extract_summary(report_text, source=source, report_type=report_type)
    blocks = convert_to_blocks(report_text, source=source)
    block_chunks = _chunk_blocks_by_count(blocks, max_blocks=80)
    first_chunk = block_chunks[0] if block_chunks else []

    payload = {
        "parent": {"database_id": database_id},
        "icon": {"type": "emoji", "emoji": icon},
        "properties": {
            "标题": {"title": [{"text": {"content": title}}]},
            "日期": {"date": {"start": date_str}},
            "周次": {"select": {"name": week_str}},
            "信源": {"select": {"name": source}},
            "类型": {"select": {"name": report_type}},
            "30秒速览": {"rich_text": rich_text(summary)},
        },
        "children": first_chunk,
    }

    try:
        shared_dir = str(Path(__file__).resolve().parent)
        if shared_dir not in sys.path:
            sys.path.insert(0, shared_dir)
        import bot_utils

        configured_proxy = (os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or "").strip()
        _resolve_fn = getattr(bot_utils, "resolve_proxy_cached", bot_utils.resolve_proxy)
        resolved_proxy, _ = _resolve_fn(configured_proxy) if configured_proxy else (None, False)

        has_tables = any(b.get("type") == "table" for b in blocks)
        with NotionClient(
            api_key,
            configured_proxy=configured_proxy,
            resolved_proxy=resolved_proxy,
            notion_version=NOTION_VERSION,
        ) as client:
            return client.upsert_page(
                database_id=database_id,
                source=source,
                date_str=date_str,
                report_type=report_type,
                payload=payload,
                block_chunks=block_chunks,
                has_tables=has_tables,
            )
    except Exception as e:
        return False, f"Notion 同步异常: {str(e)}"


def main():
    parser = argparse.ArgumentParser(description="同步 Bot 稿件到 Notion 数据库")
    parser.add_argument("--source", required=True, help="信源名称，如 '🐙 GitHub & HN', '🗽 美股与加密' 等")
    parser.add_argument("--draft", required=True, help="稿件文本路径")
    parser.add_argument("--date", default=None, help="日期 YYYY-MM-DD，缺省为当天")
    parser.add_argument("--type", default="日报", choices=["日报", "周盘点", "开盘前瞻", "收盘复盘"], help="类型")
    parser.add_argument("--title", default=None, help="自定义标题")
    parser.add_argument("--attempt", help=argparse.SUPPRESS)
    args = parser.parse_args()

    draft_path = Path(args.draft)
    diagnostics = io.StringIO()
    with redirect_stderr(diagnostics) if args.attempt else nullcontext():
        try:
            text = draft_path.read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError("稿件为空")
            ok, res = archive_to_notion(
                report_text=text,
                source=args.source,
                date_str=args.date,
                report_type=args.type,
                title_override=args.title,
            )
        except Exception as exc:
            ok, res = False, str(exc)

    res = redact_secrets(res)
    if args.attempt:
        append_jsonl_record(draft_path.parent.parent / "run.jsonl", {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "status": "ARCHIVE",
            "notion_attempt": args.attempt,
            "notion_ok": ok,
            "notion_url": res if ok else "",
            "notion_err": "" if ok else res[:200],
            "notion_diagnostics": redact_secrets(diagnostics.getvalue()).strip()[-500:],
        })
    if ok:
        print(f"✅ Notion 归档成功: {res}")
        sys.exit(0)
    else:
        print(f"⚠️ Notion 归档未完成: {res}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
