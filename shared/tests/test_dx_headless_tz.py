"""Offline tests for dbot demo, headless run.py draft/auto, BOT_TZ, holiday coverage, and proxy/source cleanup."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

BOTS_DIR = Path(__file__).resolve().parents[2]
SHARED_DIR = BOTS_DIR / "shared"
if str(BOTS_DIR) not in sys.path:
    sys.path.insert(0, str(BOTS_DIR))
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import bot_utils as bu  # noqa: E402
import market_holidays as mh  # noqa: E402
import notion_archive as na  # noqa: E402
import run as run_cli  # noqa: E402
from _bot_core import network as net  # noqa: E402
from _bot_core import terminal as term  # noqa: E402


class TestDbotDemoAndSamples(unittest.TestCase):
    def test_all_sample_fixtures_respect_html_whitelist_and_dual_renderers(self):
        samples_dir = BOTS_DIR / "shared" / "samples"
        expected_files = ("ai.txt", "x.txt", "gh-hn.txt", "us.txt", "cn-pre.txt", "cn-close.txt")
        source_map = {
            "ai.txt": "🤖 AI 产业日报",
            "x.txt": "🔥 X 热点 & AI Builder",
            "gh-hn.txt": "🐙 GitHub & HN",
            "us.txt": "🗽 美股与加密",
            "cn-pre.txt": "🇨🇳 A股",
            "cn-close.txt": "🇨🇳 A股",
        }
        for fname in expected_files:
            with self.subTest(sample=fname):
                p = samples_dir / fname
                self.assertTrue(p.is_file(), f"missing sample {fname}")
                raw = p.read_text(encoding="utf-8").strip()
                self.assertTrue(raw)
                self.assertNotIn("**", raw)
                self.assertNotIn("<br", raw.lower())
                cleaned = bu.sanitize_html(raw)
                self.assertTrue(cleaned)
                lark_lines = bu.html_to_lark_md(cleaned)
                self.assertTrue(lark_lines)
                blocks = na.convert_to_blocks(cleaned, source=source_map[fname])
                self.assertTrue(blocks)

    def test_dbot_demo_channels_filters_json_and_errors(self):
        out_default, err_default = io.StringIO(), io.StringIO()
        with redirect_stdout(out_default), redirect_stderr(err_default):
            rc = run_cli.main(["demo", "--plain"])
        self.assertEqual(rc, 0)
        self.assertIn("AI 产业日报", out_default.getvalue())
        self.assertIn("内置示例", out_default.getvalue())
        self.assertNotIn("\x1b", out_default.getvalue())
        self.assertIn("dbot demo us --full", err_default.getvalue())

        out_us_short = io.StringIO()
        with redirect_stdout(out_us_short), redirect_stderr(io.StringIO()):
            self.assertEqual(run_cli.main(["demo", "us", "--plain"]), 0)
        self.assertIn("美股收盘", out_us_short.getvalue())
        self.assertNotIn("状态定档与观察标尺", out_us_short.getvalue())
        self.assertNotIn("AI 自选股明细", out_us_short.getvalue())

        out_us_full = io.StringIO()
        with redirect_stdout(out_us_full), redirect_stderr(io.StringIO()):
            self.assertEqual(run_cli.main(["demo", "us", "--full", "--plain"]), 0)
        self.assertIn("状态定档与观察标尺", out_us_full.getvalue())
        self.assertIn("AI 自选股明细", out_us_full.getvalue())

        out_gh = io.StringIO()
        with redirect_stdout(out_gh), redirect_stderr(io.StringIO()):
            self.assertEqual(run_cli.main(["demo", "gh", "--plain"]), 0)
        self.assertIn("GitHub 今日新星榜", out_gh.getvalue())
        self.assertNotIn("持续霸榜熟面孔", out_gh.getvalue())
        self.assertNotIn("Hacker News 热榜", out_gh.getvalue())

        out_gh_all = io.StringIO()
        with redirect_stdout(out_gh_all), redirect_stderr(io.StringIO()):
            self.assertEqual(run_cli.main(["demo", "gh", "--all", "--plain"]), 0)
        self.assertIn("持续霸榜熟面孔", out_gh_all.getvalue())

        out_json, err_json = io.StringIO(), io.StringIO()
        with redirect_stdout(out_json), redirect_stderr(err_json):
            self.assertEqual(run_cli.run_demo(["today", "--json"], repo_root=BOTS_DIR, now_dt=datetime(2026, 12, 11, 17, 0)), 0)
        self.assertEqual(err_json.getvalue(), "")
        payload = json.loads(out_json.getvalue())
        self.assertEqual([item["view"] for item in payload], ["ai", "x", "gh-hn", "us", "us-news", "cn-close"])
        self.assertTrue(all(item["demo"] is True for item in payload))

        err_bad = io.StringIO()
        with redirect_stderr(err_bad):
            self.assertEqual(run_cli.main(["demo", "nonexistent-channel"]), 2)
        self.assertIn("未知示例频道", err_bad.getvalue())

        err_conflict = io.StringIO()
        with redirect_stderr(err_conflict):
            self.assertEqual(run_cli.main(["demo", "cn", "-pre", "-close"]), 2)

    def test_missing_local_archive_hint_suggests_dbot_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / "AI Daily News Bot" / "logs").mkdir(parents=True)
            err_buf = io.StringIO()
            with patch.object(run_cli, "_env_for_bot", return_value={}), redirect_stderr(err_buf):
                rc = run_cli.run_terminal_view("ai", ["--plain"], repo_root=root)
            self.assertEqual(rc, 1)
            self.assertIn("dbot demo ai", err_buf.getvalue())


class TestHeadlessDraftAndAuto(unittest.TestCase):
    def test_run_bot_draft_supports_single_dual_session_and_weekly_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. us-stock writes both report_market.txt and report_news.txt
            us_dir = root / "us stock bot"
            (us_dir / "logs").mkdir(parents=True)
            (us_dir / "prompt_market.md").write_text("MKT_PROMPT", encoding="utf-8")
            (us_dir / "prompt_news.md").write_text("NEWS_PROMPT", encoding="utf-8")
            (us_dir / "logs" / "last_context.txt").write_text(
                "=== FETCH_OK ===\n=== CONTEXT_BEGIN ===\nus ctx\n=== CONTEXT_END ===\n",
                encoding="utf-8",
            )
            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "draft_with_backend", side_effect=lambda p, c, e: f"<b>{p}</b>") as mock_draft, \
                 redirect_stdout(io.StringIO()):
                rc_us = run_cli.run_bot_draft("us-stock", repo_root=root)
            self.assertEqual(rc_us, 0)
            self.assertEqual(mock_draft.call_count, 2)
            self.assertEqual((us_dir / "logs" / "report_market.txt").read_text(encoding="utf-8").strip(), "<b>MKT_PROMPT</b>")
            self.assertEqual((us_dir / "logs" / "report_news.txt").read_text(encoding="utf-8").strip(), "<b>NEWS_PROMPT</b>")

            # 2. a-share premarket vs close
            cn_dir = root / "a-share-bot"
            (cn_dir / "logs").mkdir(parents=True)
            (cn_dir / "prompt_premarket.md").write_text("CN_PRE", encoding="utf-8")
            (cn_dir / "prompt_close.md").write_text("CN_CLOSE", encoding="utf-8")
            (cn_dir / "logs" / "last_context.txt").write_text(
                "=== FETCH_PREMARKET_OK ===\n=== CONTEXT_BEGIN ===\ncn ctx\n=== CONTEXT_END ===\n",
                encoding="utf-8",
            )
            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "draft_with_backend", side_effect=lambda p, c, e: f"<b>{p}</b>"), \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(run_cli.run_bot_draft("a-share", ["premarket"], repo_root=root), 0)
                self.assertEqual(run_cli.run_bot_draft("a-share", ["close"], repo_root=root), 0)
            self.assertEqual((cn_dir / "logs" / "report_cn_premarket.txt").read_text(encoding="utf-8").strip(), "<b>CN_PRE</b>")
            self.assertEqual((cn_dir / "logs" / "report_cn_close.txt").read_text(encoding="utf-8").strip(), "<b>CN_CLOSE</b>")

            # 3. github-hn auto-detects weekly prompt from === WEEKLY_OK ===
            gh_dir = root / "github-hn-bot"
            (gh_dir / "logs").mkdir(parents=True)
            (gh_dir / "prompt.md").write_text("GH_DAILY", encoding="utf-8")
            (gh_dir / "prompt_weekly.md").write_text("GH_WEEKLY", encoding="utf-8")
            (gh_dir / "logs" / "last_context.txt").write_text(
                "=== WEEKLY_OK ===\n=== CONTEXT_BEGIN ===\nweekly ctx\n=== CONTEXT_END ===\n",
                encoding="utf-8",
            )
            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "draft_with_backend", side_effect=lambda p, c, e: f"<b>{p}</b>"), \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(run_cli.run_bot_draft("github-hn", repo_root=root), 0)
            self.assertEqual((gh_dir / "logs" / "report_draft.txt").read_text(encoding="utf-8").strip(), "<b>GH_WEEKLY</b>")

            # 4. skip-only context is rejected without calling backend
            ai_dir = root / "AI Daily News Bot"
            (ai_dir / "logs").mkdir(parents=True)
            (ai_dir / "prompt.md").write_text("AI_PROMPT", encoding="utf-8")
            (ai_dir / "logs" / "last_context.txt").write_text("=== NO_NEWS ===\n", encoding="utf-8")
            with patch.object(run_cli, "draft_with_backend") as mock_skip, redirect_stderr(io.StringIO()):
                self.assertEqual(run_cli.run_bot_draft("ai-news", repo_root=root), 1)
            mock_skip.assert_not_called()

    def test_run_auto_single_bot_and_skip_and_delivery_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ai_dir = root / "AI Daily News Bot"
            (ai_dir / "logs").mkdir(parents=True)
            (ai_dir / "prompt.md").write_text("AI_PROMPT", encoding="utf-8")

            # 1. Single-bot happy path passes BOT_RUN_SOURCE=auto and forwards flags
            def fake_captured(bkey, mode, extra=None, *, force_run=False, repo_root=root):
                (ai_dir / "logs" / "last_context.txt").write_text(
                    "=== FETCH_OK ===\n=== CONTEXT_BEGIN ===\ndata\n=== CONTEXT_END ===\n",
                    encoding="utf-8",
                )
                return 0, "=== FETCH_OK ===\n", ""

            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "_run_mode_captured", side_effect=fake_captured), \
                 patch.object(run_cli, "draft_with_backend", return_value="<b>AI 产业日报</b>"), \
                 patch.object(run_cli, "run_bot_mode", return_value=0) as mock_send, \
                 redirect_stdout(io.StringIO()):
                rc = run_cli.run_auto(
                    "ai-news",
                    ["--local-only", "--async-notion"],
                    repo_root=root,
                    now_dt=datetime(2026, 12, 11, 9, 0),
                )
            self.assertEqual(rc, 0)
            mock_send.assert_called_once_with(
                "ai-news",
                "send",
                ["--local-only", "--async-notion"],
                repo_root=root,
                extra_env={"BOT_RUN_SOURCE": "auto"},
            )

            # 2. Holiday/no-content skip exits 0 without drafting or sending
            with patch.object(run_cli, "_env_for_bot", return_value={}), \
                 patch.object(run_cli, "_run_mode_captured", return_value=(0, "=== SKIP_ALREADY_RAN ===\n", "")), \
                 patch.object(run_cli, "run_bot_draft") as mock_draft, \
                 patch.object(run_cli, "run_bot_mode") as mock_send_skip, \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(run_cli.run_auto("ai-news", repo_root=root, now_dt=datetime(2026, 12, 11, 9, 0)), 0)
            mock_draft.assert_not_called()
            mock_send_skip.assert_not_called()

            # 3. In-flight delivery_state.json blocks draft/send to preserve original draft
            (ai_dir / "logs" / "delivery_state.json").write_text(
                json.dumps({
                    "date": "2026-12-11",
                    "parts": {"report": {"fingerprint": "abc", "confirmed": 1, "total": 2, "in_flight": True}},
                }),
                encoding="utf-8",
            )
            err_guard = io.StringIO()
            with patch.object(run_cli, "_env_for_bot", return_value={}), \
                 patch.object(run_cli, "_run_mode_captured") as mock_fetch_guard, \
                 patch.object(run_cli, "run_bot_draft") as mock_draft_guard, \
                 redirect_stderr(err_guard):
                rc_guard = run_cli.run_auto("ai-news", repo_root=root, now_dt=datetime(2026, 12, 11, 9, 5))
            self.assertEqual(rc_guard, 1)
            self.assertIn("待核实", err_guard.getvalue())
            mock_fetch_guard.assert_not_called()
            mock_draft_guard.assert_not_called()

    def test_run_auto_chain_continues_after_stage_failure_and_respects_premarket_cutoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for bkey in ("ai-news", "ai-builder", "github-hn", "a-share"):
                bdir = root / run_cli.BOTS[bkey]["dir"]
                (bdir / "logs").mkdir(parents=True)
                (bdir / "prompt.md").write_text(f"P_{bkey}", encoding="utf-8")
                (bdir / "prompt_premarket.md").write_text("P_PRE", encoding="utf-8")

            # Chain ai-daily: Stage 1 OK, Stage 2 raw-fetch fails, Stage 3 still renders, drafts & sends
            pf_results = [
                ("ai-news", "fetch", 0, "=== FETCH_OK ===\n", ""),
                ("ai-builder", "raw-fetch", 1, "=== FEED_ERROR ===\n", "x api down"),
                ("github-hn", "raw-fetch", 0, "=== RAW_FETCH_OK ===\n", ""),
            ]
            events: list[tuple[str, str]] = []

            def fake_mode_captured(bkey, mode, extra=None, *, force_run=False, repo_root=root):
                events.append((bkey, mode))
                return 0, "=== FETCH_OK ===\n", ""

            def fake_draft(bkey, extra=None, *, repo_root=root, fetch_stdout="", composite=False):
                events.append((bkey, "draft"))
                return 0

            def fake_send(bkey, mode, extra=None, *, repo_root=root, extra_env=None):
                events.append((bkey, mode))
                return 0

            with patch.object(run_cli, "_env_for_bot", return_value={}), \
                 patch.object(run_cli, "_run_prefetch_stages", return_value=pf_results), \
                 patch.object(run_cli, "_run_mode_captured", side_effect=fake_mode_captured), \
                 patch.object(run_cli, "run_bot_draft", side_effect=fake_draft), \
                 patch.object(run_cli, "run_bot_mode", side_effect=fake_send), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc_chain = run_cli.run_auto(
                    "ai-daily",
                    ["--async-notion"],
                    repo_root=root,
                    now_dt=datetime(2026, 12, 11, 9, 0),
                )
            self.assertEqual(rc_chain, 1)
            self.assertEqual(
                events,
                [
                    ("ai-news", "draft"),
                    ("ai-news", "send"),
                    ("github-hn", "render"),
                    ("github-hn", "draft"),
                    ("github-hn", "send"),
                ],
            )

            # Premarket send cutoff at 09:25 preserves draft and skips send
            with patch.object(run_cli, "_env_for_bot", return_value={}), \
                 patch.object(run_cli, "_run_mode_captured", return_value=(0, "=== FETCH_PREMARKET_OK ===\n", "")), \
                 patch.object(run_cli, "run_bot_draft", return_value=0) as mock_pre_draft, \
                 patch.object(run_cli, "run_bot_mode") as mock_pre_send, \
                 redirect_stdout(io.StringIO()) as out_pre:
                rc_pre = run_cli.run_auto(
                    "a-share",
                    ["premarket"],
                    repo_root=root,
                    now_dt=datetime(2026, 12, 11, 9, 25),
                )
            self.assertEqual(rc_pre, 0)
            mock_pre_draft.assert_called_once()
            mock_pre_send.assert_not_called()
            self.assertIn("已过盘前发送窗口", out_pre.getvalue())

            # Extra positional args on chain return 2
            with redirect_stderr(io.StringIO()):
                self.assertEqual(run_cli.run_auto("ai-daily", ["extra-arg"], repo_root=root), 2)

    def test_cli_routes_draft_and_auto(self):
        with patch.object(run_cli, "run_bot_draft", return_value=0) as mock_draft:
            self.assertEqual(run_cli.main(["draft", "ai-news"]), 0)
            self.assertEqual(run_cli.main(["ai-news", "draft"]), 0)
            self.assertEqual(mock_draft.call_count, 2)
        with patch.object(run_cli, "run_auto", return_value=0) as mock_auto:
            self.assertEqual(run_cli.main(["auto", "ai-daily", "--async-notion"]), 0)
            mock_auto.assert_called_once_with("ai-daily", ["--async-notion"])


class TestBotTimezoneHolidaysAndCleanup(unittest.TestCase):
    def test_bot_tz_resolution_and_cross_timezone_date_conversion(self):
        tz_default, label_default, ok_default = bu.resolve_bot_tz_info("")
        self.assertTrue(ok_default)
        self.assertIn("Asia/Shanghai", label_default)
        self.assertIsNotNone(tz_default)

        tz_off, label_off, ok_off = bu.resolve_bot_tz_info("UTC+8")
        self.assertTrue(ok_off)
        self.assertEqual(label_off, "UTC+8")
        self.assertEqual(tz_off.utcoffset(None).total_seconds(), 8 * 3600)

        _, _, ok_bad = bu.resolve_bot_tz_info("Mars/Olympus")
        self.assertFalse(ok_bad)

        # 2026-12-12 17:30 UTC == 2026-12-13 01:30 Asia/Shanghai
        utc_ts = datetime(2026, 12, 12, 17, 30, tzinfo=timezone.utc).timestamp()
        self.assertEqual(bu.bot_date_from_timestamp(utc_ts, "UTC"), "2026-12-12")
        self.assertEqual(bu.bot_date_from_timestamp(utc_ts, "Asia/Shanghai"), "2026-12-13")
        self.assertEqual(bu.bot_fromtimestamp(utc_ts, "Asia/Shanghai").hour, 1)
        self.assertIsNone(bu.bot_fromtimestamp(utc_ts, "Asia/Shanghai").tzinfo)

    def test_holiday_coverage_warnings_and_doctor_reporting(self):
        self.assertEqual(mh.holiday_coverage_warnings(date(2026, 6, 15)), [])
        w_late26 = mh.holiday_coverage_warnings(date(2026, 12, 12))
        self.assertTrue(any("2027" in w and "推算" in w for w in w_late26))

        w_late27 = mh.holiday_coverage_warnings(date(2027, 11, 20))
        self.assertTrue(any("CN_HOLIDAYS" in w and "2027" in w for w in w_late27))
        self.assertTrue(any("NYSE_HOLIDAYS" in w and "2027" in w for w in w_late27))

        w_2028 = mh.holiday_coverage_warnings(date(2028, 1, 5))
        self.assertTrue(any("CN_HOLIDAYS" in w and "2028" in w for w in w_2028))
        self.assertTrue(any("NYSE_HOLIDAYS" in w and "2028" in w for w in w_2028))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / ".env").write_text("BOT_TZ=Mars/Olympus\n", encoding="utf-8")
            buf = io.StringIO()
            with patch.dict(os.environ, {"BOT_PLIST_PREFIX": ""}, clear=True), redirect_stdout(buf):
                rc = term.run_doctor(root, online=False, color=False, now_dt=datetime(2028, 1, 5, 10, 0))
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("[WARN] BOT_TZ='Mars/Olympus'", out)
            self.assertIn("[WARN] A 股休市表 CN_HOLIDAYS", out)
            self.assertIn("[WARN] 美股休市表 NYSE_HOLIDAYS", out)

    def test_proxy_candidates_defaults_empty_and_reads_env_dynamically(self):
        probed: list[str | None] = []
        with patch.dict(os.environ, {"PROXY_CANDIDATES": ""}, clear=False), \
             patch.object(bu, "PROXY_CANDIDATES", ()), \
             patch.object(net, "PROXY_CANDIDATES", ()), \
             patch.object(bu, "_probe", side_effect=lambda u, t=5: (probed.append(u), u is None)[1]):
            res, switched = bu.resolve_proxy("http://127.0.0.1:9999")
        self.assertEqual((res, switched), ("", True))
        self.assertEqual(probed, ["http://127.0.0.1:9999", None])

        probed.clear()
        with patch.dict(os.environ, {"PROXY_CANDIDATES": "7890,7891"}, clear=False), \
             patch.object(bu, "PROXY_CANDIDATES", ()), \
             patch.object(net, "PROXY_CANDIDATES", ()), \
             patch.object(bu, "_probe", side_effect=lambda u, t=5: (probed.append(u), u == "http://127.0.0.1:7891")[1]):
            res2, switched2 = bu.resolve_proxy("http://127.0.0.1:9999")
        self.assertEqual((res2, switched2), ("http://127.0.0.1:7891", True))
        self.assertEqual(probed, ["http://127.0.0.1:9999", "http://127.0.0.1:7890", "http://127.0.0.1:7891"])

    def test_resolve_run_source_defaults_to_agent_and_honors_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(bu.resolve_run_source(), "agent")
        with patch.dict(os.environ, {"BOT_RUN_SOURCE": "auto"}, clear=True):
            self.assertEqual(bu.resolve_run_source(), "auto")


if __name__ == "__main__":
    unittest.main()
