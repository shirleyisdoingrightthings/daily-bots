"""Offline regression tests for report_type, business date_str alignment, and stock send gates."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime as real_datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

SHARED_DIR = Path(__file__).resolve().parent.parent
BOTS_DIR = SHARED_DIR.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import bot_utils  # noqa: E402
import notion_archive  # noqa: E402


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
        spec.loader.exec_module(mod)
        return mod
    finally:
        if added and str(bot_dir) in sys.path:
            sys.path.remove(str(bot_dir))


class _FakeDatetimeSunday(real_datetime):
    @classmethod
    def now(cls, tz=None):
        # 2026-11-15 is a Sunday (weekday() == 6)
        return cls(2026, 11, 15, 10, 0, 0)


class _FakeDatetimeNov14(real_datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 14, 15, 0, 0)


class TestExtractReportDate(unittest.TestCase):
    def test_extracts_cn_and_iso_and_ignores_builder_utc_span(self):
        self.assertEqual(
            bot_utils.extract_report_date("<b>🔥 X 热点 · 2026年11月13日</b>\n\n正文"),
            "2026-11-13",
        )
        self.assertEqual(
            bot_utils.extract_report_date(
                "<b>🛠 AI Builder 日报 · 2026-11-14</b>\n\n这批推文来自 2026-11-13 UTC，讨论热点。"
            ),
            "2026-11-14",
        )

    def test_returns_default_when_missing_or_invalid_or_only_utc_span(self):
        self.assertEqual(bot_utils.extract_report_date("无日期标题\n\n正文", default="2026-11-10"), "2026-11-10")
        self.assertIsNone(bot_utils.extract_report_date("<b>标题 · 2026-13-45</b>"))
        self.assertEqual(
            bot_utils.extract_report_date(
                "AI Builder 动态\n\n这批推文来自 2026-11-13 09:04 ~ 2026-11-14 05:19 UTC，正文。",
                default="2026-11-14",
            ),
            "2026-11-14",
        )


class TestSendXLinkedDateForwarding(unittest.TestCase):
    def test_forwards_heading_date_over_clock_and_falls_back_to_fetch_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            draft = tdir / "draft.txt"
            log_file = tdir / "run.log"
            cache_file = tdir / "pending.json"
            fetch_meta = tdir / "fetch_meta.json"
            sent_urls = tdir / "sent_urls.json"

            fetch_meta.write_text(
                json.dumps({"log_summary": "原帖 3 条", "fetch_date": "2026-11-12", "metrics": {}}),
                encoding="utf-8",
            )
            draft.write_text(
                '<b>🔥 X 热点 · 2026-11-13</b>\n\n1. 测试话题\n\n<a href="https://x.com/u/status/123">原帖</a>',
                encoding="utf-8",
            )
            write_log = MagicMock()
            save_pending = MagicMock()

            with patch.object(bot_utils, "already_ran_today", return_value=False), patch.object(
                bot_utils, "send_feishu", return_value=1
            ), patch.object(bot_utils, "record_sent_urls", return_value=1), patch.object(
                bot_utils, "record_daily_ledger"
            ), patch.object(
                bot_utils, "datetime", _FakeDatetimeNov14
            ), patch.object(
                notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/p1")
            ) as mock_archive, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc = bot_utils.send_x_linked_report(
                    draft,
                    log_file=log_file,
                    cache_file=cache_file,
                    fetch_meta=fetch_meta,
                    sent_urls=sent_urls,
                    webhook="https://hook.local",
                    write_log=write_log,
                    save_pending=save_pending,
                    link_label="原帖",
                )
            self.assertEqual(rc, 0)
            mock_archive.assert_called_once()
            self.assertEqual(mock_archive.call_args.kwargs["date_str"], "2026-11-13")

            # Fallback to fetch_meta.fetch_date when heading lacks a date
            draft.write_text(
                '<b>🛠 AI Builder 动态</b>\n\n<a href="https://x.com/u/status/456">原推</a>',
                encoding="utf-8",
            )
            with patch.object(bot_utils, "already_ran_today", return_value=False), patch.object(
                bot_utils, "send_feishu", return_value=1
            ), patch.object(bot_utils, "record_sent_urls", return_value=1), patch.object(
                bot_utils, "record_daily_ledger"
            ), patch.object(
                bot_utils, "datetime", _FakeDatetimeNov14
            ), patch.object(
                notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/p2")
            ) as mock_archive2, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc2 = bot_utils.send_x_linked_report(
                    draft,
                    log_file=log_file,
                    cache_file=cache_file,
                    fetch_meta=fetch_meta,
                    sent_urls=sent_urls,
                    webhook="https://hook.local",
                    write_log=write_log,
                    save_pending=save_pending,
                    link_label="原推",
                )
            self.assertEqual(rc2, 0)
            self.assertEqual(mock_archive2.call_args.kwargs["date_str"], "2026-11-12")


class TestGithubHnAndAiDailyAlignment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gh_mod = _load_module("test_github_hn_report_mod", BOTS_DIR / "github-hn-bot", "github_hn_report.py")
        cls.daily_mod = _load_module("test_daily_report_mod", BOTS_DIR / "AI Daily News Bot", "daily_report.py")

    def test_github_hn_since_override_and_fetch_meta_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            archive_dir = tdir / "archive"
            archive_dir.mkdir()
            draft = tdir / "draft.txt"
            log_file = tdir / "run.log"
            cache_file = tdir / "pending.json"
            fetch_meta = tdir / "fetch_meta.json"
            seen_history = tdir / "seen.json"

            ledger_file = tdir / "daily_topic_ledger.json"

            draft.write_text(
                '<b>🐙 GitHub Trending · 2026年11月14日</b>\n\n<a href="https://github.com/a/b">a/b</a>',
                encoding="utf-8",
            )
            fetch_meta.write_text(json.dumps({"metrics": {"since": "daily"}}), encoding="utf-8")

            with patch.object(self.gh_mod, "DRAFT_FILE", draft), patch.object(
                self.gh_mod, "LOG_FILE", log_file
            ), patch.object(self.gh_mod, "CACHE_FILE", cache_file), patch.object(
                self.gh_mod, "save_pending"
            ), patch.object(
                bot_utils, "DAILY_LEDGER_FILE", ledger_file
            ), patch.object(
                self.gh_mod, "FETCH_META", fetch_meta
            ), patch.object(self.gh_mod, "ARCHIVE_DIR", archive_dir), patch.object(
                self.gh_mod, "SEEN_HISTORY", seen_history
            ), patch.object(self.gh_mod, "FEISHU_WEBHOOK", "https://hook.local"), patch.object(
                self.gh_mod, "already_ran_today", return_value=False
            ), patch.object(
                self.gh_mod, "send_feishu", return_value=1
            ), patch.object(self.gh_mod, "record_seen_history", return_value=1), patch.object(
                self.gh_mod, "write_log"
            ), patch.object(
                self.gh_mod, "datetime", _FakeDatetimeNov14
            ), patch.object(
                notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/gh1")
            ) as mock_archive, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc = self.gh_mod.run_send(since_override="weekly")
            self.assertEqual(rc, 0)
            self.assertEqual(mock_archive.call_args.kwargs["report_type"], "周盘点")
            self.assertEqual(mock_archive.call_args.kwargs["date_str"], "2026-11-14")
            self.assertTrue(ledger_file.exists())
            self.assertIn("2026-11-14", json.loads(ledger_file.read_text(encoding="utf-8")))

            # Passing since_override="daily" on a mocked Sunday still produces 日报
            with patch.object(self.gh_mod, "DRAFT_FILE", draft), patch.object(
                self.gh_mod, "LOG_FILE", log_file
            ), patch.object(self.gh_mod, "CACHE_FILE", cache_file), patch.object(
                self.gh_mod, "save_pending"
            ), patch.object(
                bot_utils, "DAILY_LEDGER_FILE", ledger_file
            ), patch.object(
                self.gh_mod, "FETCH_META", fetch_meta
            ), patch.object(self.gh_mod, "ARCHIVE_DIR", archive_dir), patch.object(
                self.gh_mod, "SEEN_HISTORY", seen_history
            ), patch.object(self.gh_mod, "FEISHU_WEBHOOK", "https://hook.local"), patch.object(
                self.gh_mod, "already_ran_today", return_value=False
            ), patch.object(
                self.gh_mod, "send_feishu", return_value=1
            ), patch.object(self.gh_mod, "record_seen_history", return_value=1), patch.object(
                self.gh_mod, "write_log"
            ), patch.object(
                self.gh_mod, "datetime", _FakeDatetimeSunday
            ), patch.object(
                notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/gh2")
            ) as mock_archive2, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc2 = self.gh_mod.run_send(since_override="daily")
            self.assertEqual(rc2, 0)
            self.assertEqual(mock_archive2.call_args.kwargs["report_type"], "日报")

            # No CLI override & no date in heading: recovers both date_str and weekly from fetch_meta
            draft.write_text('<b>GitHub Weekly</b>\n<a href="https://github.com/a/b">a/b</a>', encoding="utf-8")
            fetch_meta.write_text(
                json.dumps({"date_str": "2026-11-09", "metrics": {"since": "weekly"}}),
                encoding="utf-8",
            )
            with patch.object(self.gh_mod, "DRAFT_FILE", draft), patch.object(
                self.gh_mod, "LOG_FILE", log_file
            ), patch.object(self.gh_mod, "CACHE_FILE", cache_file), patch.object(
                self.gh_mod, "save_pending"
            ), patch.object(
                bot_utils, "DAILY_LEDGER_FILE", ledger_file
            ), patch.object(
                self.gh_mod, "FETCH_META", fetch_meta
            ), patch.object(self.gh_mod, "ARCHIVE_DIR", archive_dir), patch.object(
                self.gh_mod, "SEEN_HISTORY", seen_history
            ), patch.object(self.gh_mod, "FEISHU_WEBHOOK", "https://hook.local"), patch.object(
                self.gh_mod, "already_ran_today", return_value=False
            ), patch.object(
                self.gh_mod, "send_feishu", return_value=1
            ), patch.object(self.gh_mod, "record_seen_history", return_value=1), patch.object(
                self.gh_mod, "write_log"
            ), patch.object(
                self.gh_mod, "datetime", _FakeDatetimeNov14
            ), patch.object(
                notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/gh3")
            ) as mock_archive3, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc3 = self.gh_mod.run_send()
            self.assertEqual(rc3, 0)
            self.assertEqual(mock_archive3.call_args.kwargs["date_str"], "2026-11-09")
            self.assertEqual(mock_archive3.call_args.kwargs["report_type"], "周盘点")
            self.assertTrue((archive_dir / "2026-11-09.txt").exists())

    def test_daily_report_forwards_business_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            draft = tdir / "draft.txt"
            log_file = tdir / "run.log"
            cache_file = tdir / "pending.json"
            fetch_meta = tdir / "fetch_meta.json"
            sent_urls = tdir / "sent_urls.json"

            fetch_meta.write_text(
                json.dumps({"log_summary": "抓取5条 → 保留2条", "fetch_date": "2026-11-12", "metrics": {}}),
                encoding="utf-8",
            )
            draft.write_text(
                '<b>📋 AI 产业日报 · 2026-11-13</b>\n\n<a href="https://a.com"><b>标题</b></a>',
                encoding="utf-8",
            )
            with patch.object(self.daily_mod, "LOG_FILE", log_file), patch.object(
                self.daily_mod, "CACHE_FILE", cache_file
            ), patch.object(self.daily_mod, "save_pending"), patch.object(
                self.daily_mod, "record_daily_ledger"
            ), patch.object(self.daily_mod, "FETCH_META", fetch_meta), patch.object(
                self.daily_mod, "SENT_URLS", sent_urls
            ), patch.object(self.daily_mod, "FEISHU_WEBHOOK", "https://hook.local"), patch.object(
                self.daily_mod, "already_ran_today", return_value=False
            ), patch.object(
                self.daily_mod, "send_report", return_value=1
            ), patch.object(self.daily_mod, "record_sent_urls", return_value=1), patch.object(
                self.daily_mod, "write_log"
            ), patch.object(
                self.daily_mod, "datetime", _FakeDatetimeNov14
            ), patch.object(
                notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/ai1")
            ) as mock_archive, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc = self.daily_mod.run_send(draft)
            self.assertEqual(rc, 0)
            self.assertEqual(mock_archive.call_args.kwargs["date_str"], "2026-11-13")


class TestStockSendGatesAndSanitization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.us_mod = _load_module("test_us_stock_report_mod", BOTS_DIR / "us stock bot", "stock_report.py")
        cls.cn_mod = _load_module("test_a_share_report_gate_mod", BOTS_DIR / "a-share-bot", "a_share_report.py")

    def test_us_stock_send_blocks_mismatched_draft_and_sanitizes_notion_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            dm = tdir / "report_market.txt"
            dn = tdir / "report_news.txt"
            meta = tdir / "fetch_meta.json"
            meta.write_text(json.dumps({
                "session": "2026-11-13",
                "snapshot": {"session": "2026-11-13", "indices": "标普 500"},
            }), encoding="utf-8")
            # Wrong title marker should be rejected by freshness/identity gate
            dm.write_text("<b>错误标题 · 2026-11-13</b>\n正文", encoding="utf-8")
            dn.write_text('<b>📋 美股要闻 · 2026-11-13</b>\n<a href="https://cnbc.com/1">n</a>', encoding="utf-8")
            with patch.object(self.us_mod, "DRAFT_MARKET", dm), patch.object(
                self.us_mod, "DRAFT_NEWS", dn
            ), patch.object(self.us_mod, "LOG_FILE", tdir / "run.log"), patch.object(
                self.us_mod, "FETCH_META", meta
            ), patch.object(
                self.us_mod, "FEISHU_WEBHOOK", "https://hook.local"
            ), patch.object(self.us_mod, "already_ran_today", return_value=False), patch.object(
                self.us_mod, "write_log"
            ) as mock_log, patch.dict(os.environ, {"FORCE_RUN": ""}):
                rc_bad = self.us_mod.run_send()
            self.assertEqual(rc_bad, 1)
            self.assertIn("身份标识", str(mock_log.call_args))

            # Valid drafts with bare `< 6000` must reach archive_and_sync_notion sanitized
            dm.write_text("<b>📊 美股收盘 & 加密行情 · 2026-11-13</b>\n若标普 < 6000 则防守", encoding="utf-8")
            dn.write_text('<b>📋 美股要闻 · 2026-11-13</b>\n<a href="https://cnbc.com/1"><b>头条</b></a>', encoding="utf-8")
            ledger_file = tdir / "daily_topic_ledger.json"
            with patch.object(self.us_mod, "DRAFT_MARKET", dm), patch.object(
                self.us_mod, "DRAFT_NEWS", dn
            ), patch.object(self.us_mod, "LOG_FILE", tdir / "run.log"), patch.object(
                self.us_mod, "FETCH_META", meta
            ), patch.object(
                self.us_mod, "CACHE_FILE", tdir / "pending.json"
            ), patch.object(self.us_mod, "LAST_SESSION", tdir / ".last_session"), patch.object(
                self.us_mod, "FEISHU_WEBHOOK", "https://hook.local"
            ), patch.object(self.us_mod, "already_ran_today", return_value=False), patch.object(
                self.us_mod, "send_report", return_value=1
            ), patch.object(self.us_mod, "save_pending"), patch.object(
                self.us_mod, "record_sent_urls", return_value=1
            ), patch.object(self.us_mod, "MARKET_MEMORY", tdir / "market_memory.json"), patch.object(
                bot_utils, "DAILY_LEDGER_FILE", ledger_file
            ), patch.object(
                self.us_mod, "write_log"
            ), patch.object(
                self.us_mod, "archive_and_sync_notion", return_value={"notion_ok": True, "notion_url": "https://notion.so/us"}
            ) as mock_arch, patch.dict(os.environ, {"FORCE_RUN": "1"}):
                rc_ok = self.us_mod.run_send()
            self.assertEqual(rc_ok, 0)
            self.assertTrue(ledger_file.exists())
            ledger_data = json.loads(ledger_file.read_text(encoding="utf-8"))
            self.assertTrue(any("🗽 美股与加密" in day_bucket for day_bucket in ledger_data.values()))
            archived_text = mock_arch.call_args[0][0]
            self.assertIn("&lt; 6000", archived_text)
            self.assertEqual((tdir / ".last_session").read_text(encoding="utf-8"), "2026-11-13")
            memory = json.loads((tdir / "market_memory.json").read_text(encoding="utf-8"))
            self.assertEqual(len(memory), 1)
            self.assertEqual(memory[0]["session"], "2026-11-13")
            self.assertEqual(memory[0]["indices"], "标普 500")

    def test_news_retry_uses_original_fetch_time_and_sends_market_only_once(self):
        us = self.us_mod
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            files = {"DRAFT_MARKET": "market.txt", "DRAFT_NEWS": "news.txt",
                     "LOG_FILE": "run.log", "FETCH_META": "fetch_meta.json",
                     "CACHE_FILE": "pending.json", "LAST_SESSION": ".last_session"}
            for name, filename in files.items():
                stack.enter_context(patch.object(us, name, root / filename))
            for name in ("write_log", "save_pending", "record_sent_urls", "archive_and_sync_notion"):
                stack.enter_context(patch.object(us, name))
            stack.enter_context(patch.object(bot_utils, "DAILY_LEDGER_FILE", root / "daily_topic_ledger.json"))
            stack.enter_context(patch.object(us, "already_ran_today", return_value=False))
            stack.enter_context(patch.object(us, "FEISHU_WEBHOOK", "https://hook.local"))
            stack.enter_context(patch.object(bot_utils, "datetime", _FakeDatetimeNov14))
            stack.enter_context(patch.dict(os.environ, {"FORCE_RUN": ""}))
            recent = _FakeDatetimeNov14.now().timestamp()
            us.FETCH_META.write_text(json.dumps({"session": "2026-11-13"}), encoding="utf-8")
            market = "美股收盘 · 2026-11-13"
            news = '美股要闻 · 2026-11-13 <a href="https://example.com/n">新闻</a>'
            us.DRAFT_MARKET.write_text(market, encoding="utf-8")
            us.DRAFT_NEWS.write_text(news, encoding="utf-8")
            os.utime(us.FETCH_META, (recent - 10,) * 2)
            for path in (us.DRAFT_MARKET, us.DRAFT_NEWS):
                os.utime(path, (recent,) * 2)
            send = stack.enter_context(patch.object(us, "send_report",
                                                    side_effect=[1, RuntimeError("timeout"), 1]))
            self.assertEqual(us.run_send(), 1)
            self.assertEqual(json.loads(us.FETCH_META.read_text(encoding="utf-8"))["market_sent_session"], "2026-11-13")
            os.utime(us.FETCH_META, (recent + 30,) * 2)
            self.assertEqual(us.run_send(), 0)
            self.assertEqual([call.args[0] for call in send.call_args_list], [market, news, news])
            self.assertEqual(us.LAST_SESSION.read_text(encoding="utf-8"), "2026-11-13")

    def test_stale_fetch_and_draft_rejected_even_if_their_business_dates_match(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bot_utils, "datetime", _FakeDatetimeNov14), patch.dict(os.environ, {"FORCE_RUN": ""}):
            root = Path(tmp)
            draft, meta = root / "draft.txt", root / "fetch_meta.json"
            text = '日报 · 2026-11-13 <a href="https://example.com/n">新闻</a>'
            draft.write_text(text, encoding="utf-8")
            old = real_datetime(2026, 11, 13, 10).timestamp()
            today = _FakeDatetimeNov14.now().timestamp()
            for field, touched, written in (("fetch_date", today, today),
                                            ("session", old, old), ("session", old, today)):
                with self.subTest(field=field, draft=written):
                    meta.write_text(json.dumps({field: "2026-11-13"}), encoding="utf-8")
                    os.utime(meta, (touched,) * 2)
                    os.utime(draft, (written,) * 2)
                    ok, msg = bot_utils.validate_draft_freshness_and_identity(
                        draft, text, fetch_meta_path=meta, webhook="https://hook.local")
                    self.assertFalse(ok)
                    self.assertIn("旧稿", msg)

    def test_us_stock_send_rejects_stale_session_date_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            dm = tdir / "report_market.txt"
            dn = tdir / "report_news.txt"
            meta = tdir / "fetch_meta.json"
            meta.write_text(json.dumps({"session": "2026-11-14"}), encoding="utf-8")
            dm.write_text("<b>📊 美股收盘 & 加密行情 · 2026-11-13</b>\n旧日正文", encoding="utf-8")
            dn.write_text('<b>📋 美股要闻 · 2026-11-13</b>\n<a href="https://cnbc.com/1">n</a>', encoding="utf-8")
            with patch.object(self.us_mod, "DRAFT_MARKET", dm), patch.object(
                self.us_mod, "DRAFT_NEWS", dn
            ), patch.object(self.us_mod, "LOG_FILE", tdir / "run.log"), patch.object(
                self.us_mod, "FETCH_META", meta
            ), patch.object(
                self.us_mod, "FEISHU_WEBHOOK", "https://hook.local"
            ), patch.object(self.us_mod, "already_ran_today", return_value=False), patch.object(
                self.us_mod, "write_log"
            ) as mock_log, patch.dict(os.environ, {"FORCE_RUN": ""}):
                rc = self.us_mod.run_send()
            self.assertEqual(rc, 1)
            self.assertIn("2026-11-13", str(mock_log.call_args))
            self.assertIn("2026-11-14", str(mock_log.call_args))

    def test_a_share_send_uses_cn_secret_and_sanitizes_notion_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            draft = tdir / "report_cn_close.txt"
            meta = tdir / "fetch_meta_close.json"
            meta.write_text(json.dumps({"metrics": {"session": "close"}}), encoding="utf-8")
            draft.write_text("<b>🇨🇳 A股收盘复盘 · 2026-11-13</b>\n若沪指 < 3850 且仓位 > 35% 减仓", encoding="utf-8")
            with patch.object(self.cn_mod, "_session_draft_path", return_value=draft), patch.object(
                self.cn_mod, "_session_meta_path", return_value=meta
            ), patch.object(self.cn_mod, "LOG_FILE", tdir / "run.log"), patch.object(
                self.cn_mod, "CACHE_FILE", tdir / "pending.json"
            ), patch.object(
                self.cn_mod, "ARCHIVE_DIR", tdir / "archive"
            ), patch.object(self.cn_mod, "FEISHU_WEBHOOK_CN", "https://hook.cn"), patch.object(
                self.cn_mod, "_session_ran_today", return_value=False
            ), patch.object(self.cn_mod, "send_feishu", return_value=1) as mock_send, patch.object(
                self.cn_mod, "save_pending"
            ), patch.object(self.cn_mod, "write_log"), patch.object(
                self.cn_mod, "archive_and_sync_notion", return_value={"notion_ok": True, "notion_url": "https://notion.so/cn"}
            ) as mock_arch, patch.dict(
                os.environ, {"FORCE_RUN": "1", "FEISHU_SECRET": "wrong-group-a", "FEISHU_SECRET_CN": "cn-secret-ok"}
            ):
                rc = self.cn_mod.run_send("close")
            self.assertEqual(rc, 0)
            self.assertEqual(mock_send.call_args.kwargs["secret"], "cn-secret-ok")
            archived_text = mock_arch.call_args[0][0]
            self.assertIn("&lt; 3850", archived_text)
            self.assertIn("&gt; 35%", archived_text)


if __name__ == "__main__":
    unittest.main()
