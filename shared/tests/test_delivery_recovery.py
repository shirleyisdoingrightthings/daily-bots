"""Offline checks for interrupted delivery and archive recovery."""

import json
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

SHARED = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SHARED), str(SHARED.parent)]

import bot_utils as bu
import requests
import run
from _bot_core.delivery_state import serialize_delivery
from _bot_core.feishu import FeishuRejected
from bot_registry import load_jsonl_rows
from notion_reconcile import collect_reconcile_tasks


class DeliveryRecoveryTests(unittest.TestCase):
    def test_confirmed_cards_are_skipped_after_rejection_and_after_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.log"
            send = serialize_delivery(lambda: path)(
                lambda: bu.send_feishu("report", "https://example.test/hook")
            )
            card = Mock(side_effect=[None, FeishuRejected("declined"), None])
            with patch.object(bu, "_feishu_send_card", card), patch.object(
                bu, "paginate_feishu", return_value=["first", "second"]
            ), patch.object(bu.time, "sleep"):
                with self.assertRaises(FeishuRejected):
                    send()
                self.assertEqual(send(), 2)
                self.assertEqual(send(), 2)
            self.assertEqual([call.args[1] for call in card.call_args_list], ["first", "second", "second"])

    def test_unknown_card_requires_explicit_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.log"
            send = serialize_delivery(lambda: path)(
                lambda: bu.send_feishu("report", "https://example.test/hook")
            )
            card = Mock(side_effect=[requests.ReadTimeout("timeout"), None])
            with patch.object(bu, "_feishu_send_card", card), patch.object(
                bu, "paginate_feishu", return_value=["first", "second"]
            ), patch.object(bu.time, "sleep"), patch.dict("os.environ", {"FEISHU_UNCERTAIN_ACTION": ""}):
                with self.assertRaises(requests.ReadTimeout):
                    send()
                with self.assertRaisesRegex(ValueError, "送达结果未知"):
                    send()
                with patch.dict("os.environ", {"FEISHU_UNCERTAIN_ACTION": "report:1:confirmed"}):
                    self.assertEqual(send(), 2)
            self.assertEqual([call.args[1] for call in card.call_args_list], ["first", "second"])

    def test_feishu_requires_explicit_success_and_does_not_replay_ambiguous_response(self):
        for body in ({}, {"code": False}, []):
            response = Mock(ok=True, status_code=200)
            response.json.return_value = body
            with patch.object(bu._FEISHU_SESSION, "post", return_value=response) as post:
                with self.assertRaises(requests.RequestException):
                    bu._feishu_send_card("https://example.test/hook", "report")
            post.assert_called_once()

    def test_worker_failure_is_recoverable_without_parent_send_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = root / "AI Daily News Bot" / "logs"
            archive = logs / "archive"
            archive.mkdir(parents=True)
            day = datetime.now().date().isoformat()
            (archive / f"{day}.txt").write_text("Daily report", encoding="utf-8")
            journal = logs / "run.jsonl"
            pending = {"status": "ARCHIVE_PENDING", "notion_attempt": "offline",
                       "notion_async": True, "notion_started_at": time.time(),
                       "notion_ok": None, "notion_date": day}
            result = {"status": "ARCHIVE", "notion_attempt": "offline", "notion_ok": False}
            journal.write_text(json.dumps(pending) + "\n", encoding="utf-8")
            self.assertEqual(collect_reconcile_tasks(bots_root=root, target_dates={day}), [])
            with journal.open("a", encoding="utf-8") as output:
                output.write(json.dumps(result) + "\n")
            self.assertTrue(load_jsonl_rows(journal)[0]["archive_only"])
            self.assertEqual(len(collect_reconcile_tasks(bots_root=root, target_dates={day})), 1)

    def test_missing_log_only_fails_when_session_is_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for hour, expected in ((8, 0), (17, 1), (22, 1)):
                with self.subTest(hour=hour):
                    actual = run.run_health_check(
                        "ai-news", now_dt=datetime(2026, 12, 4, hour),
                        missing_wait_sec=0, missed_lookback=0, repo_root=root,
                    )
                    self.assertEqual(actual, expected)
            self.assertEqual(run.run_health_check(
                "us-stock", now_dt=datetime(2026, 12, 5, 17),
                missing_wait_sec=0, missed_lookback=0, repo_root=root,
            ), 1)
            self.assertEqual(run.run_health_check(
                "us-stock", now_dt=datetime(2026, 12, 6, 17),
                missing_wait_sec=0, missed_lookback=0, repo_root=root,
            ), 0)

    def test_clock_skew_tolerance_and_corrupted_delivery_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = root / "AI Daily News Bot" / "logs"
            archive = logs / "archive"
            archive.mkdir(parents=True)
            day = datetime.now().date().isoformat()
            (archive / f"{day}.txt").write_text("Daily report", encoding="utf-8")

            journal = logs / "run.jsonl"
            now_ts = time.time()
            journal.write_text(
                json.dumps({
                    "status": "ARCHIVE_PENDING",
                    "notion_attempt": "async",
                    "notion_async": True,
                    "notion_started_at": now_ts + 5,
                    "notion_ok": None,
                    "notion_date": day,
                }) + "\n",
                encoding="utf-8",
            )
            self.assertIsNone(load_jsonl_rows(journal)[0]["notion_ok"])
            self.assertEqual(collect_reconcile_tasks(bots_root=root, target_dates={day}), [])

            for bad_ts in (now_ts + 120, now_ts - 1801):
                with self.subTest(bad_ts=bad_ts):
                    journal.write_text(
                        json.dumps({
                            "status": "ARCHIVE_PENDING",
                            "notion_attempt": "async",
                            "notion_async": True,
                            "notion_started_at": bad_ts,
                            "notion_ok": None,
                            "notion_date": day,
                        }) + "\n",
                        encoding="utf-8",
                    )
                    rows = load_jsonl_rows(journal)
                    self.assertFalse(rows[0]["notion_ok"])
                    self.assertEqual(len(collect_reconcile_tasks(bots_root=root, target_dates={day})), 1)

            log_path = root / "delivery" / "run.log"
            log_path.parent.mkdir(parents=True)
            (log_path.parent / "delivery_state.json").write_text("{corrupt", encoding="utf-8")
            send = serialize_delivery(lambda: log_path)(
                lambda: bu.send_feishu("report", "https://example.test/hook")
            )
            with self.assertRaises(ValueError) as ctx:
                send()
            self.assertIn("投递状态文件", str(ctx.exception))
