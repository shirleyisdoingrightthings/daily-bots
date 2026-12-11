"""Offline tests for 15-day rolling log retention and 7-day local archive retention."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

SHARED_DIR = Path(__file__).resolve().parent.parent
BOTS_DIR = SHARED_DIR.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))
if str(BOTS_DIR) not in sys.path:
    sys.path.insert(0, str(BOTS_DIR))

import bot_utils  # noqa: E402
import run as run_cli  # noqa: E402


class TestLogRetention(unittest.TestCase):
    def test_resolve_retention_days_defaults_and_env_overrides(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(bot_utils.resolve_log_retention_days(), 15)
            self.assertEqual(bot_utils.resolve_archive_retention_days(), 7)
        with patch.dict(
            os.environ,
            {"BOT_LOG_RETENTION_DAYS": "21", "BOT_ARCHIVE_RETENTION_DAYS": "10"},
            clear=True,
        ):
            self.assertEqual(bot_utils.resolve_log_retention_days(), 21)
            self.assertEqual(bot_utils.resolve_archive_retention_days(), 10)

    def test_prune_run_log_drops_expired_entries_and_continuations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir(parents=True)
            log_path = logs_dir / "run.log"
            log_path.write_text(
                "2026-10-01 09:00  [OK]  old run\n"
                "  continuation detail of old run\n"
                "2026-11-17 09:00  [FAIL]  boundary expired\n"
                "2026-11-18 09:00  [OK]  boundary kept\n"
                "  continuation detail of kept run\n"
                "2026-12-03 09:20  [OK]  today run\n",
                encoding="utf-8",
            )

            res = bot_utils.prune_bot_logs(logs_dir, reference_date="2026-12-03")
            self.assertEqual(res["cutoff"], "2026-11-18")
            self.assertEqual(res["archive_cutoff"], "2026-11-26")
            self.assertEqual(res["run_log_removed"], 3)
            kept = log_path.read_text(encoding="utf-8")
            self.assertNotIn("2026-10-01", kept)
            self.assertNotIn("continuation detail of old run", kept)
            self.assertNotIn("2026-11-17", kept)
            self.assertIn("2026-11-18 09:00  [OK]  boundary kept", kept)
            self.assertIn("continuation detail of kept run", kept)
            self.assertIn("2026-12-03 09:20  [OK]  today run", kept)

            res2 = bot_utils.prune_bot_logs(logs_dir, reference_date="2026-12-03")
            self.assertEqual(res2["run_log_removed"], 0)

    def test_prune_run_jsonl_drops_expired_and_preserves_recent_or_undated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir(parents=True)
            jsonl_path = logs_dir / "run.jsonl"
            lines = [
                json.dumps({"ts": "2026-06-13 11:33", "status": "OK", "msg": "very old"}),
                json.dumps({"ts": "2026-11-17 23:59", "status": "OK", "msg": "day-16"}),
                json.dumps({"ts": "2026-11-18 09:00", "status": "OK", "msg": "day-15 kept"}),
                json.dumps({"ts": "2026-12-03 09:20", "status": "OK", "msg": "today"}),
                "{corrupted-undated-line",
            ]
            jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            res = bot_utils.prune_bot_logs(logs_dir, reference_date="2026-12-03")
            self.assertEqual(res["run_jsonl_removed"], 2)
            kept_lines = jsonl_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(kept_lines), 3)
            joined = "\n".join(kept_lines)
            self.assertNotIn("very old", joined)
            self.assertNotIn("day-16", joined)
            self.assertIn("day-15 kept", joined)
            self.assertIn("{corrupted-undated-line", joined)

    def test_prune_archive_txt_defaults_to_7_days_and_supports_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            archive_dir = logs_dir / "archive"
            archive_dir.mkdir(parents=True)

            expired_daily = archive_dir / "2026-11-25.txt"
            expired_pre = archive_dir / "2026-11-24_premarket.txt"
            excluded_old = archive_dir / "2026-11-10_close.txt"
            kept_boundary = archive_dir / "2026-11-26_close.txt"
            kept_today = archive_dir / "2026-12-03.txt"
            for f in (expired_daily, expired_pre, excluded_old, kept_boundary, kept_today):
                f.write_text("draft content", encoding="utf-8")

            dry = bot_utils.prune_bot_logs(
                logs_dir,
                reference_date="2026-12-03",
                exclude_paths={excluded_old},
                dry_run=True,
            )
            self.assertEqual(dry["archive_cutoff"], "2026-11-26")
            self.assertEqual(dry["archive_removed"], 2)
            self.assertTrue(expired_daily.exists())
            self.assertTrue(expired_pre.exists())

            live = bot_utils.prune_bot_logs(
                logs_dir,
                reference_date="2026-12-03",
                exclude_paths={excluded_old},
                dry_run=False,
            )
            self.assertEqual(live["archive_removed"], 2)
            self.assertFalse(expired_daily.exists())
            self.assertFalse(expired_pre.exists())
            self.assertTrue(excluded_old.exists())
            self.assertTrue(kept_boundary.exists())
            self.assertTrue(kept_today.exists())

    def test_archive_and_sync_notion_auto_prunes_7d_archive_and_15d_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            archive_dir = logs_dir / "archive"
            archive_dir.mkdir(parents=True)
            (archive_dir / "2026-11-06.txt").write_text("stale archive", encoding="utf-8")
            (archive_dir / "2026-11-07.txt").write_text("7d boundary archive", encoding="utf-8")
            (logs_dir / "run.log").write_text(
                "2026-10-29 09:00  [OK]  stale log\n"
                "2026-11-06 09:00  [OK]  15d-kept log\n",
                encoding="utf-8",
            )

            with patch("notion_archive.archive_to_notion", return_value=(True, "https://notion.so/ok")):
                meta = bot_utils.archive_and_sync_notion(
                    "<b>2026-11-14 日报</b>",
                    "🤖 AI 产业日报",
                    date_str="2026-11-14",
                    archive_dir=archive_dir,
                    async_notion=False,
                )

            self.assertTrue(meta["notion_ok"])
            self.assertTrue((archive_dir / "2026-11-14.txt").exists())
            self.assertTrue((archive_dir / "2026-11-07.txt").exists())
            self.assertFalse((archive_dir / "2026-11-06.txt").exists())
            log_txt = (logs_dir / "run.log").read_text(encoding="utf-8")
            self.assertNotIn("2026-10-29", log_txt)
            self.assertIn("2026-11-06", log_txt)

    def test_prune_uses_per_bot_dotenv_and_cli_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            bot = root / "AI Daily News Bot"
            bot.mkdir()
            (root / ".env").write_text("BOT_LOG_RETENTION_DAYS=22\n", encoding="utf-8")
            (bot / ".env").write_text("BOT_LOG_RETENTION_DAYS=10\nBOT_ARCHIVE_RETENTION_DAYS=3\n", encoding="utf-8")
            with patch("_bot_core.runtime.prune_bot_logs", return_value={
                "cutoff": "", "archive_cutoff": "", "run_log_removed": 0, "run_jsonl_removed": 0, "archive_removed": 0
            }) as prune:
                self.assertEqual(run_cli.run_prune_logs(archive_keep_days=4, dry_run=True, repo_root=root), 0)
            policies = {c.args[0].parent.name: (c.kwargs["keep_days"], c.kwargs["archive_keep_days"])
                        for c in prune.call_args_list}
            self.assertEqual(policies["AI Daily News Bot"], (10, 4))
            self.assertEqual(policies["us stock bot"], (22, 4))

    def test_run_prune_logs_scans_all_bots_with_separate_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            ai_logs = repo_root / "AI Daily News Bot" / "logs"
            (ai_logs / "archive").mkdir(parents=True)
            (ai_logs / "run.log").write_text(
                "2026-10-01 09:00  [OK]  old\n2026-12-03 09:00  [OK]  new\n",
                encoding="utf-8",
            )
            (ai_logs / "archive" / "2026-10-01.txt").write_text("old", encoding="utf-8")

            buf_dry = StringIO()
            with redirect_stdout(buf_dry):
                rc_dry = run_cli.run_prune_logs(
                    keep_days=15, archive_keep_days=7, reference_date="2026-12-03", dry_run=True, repo_root=repo_root
                )
            self.assertEqual(rc_dry, 0)
            self.assertIn("[DRY-RUN]", buf_dry.getvalue())
            self.assertIn("归档近 7 天", buf_dry.getvalue())
            self.assertTrue((ai_logs / "archive" / "2026-10-01.txt").exists())

            buf_live = StringIO()
            with redirect_stdout(buf_live):
                rc_live = run_cli.run_prune_logs(
                    keep_days=15, archive_keep_days=7, reference_date="2026-12-03", dry_run=False, repo_root=repo_root
                )
            self.assertEqual(rc_live, 0)
            self.assertIn("run.log 1 行", buf_live.getvalue())
            self.assertIn("archive 1 个", buf_live.getvalue())
            self.assertFalse((ai_logs / "archive" / "2026-10-01.txt").exists())
            self.assertEqual(
                (ai_logs / "run.log").read_text(encoding="utf-8"),
                "2026-12-03 09:00  [OK]  new\n",
            )


if __name__ == "__main__":
    unittest.main()
