"""Offline characterization tests for AI 3-in-1 fetch/gather pipelines."""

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

import feedparser

SHARED_DIR = Path(__file__).resolve().parent.parent
BOTS_DIR = SHARED_DIR.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import bot_utils  # noqa: E402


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
    gh_sources = _load_module("char_github_hn_sources", gh_dir, "sources.py")
    sys.modules["sources"] = gh_sources
    try:
        return _load_module("char_github_hn_report", gh_dir, "github_hn_report.py")
    finally:
        if prev_sources is None:
            sys.modules.pop("sources", None)
        else:
            sys.modules["sources"] = prev_sources


dr = _load_module("char_ai_daily_report", BOTS_DIR / "AI Daily News Bot", "daily_report.py")
br = _load_module("char_ai_builder_report", BOTS_DIR / "ai-builder-bot", "builder_report.py")
ghr = _load_github_hn_module()


class TestAIDailyFetchCharacterization(unittest.TestCase):
    def test_fetch_tldr_parses_article_cards_and_strips_read_time(self):
        now_utc = datetime.now(timezone.utc)
        recent_struct = (now_utc - timedelta(hours=2)).timetuple()
        ai_issue = feedparser.util.FeedParserDict({
            "link": "https://tldr.tech/ai/2026-12-01",
            "published_parsed": recent_struct,
        })
        parsed_ai = feedparser.util.FeedParserDict({"entries": [ai_issue]})
        parsed_tech = feedparser.util.FeedParserDict({"entries": []})

        tldr_html = (
            '<article><a href="https://promo.example.com/ad?utm_source=tldr">'
            "<h3>Sponsor Pitch (Sponsor)</h3></a><div>Promo text.</div></article>"
            '<article><a href="https://openai.com/x?utm_source=tldr">'
            "<h3>Model Release (4 minute read)</h3></a><div>Summary text.</div></article>"
        )

        mock_resp = MagicMock(status_code=200, content=b"<rss/>")
        mock_resp.raise_for_status.return_value = None

        with patch.object(bot_utils, "get_thread_session", return_value=MagicMock(**{"get.return_value": mock_resp})), \
             patch.object(feedparser, "parse", side_effect=[parsed_ai, parsed_tech]), \
             patch.object(dr, "_fetch_tldr_page", return_value=tldr_html):
            items = dr.fetch_tldr()

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Model Release")
        self.assertEqual(items[0].link, "https://openai.com/x")
        self.assertIn("Summary text.", items[0].summary)

    def test_build_ai_context_preserves_tldr_first_dedup_and_drops_sent_or_stale(self):
        now_utc = datetime.now(timezone.utc)
        fresh_ts = (now_utc - timedelta(hours=1)).timetuple()
        stale_ts = (now_utc - timedelta(hours=40)).timetuple()
        today_iso = now_utc.strftime("%Y-%m-%d")

        entries = [
            feedparser.util.FeedParserDict({
                "title": "Model Release",
                "link": "https://openai.com/x",
                "summary": "TLDR curated summary",
                "published_parsed": fresh_ts,
                "__src": "tldr.tech",
                "__window_h": 48,
            }),
            feedparser.util.FeedParserDict({
                "title": "Model Release Duplicate",
                "link": "https://openai.com/x?utm_source=tc",
                "summary": "TC duplicate summary",
                "published_parsed": fresh_ts,
                "__src": "techcrunch.com",
                "__window_h": 24,
            }),
            feedparser.util.FeedParserDict({
                "title": "Already Sent News",
                "link": "https://already-sent.example.com/story",
                "summary": "Already sent summary",
                "published_parsed": fresh_ts,
                "__src": "techcrunch.com",
                "__window_h": 24,
            }),
            feedparser.util.FeedParserDict({
                "title": "Stale News",
                "link": "https://the-decoder.com/old-story",
                "summary": "Stale summary",
                "published_parsed": stale_ts,
                "__src": "the-decoder.com",
                "__window_h": 24,
            }),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sent_file = tdir / "sent_urls.json"
            sent_file.write_text(
                json.dumps({bot_utils.url_key("https://already-sent.example.com/story"): today_iso}),
                encoding="utf-8",
            )
            with patch.object(dr, "SENT_URLS", sent_file), \
                 patch.object(dr, "fetch_article_text", return_value=""):
                context, kept_per_source, drops = dr.build_ai_context(entries)

        self.assertEqual(kept_per_source, {"tldr.tech": 1})
        self.assertEqual(drops, {"dup": 1, "already_sent": 1, "stale": 1, "promo": 0})
        self.assertIn("[原始英文标题] Model Release", context)
        self.assertIn("[链接] https://openai.com/x", context)
        self.assertIn("TLDR curated summary", context)
        self.assertNotIn("TC duplicate summary", context)
        self.assertNotIn("Already Sent News", context)
        self.assertNotIn("Stale News", context)

    def test_full_newsletter_still_includes_and_counts_later_sources(self):
        stamp = datetime.now(timezone.utc).timetuple()
        entries = [
            feedparser.util.FeedParserDict({
                "__src": src, "title": f"{src} story {i}",
                "link": f"https://{src}/story/{i}", "published_parsed": stamp,
            })
            for src, count in (("tldr.tech", 35), ("therobotreport.com", 3), ("arstechnica.com", 2))
            for i in range(count)
        ]
        with patch.object(dr, "load_sent_urls", return_value={}), \
             patch.object(dr, "fetch_article_text", return_value="") as article:
            context, kept, drops = dr.build_ai_context(entries)
        self.assertEqual(kept, {"tldr.tech": 35, "therobotreport.com": 3, "arstechnica.com": 2})
        self.assertEqual(sum(drops.values()), 0)
        self.assertEqual(article.call_count, 28)
        self.assertIn("arstechnica.com story 1", context)
        self.assertIn("therobotreport.com story 2", context)

    def test_run_fetch_happy_path_writes_fetch_meta_and_last_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            log_file = tdir / "run.log"
            fetch_meta = tdir / "fetch_meta.json"
            last_context = tdir / "last_context.txt"
            ledger_file = tdir / "daily_topic_ledger.json"

            ai_ctx = (
                "[原始英文标题] Test AI Launch\n"
                "[链接] https://openai.com/x\n"
                "[来源域名] https://openai.com/x\n"
                "[正文/摘要（摘要）] Concise summary.\n----"
            )
            fake_stats = {"tldr.tech": {"fetched": 1, "kept": 1}, "wired.com": {"fetched": 2, "kept": 0}}

            buf = io.StringIO()
            with patch.object(dr, "LOG_FILE", log_file), \
                 patch.object(dr, "FETCH_META", fetch_meta), \
                 patch.object(dr, "LAST_CONTEXT", last_context), \
                 patch.object(dr, "write_log", MagicMock()), \
                 patch.object(dr, "already_ran_today", return_value=False), \
                 patch.object(dr, "_proxy_ok", return_value=True), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.object(dr, "fetch_news", return_value=(ai_ctx, 3, 1, ["wired.com"], fake_stats, {})), \
                 redirect_stdout(buf):
                rc = dr.run_fetch()

            self.assertEqual(rc, 0)
            self.assertIn("=== FETCH_OK ===", buf.getvalue())
            self.assertTrue(fetch_meta.exists())
            meta = json.loads(fetch_meta.read_text(encoding="utf-8"))
            self.assertEqual(meta["kind"], "daily")
            self.assertEqual(meta["metrics"]["rss_fetched"], 3)
            self.assertEqual(meta["metrics"]["rss_kept"], 1)
            self.assertEqual(meta["metrics"]["rss_zero_sources"], ["wired.com"])
            self.assertTrue(last_context.exists())
            saved = last_context.read_text(encoding="utf-8")
            self.assertIn("=== FETCH_OK ===", saved)
            self.assertIn("=== CONTEXT_BEGIN ===", saved)
            self.assertIn("=== CONTEXT_END ===", saved)
            self.assertIn("[原始英文标题] Test AI Launch", saved)


class TestAIBuilderFetchCharacterization(unittest.TestCase):
    def test_fetch_x_list_twitterapi_ranks_dedups_and_enriches(self):
        now_utc = datetime.now(timezone.utc)
        fresh_iso = (now_utc - timedelta(hours=1)).isoformat()

        tweets_payload = {
            "tweets": [
                {
                    "id": "1002",
                    "createdAt": fresh_iso,
                    "text": "ICYMI: earlier thread on training recipes",
                    "likeCount": 700,
                    "replyCount": 12,
                    "retweetCount": 20,
                    "quoteCount": 2,
                    "author": {"userName": "bob", "name": "Bob"},
                    "entities": {"urls": []},
                },
                {
                    "id": "1001",
                    "createdAt": fresh_iso,
                    "text": "New post with X Article and blog https://t.co/blog1",
                    "likeCount": 400,
                    "replyCount": 60,
                    "retweetCount": 30,
                    "quoteCount": 10,
                    "author": {"userName": "alice", "name": "Alice"},
                    "article": {"title": "Deep Agent Notes"},
                    "entities": {
                        "urls": [
                            {
                                "url": "https://t.co/blog1",
                                "expanded_url": "https://alice.dev/agent-notes",
                            }
                        ]
                    },
                },
                {
                    "id": "1003",
                    "createdAt": fresh_iso,
                    "text": "Duplicate tweet already in today ledger",
                    "likeCount": 200,
                    "replyCount": 5,
                    "retweetCount": 3,
                    "quoteCount": 0,
                    "author": {"userName": "carol", "name": "Carol"},
                    "entities": {"urls": []},
                },
                {
                    "id": "1004",
                    "createdAt": fresh_iso,
                    "text": "RT @alice: amplifying",
                    "likeCount": 5,
                    "replyCount": 0,
                    "retweetCount": 0,
                    "quoteCount": 0,
                    "author": {"userName": "dave", "name": "Dave"},
                    "entities": {"urls": []},
                },
            ],
            "has_next_page": False,
        }
        list_resp = MagicMock(status_code=200)
        list_resp.json.return_value = tweets_payload

        fake_replies = [
            {
                "handle": "ext_eng",
                "name": "Ext Eng",
                "likes": 45,
                "replies": 3,
                "is_author": False,
                "text": "Real production latency numbers look promising.",
                "url": "https://x.com/ext_eng/status/9001",
            }
        ]

        with patch.object(br, "_twitterapi_get", return_value=list_resp), \
             patch.object(br, "_fetch_twitterapi_article", return_value=("Deep Agent Notes", "Full X article paragraph.")), \
             patch.object(br, "_fetch_tweet_top_replies", return_value=fake_replies), \
             patch.object(br, "fetch_article_text", return_value="External blog full content " * 10):
            rows, stats = br._fetch_x_list_twitterapi(
                123456,
                sent_before=set(),
                api_key="fake-key",
                ledger_x_ids={"1003"},
                enrich_details=True,
            )

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], 1001)
        self.assertEqual(rows[0]["handle"], "alice")
        self.assertEqual(rows[0]["article_full_text"], "Full X article paragraph.")
        self.assertEqual(len(rows[0]["top_replies"]), 1)
        self.assertEqual(len(rows[0]["ext_excerpts"]), 1)
        self.assertEqual(rows[1]["id"], 1002)
        self.assertTrue(rows[1]["is_icymi"])
        self.assertEqual(stats["dropped_dup"], 1)
        self.assertEqual(stats["dropped_rt"], 1)
        self.assertEqual(stats["enriched_articles"], 1)
        self.assertEqual(stats["enriched_replies"], 1)
        self.assertEqual(stats["enriched_blogs"], 1)

        rendered = br._format_context(rows, stats)
        self.assertIn("疑似 ICYMI", rendered)
        self.assertIn("Full X article paragraph.", rendered)

    def test_gather_integrates_ledger_and_sent_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sent_file = tdir / "sent_urls.json"
            ledger_file = tdir / "daily_topic_ledger.json"
            today_iso = datetime.now().strftime("%Y-%m-%d")

            bot_utils.record_daily_ledger(
                "🤖 AI 产业日报",
                f'<b>📋 AI 产业日报 · {today_iso}</b>\n<a href="https://x.com/u/status/555"><b>前序热点</b></a>',
                date_str=today_iso,
                ledger_path=ledger_file,
            )
            sent_file.write_text(
                json.dumps({bot_utils.url_key("https://x.com/u/status/444"): today_iso}),
                encoding="utf-8",
            )

            now_utc = datetime.now(timezone.utc)
            fake_rows = [
                {
                    "id": 777,
                    "handle": "alice",
                    "name": "Alice",
                    "bio": "Researcher",
                    "url": "https://x.com/alice/status/777",
                    "text": "Fresh builder launch",
                    "createdAt": now_utc.isoformat(),
                    "likes": 120,
                    "retweets": 10,
                    "replies": 8,
                    "quotes": 2,
                    "isQuote": False,
                    "has_article": False,
                    "is_repeat_ext": False,
                    "is_icymi": False,
                    "heat_score": 262,
                }
            ]
            fake_stats = {
                "backend": "twitterapi.io",
                "list_id": 98765,
                "scanned": 10,
                "builders": 1,
                "dropped_rt": 0,
                "dropped_reply": 0,
                "dropped_old": 0,
                "dropped_dup": 2,
                "dropped_cap": 0,
                "enriched_articles": 0,
                "enriched_blogs": 0,
                "enriched_replies": 0,
                "fetched_at": now_utc,
            }

            with patch.object(br, "SENT_URLS", sent_file), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.dict(os.environ, {"X_LIST_ID": "98765", "TWITTERAPI_IO_KEY": "fake-key", "REPORT_DATE": today_iso}), \
                 patch.object(br, "_fetch_x_list_twitterapi", return_value=(fake_rows, fake_stats)) as mock_fetch:
                context, metrics = br.gather()

            mock_fetch.assert_called_once()
            call_args = mock_fetch.call_args
            self.assertEqual(call_args.args[0], 98765)
            self.assertIn(bot_utils.url_key("https://x.com/u/status/444"), call_args.args[1])
            self.assertIn(bot_utils.url_key("https://x.com/u/status/555"), call_args.args[1])
            self.assertIn("555", call_args.kwargs["ledger_x_ids"])
            self.assertEqual(metrics["tweets"], 1)
            self.assertIn("=== TODAY_LEDGER_BEGIN ===", context)
            self.assertIn("https://x.com/alice/status/777", context)

    def test_run_fetch_happy_path_and_no_tweets(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            log_file = tdir / "run.log"
            fetch_meta = tdir / "fetch_meta.json"
            last_context = tdir / "last_context.txt"
            ledger_file = tdir / "daily_topic_ledger.json"

            mock_log = MagicMock()
            buf_empty = io.StringIO()
            with patch.object(br, "LOG_FILE", log_file), \
                 patch.object(br, "FETCH_META", fetch_meta), \
                 patch.object(br, "LAST_CONTEXT", last_context), \
                 patch.object(br, "write_log", mock_log), \
                 patch.object(br, "already_ran_today", return_value=False), \
                 patch.object(br, "_proxy_ok", return_value=True), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.object(br, "gather", return_value=("", {"tweets": 0, "builders": 0})), \
                 redirect_stdout(buf_empty):
                rc_empty = br.run_fetch()

            self.assertEqual(rc_empty, 0)
            self.assertIn("=== NO_TWEETS ===", buf_empty.getvalue())
            mock_log.assert_called_once()
            self.assertEqual(mock_log.call_args.args[0], "WARN")
            self.assertFalse(fetch_meta.exists())

            sample_ctx = "--- 1. @alice（Alice｜AI）\n[原推] https://x.com/alice/status/1001"
            sample_metrics = {"source_mode": "x_list", "list_id": 123, "tweets": 2, "builders": 2}
            buf_ok = io.StringIO()
            with patch.object(br, "LOG_FILE", log_file), \
                 patch.object(br, "FETCH_META", fetch_meta), \
                 patch.object(br, "LAST_CONTEXT", last_context), \
                 patch.object(br, "write_log", mock_log), \
                 patch.object(br, "already_ran_today", return_value=False), \
                 patch.object(br, "_proxy_ok", return_value=True), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.object(br, "gather", return_value=(sample_ctx, sample_metrics)), \
                 redirect_stdout(buf_ok):
                rc_ok = br.run_fetch()

            self.assertEqual(rc_ok, 0)
            self.assertIn("=== FETCH_OK ===", buf_ok.getvalue())
            self.assertTrue(fetch_meta.exists())
            meta = json.loads(fetch_meta.read_text(encoding="utf-8"))
            self.assertEqual(meta["metrics"]["tweets"], 2)
            self.assertIn("builder 2 位 / 推文 2 条", meta["log_summary"])
            self.assertTrue(last_context.exists())
            saved = last_context.read_text(encoding="utf-8")
            self.assertIn("=== FETCH_OK ===", saved)
            self.assertIn("=== CONTEXT_BEGIN ===", saved)
            self.assertIn("=== CONTEXT_END ===", saved)
            self.assertIn("@alice", saved)


class TestGitHubHNFetchCharacterization(unittest.TestCase):
    def test_run_fetch_daily_and_weekly_markers_and_single_source_degradation(self):
        fake_repo = {
            "rank": 1,
            "repo": "acme/fresh-agent",
            "url": "https://github.com/acme/fresh-agent",
            "language": "Python",
            "total_stars": "4,200",
            "forks": "300",
            "period_stars": "810 stars today",
            "description": "Fast local agent runner",
            "readme_excerpt": "Quick start guide.",
            "source_tag": "Daily",
            "prev_date": None,
        }
        fake_hn = {
            "title": "Open Rust Kernel Driver",
            "url": "https://example.com/rust-driver",
            "hn_url": "https://news.ycombinator.com/item?id=5001",
            "badge": "Best",
            "points": 410,
            "num_comments": 195,
            "author": "alice",
            "article_excerpt": "Driver details.",
            "top_comments": ["[alice] Works well in testing."],
            "prev_date": None,
            "in_today_ledger": False,
        }

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            log_file = tdir / "run.log"
            fetch_meta = tdir / "fetch_meta.json"
            last_context = tdir / "last_context.txt"
            seen_history = tdir / "seen_history.json"
            ledger_file = tdir / "daily_topic_ledger.json"

            gh_daily = {
                "since": "daily",
                "url": "https://github.com/trending?since=daily",
                "repos": [fake_repo],
                "fresh_repos": [fake_repo],
                "recurring_repos": [],
                "raw_count": 1,
            }
            gh_weekly = {
                "since": "weekly",
                "url": "https://github.com/trending?since=weekly",
                "repos": [fake_repo],
                "fresh_repos": [fake_repo],
                "recurring_repos": [],
                "raw_count": 1,
            }
            gh_empty = {
                "since": "daily",
                "url": "https://github.com/trending?since=daily",
                "repos": [],
                "fresh_repos": [],
                "recurring_repos": [],
                "raw_count": 0,
            }
            hn_non_empty = {"items": [fake_hn], "raw_count": 1}
            hn_empty = {"items": [], "raw_count": 0}

            mock_log = MagicMock()
            common_patches = [
                patch.object(ghr, "LOG_FILE", log_file),
                patch.object(ghr, "FETCH_META", fetch_meta),
                patch.object(ghr, "LAST_CONTEXT", last_context),
                patch.object(ghr, "SEEN_HISTORY", seen_history),
                patch.object(ghr, "write_log", mock_log),
                patch.object(ghr, "already_ran_today", return_value=False),
                patch.object(ghr, "_proxy_ok", return_value=True),
                patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file),
            ]

            with ExitStack() as stack:
                for p in common_patches:
                    stack.enter_context(p)
                # 1. Daily happy path
                buf = io.StringIO()
                with patch.object(ghr.sources, "fetch_github_trending", return_value=gh_daily), \
                     patch.object(ghr.sources, "fetch_hn_top8", return_value=hn_non_empty), \
                     redirect_stdout(buf):
                    rc_daily = ghr.run_fetch(since_override="daily")
                self.assertEqual(rc_daily, 0)
                self.assertIn("=== FETCH_OK ===", buf.getvalue())
                daily_ctx = last_context.read_text(encoding="utf-8")
                self.assertIn("=== FETCH_OK ===", daily_ctx)
                self.assertIn("=== CONTEXT_BEGIN ===", daily_ctx)
                self.assertIn("[GitHub 新星 #1] acme/fresh-agent", daily_ctx)
                self.assertIn("[HN #1] Open Rust Kernel Driver", daily_ctx)
                self.assertEqual(json.loads(fetch_meta.read_text(encoding="utf-8"))["metrics"]["since"], "daily")

                # 2. Weekly happy path
                buf_w = io.StringIO()
                with patch.object(ghr.sources, "fetch_github_trending", return_value=gh_weekly), \
                     patch.object(ghr.sources, "fetch_hn_top8", return_value=hn_non_empty), \
                     redirect_stdout(buf_w):
                    rc_weekly = ghr.run_fetch(since_override="weekly")
                self.assertEqual(rc_weekly, 0)
                self.assertIn("=== WEEKLY_OK ===", buf_w.getvalue())
                weekly_ctx = last_context.read_text(encoding="utf-8")
                self.assertIn("=== WEEKLY_OK ===", weekly_ctx)
                self.assertIn("=== CONTEXT_BEGIN ===", weekly_ctx)
                self.assertIn("GitHub Weekly", weekly_ctx)
                self.assertEqual(json.loads(fetch_meta.read_text(encoding="utf-8"))["metrics"]["since"], "weekly")

                # 3. Single-source degradation (GitHub empty, HN succeeds)
                mock_log.reset_mock()
                buf_deg = io.StringIO()
                with patch.object(ghr.sources, "fetch_github_trending", return_value=gh_empty), \
                     patch.object(ghr.sources, "fetch_hn_top8", return_value=hn_non_empty), \
                     redirect_stdout(buf_deg):
                    rc_deg = ghr.run_fetch(since_override="daily")
                self.assertEqual(rc_deg, 0)
                self.assertIn("=== FETCH_OK ===", buf_deg.getvalue())
                deg_ctx = last_context.read_text(encoding="utf-8")
                self.assertIn("⚠️ 【单源降级声明】", deg_ctx)
                self.assertIn("[HN #1] Open Rust Kernel Driver", deg_ctx)
                self.assertTrue(any(c.args[0] == "WARN" for c in mock_log.call_args_list))

                # 4. Both empty -> NO_DATA
                mock_log.reset_mock()
                buf_nodata = io.StringIO()
                with patch.object(ghr.sources, "fetch_github_trending", return_value=gh_empty), \
                     patch.object(ghr.sources, "fetch_hn_top8", return_value=hn_empty), \
                     redirect_stdout(buf_nodata):
                    rc_empty = ghr.run_fetch(since_override="daily")
                self.assertEqual(rc_empty, 0)
                self.assertIn("=== NO_DATA ===", buf_nodata.getvalue())
                self.assertIn("=== NO_DATA ===", last_context.read_text(encoding="utf-8"))
                self.assertTrue(any(c.args[0] == "WARN" for c in mock_log.call_args_list))


if __name__ == "__main__":
    unittest.main()
