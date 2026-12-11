"""Offline unit tests for early SKIP_NO_NEW_SESSION short-circuit in us stock bot/stock_report.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SHARED_DIR = Path(__file__).resolve().parent.parent
BOTS_DIR = SHARED_DIR.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))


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


class TestStockReportEarlySkip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock_mod = _load_module(
            "test_stock_report_early_skip_mod",
            BOTS_DIR / "us stock bot",
            "stock_report.py",
        )

    def test_gather_short_circuits_when_session_matches(self):
        fail_fast = MagicMock(side_effect=AssertionError("must not be called"))
        spx_quotes = {".SPX": {"symbol": ".SPX", "last": "6032.38"}}

        with patch.object(self.stock_mod, "load_custom_watchlist", return_value=None), \
             patch.object(self.stock_mod, "fetch_quotes", return_value=spx_quotes), \
             patch.object(self.stock_mod, "session_date", return_value="2026-11-30"), \
             patch.object(self.stock_mod, "fetch_rss", fail_fast), \
             patch.object(self.stock_mod, "update_zero_streak", fail_fast), \
             patch.object(self.stock_mod, "fetch_crypto_snapshot", fail_fast), \
             patch.object(self.stock_mod, "fetch_financial_events", fail_fast), \
             patch.object(self.stock_mod, "fetch_us_ma_trends_detail", fail_fast), \
             patch.object(self.stock_mod, "exa_agent_verify_catalysts", fail_fast):
            res = self.stock_mod.gather(skip_if_session="2026-11-30")

        self.assertEqual(res, {"skipped_session": "2026-11-30", "session": "2026-11-30"})

    def test_run_fetch_emits_skip_no_new_session_without_rss_or_exa(self):
        fail_fast = MagicMock(side_effect=AssertionError("must not be called"))
        spx_quotes = {".SPX": {"symbol": ".SPX", "last": "6032.38"}}
        write_log_mock = MagicMock()

        with tempfile.TemporaryDirectory() as tmp:
            last_session_file = Path(tmp) / ".last_session"
            last_session_file.write_text("2026-11-30", encoding="utf-8")

            stdout_buf = io.StringIO()
            with patch.object(self.stock_mod, "LAST_SESSION", last_session_file), \
                 patch.object(self.stock_mod, "already_ran_today", return_value=False), \
                 patch.object(self.stock_mod, "_proxy_ok", return_value=True), \
                 patch.object(self.stock_mod, "load_custom_watchlist", return_value=None), \
                 patch.object(self.stock_mod, "fetch_quotes", return_value=spx_quotes), \
                 patch.object(self.stock_mod, "session_date", return_value="2026-11-30"), \
                 patch.object(self.stock_mod, "write_log", write_log_mock), \
                 patch.object(self.stock_mod, "fetch_rss", fail_fast), \
                 patch.object(self.stock_mod, "exa_agent_verify_catalysts", fail_fast), \
                 patch.dict(os.environ, {"FORCE_RUN": ""}), \
                 contextlib.redirect_stdout(stdout_buf):
                rc = self.stock_mod.run_fetch()

        self.assertEqual(rc, 0)
        self.assertIn("=== SKIP_NO_NEW_SESSION === 2026-11-30", stdout_buf.getvalue())
        write_log_mock.assert_called_once()
        self.assertEqual(write_log_mock.call_args[0][0], "WARN")

    def test_gather_proceeds_when_session_is_new(self):
        spx_quotes = {".SPX": {"symbol": ".SPX", "last": "6032.38"}}
        fetch_rss_mock = MagicMock(return_value=[])
        crypto_mock = {"prices": {"BTC": "$95,000"}, "fear_val": "65", "fear_label": "Greed"}
        fin_events_mock = {"earnings": [], "macro": []}
        drops_mock = {"dup": 0, "already_sent": 0, "stale": 0, "off_topic": 0, "no_content": 0}

        with tempfile.TemporaryDirectory() as tmp:
            zero_streak_file = Path(tmp) / ".zero_streak.json"
            with patch.object(self.stock_mod, "ZERO_STREAK", zero_streak_file), \
                 patch.object(self.stock_mod, "load_custom_watchlist", return_value=None), \
                 patch.object(self.stock_mod, "fetch_quotes", return_value=spx_quotes), \
                 patch.object(self.stock_mod, "session_date", return_value="2026-11-30"), \
                 patch.object(self.stock_mod, "fetch_rss", fetch_rss_mock), \
                 patch.object(self.stock_mod, "load_daily_ledger", return_value={"urls": set()}), \
                 patch.object(self.stock_mod, "format_ledger_context", return_value=""), \
                 patch.object(self.stock_mod, "build_news_context", return_value=([], {}, drops_mock)), \
                 patch.object(self.stock_mod, "update_zero_streak", return_value=[]), \
                 patch.object(self.stock_mod, "fetch_crypto_snapshot", return_value=crypto_mock), \
                 patch.object(self.stock_mod, "fetch_financial_events", return_value=fin_events_mock), \
                 patch.object(self.stock_mod, "_resolve_session_vix", return_value=(14.5, "14.50")), \
                 patch.object(self.stock_mod, "fetch_us_ma_trends_detail", return_value=({}, {})), \
                 patch.object(self.stock_mod, "exa_enrich_enabled", return_value=False):
                res = self.stock_mod.gather(skip_if_session="2026-11-29")

        self.assertGreaterEqual(fetch_rss_mock.call_count, 1)
        self.assertIsNotNone(res)
        self.assertEqual(res["session"], "2026-11-30")
        self.assertNotIn("skipped_session", res)


if __name__ == "__main__":
    unittest.main()
