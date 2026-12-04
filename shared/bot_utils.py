"""
bot_utils.py — Daily Bots Monorepo（5 个现役自动化日报 Bot）共用的共享运行时工具库。

各 bot 通过 `sys.path.insert(Path(__file__).resolve().parent.parent / "shared")`
从脚本自身位置推导本目录。本文件作为 100% 向后兼容的薄门面（facade），
将具体实现委托给 `shared/_bot_core/` 下的模块化子模块。
"""

from __future__ import annotations

import base64  # noqa: F401
import concurrent.futures  # noqa: F401
import functools  # noqa: F401
import hashlib  # noqa: F401
import hmac  # noqa: F401
import html  # noqa: F401
import json  # noqa: F401
import os  # noqa: F401
import re  # noqa: F401
import subprocess  # noqa: F401
import sys  # noqa: F401
import tempfile  # noqa: F401
import threading  # noqa: F401
import time  # noqa: F401
from concurrent.futures import ThreadPoolExecutor  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from pathlib import Path  # noqa: F401
from typing import Callable  # noqa: F401
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit  # noqa: F401

import feedparser  # noqa: F401
import requests  # noqa: F401
from requests.adapters import HTTPAdapter  # noqa: F401

_SHARED_DIR = str(Path(__file__).resolve().parent)
if _SHARED_DIR not in sys.path:
    sys.path.insert(0, _SHARED_DIR)

from _bot_core.raw_cache import validate_raw_cache  # noqa: E402, F401
from _bot_core.delivery import (  # noqa: E402, F401
    archive_and_sync_notion, notion_log_tag,
    deliver_report,
    extract_report_date,
    select_a_share_draft,
    validate_a_share_draft_session,
    send_x_linked_report,
    validate_draft_freshness_and_identity,
)
from _bot_core.exa import (  # noqa: E402, F401
    EXA_ALLOWED_EFFORTS,
    EXA_API_BASE,
    _EXA_DEFAULT_EFFORT,
    _EXA_MCP_CONFIG_PATH,
    _build_session_for_proxy,
    _exa_headers,
    _exa_request,
    _normalize_exa_effort,
    _resolve_exa_proxy_candidates,
    exa_enrich_enabled,
    exa_fetch_contents,
    exa_search_fallback,
    get_exa_api_key,
)
from _bot_core.exa_agent import (  # noqa: E402, F401
    _CATALYST_TYPE_CN,
    _build_catalyst_output_schema,
    exa_agent_verify_catalysts,
    format_exa_catalyst_block,
)
from _bot_core.feishu import (  # noqa: E402, F401
    FEISHU_BODY_LIMIT,
    FEISHU_SECRET_ENV,
    FEISHU_WEBHOOK_ENV,
    _ALLOWED_TAGS,
    _A_RE,
    _B_RE,
    _FEISHU_ENVELOPE_BUDGET,
    _FEISHU_PAGE_GAP_S,
    _FEISHU_SESSION,
    _LARK_BREAK_PREFIXES,
    _LARK_HEADER_METRICS,
    _LARK_ITEM_INTERNAL_PREFIXES,
    _LARK_SECTION_HEADERS,
    _SENTINEL_RE,
    _STRIP_TAGS_RE,
    _TAG_RE,
    _UNESCAPED_AMP_RE,
    _card_payload,
    _feishu_send_card,
    _feishu_sign,
    _greedy_pages,
    _line_cost,
    _md_bold_runs,
    _md_plain,
    _md_wrap,
    _payload_bytes,
    _strip_md_stars,
    html_to_lark_md,
    paginate_feishu,
    sanitize_html,
    send_feishu,
)
from _bot_core.ledger import (  # noqa: E402, F401
    DAILY_LEDGER_FILE,
    DAILY_LEDGER_KEEP_DAYS,
    SENT_URLS_KEEP_DAYS,
    X_POST_RE,
    _HREF_RE,
    _URL_KEY_REDDIT_RE,
    _URL_KEY_X_RE,
    _days_ago_str,
    extract_hrefs,
    extract_report_headlines,
    format_ledger_context,
    format_recent_self_headlines,
    load_daily_ledger,
    load_recent_bot_headlines,
    load_sent_urls,
    record_daily_ledger,
    record_sent_urls,
    update_zero_streak,
    url_key,
)
from _bot_core.network import (  # noqa: E402, F401
    PROXY_CANDIDATES,
    _ARTICLE_ALLOWED_CT,
    _ARTICLE_BLOCK_RE,
    _ARTICLE_JSONLD_RE,
    _ARTICLE_MAX_BYTES,
    _ARTICLE_P_RE,
    _ARTICLE_TAG_RE,
    _ARTICLE_UA,
    _ARTICLE_WS_RE,
    _ORIG_RESOLVE_PROXY,
    _PROBE_URL,
    _PROXY_CACHE,
    _PROXY_CACHE_LOCK,
    _RSS_UA,
    _THREAD_LOCAL,
    _article_from_jsonld,
    _article_from_paragraphs,
    _article_norm,
    _decode_http_bytes,
    _probe,
    clear_proxy_cache,
    fetch_article_text,
    fetch_rss,
    get_thread_session,
    parallel_map,
    remaining_timeout,
    retry_sleep,
    proxy_ok,
    resolve_proxy,
    resolve_proxy_cached,
)
from _bot_core.runtime import (  # noqa: E402, F401
    ARCHIVE_RETENTION_DAYS,
    DEFAULT_BROWSER_UA,
    LOG_RETENTION_DAYS,
    _SECRET_BEARER_RE,
    _SECRET_QUERY_RE,
    _SECRET_URL_RE,
    _SECRET_USERINFO_RE,
    already_ran_today,
    atomic_json_update,
    atomic_json_write,
    atomic_write_text,
    emit_fetch_output,
    fcntl,
    make_logger,
    make_pending_saver,
    msvcrt,
    parse_entry_date,
    prune_bot_logs,
    redact_secrets,
    resolve_archive_retention_days,
    resolve_log_retention_days,
    with_retry,
)
