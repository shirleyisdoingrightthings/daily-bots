"""Offline tests for archive_and_sync_notion, run.py health checks, and notion_reconcile.py."""

from __future__ import annotations

import json
import time
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

SHARED_DIR = Path(__file__).resolve().parent.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import bot_utils  # noqa: E402
import notion_archive  # noqa: E402
import notion_reconcile  # noqa: E402


class TestArchiveAndSyncNotion(unittest.TestCase):
    def test_writes_archive_file_and_returns_status_dicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            adir = Path(tmp) / "archive"
            with patch.object(notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/ok1")):
                res_ok = bot_utils.archive_and_sync_notion(
                    "正文内容",
                    "🤖 AI 产业日报",
                    date_str="2026-11-14",
                    archive_dir=adir,
                    archive_filename="2026-11-14.txt",
                )
            self.assertEqual(
                res_ok,
                {"notion_ok": True, "notion_url": "https://notion.so/ok1", "notion_date": "2026-11-14"},
            )
            self.assertEqual((adir / "2026-11-14.txt").read_text(encoding="utf-8"), "正文内容")

            long_err = "E" * 260
            with patch.object(notion_archive, "archive_to_notion", return_value=(False, long_err)):
                res_fail = bot_utils.archive_and_sync_notion(
                    "失败重试稿",
                    "🤖 AI 产业日报",
                    date_str="2026-11-14",
                    archive_dir=adir,
                )
            self.assertFalse(res_fail["notion_ok"])
            self.assertEqual(res_fail["notion_url"], "")
            self.assertEqual(len(res_fail["notion_err"]), 200)

            with patch.object(notion_archive, "archive_to_notion", side_effect=RuntimeError("boom")):
                res_exc = bot_utils.archive_and_sync_notion(
                    "异常稿",
                    "🤖 AI 产业日报",
                    date_str="2026-11-14",
                )
            self.assertFalse(res_exc["notion_ok"])
            self.assertEqual(res_exc["notion_url"], "")
            self.assertIn("boom", res_exc["notion_err"])

    def test_archive_and_sync_notion_async_mode_writes_local_file_and_spawns_background_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            adir = Path(tmp) / "archive"
            with patch.dict(
                "os.environ",
                {
                    "BOT_ASYNC_NOTION": "1",
                    "NOTION_ARCHIVE_API_KEY": "secret_dummy",
                    "NOTION_ARCHIVE_DATABASE_ID": "db_dummy",
                },
            ), patch("subprocess.Popen") as mock_popen, patch.object(
                notion_archive,
                "archive_to_notion",
                side_effect=AssertionError("sync archive_to_notion must not run in async mode"),
            ):
                res = bot_utils.archive_and_sync_notion(
                    "异步归档正文",
                    "🤖 AI 产业日报",
                    date_str="2026-12-02",
                    archive_dir=adir,
                    archive_filename="2026-12-02.txt",
                    report_type="日报",
                )

            pending_rows = [
                json.loads(line)
                for line in (adir.parent / "run.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(pending_rows[-1]["status"], "ARCHIVE_PENDING")
            self.assertEqual(pending_rows[-1]["notion_attempt"], res["notion_attempt"])
            expected_path = adir / "2026-12-02.txt"
            self.assertTrue(expected_path.exists())
            self.assertEqual(expected_path.read_text(encoding="utf-8"), "异步归档正文")
            mock_popen.assert_called_once()
            cmd = mock_popen.call_args.args[0]
            kwargs = mock_popen.call_args.kwargs
            self.assertEqual(Path(cmd[1]).name, "notion_archive.py")
            self.assertEqual(Path(cmd[cmd.index("--draft") + 1]), expected_path.resolve())
            self.assertEqual(cmd[cmd.index("--source") + 1], "🤖 AI 产业日报")
            self.assertEqual(cmd[cmd.index("--date") + 1], "2026-12-02")
            self.assertEqual(cmd[cmd.index("--type") + 1], "日报")
            if sys.platform == "win32":
                self.assertTrue(kwargs["creationflags"] & subprocess.DETACHED_PROCESS)
            else:
                self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs.get("stdout"), subprocess.DEVNULL)
            self.assertEqual(kwargs.get("stderr"), subprocess.DEVNULL)
            self.assertTrue(res.get("notion_async"))
            self.assertIsNone(res["notion_ok"])
            self.assertEqual(res.get("archive_path"), str(expected_path))
            self.assertEqual(res.get("notion_url"), "")
            self.assertEqual(res.get("notion_err"), "")

    def test_async_child_completion_precedes_or_follows_pending_and_is_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            draft = root / "archive" / "2026-12-02.txt"
            draft.parent.mkdir()
            draft.write_text("正文", encoding="utf-8")
            cmd = ["notion_archive.py", "--attempt", "job1", "--draft", str(draft),
                   "--source", "🤖 AI 产业日报", "--date", "2026-12-02"]
            pending = {"ts": "2026-12-02 09:05", "status": "OK", "notion_attempt": "job1",
                       "notion_async": True, "notion_ok": None, "notion_date": "2026-12-02",
                       "notion_started_at": time.time()}
            path = root / "run.jsonl"

            def fail(**kwargs):
                print("warning Bearer fakecredential", file=sys.stderr)
                raise ValueError("HTTP 503 Bearer fakecredential")

            with patch.object(sys, "argv", cmd), patch.object(notion_archive, "archive_to_notion", side_effect=fail), self.assertRaises(SystemExit) as exc:
                notion_archive.main()
            self.assertEqual(exc.exception.code, 1)
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("fakecredential", raw)
            self.assertIn("warning Bearer ***", raw)
            sent = json.dumps(pending) + "\n"
            for order in (raw + sent, sent + raw):
                path.write_text(order, encoding="utf-8")
                rows = notion_reconcile.load_jsonl_rows(path)
                self.assertEqual(len(rows), 1)
                self.assertIn("HTTP 503", rows[0]["notion_err"])
                self.assertEqual(notion_reconcile.collect_failed_keys(rows, {"2026-12-02"}), {("2026-12-02", "")})
            with patch.object(sys, "argv", cmd), patch.object(notion_archive, "archive_to_notion", return_value=(True, "https://notion.so/test-page")), self.assertRaises(SystemExit) as exc:
                notion_archive.main()
            self.assertEqual(exc.exception.code, 0)
            success = notion_reconcile.load_jsonl_rows(path)
            self.assertEqual(notion_reconcile.collect_failed_keys(success, {"2026-12-02"}), set())
            self.assertEqual(success[0]["notion_url"], "https://notion.so/test-page")
            path.write_text(sent, encoding="utf-8")
            self.assertIsNone(notion_reconcile.load_jsonl_rows(path)[0]["notion_ok"])
            with patch("bot_registry.time.time", return_value=pending["notion_started_at"] + 3600):
                self.assertIs(notion_reconcile.load_jsonl_rows(path)[0]["notion_ok"], False)
            for extra in ({"notion_started_at": {}}, {"notion_attempt": []}):
                path.write_text(json.dumps({**pending, **extra}), encoding="utf-8")
                self.assertIs(notion_reconcile.load_jsonl_rows(path)[0]["notion_ok"], False)



class TestNotionReconcile(unittest.TestCase):
    def _seed_bot(self, root: Path, bot_name: str, archives: dict[str, str], jsonl_rows: list[dict]):
        logs_dir = root / bot_name / "logs"
        arch_dir = logs_dir / "archive"
        arch_dir.mkdir(parents=True, exist_ok=True)
        for fname, content in archives.items():
            (arch_dir / fname).write_text(content, encoding="utf-8")
        if jsonl_rows:
            (logs_dir / "run.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in jsonl_rows) + "\n",
                encoding="utf-8",
            )

    def test_parses_a_share_sessions_and_github_weekly_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_bot(
                root,
                "a-share-bot",
                {
                    "2026-11-14_premarket.txt": "早盘正文",
                    "2026-11-14_close.txt": "收盘正文",
                },
                [
                    {
                        "ts": "2026-11-14 09:05",
                        "status": "OK",
                        "session": "premarket",
                        "notion_ok": False,
                        "notion_date": "2026-11-14",
                        "notion_err": "HTTP 500",
                    },
                    {
                        "ts": "2026-11-14 16:20",
                        "status": "OK",
                        "session": "close",
                        "notion_ok": True,
                        "notion_date": "2026-11-14",
                    },
                ],
            )
            self._seed_bot(
                root,
                "github-hn-bot",
                {"2026-11-14.txt": "日常榜正文", "2026-11-09.txt": "周榜"},
                [
                    {
                        "ts": "2026-11-14 09:35",
                        "status": "OK",
                        "since": "weekly",
                        "notion_ok": False,
                        "notion_date": "2026-11-14",
                    }
                ],
            )

            # --only-failed picks premarket (failed) and skips close (succeeded), plus github-hn failed weekly
            failed_tasks = notion_reconcile.collect_reconcile_tasks(
                bots_root=root, target_dates={"2026-11-14"}, only_failed=True
            )
            self.assertEqual(len(failed_tasks), 2)
            cn_task = [t for t in failed_tasks if t["bot"] == "a-share-bot"][0]
            self.assertEqual(cn_task["report_type"], "开盘前瞻")
            gh_task = [t for t in failed_tasks if t["bot"] == "github-hn-bot"][0]
            self.assertEqual(gh_task["report_type"], "周盘点")

            # --force picks both premarket and close for a-share-bot (and accepts CLI alias `a-share`)
            force_tasks = notion_reconcile.collect_reconcile_tasks(
                bots_root=root, target_dates={"2026-11-14"}, bot_filter="a-share", only_failed=False
            )
            self.assertEqual(
                [t["report_type"] for t in force_tasks],
                ["收盘复盘", "开盘前瞻"],
            )

    def test_force_matches_us_stock_t_minus_1_and_reconcile_records_run_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_bot(
                root,
                "us stock bot",
                {"2026-11-13.txt": "美股收盘正文"},
                [{"ts": "2026-11-14 09:05", "status": "OK", "notion_ok": False, "notion_date": "2026-11-13"}],
            )
            # --force with run date 2026-11-14 and CLI alias `us-stock` matches T-1 archive 2026-11-13.txt
            tasks = notion_reconcile.collect_reconcile_tasks(
                bots_root=root, target_dates={"2026-11-14"}, bot_filter="us-stock", only_failed=False
            )
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0]["date_str"], "2026-11-13")

            with patch.object(notion_reconcile, "archive_to_notion", return_value=(True, "https://notion.so/us1")):
                rc = notion_reconcile.run_reconcile(
                    bots_root=root, date_str="2026-11-14", bot_filter="us-stock", only_failed=True, dry_run=False
                )
            self.assertEqual(rc, 0)
            rows = [
                json.loads(line)
                for line in (root / "us stock bot" / "logs" / "run.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertTrue(rows[-1]["notion_ok"])
            self.assertTrue(rows[-1]["reconciled"])
            self.assertEqual(rows[-1]["notion_date"], "2026-11-13")
            # Subsequent --only-failed run finds 0 remaining failed tasks
            remaining = notion_reconcile.collect_reconcile_tasks(
                bots_root=root, target_dates={"2026-11-14"}, bot_filter="us-stock", only_failed=True
            )
            self.assertEqual(remaining, [])

    def test_reconcile_for_previous_day_preserves_current_failure(self):
        from bot_registry import notion_status_for_dates
        rows = [
            {"ts": "2026-12-02 09:00", "status": "OK", "notion_date": "2026-12-02",
             "notion_ok": False, "notion_err": "HTTP 503"},
            {"ts": "2026-12-02 09:20", "status": "OK", "notion_date": "2026-12-01",
             "reconciled": True, "notion_ok": True},
        ]
        self.assertEqual(notion_status_for_dates(rows, {"2026-12-02"}), {("2026-12-02", ""): rows[0]})

    def test_dry_run_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_bot(
                root,
                "AI Daily News Bot",
                {"2026-11-14.txt": "AI 日报正文"},
                [{"ts": "2026-11-14 15:10", "status": "OK", "notion_ok": False}],
            )
            with patch.object(notion_reconcile, "archive_to_notion") as mock_arch:
                rc_dry = notion_reconcile.run_reconcile(
                    bots_root=root, date_str="2026-11-14", only_failed=True, dry_run=True
                )
            self.assertEqual(rc_dry, 0)
            mock_arch.assert_not_called()

            with patch.object(notion_reconcile, "archive_to_notion", return_value=(False, "HTTP 502")):
                rc_fail = notion_reconcile.run_reconcile(
                    bots_root=root, date_str="2026-11-14", only_failed=True, dry_run=False
                )
            self.assertEqual(rc_fail, 1)

            with patch.object(notion_reconcile, "archive_to_notion", return_value=(True, "https://notion.so/p9")):
                rc_ok = notion_reconcile.run_reconcile(
                    bots_root=root, date_str="2026-11-14", only_failed=True, dry_run=False
                )
            self.assertEqual(rc_ok, 0)


class TestUnifiedRunCliAndHealthCheck(unittest.TestCase):
    def test_daily_github_draft_with_recurring_toggle_not_misclassified_as_weekly(self):
        daily_txt = (
            "<b>🐙 GitHub Trending & Hacker News 早报 · 2026年11月28日</b>\n\n"
            "<b>🚀 一、GitHub 今日新星榜（Daily 新面孔）</b>\n"
            "<b>🔁 持续霸榜熟面孔</b>\n· repo"
        )
        # 2026-11-28 is Saturday -> MUST resolve to 日报, NOT 周盘点!
        self.assertEqual(
            notion_reconcile._resolve_github_hn_report_type("2026-11-28", daily_txt, []),
            "日报",
        )
        weekly_txt = "<b>🐙 GitHub Weekly 本周趋势榜</b>\n<b>🔥 持续霸榜</b>"
        self.assertEqual(
            notion_reconcile._resolve_github_hn_report_type("2026-11-28", weekly_txt, []),
            "周盘点",
        )

    def test_health_check_warns_on_notion_ok_false_and_exits_zero(self):
        import io
        from contextlib import redirect_stdout
        repo_root = SHARED_DIR.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import run as runner

        today = bot_utils.bot_today()
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            bot_dir = fake_root / "AI Daily News Bot"
            logs_dir = bot_dir / "logs"
            logs_dir.mkdir(parents=True)
            (logs_dir / "run.log").write_text(f"{today} 09:05  [OK]  AI写稿 → 飞书推送成功 | Notion ⚠️\n", encoding="utf-8")
            (logs_dir / "run.jsonl").write_text(
                json.dumps({"ts": f"{today} 09:05", "status": "OK", "notion_ok": False, "notion_err": "HTTP 503"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.run_health_check("ai-news", missed_lookback=0, missing_wait_sec=0, repo_root=fake_root)
            self.assertEqual(rc, 0)
            self.assertIn("[health_check] WARN: notion_ok=False (HTTP 503)", buf.getvalue())

            with open(logs_dir / "run.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": f"{today} 09:10", "status": "OK", "notion_ok": True}, ensure_ascii=False) + "\n")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = runner.run_health_check("ai-news", missed_lookback=0, missing_wait_sec=0, repo_root=fake_root)
            self.assertEqual(rc2, 0)
            self.assertNotIn("notion_ok=False", buf2.getvalue())

    def test_a_share_session_filter_prevents_morning_ok_masking_and_matches_no_news(self):
        import io
        from contextlib import redirect_stdout
        repo_root = SHARED_DIR.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import run as runner

        now_dt = datetime(2026, 11, 27, 17, 0)
        today = now_dt.strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            bot_dir = fake_root / "a-share-bot"
            logs_dir = bot_dir / "logs"
            logs_dir.mkdir(parents=True)
            (logs_dir / "run.log").write_text(
                f"{today} 09:15  [OK]  A股开盘前瞻飞书推送成功 (premarket)\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.run_health_check("a-share", session_filter="close", now_dt=now_dt, missed_lookback=0, missing_wait_sec=0, repo_root=fake_root)
            self.assertEqual(rc, 1)
            self.assertIn(f"[health_check] FAIL: 今天（{today}）应发稿件缺少运行记录", buf.getvalue())

            (logs_dir / "run.log").write_text(
                f"{today} 16:15  [WARN]  今日休市（close），未出稿\n",
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = runner.run_health_check("a-share", session_filter="close", now_dt=now_dt, missed_lookback=0, missing_wait_sec=0, repo_root=fake_root)
            self.assertEqual(rc2, 0)
            self.assertIn(f"[health_check] NO_NEWS: 今天（{today}）", buf2.getvalue())

    def test_build_bot_env_priority_order(self):
        repo_root = SHARED_DIR.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import run as runner

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            (fake_root / "shared").mkdir()
            bot_dir = fake_root / "AI Daily News Bot"
            bot_dir.mkdir()
            (fake_root / ".env").write_text("A=root\nB=root\nC=root\n", encoding="utf-8")
            (fake_root / "shared" / ".env").write_text("B=shared\nC=shared\n", encoding="utf-8")
            (bot_dir / ".env").write_text("A=\nB=\" \"\nC=bot\n", encoding="utf-8")
            env = runner.build_bot_env(bot_dir, "ai-daily-news-bot", base_env={"D": "shell"}, repo_root=fake_root)
            self.assertEqual(env["A"], "root")
            self.assertEqual(env["B"], "shared")
            self.assertEqual(env["C"], "bot")
            self.assertEqual(env["D"], "shell")

    def test_health_retries_only_matching_session_and_uses_bot_env(self):
        import run as runner
        from unittest.mock import patch

        now = datetime(2026, 11, 27, 17)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bot = root / "a-share-bot"
            logs = bot / "logs"
            logs.mkdir(parents=True)
            (bot / ".env").write_text("REPAIR_RETRY_DELAY=2\n", encoding="utf-8")
            (logs / "run.log").write_text("2026-11-27 16:30 [FAIL] (close) timeout\n", encoding="utf-8")
            plain = logs / "report_cn.txt"
            plain.write_text("开盘前瞻 · 2026-11-27\n上次收盘复盘", encoding="utf-8")
            import os
            now_ts = bot_utils.bot_timestamp(now)
            os.utime(plain, (now_ts,) * 2)
            with patch.dict(os.environ, {}, clear=True), patch.object(runner.time, "sleep") as sleep, patch.object(runner, "run_bot_mode") as send:
                def check():
                    return runner.run_health_check("a-share", session_filter="close", now_dt=now,
                                                   missed_lookback=0, missing_wait_sec=0, repo_root=root)
                self.assertEqual(check(), 1)
                send.assert_not_called()
                self.assertIn("- [ ]", (bot / "changelog.md").read_text(encoding="utf-8"))
                close = logs / "report_cn_close.txt"
                close.write_text("收盘复盘 · 2026-11-27", encoding="utf-8")
                os.utime(close, (now_ts - 1,) * 2)
                self.assertEqual(check(), 1)
                sleep.assert_called_once_with(2)
                send.assert_called_once_with("a-share", "send", ["--session", "close"], repo_root=root)

    def test_health_counts_distinct_success_days_and_migrates_integer(self):
        import run as runner
        import os
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".ok_streak"
            path.write_text("2\n", encoding="utf-8")
            ts = bot_utils.bot_timestamp(datetime(2026, 11, 27, 17))
            os.utime(path, (ts, ts))
            self.assertEqual(runner._update_ok_streak(path, "2026-11-27"), 2)
            self.assertEqual(runner._update_ok_streak(path, "2026-11-28"), 3)
            self.assertEqual(runner._update_ok_streak(path, "2026-11-28"), 3)

    def test_build_bot_env_plist_fallback_order(self):
        import plistlib
        repo_root = SHARED_DIR.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import run as runner

        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            la_dir = fake_home / "Library" / "LaunchAgents"
            la_dir.mkdir(parents=True)
            fake_root = fake_home / "repo"
            (fake_root / "shared").mkdir(parents=True)
            bot_dir = fake_root / "a-share-bot"
            bot_dir.mkdir()
            with open(la_dir / "com.example.cn-hk-stock-bot.plist", "wb") as f:
                plistlib.dump({"EnvironmentVariables": {"FEISHU_WEBHOOK_CN": "https://legacy.hook"}}, f)

            with patch.object(Path, "home", return_value=fake_home):
                env = runner.build_bot_env(
                    bot_dir,
                    "a-share-bot",
                    base_env={"BOT_PLIST_PREFIX": "com.example"},
                    repo_root=fake_root,
                    plist_fallbacks=("cn-hk-stock-bot",),
                )
            self.assertEqual(env["FEISHU_WEBHOOK_CN"], "https://legacy.hook")

            # Primary a-share-bot plist wins over legacy fallback when present
            with open(la_dir / "com.example.a-share-bot.plist", "wb") as f:
                plistlib.dump({"EnvironmentVariables": {"FEISHU_WEBHOOK_CN": "https://primary.hook"}}, f)
            with patch.object(Path, "home", return_value=fake_home):
                env2 = runner.build_bot_env(
                    bot_dir,
                    "a-share-bot",
                    base_env={"BOT_PLIST_PREFIX": "com.example"},
                    repo_root=fake_root,
                    plist_fallbacks=("cn-hk-stock-bot",),
                )
            self.assertEqual(env2["FEISHU_WEBHOOK_CN"], "https://primary.hook")

    def test_resolve_python_exe_prefers_bot_python(self):
        repo_root = SHARED_DIR.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import run as runner

        self.assertEqual(runner._resolve_python_exe({"BOT_PYTHON": "/custom/py"}), "/custom/py")
        self.assertEqual(runner._resolve_python_exe({"BOT_PYTHON": "  "}), sys.executable)

    def test_health_check_premarket_ignores_close_session_notion_failure(self):
        import io
        from contextlib import redirect_stdout
        repo_root = SHARED_DIR.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import run as runner

        now_dt = datetime(2026, 11, 27, 17, 0)
        today = now_dt.strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            bot_dir = fake_root / "a-share-bot"
            logs_dir = bot_dir / "logs"
            logs_dir.mkdir(parents=True)
            (logs_dir / "run.log").write_text(
                f"{today} 09:15  [OK]  A股开盘前瞻飞书推送成功 (premarket)\n"
                f"{today} 16:15  [OK]  A股收盘复盘飞书推送成功 (close)\n",
                encoding="utf-8",
            )
            (logs_dir / "run.jsonl").write_text(
                "\n".join([
                    json.dumps({"ts": f"{today} 09:15", "status": "OK", "session": "premarket", "notion_ok": True}, ensure_ascii=False),
                    json.dumps({"ts": f"{today} 16:15", "status": "OK", "session": "close", "notion_ok": False, "notion_err": "HTTP 502"}, ensure_ascii=False),
                ]) + "\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.run_health_check(
                    "a-share",
                    session_filter="premarket",
                    now_dt=now_dt,
                    missed_lookback=0,
                    missing_wait_sec=0,
                    repo_root=fake_root,
                )
            self.assertEqual(rc, 0)
            self.assertNotIn("notion_ok=False", buf.getvalue())
            self.assertIn("OK", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
