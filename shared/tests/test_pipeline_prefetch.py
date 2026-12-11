"""Offline tests for raw-fetch/render pipeline split and run.py prefetch."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

SHARED_DIR = Path(__file__).resolve().parent.parent
BOTS_DIR = SHARED_DIR.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))
if str(BOTS_DIR) not in sys.path:
    sys.path.insert(0, str(BOTS_DIR))

import bot_utils  # noqa: E402
import run as runner  # noqa: E402


def _load_module(name: str, bot_dir: Path, filename: str):
    path = bot_dir / filename
    added = False
    if str(bot_dir) not in sys.path:
        sys.path.insert(0, str(bot_dir))
        added = True
    try:
        spec = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        if added and str(bot_dir) in sys.path:
            sys.path.remove(str(bot_dir))


def _load_github_hn_module():
    gh_dir = BOTS_DIR / "github-hn-bot"
    prev_sources = sys.modules.get("sources")
    gh_sources = _load_module("prefetch_github_hn_sources", gh_dir, "sources.py")
    sys.modules["sources"] = gh_sources
    try:
        return _load_module("prefetch_github_hn_report", gh_dir, "github_hn_report.py")
    finally:
        if prev_sources is None:
            sys.modules.pop("sources", None)
        else:
            sys.modules["sources"] = prev_sources


br = _load_module("prefetch_ai_builder_report", BOTS_DIR / "ai-builder-bot", "builder_report.py")
ghr = _load_github_hn_module()
asr = _load_module("prefetch_a_share_report", BOTS_DIR / "a-share-bot", "a_share_report.py")


def _make_sample_a_share_payload(today_str: str) -> dict:
    quotes = {
        "sh000001": {"name": "上证指数", "last": 3400.0, "pct": 0.65, "pct_str": "+0.65%", "amount_yi": 5200.0, "open": 3380.0, "amplitude": 1.1, "time": "20261201150000"},
        "sz399001": {"name": "深证成指", "last": 10800.0, "pct": 0.90, "pct_str": "+0.90%", "amount_yi": 6800.0, "open": 10720.0, "amplitude": 1.4, "time": "20261201150000"},
        "sz399006": {"name": "创业板指", "last": 2260.0, "pct": 1.20, "pct_str": "+1.20%", "amount_yi": 3100.0, "open": 2235.0, "amplitude": 1.8, "time": "20261201150000"},
        "sh000688": {"name": "科创50", "last": 990.0, "pct": 1.45, "pct_str": "+1.45%", "amount_yi": 950.0, "open": 978.0, "amplitude": 2.0, "time": "20261201150000"},
        "sh000300": {"name": "沪深300", "last": 3950.0, "pct": 0.70, "pct_str": "+0.70%", "amount_yi": 2600.0, "open": 3925.0, "amplitude": 1.0, "time": "20261201150000"},
        "sh000852": {"name": "中证1000", "last": 6100.0, "pct": 1.10, "pct_str": "+1.10%", "amount_yi": 2900.0, "open": 6040.0, "amplitude": 1.5, "time": "20261201150000"},
        "sh000922": {"name": "中证红利", "last": 5200.0, "pct": -0.20, "pct_str": "-0.20%", "amount_yi": 420.0, "open": 5210.0, "amplitude": 0.8, "time": "20261201150000"},
        "us.INX": {"name": "标普500", "last": 6020.0, "pct": 0.85, "pct_str": "+0.85%", "amount_yi": 0.0, "open": 5990.0, "amplitude": 0.9, "time": f"{today_str} 16:00:00"},
    }
    return {
        "date_str": today_str,
        "session_mode": "premarket",
        "fetched_at": datetime.now().isoformat(),
        "fetched_at_ts": time.time(),
        "sh_date": "20261201",
        "is_premarket_intraday": False,
        "elapsed_mins": 240,
        "is_close_intraday": False,
        "quotes": quotes,
        "cn_pool_sectors": {"gainers": [], "losers": []},
        "sina_macro": {"hf_CHA50CFD": {"name": "富时A50", "last": 13550.0, "pct": 0.55}},
        "btc_rt": {"last": 95000.0, "pct": 1.8},
        "em_breadth": {"up": 3100, "down": 1900, "zt": 58, "dt": 3, "zb": 12, "max_lbc": 4},
        "em_sectors": None,
        "em_turnover_hist": {"2026-11-30": 11500.0},
        "telegraph": ["[宏观政策] 央行今日开展逆回购操作维护流动性合理充裕"],
        "ma_detail_map": {"sh000001": {"text": "MA20上方 | RSI=56.0", "bar": {"date": "2026-12-01", "close": 3400.0, "pct": 0.65, "amplitude": 1.1}}},
        "exa_catalyst_block": "",
        "exa_macro_lines": [],
    }


class TestPipelinePrefetchAndRender(unittest.TestCase):
    def test_raw_cache_legacy_dates_and_identity(self):
        now = datetime.now(timezone.utc)
        date = now.date().isoformat()
        builder = {"date_str": date, "rows": [], "stats": {"fetched_at": now.strftime("%a, %d %b %Y %H:%M:%S GMT")}}
        self.assertEqual(br._is_raw_cache_valid(builder, date), (True, ""))
        github = {"date_str": date, "since": "weekly", "gh_data": {}, "hn_data": {}, "fetched_at": now.isoformat()}
        self.assertEqual(ghr._is_raw_cache_valid(github, date, "weekly"), (True, ""))
        self.assertFalse(ghr._is_raw_cache_valid(github, date, "daily")[0])
        market = {"date_str": date, "quotes": {}, "session_mode": "close",
                  "fetched_at_ts": (now - timedelta(hours=2)).timestamp()}
        self.assertFalse(asr._is_raw_cache_valid(market, date, "close", now)[0])
        market["fetched_at_ts"] += 1
        self.assertTrue(asr._is_raw_cache_valid(market, date, "close", now)[0])
        self.assertFalse(asr._is_raw_cache_valid(market, date, "premarket", now)[0])

    def test_github_hn_render_applies_ledger_written_after_raw_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            raw_cache = tdir / "raw_cache.json"
            fetch_meta = tdir / "fetch_meta.json"
            last_context = tdir / "last_context.txt"
            log_file = tdir / "run.log"
            seen_history = tdir / "seen_history.json"
            ledger_file = tdir / "daily_topic_ledger.json"

            today_iso = datetime.now().strftime("%Y-%m-%d")
            raw_payload = {
                "date_str": today_iso,
                "fetched_at": datetime.now().isoformat(),
                "fetched_at_ts": time.time(),
                "since": "daily",
                "gh_err": "",
                "hn_err": "",
                "gh_data": {
                    "since": "daily",
                    "url": "https://github.com/trending?since=daily",
                    "repos": [
                        {
                            "rank": 1,
                            "repo": "acme/agent-cli",
                            "url": "https://github.com/acme/agent-cli",
                            "language": "Python",
                            "total_stars": "3,200",
                            "forks": "190",
                            "period_stars": "510 stars today",
                            "description": "Local coding CLI",
                            "readme_excerpt": "",
                            "source_tag": "Daily",
                            "prev_date": None,
                        }
                    ],
                },
                "hn_data": {
                    "items": [
                        {
                            "id": "101",
                            "title": "Stage-1 Already Covered Story",
                            "url": "https://example.com/stage1-story",
                            "hn_url": "https://news.ycombinator.com/item?id=101",
                            "badge": "Top实时热议",
                            "points": 500,
                            "num_comments": 120,
                            "author": "alice",
                            "article_excerpt": "Covered in AI Daily.",
                            "top_comments": [],
                            "prev_date": None,
                            "in_today_ledger": False,
                        },
                        {
                            "id": "109",
                            "title": "Candidate #9 Backfill Story",
                            "url": "https://example.com/candidate-9",
                            "hn_url": "https://news.ycombinator.com/item?id=109",
                            "badge": "24h热榜",
                            "points": 210,
                            "num_comments": 45,
                            "author": "bob",
                            "article_excerpt": "Fresh candidate.",
                            "top_comments": [],
                            "prev_date": None,
                            "in_today_ledger": False,
                        },
                    ],
                    "raw_count": 2,
                },
            }
            raw_cache.write_text(json.dumps(raw_payload, ensure_ascii=False), encoding="utf-8")

            # Stage 1 writes ledger AFTER raw-fetch finished
            ledger_file.write_text(
                json.dumps(
                    {
                        today_iso: {
                            "🤖 AI 产业日报": {
                                "ts": f"{today_iso}T09:02:00",
                                "headlines": ["Stage-1 Headline"],
                                "urls": ["https://example.com/stage1-story"],
                                "x_status_ids": [],
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with patch.object(ghr, "RAW_CACHE", raw_cache), \
                 patch.object(ghr, "FETCH_META", fetch_meta), \
                 patch.object(ghr, "LAST_CONTEXT", last_context), \
                 patch.object(ghr, "LOG_FILE", log_file), \
                 patch.object(ghr, "SEEN_HISTORY", seen_history), \
                 patch.object(ghr, "write_log", MagicMock()), \
                 patch.object(ghr, "already_ran_today", return_value=False), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.object(ghr.sources, "fetch_github_trending", side_effect=AssertionError("network must not be called")), \
                 patch.object(ghr.sources, "fetch_hn_top8", side_effect=AssertionError("network must not be called")), \
                 redirect_stdout(buf):
                rc = ghr.run_render(since_override="daily")

            self.assertEqual(rc, 0)
            self.assertIn("=== FETCH_OK ===", buf.getvalue())
            ctx = last_context.read_text(encoding="utf-8")
            self.assertIn("=== TODAY_LEDGER_BEGIN ===", ctx)
            self.assertIn("Stage-1 Headline", ctx)
            self.assertIn("🔁 今日 09:00 前序 AI 日报已播", ctx)
            self.assertIn("Candidate #9 Backfill Story", ctx)
            meta = json.loads(fetch_meta.read_text(encoding="utf-8"))
            self.assertEqual(meta["metrics"]["hn_repeat"], 1)
            self.assertEqual(meta["metrics"]["hn_count"], 2)

    def test_ai_builder_render_applies_ledger_written_after_raw_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            raw_cache = tdir / "raw_cache.json"
            fetch_meta = tdir / "fetch_meta.json"
            last_context = tdir / "last_context.txt"
            log_file = tdir / "run.log"
            sent_urls = tdir / "sent_urls.json"
            ledger_file = tdir / "daily_topic_ledger.json"

            today_iso = datetime.now().strftime("%Y-%m-%d")
            now_utc = datetime.now(timezone.utc)
            raw_payload = {
                "date_str": today_iso,
                "fetched_at": datetime.now().isoformat(),
                "fetched_at_ts": time.time(),
                "rows": [
                    {
                        "id": 555,
                        "handle": "dup_builder",
                        "name": "Dup Builder",
                        "bio": "AI",
                        "url": "https://x.com/dup_builder/status/555",
                        "text": "Covered by Stage 1",
                        "createdAt": now_utc.isoformat(),
                        "likes": 900,
                        "retweets": 100,
                        "replies": 50,
                        "quotes": 10,
                        "heat_score": 1880,
                        "isQuote": False,
                        "has_article": False,
                        "article_title": "",
                        "article_full_text": "",
                        "ext_urls": [],
                        "qt_url": "",
                        "ext_excerpts": [],
                        "top_replies": [],
                        "is_repeat_ext": False,
                        "is_icymi": False,
                    },
                    {
                        "id": 777,
                        "handle": "alice",
                        "name": "Alice",
                        "bio": "Researcher",
                        "url": "https://x.com/alice/status/777",
                        "text": "Fresh builder launch",
                        "createdAt": now_utc.isoformat(),
                        "likes": 300,
                        "retweets": 40,
                        "replies": 20,
                        "quotes": 5,
                        "heat_score": 700,
                        "isQuote": False,
                        "has_article": False,
                        "article_title": "",
                        "article_full_text": "",
                        "ext_urls": [],
                        "qt_url": "",
                        "ext_excerpts": [],
                        "top_replies": [],
                        "is_repeat_ext": False,
                        "is_icymi": False,
                    },
                ],
                "stats": {
                    "backend": "twitterapi.io",
                    "list_id": 98765,
                    "scanned": 12,
                    "builders": 2,
                    "dropped_rt": 0,
                    "dropped_reply": 0,
                    "dropped_old": 0,
                    "dropped_dup": 0,
                    "dropped_cap": 0,
                    "enriched_articles": 0,
                    "enriched_blogs": 0,
                    "enriched_replies": 0,
                    "fetched_at": now_utc.isoformat(),
                },
            }
            repeated = dict(raw_payload["rows"][1], id=888, handle="repost",
                            url="https://x.com/repost/status/888", likes=1000,
                            replies=0, retweets=0, quotes=0, heat_score=1000,
                            ext_urls=["https://example.org/launch"])
            raw_payload["rows"].insert(1, repeated)
            raw_cache.write_text(json.dumps(raw_payload, ensure_ascii=False), encoding="utf-8")

            ledger_file.write_text(
                json.dumps(
                    {
                        today_iso: {
                            "🤖 AI 产业日报": {
                                "ts": f"{today_iso}T09:02:00",
                                "headlines": ["Stage-1 Covered Tweet Story"],
                                "urls": ["https://x.com/dup_builder/status/555", "https://example.org/launch"],
                                "x_status_ids": ["555"],
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with patch.object(br, "RAW_CACHE", raw_cache), \
                 patch.object(br, "FETCH_META", fetch_meta), \
                 patch.object(br, "LAST_CONTEXT", last_context), \
                 patch.object(br, "LOG_FILE", log_file), \
                 patch.object(br, "SENT_URLS", sent_urls), \
                 patch.object(br, "write_log", MagicMock()), \
                 patch.object(br, "already_ran_today", return_value=False), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.object(br, "_fetch_x_list_twitterapi", side_effect=AssertionError("network must not be called")), \
                 redirect_stdout(buf):
                rc = br.run_render()

            self.assertEqual(rc, 0)
            self.assertIn("=== FETCH_OK ===", buf.getvalue())
            ctx = last_context.read_text(encoding="utf-8")
            self.assertIn("=== TODAY_LEDGER_BEGIN ===", ctx)
            self.assertIn("Stage-1 Covered Tweet Story", ctx)
            self.assertLess(ctx.index("--- 1. @alice"), ctx.index("--- 2. @repost"))
            self.assertIn("[热度分] 250", ctx)
            self.assertIn("正文按写稿规范默认省略", ctx)
            self.assertNotIn("可照实写", ctx)
            self.assertIn("https://x.com/alice/status/777", ctx)
            self.assertNotIn("https://x.com/dup_builder/status/555\n[正文]", ctx)
            meta = json.loads(fetch_meta.read_text(encoding="utf-8"))
            self.assertEqual(meta["metrics"]["tweets"], 2)
            self.assertEqual(meta["metrics"]["builders"], 2)

    def test_a_share_render_picks_up_us_report_written_after_raw_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            (logs / "archive").mkdir()
            us_bot_logs = tdir / "us_bot" / "logs"
            us_bot_logs.mkdir(parents=True)

            today_str = datetime.now().strftime("%Y-%m-%d")
            raw_cache_path = logs / "raw_cache_premarket.json"
            raw_cache_path.write_text(
                json.dumps(_make_sample_a_share_payload(today_str), ensure_ascii=False),
                encoding="utf-8",
            )

            # Stage 1 writes US market report AFTER A-share raw-fetch completed
            us_mkt = us_bot_logs / "report_market.txt"
            us_mkt.write_text(
                f"<b>🗽 美股收盘 & 加密行情 · {today_str}</b>\n标普收涨 1.2% · 纳指领涨半导体。",
                encoding="utf-8",
            )

            buf = io.StringIO()
            patches = [
                patch.object(asr, "BASE", tdir),
                patch.object(asr, "LOG_FILE", logs / "run.log"),
                patch.object(asr, "JSONL_FILE", logs / "run.jsonl"),
                patch.object(asr, "FETCH_META", logs / "fetch_meta.json"),
                patch.object(asr, "LAST_CONTEXT", logs / "last_context.txt"),
                patch.object(asr, "MARKET_MEMORY", logs / "market_memory.json"),
                patch.object(asr, "ARCHIVE_DIR", logs / "archive"),
                patch.object(asr, "US_BOT_DIR", tdir / "us_bot"),
                patch.object(asr, "write_log", MagicMock()),
                patch.object(asr, "fetch_gtimg_quotes", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_sina_macro_and_futures", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_btc_realtime", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_cn_breadth_and_limits", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_cn_sectors_top3", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_cn_turnover_history", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_cn_margin_balance", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_ma_trend_detail", side_effect=AssertionError("network must not be called")),
                patch.object(asr, "fetch_sina_telegraph", side_effect=AssertionError("network must not be called")),
                patch.dict(os.environ, {"FORCE_RUN": "1"}),
            ]
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                with redirect_stdout(buf):
                    rc = asr.run_render("premarket")

            self.assertEqual(rc, 0)
            self.assertIn("=== FETCH_PREMARKET_OK ===", buf.getvalue())
            ctx = (logs / "last_context.txt").read_text(encoding="utf-8")
            self.assertIn("标普收涨 1.2% · 纳指领涨半导体。", ctx)

    def test_render_falls_back_when_raw_cache_stale_or_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            missing_cache = tdir / "missing_raw_cache.json"
            stale_cache = tdir / "stale_raw_cache.json"
            today_iso = datetime.now().strftime("%Y-%m-%d")

            stale_cache.write_text(
                json.dumps(
                    {
                        "date_str": today_iso,
                        "since": "daily",
                        "session_mode": "premarket",
                        "fetched_at": (datetime.now() - timedelta(hours=3)).isoformat(),
                        "fetched_at_ts": time.time() - 10800,
                        "gh_data": {},
                        "hn_data": {},
                        "rows": [],
                        "stats": {},
                        "quotes": {},
                    }
                ),
                encoding="utf-8",
            )

            # 1. github-hn missing & stale fallback
            for cache_p in (missing_cache, stale_cache):
                with patch.object(ghr, "RAW_CACHE", cache_p), \
                     patch.object(ghr, "already_ran_today", return_value=False), \
                     patch.object(ghr, "run_fetch", return_value=42) as mock_fb:
                    self.assertEqual(ghr.run_render(since_override="daily"), 42)
                    mock_fb.assert_called_once_with(since_override="daily")

            # 2. ai-builder missing & stale fallback
            for cache_p in (missing_cache, stale_cache):
                with patch.object(br, "RAW_CACHE", cache_p), \
                     patch.object(br, "already_ran_today", return_value=False), \
                     patch.object(br, "run_fetch", return_value=43) as mock_fb:
                    self.assertEqual(br.run_render(), 43)
                    mock_fb.assert_called_once_with()

            # 3. a-share missing & stale fallback
            logs = tdir / "a_logs"
            logs.mkdir()
            (logs / "raw_cache_premarket.json").write_text(stale_cache.read_text(encoding="utf-8"), encoding="utf-8")
            with patch.object(asr, "BASE", tdir), \
                 patch.object(asr, "LOG_FILE", logs / "run.log"), \
                 patch.object(asr, "_session_raw_cache_path", return_value=logs / "raw_cache_premarket.json"), \
                 patch.object(asr, "run_fetch", return_value=44) as mock_fb, \
                 patch.dict(os.environ, {"FORCE_RUN": "1"}):
                self.assertEqual(asr.run_render("premarket"), 44)
                mock_fb.assert_called_once_with("premarket")

    def test_run_prefetch_spawns_chain_members_concurrently(self):
        events: list[tuple[str, str]] = []

        class FakePopen:
            def __init__(self, cmd, **_kwargs):
                self.cmd = cmd
                self.returncode = 0
                script_name = Path(cmd[1]).name
                events.append(("spawn", script_name))

            def communicate(self, timeout=None):
                script_name = Path(self.cmd[1]).name
                events.append(("communicate", script_name))
                if script_name == "daily_report.py":
                    return ("=== FETCH_OK ===\n=== SOURCE_ALERT ===\nfoo slow\n=== CONTEXT_SAVED === x\n", "")
                return ("=== RAW_FETCH_OK === ok\n", "")

        buf = io.StringIO()
        with patch.object(runner.subprocess, "Popen", side_effect=FakePopen), \
             redirect_stdout(buf):
            rc = runner.run_prefetch("ai-daily")

        self.assertEqual(rc, 0)
        self.assertEqual(
            [e[0] for e in events],
            ["spawn", "spawn", "spawn", "communicate", "communicate", "communicate"],
        )
        self.assertEqual(
            [e[1] for e in events[:3]],
            ["daily_report.py", "builder_report.py", "github_hn_report.py"],
        )
        out_txt = buf.getvalue()
        self.assertIn("[prefetch] ai-news (fetch): rc=0", out_txt)
        self.assertIn("[prefetch] ai-builder (raw-fetch): rc=0", out_txt)
        self.assertIn("[prefetch] github-hn (raw-fetch): rc=0", out_txt)
        self.assertIn("=== SOURCE_ALERT ===", out_txt)

    def test_prefetch_kills_timed_out_child_and_rejects_bot_arguments(self):
        stalled, success = MagicMock(), MagicMock()
        stalled.communicate.side_effect = [runner.subprocess.TimeoutExpired("fetch", 300), ("", "")]
        stalled.poll.return_value = None
        stalled.returncode = -9
        success.communicate.return_value = ("=== RAW_FETCH_OK ===", "")
        success.returncode = 0
        with patch.object(runner.subprocess, "Popen", side_effect=[stalled, success]) as spawn:
            self.assertEqual(runner.run_prefetch("morning-catchup", extra_args=["--session", "close"]), 2)
            spawn.assert_not_called()
            self.assertEqual(runner.run_prefetch("morning-catchup"), 0)
        stalled.kill.assert_called_once_with()
        self.assertEqual(stalled.communicate.call_count, 2)
        self.assertLessEqual(success.communicate.call_args.kwargs["timeout"], 300)

    def test_prefetch_clamps_timeout_against_float_rounding(self):
        base = 256.7
        self.assertGreater((base + 300) - base, 300)
        ok_proc = MagicMock()
        ok_proc.communicate.return_value = ("=== RAW_FETCH_OK ===", "")
        ok_proc.returncode = 0
        with patch.object(runner.time, "monotonic", return_value=base), \
             patch.object(runner.subprocess, "Popen", return_value=ok_proc):
            rc = runner.run_prefetch("morning-catchup")
        self.assertEqual(rc, 0)
        passed_timeout = ok_proc.communicate.call_args.kwargs["timeout"]
        self.assertGreaterEqual(passed_timeout, 0)
        self.assertLessEqual(passed_timeout, 300)

    def test_run_prefetch_morning_catchup_and_all_fail_and_send_log_echo(self):
        spawned_cmds: list[list[str]] = []

        class FailPopen:
            def __init__(self, cmd, **_kwargs):
                spawned_cmds.append(cmd)
                self.returncode = 1

            def communicate(self, timeout=None):
                return ("", "boom")

        with patch.object(runner.subprocess, "Popen", side_effect=FailPopen):
            rc = runner.run_prefetch("morning-catchup")

        self.assertEqual(rc, 1)
        self.assertEqual(len(spawned_cmds), 2)
        self.assertIn("--session", spawned_cmds[1])
        self.assertIn("premarket", spawned_cmds[1])
        self.assertIn("raw-fetch", spawned_cmds[1])

        # Verify run_bot_mode(..., "send") prints final non-empty run.log line on rc=0
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            bot_dir = troot / "github-hn-bot"
            (bot_dir / "logs").mkdir(parents=True)
            (bot_dir / "github_hn_report.py").write_text("# stub\n", encoding="utf-8")
            (bot_dir / "logs" / "run.log").write_text(
                "2026-12-01 09:00  [OK]  old\n2026-12-02 09:05  [OK]  fresh line\n\n",
                encoding="utf-8",
            )
            fake_proc = MagicMock(returncode=0)
            buf = io.StringIO()
            with patch.object(runner.subprocess, "run", return_value=fake_proc), \
                 redirect_stdout(buf):
                rc_send = runner.run_bot_mode("github-hn", "send", repo_root=troot)
            self.assertEqual(rc_send, 0)
            self.assertEqual(buf.getvalue().strip(), "2026-12-02 09:05  [OK]  fresh line")

        # Verify CLI routing for `render <bot>` and `<bot> render`
        with patch.object(runner, "run_bot_mode", return_value=0) as mock_run_mode:
            self.assertEqual(runner.main(["render", "a-share", "premarket"]), 0)
            mock_run_mode.assert_called_once_with("a-share", "render", ["premarket"])

        with patch.object(runner, "run_bot_mode", return_value=0) as mock_run_mode2:
            self.assertEqual(runner.main(["github-hn", "render", "weekly"]), 0)
            mock_run_mode2.assert_called_once_with("github-hn", "render", ["weekly"])

    def test_raw_fetch_writes_cache_and_emits_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            # 1. github-hn raw-fetch requests limit=12 and writes raw_cache.json
            gh_cache = tdir / "gh_raw_cache.json"
            buf_gh = io.StringIO()
            with patch.object(ghr, "RAW_CACHE", gh_cache), \
                 patch.object(ghr, "LOG_FILE", tdir / "gh_run.log"), \
                 patch.object(ghr, "SEEN_HISTORY", tdir / "gh_seen.json"), \
                 patch.object(ghr, "already_ran_today", return_value=False), \
                 patch.object(ghr, "_proxy_ok", return_value=True), \
                 patch.object(ghr.sources, "fetch_github_trending", return_value={"since": "daily", "url": "https://github.com/trending?since=daily", "repos": [{"rank": 1, "repo": "a/b", "url": "https://github.com/a/b", "language": "Py", "total_stars": "10", "forks": "1", "period_stars": "5", "description": "d", "readme_excerpt": "", "prev_date": None}]}), \
                 patch.object(ghr.sources, "fetch_hn_top8", return_value={"items": [], "raw_count": 0}) as mock_hn, \
                 redirect_stdout(buf_gh):
                rc_gh = ghr.run_raw_fetch(since_override="daily")
            self.assertEqual(rc_gh, 0)
            self.assertIn("=== RAW_FETCH_OK ===", buf_gh.getvalue())
            self.assertEqual(mock_hn.call_args.kwargs["limit"], 12)
            self.assertTrue(gh_cache.is_file())

            # 2. ai-builder raw-fetch writes raw_cache.json without reading ledger
            br_cache = tdir / "br_raw_cache.json"
            buf_br = io.StringIO()
            now_utc = datetime.now(timezone.utc)
            fake_rows = [{"id": 1, "handle": "a", "name": "A", "bio": "", "url": "https://x.com/a/status/1", "text": "hi", "createdAt": now_utc.isoformat(), "likes": 10, "retweets": 1, "replies": 0, "quotes": 0, "heat_score": 13, "isQuote": False, "has_article": False, "article_title": "", "article_full_text": "", "ext_urls": [], "qt_url": "", "ext_excerpts": [], "top_replies": [], "is_repeat_ext": False, "is_icymi": False}]
            fake_stats = {"backend": "twitterapi.io", "list_id": 123, "scanned": 1, "builders": 1, "dropped_rt": 0, "dropped_reply": 0, "dropped_old": 0, "dropped_dup": 0, "dropped_cap": 0, "enriched_articles": 0, "enriched_blogs": 0, "enriched_replies": 0, "fetched_at": now_utc}
            with patch.object(br, "RAW_CACHE", br_cache), \
                 patch.object(br, "LOG_FILE", tdir / "br_run.log"), \
                 patch.object(br, "SENT_URLS", tdir / "br_sent.json"), \
                 patch.object(br, "already_ran_today", return_value=False), \
                 patch.object(br, "_proxy_ok", return_value=True), \
                 patch.dict(os.environ, {"X_LIST_ID": "123", "TWITTERAPI_IO_KEY": "k"}), \
                 patch.object(br, "_fetch_x_list_twitterapi", return_value=(fake_rows, fake_stats)), \
                 patch.object(br, "load_daily_ledger", side_effect=AssertionError("raw-fetch must not read ledger")), \
                 redirect_stdout(buf_br):
                rc_br = br.run_raw_fetch()
            self.assertEqual(rc_br, 0)
            self.assertIn("=== RAW_FETCH_OK ===", buf_br.getvalue())
            self.assertTrue(br_cache.is_file())

            # 3. a-share raw-fetch writes raw_cache_premarket.json without reading US report
            cn_logs = tdir / "cn_logs"
            cn_logs.mkdir()
            today_str = datetime.now().strftime("%Y-%m-%d")
            sample_payload = _make_sample_a_share_payload(today_str)
            buf_cn = io.StringIO()
            with patch.object(asr, "BASE", tdir), \
                 patch.object(asr, "LOG_FILE", cn_logs / "run.log"), \
                 patch.object(asr, "_session_raw_cache_path", return_value=cn_logs / "raw_cache_premarket.json"), \
                 patch.object(asr, "_collect_raw_payload", return_value=(sample_payload, 0)), \
                 patch.object(asr, "_load_latest_us_report", side_effect=AssertionError("raw-fetch must not read US report")), \
                 patch.dict(os.environ, {"FORCE_RUN": "1"}), \
                 redirect_stdout(buf_cn):
                rc_cn = asr.run_raw_fetch("premarket")
            self.assertEqual(rc_cn, 0)
            self.assertIn("=== RAW_FETCH_OK ===", buf_cn.getvalue())
            self.assertTrue((cn_logs / "raw_cache_premarket.json").is_file())

    def test_cli_delegates_to_configured_interpreter_and_preserves_child_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bot_dir = root / "a-share-bot"
            bot_dir.mkdir()
            script = bot_dir / "a_share_report.py"
            script.touch()
            with patch.object(runner, "build_bot_env", return_value={"BOT_PYTHON": "custom-python"}), \
                 patch.object(runner.subprocess, "run", return_value=MagicMock(returncode=7)) as child:
                result = runner.run_bot_mode("a-share-bot", "fetch", ["premarket"], repo_root=root)
            self.assertEqual(result, 7)
            self.assertEqual(child.call_args.args[0], [
                "custom-python", str(script), "--mode", "fetch", "--session", "premarket",
            ])
            self.assertEqual(child.call_args.kwargs["cwd"], str(bot_dir))
            self.assertEqual(child.call_args.kwargs["env"]["PYTHONUTF8"], "1")

    def test_prepare_bot_invocation_async_notion_flag_sets_env_and_strips_arg(self):
        import run as runner

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            news_dir = troot / "AI Daily News Bot"
            news_dir.mkdir(parents=True)
            (news_dir / "daily_report.py").write_text("# stub\n", encoding="utf-8")

            with patch.dict(os.environ, {"BOT_ASYNC_NOTION": ""}, clear=False):
                prepared = runner._prepare_bot_invocation(
                    "ai-news",
                    "send",
                    ["--async-notion"],
                    repo_root=troot,
                )
            self.assertIsNotNone(prepared)
            _, _, cmd, env = prepared
            self.assertEqual(env.get("BOT_ASYNC_NOTION"), "1")
            self.assertNotIn("--async-notion", cmd)

    def test_builder_reply_conversation_id_render_cap_backfill_and_empty_cache_cleanup(self):
        br = _load_module("test_pf_audit_builder", BOTS_DIR / "ai-builder-bot", "builder_report.py")

        replies_resp = {
            "tweets": [
                {
                    "id": "201",
                    "isReply": True,
                    "conversationId": "100",
                    "likeCount": 12,
                    "replyCount": 1,
                    "text": "Good thread insight with real benchmarks and reproducible latency",
                    "author": {"userName": "bob", "name": "Bob"},
                },
                {
                    "id": "202",
                    "isReply": True,
                    "conversationId": "999",
                    "likeCount": 50,
                    "replyCount": 5,
                    "text": "Unrelated thread noise with plenty of characters to pass filter",
                    "author": {"userName": "carol", "name": "Carol"},
                },
            ],
            "has_next_page": False,
        }
        mock_replies_resp = MagicMock(status_code=200)
        mock_replies_resp.json.return_value = replies_resp
        with patch.object(br, "_twitterapi_get", return_value=mock_replies_resp):
            top_reps = br._fetch_tweet_top_replies("200", "alice", "api-key", conversation_id="100")
        self.assertEqual([r["handle"] for r in top_reps], ["bob"])

        def _row(tid: int, handle: str, likes: int, *, enriched: bool = False):
            return {
                "id": tid,
                "conversation_id": str(tid),
                "handle": handle,
                "name": handle,
                "bio": "builder",
                "date": "12-12 08:00",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "url": f"https://x.com/{handle.lower()}/status/{tid}",
                "text": f"Post {tid}",
                "likes": likes,
                "replies": 5,
                "retweets": 2,
                "quotes": 1,
                "heat_score": float(likes),
                "has_article": enriched,
                "isQuote": False,
                "article_title": "Art" if enriched else "",
                "article_full_text": "Full article text" if enriched else "",
                "ext_excerpts": [("https://example.com/blog", "excerpt")] if enriched else [],
                "top_replies": [{"handle": "bob", "likes": 5, "replies": 1, "text": "nice"}] if enriched else [],
                "urls": [],
            }

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            logs = bdir / "logs"
            logs.mkdir()
            raw_cache = logs / "raw_cache.json"
            raw_cache.write_text('{"stale": true}', encoding="utf-8")
            last_ctx = logs / "last_context.txt"
            fetch_meta = logs / "fetch_meta.json"
            sent_urls = logs / "sent_urls.json"
            raw_rows = [
                _row(1001, "Alice", 500, enriched=True),
                _row(1002, "Alice", 400, enriched=False),
                _row(1003, "alice", 300, enriched=False),
                _row(1004, "alice", 200, enriched=False),
            ]
            raw_stats = {
                "list_id": "12345",
                "fetched_at": datetime.now(timezone.utc),
                "builders": 2,
                "scanned": 10,
                "dropped_rt": 0,
                "dropped_reply": 0,
                "dropped_old": 0,
                "dropped_dup": 0,
                "dropped_cap": 0,
                "enriched_articles": 1,
                "enriched_blogs": 1,
                "enriched_replies": 1,
                "window_h": 24,
            }
            with patch.object(br, "BASE", bdir), \
                 patch.object(br, "LOG_FILE", logs / "run.log"), \
                 patch.object(br, "JSONL_FILE", logs / "run.jsonl"), \
                 patch.object(br, "RAW_CACHE", raw_cache), \
                 patch.object(br, "LAST_CONTEXT", last_ctx), \
                 patch.object(br, "FETCH_META", fetch_meta), \
                 patch.object(br, "SENT_URLS", sent_urls), \
                 patch.object(br, "write_log"), \
                 patch.object(br, "_load_plist_env_if_needed"), \
                 patch.object(br, "_proxy_ok", return_value=True), \
                 patch.object(br, "already_ran_today", return_value=False), \
                 patch.object(br, "_parse_list_id", return_value="12345"), \
                 patch.object(br, "PER_BUILDER_CAP", 2), \
                 patch.dict(os.environ, {"FORCE_RUN": ""}, clear=False):
                with patch.object(br, "_fetch_x_list", return_value=([], dict(raw_stats))):
                    buf_empty = io.StringIO()
                    with redirect_stdout(buf_empty):
                        rc_empty = br.run_raw_fetch()
                self.assertEqual(rc_empty, 0)
                self.assertIn("=== NO_TWEETS ===", buf_empty.getvalue())
                self.assertFalse(raw_cache.exists())

                with patch.object(br, "_fetch_x_list", return_value=(raw_rows, dict(raw_stats))) as mock_fetch:
                    buf_raw = io.StringIO()
                    with redirect_stdout(buf_raw):
                        rc_raw = br.run_raw_fetch()
                self.assertEqual(rc_raw, 0)
                self.assertEqual(mock_fetch.call_args.kwargs["per_builder_cap"], 4)

                with patch.object(
                    br,
                    "load_daily_ledger",
                    return_value={"urls": set(), "x_status_ids": {"1001"}, "titles": set(), "date": datetime.now().strftime("%Y-%m-%d")},
                ):
                    buf_ren = io.StringIO()
                    with redirect_stdout(buf_ren):
                        rc_ren = br.run_render()
                self.assertEqual(rc_ren, 0)
                meta = json.loads(fetch_meta.read_text(encoding="utf-8"))["metrics"]
                self.assertEqual(meta["tweets"], 2)
                self.assertEqual(meta["builders"], 1)
                self.assertEqual(meta["dropped_dup"], 1)
                self.assertEqual(meta["dropped_cap"], 1)
                self.assertEqual(meta["enriched_articles"], 0)
                self.assertEqual(meta["enriched_blogs"], 0)
                self.assertEqual(meta["enriched_replies"], 0)


if __name__ == "__main__":
    unittest.main()
