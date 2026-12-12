"""Offline characterization tests for market bots, run.py Level 1 repair, and bot_utils."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime as real_datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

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


sr = _load_module("char_us_stock_report", BOTS_DIR / "us stock bot", "stock_report.py")
asr = _load_module("char_a_share_report", BOTS_DIR / "a-share-bot", "a_share_report.py")


def _make_us_quotes(session_str: str = "2026-11-19") -> dict:
    quotes = {}

    def _q(last: float, pct: float, name: str = "") -> dict:
        return {
            "last": f"{last:,.2f}",
            "change_pct": f"{pct:+.2f}%",
            "open": f"{last * 0.995:,.2f}",
            "high": f"{last * 1.01:,.2f}",
            "low": f"{last * 0.99:,.2f}",
            "previous_day_closing": f"{last / (1 + pct / 100):,.2f}",
            "yrhiprice": f"{last * 1.05:,.2f}",
            "yrloprice": f"{last * 0.80:,.2f}",
            "last_time": f"{session_str} 16:00:00",
            "shortName": name,
        }

    quotes[".SPX"] = _q(6000.0, 0.85, "S&P 500")
    quotes[".IXIC"] = _q(19200.0, 1.35, "Nasdaq")
    quotes[".DJI"] = _q(44100.0, 0.40, "Dow")
    quotes[".RUT"] = _q(2350.0, 1.10, "Russell 2000")
    quotes["US2Y"] = _q(4.25, -0.50, "US 2Y")
    quotes["US10Y"] = _q(4.42, -0.30, "US 10Y")
    quotes[".VIX"] = _q(15.20, -4.10, "VIX")
    quotes[".VIX3M"] = _q(17.80, -2.00, "VIX3M")
    quotes[".DXY"] = _q(105.40, -0.25, "DXY")
    quotes["XAU="] = _q(2680.0, 0.60, "Gold")
    quotes["@LCO.1"] = _q(73.50, -0.80, "Brent")
    quotes["SOXX"] = _q(228.0, 2.10, "SOXX")
    quotes["HYG"] = _q(79.40, 0.25, "HYG")
    quotes["IEI"] = _q(117.10, 0.10, "IEI")
    quotes["RSP"] = _q(182.50, 0.95, "RSP")

    sec_pcts = [1.9, 1.4, 1.1, 0.7, 0.4, 0.1, -0.1, -0.3, -0.6, -0.9, -1.3]
    for (sym, name), pct in zip(sr.SECTORS, sec_pcts):
        quotes[sym] = _q(100.0, pct, name)

    for sym, _ in (sym_pair for members in sr.SECTOR_STOCKS.values() for sym_pair in members):
        if sym not in quotes:
            quotes[sym] = _q(150.0, 0.5 if sym in ("NVDA", "AAPL", "MSFT") else -0.4, sym)
    quotes["NVDA"] = _q(145.0, 3.20, "NVIDIA")
    quotes["XOM"] = _q(118.0, -1.80, "Exxon")

    for sym in sr.CORE_BREADTH_30 + sr.WATCHLIST:
        if sym not in quotes:
            quotes[sym] = _q(120.0, 0.35, sym)
    return quotes


def _make_us_gather_data(session_str: str = "2026-11-19") -> dict:
    return {
        "quotes": _make_us_quotes(session_str),
        "session": session_str,
        "crypto": {
            "prices": {
                "BTC": "$95,000 (+2.1%)",
                "ETH": "$3,400 (+1.5%)",
                "BNB": "$620 (+0.4%)",
                "SOL": "$215 (+3.0%)",
                "XRP": "$1.12 (+0.5%)",
                "HYPE": "$24.5 (+4.2%)",
            },
            "global": {
                "total_market_cap_b": "$3.20T",
                "market_cap_change_24h": "+1.8%",
                "btc_dominance": "58.2%",
                "bull_bear_label": "牛市主导",
            },
            "fear_val": "72",
            "fear_label": "Greed",
            "perp": {
                "BTC": {"ann_funding": "+10.5%", "oi_24h_chg": "+2.3%", "venue": "Binance"},
                "ETH": {"ann_funding": "+9.2%", "oi_24h_chg": "+1.1%", "venue": "Binance"},
            },
        },
        "ma_trends": {
            ".SPX": "MA20上方 | RSI=61.2",
            ".IXIC": "MA20上方 | RSI=63.4",
            ".RUT": "MA20上方 | RSI=57.0",
        },
        "rvols": {".SPX": 1.15, ".IXIC": 1.22, ".RUT": 0.98},
        "fin_events": {
            "window": "2026-11-20 ~ 2026-11-26",
            "holiday_alerts": [],
            "today_actuals": [
                {"event": "Initial Jobless Claims", "actual": "215K", "consensus": "220K", "previous": "217K"}
            ],
            "earnings": [
                {"date": "2026-11-20", "time": "AMC", "symbol": "NVDA", "is_custom": True, "market_cap": 3.5e12}
            ],
            "macro": [
                {"date": "2026-11-25", "event": "PCE", "consensus": "2.8%", "previous": "2.7%"}
            ],
        },
        "custom_watchlist": {
            "name": "AI 自选股",
            "emoji": "🍰",
            "groups": [
                {"name": "芯片层", "emoji": "🧠", "tickers": [{"symbol": "NVDA", "name": "英伟达"}]}
            ],
        },
        "ledger_block": "",
        "exa_catalysts": [],
        "exa_macro_lines": [],
        "news_lines": ["[CNBC] Chipmakers lead rally on AI demand\n链接: https://www.cnbc.com/1"],
        "news_count": 1,
        "entries": [MagicMock()],
        "zero_sources": [],
        "source_stats": {"www.cnbc.com": {"fetched": 1, "kept": 1}},
        "stale_sources": {},
        "today": "2026-11-20",
    }


def _make_a_share_quotes(sh_time: str, us_time: str) -> dict[str, dict]:
    quotes: dict[str, dict] = {}

    def _q(code: str, name: str, last: float, pct: float, amount_yi: float = 50.0, t_str: str = sh_time) -> dict:
        return {
            "code": code,
            "name": name,
            "last": last,
            "prev_close": last / (1 + pct / 100) if pct > -99 else last,
            "open": last * 0.998,
            "high": last * 1.012,
            "low": last * 0.992,
            "pct": pct,
            "pct_str": f"{pct:+.2f}%",
            "turnover_rate": 1.8,
            "amplitude": 2.0,
            "amount_yi": amount_yi,
            "time": t_str,
        }

    for code, label in asr.CN_INDICES:
        pct = 1.15 if code in ("sz399006", "sh000852") else 0.55
        amt = 8500.0 if code == "sh000001" else (11200.0 if code == "sz399001" else 300.0)
        quotes[code] = _q(code, label, 3400.0, pct, amount_yi=amt)
    quotes["sh000922"] = _q("sh000922", "中证红利", 5200.0, -0.20, amount_yi=120.0)

    for code, label in asr.CN_BOND_ETFS + asr.CN_CSI300_ETFS + asr.CN_BROAD_ETFS:
        if code not in quotes:
            quotes[code] = _q(code, label, 4.10, 0.45, amount_yi=42.0)

    sec_names = list(asr.CN_SECTOR_POOL.keys())
    for idx, sec_name in enumerate(sec_names):
        base_pct = 2.4 - idx * 0.32
        for m_idx, (code, nm) in enumerate(asr.CN_SECTOR_POOL[sec_name]):
            stock_pct = base_pct + (0.4 - m_idx * 0.15)
            quotes[code] = _q(code, nm, 50.0 + idx, stock_pct, amount_yi=25.0)

    for code, label in asr.US_MAPPING:
        quotes[code] = _q(code, label, 200.0, 0.75, amount_yi=0.0, t_str=us_time)

    return quotes


class _FakePremarketDatetime(real_datetime):
    @classmethod
    def now(cls, tz=None):
        # 2026-11-17 is Tuesday, 09:10 inside premarket window (08:30-09:24)
        return cls(2026, 11, 17, 9, 10, 0)


class _FakeCloseDatetime(real_datetime):
    @classmethod
    def now(cls, tz=None):
        # 2026-11-17 is Tuesday, 16:15 inside close window (>=15:00)
        return cls(2026, 11, 17, 16, 15, 0)


class TestUSStockFetchCharacterization(unittest.TestCase):
    def test_session_date_excludes_24h_assets_and_accepts_cash_etf(self):
        quotes = {"XAU=": {"last_time": "2026-11-30T02:00:00Z"},
                  "@LCO.1": {"last_time": "2026-11-30T02:00:00Z"}}
        self.assertEqual(sr.session_date(quotes), "")
        quotes["XLK"] = {"last_time": "2026-11-27 16:00:00"}
        self.assertEqual(sr.session_date(quotes), "2026-11-27")
        quotes[".SPX"] = {"last_time": "2026-11-30T16:00:00-0500"}
        self.assertEqual(sr.session_date(quotes), "2026-11-30")

    def test_unchanged_and_missing_are_excluded_from_directional_rankings(self):
        data = _make_us_gather_data()
        for ticker, change in (("NVDA", "UNCH"), ("AAPL", "N/A"), ("MSFT", "-1%"), ("AMZN", "+1%")):
            data["quotes"][ticker]["change_pct"] = change
        with patch.object(sr, "WATCHLIST", ["NVDA", "AAPL", "MSFT", "AMZN"]), \
             patch.object(sr, "_format_us_memory_block", return_value=""):
            ctx = sr.build_context(data)
        gainers = ctx.split("【全市场焦点个股涨幅前 8】\n")[1].split("----------------")[0]
        losers = ctx.split("【全市场焦点个股跌幅前 8】\n")[1].split("----------------")[0]
        self.assertEqual([line.split(":")[0] for line in gainers.splitlines()], ["AMZN"])
        self.assertEqual([line.split(":")[0] for line in losers.splitlines()], ["MSFT"])
        self.assertEqual(sr._pct(data["quotes"]["NVDA"]), 0)
        self.assertIsNone(sr._num("UNCH"))

    def test_expired_calendars_warn_on_cross_year_lookahead(self):
        with patch.object(sr, "parallel_map", return_value=[]):
            alerts = sr.fetch_financial_events("2027-12-30")["holiday_alerts"]
        self.assertTrue(any("仅覆盖至 2027" in a for a in alerts))
        with self.assertWarnsRegex(UserWarning, "仅覆盖至 2027"):
            asr._next_cn_trading_day(real_datetime(2027, 12, 31))

    def test_cnbc_merges_list_and_singleton_batches_by_symbol(self):
        symbols = [f"TEST{i}" for i in range(51)]
        quotes = [{"symbol": sym, "last": str(i + 1)} for i, sym in enumerate(symbols)]

        def get_quotes(url, **kwargs):
            requested = parse_qs(urlsplit(url).query)["symbols"][0].split("|")
            if requested == symbols[:50]:
                payload = quotes[:50] + [{"error": "no such symbol"}]
            elif requested == symbols[50:]:
                payload = quotes[-1]
            else:
                raise AssertionError(f"Unexpected batch: {requested}")
            response = MagicMock()
            response.json.return_value = {"FormattedQuoteResult": {"FormattedQuote": payload}}
            return response

        with patch.object(sr.SESSION, "get", side_effect=get_quotes) as fetch:
            self.assertEqual(sr.fetch_quotes(symbols), {q["symbol"]: q for q in quotes})
            self.assertEqual(fetch.call_count, 2)

    def test_build_context_renders_quotes_crypto_events_and_watchlist(self):
        data = _make_us_gather_data("2026-11-19")
        with tempfile.TemporaryDirectory() as tmp:
            mem_path = Path(tmp) / "market_memory.json"
            with patch.object(sr, "MARKET_MEMORY", mem_path):
                ctx = sr.build_context(data)

        self.assertIn("【收盘交易日】2026-11-19", ctx)
        self.assertIn("标普500:", ctx)
        self.assertIn("【均衡宽度、久期中性信用与双维度趋势/波动率】", ctx)
        self.assertIn("恐惧贪婪指数: 72 (Greed)", ctx)
        self.assertIn("即将到来的重大财报（★为个人自选股）：11-20 AMC ★NVDA", ctx)
        self.assertIn("【🍰 AI 自选股追踪（共 1 只）】", ctx)
        self.assertIn("【11大板块表现（按涨跌幅排序）】", ctx)
        self.assertIn("【领涨 Top 3 板块 & 领跌 Top 3 板块（含各板块内 Top 3 个股）】", ctx)
        self.assertIn("[CNBC] Chipmakers lead rally on AI demand", ctx)

    def test_run_fetch_happy_path_writes_fetch_meta_and_last_context(self):
        data = _make_us_gather_data("2026-11-19")
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            log_file = tdir / "run.log"
            fetch_meta = tdir / "fetch_meta.json"
            last_context = tdir / "last_context.txt"
            last_session = tdir / ".last_session"
            mem_path = tdir / "market_memory.json"

            # Explicit force must bypass both the early session guard and the post-fetch guard.
            last_session.write_text(data["session"], encoding="utf-8")
            buf = io.StringIO()
            with patch.object(sr, "LOG_FILE", log_file), \
                 patch.object(sr, "FETCH_META", fetch_meta), \
                 patch.object(sr, "LAST_CONTEXT", last_context), \
                 patch.object(sr, "LAST_SESSION", last_session), \
                 patch.object(sr, "MARKET_MEMORY", mem_path), \
                 patch.object(sr, "write_log", MagicMock()), \
                 patch.object(sr, "already_ran_today", return_value=False), \
                 patch.object(sr, "_proxy_ok", return_value=True), \
                 patch.dict(os.environ, {"FORCE_RUN": "1"}), \
                 patch.object(sr, "gather", return_value=data) as gather, \
                 redirect_stdout(buf):
                rc = sr.run_fetch()

            gather.assert_called_once_with(skip_if_session="")
            self.assertEqual(rc, 0)
            self.assertIn("=== FETCH_OK ===", buf.getvalue())
            self.assertTrue(fetch_meta.exists())
            meta = json.loads(fetch_meta.read_text(encoding="utf-8"))
            self.assertEqual(meta["session"], "2026-11-19")
            self.assertEqual(meta["metrics"]["rss_kept"], 1)
            self.assertIn("indices", meta["snapshot"])
            self.assertTrue(last_context.exists())
            saved = last_context.read_text(encoding="utf-8")
            self.assertIn("=== FETCH_OK ===", saved)
            self.assertIn("=== CONTEXT_BEGIN ===", saved)
            self.assertIn("=== CONTEXT_END ===", saved)
            self.assertIn("【收盘交易日】2026-11-19", saved)


class TestAShareFetchCharacterization(unittest.TestCase):
    def test_official_pmi_search_and_hints_follow_actual_month_end(self):
        for today, month in [("2026-02-28", "2026-02"), ("2028-02-29", "2028-02"),
                             ("2026-03-01", "2026-02"), ("2027-01-01", "2026-12")]:
            with self.subTest(today=today), patch.object(asr, "exa_search_fallback", return_value=[]) as search:
                asr.enrich_cn_macro_events([], today)
                search.assert_called_once()
                self.assertIn(month, search.call_args.args[0])
        for dt, expected in [(real_datetime(2026, 2, 25), "02-28"), (real_datetime(2028, 2, 25), "02-29"),
                             (real_datetime(2026, 3, 29), "03-31")]:
            hints = [item for item in asr._build_cn_macro_calendar_hints(dt) if "官方制造业" in item]
            self.assertEqual(len(hints), 1)
            self.assertTrue(hints[0].startswith(expected))
        with patch.object(asr, "exa_search_fallback") as search:
            asr.enrich_cn_macro_events([], "2026-03-30")
            search.assert_not_called()

    def test_gtimg_decodes_quote_positions_and_ignores_truncated_rows(self):
        fields = [""] * 44
        for index, value in {
            1: "上证指数", 3: "3210", 4: "3200", 5: "3190", 30: "20261203150000",
            32: "0.31", 33: "3220", 34: "3185", 37: "250000", 38: "1.65", 43: "1.09",
        }.items():
            fields[index] = value
        quote_text = 'v_sh000001="' + "~".join(fields) + '";'
        response = MagicMock(text='v_bad="short";\n' + quote_text)
        with patch.object(asr.DIRECT_SESSION, "get", return_value=response):
            quotes = asr.fetch_gtimg_quotes(["bad", "sh000001"])
        self.assertEqual(quotes, {"sh000001": {
            "code": "sh000001", "name": "上证指数", "last": 3210, "prev_close": 3200,
            "open": 3190, "high": 3220, "low": 3185, "pct": 0.31, "pct_str": "+0.31%",
            "turnover_rate": 1.65, "amplitude": 1.09, "amount_yi": 25, "time": "20261203150000",
        }})

    def test_run_fetch_premarket_and_close_happy_paths(self):
        fake_macro = {
            "hf_CHA50CFD": {"name": "富时A50", "last": 13500.0, "pct": 0.45},
            "fx_susdcnh": {"name": "离岸人民币", "last": 7.2100, "pct": -0.10},
            "nf_IF0": {"name": "IF主力", "last": 4010.0, "pct": 0.50},
        }
        fake_btc = {"last": 92000.0, "pct": 1.25}
        fake_breadth = {"up": 3200, "down": 1800, "zt": 65, "dt": 4, "zb": 15, "max_lbc": 5}
        fake_turn = {f"2026-11-{d:02d}": 18000.0 for d in range(1, 17)}
        fake_ma = {
            "text": "MA20上方 | RSI=58.0",
            "bar": {"date": "2026-11-16", "close": 3400.0, "pct": 0.55, "amplitude": 1.8},
        }
        fake_tele = ["[宏观政策] 央行开展7天期逆回购操作维护流动性合理充裕"]

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            (logs / "archive").mkdir()
            us_bot_logs = tdir / "us_bot" / "logs"
            us_bot_logs.mkdir(parents=True)
            us_mkt = us_bot_logs / "report_market.txt"
            us_mkt.write_text(
                "<b>🗽 美股收盘 & 加密行情 · 2026-11-16</b>\n标普收涨。",
                encoding="utf-8",
            )
            us_ts = bot_utils.bot_timestamp(real_datetime(2026, 11, 17, 9, 5, 0), "Asia/Shanghai")
            os.utime(us_mkt, (us_ts, us_ts))
            (logs / "archive" / "2026-11-16_close.txt").write_text(
                "<b>🇨🇳 A股收盘复盘 · 2026-11-16</b>\n前日收涨。",
                encoding="utf-8",
            )

            common_patches = [
                patch.object(asr, "BASE", tdir),
                patch.object(asr, "LOG_FILE", logs / "run.log"),
                patch.object(asr, "JSONL_FILE", logs / "run.jsonl"),
                patch.object(asr, "FETCH_META", logs / "fetch_meta.json"),
                patch.object(asr, "LAST_CONTEXT", logs / "last_context.txt"),
                patch.object(asr, "MARKET_MEMORY", logs / "market_memory.json"),
                patch.object(asr, "ARCHIVE_DIR", logs / "archive"),
                patch.object(asr, "US_BOT_DIR", tdir / "us_bot"),
                patch.object(asr, "write_log", MagicMock()),
                patch.object(asr, "fetch_sina_macro_and_futures", return_value=fake_macro),
                patch.object(asr, "fetch_btc_realtime", return_value=fake_btc),
                patch.object(asr, "fetch_cn_breadth_and_limits", return_value=fake_breadth),
                patch.object(asr, "fetch_cn_sectors_top3", return_value=None),
                patch.object(asr, "fetch_cn_turnover_history", return_value=fake_turn),
                patch.object(asr, "fetch_cn_margin_balance", return_value={}),
                patch.object(asr, "fetch_ma_trend_detail", return_value=fake_ma),
                patch.object(asr, "fetch_sina_telegraph", return_value=fake_tele),
                patch.object(asr, "exa_enrich_enabled", return_value=False),
                patch.dict(os.environ, {"FORCE_RUN": ""}),
            ]

            with ExitStack() as stack:
                for p in common_patches:
                    stack.enter_context(p)

                # 1. Premarket happy path
                pre_quotes = _make_a_share_quotes("20261116150000", "2026-11-16 16:00:00")
                buf_pre = io.StringIO()
                with patch.object(asr, "datetime", _FakePremarketDatetime), \
                     patch.object(asr, "fetch_gtimg_quotes", return_value=pre_quotes), \
                     redirect_stdout(buf_pre):
                    rc_pre = asr.run_fetch("premarket")

                self.assertEqual(rc_pre, 0)
                self.assertIn("=== FETCH_PREMARKET_OK ===", buf_pre.getvalue())
                self.assertTrue((logs / "fetch_meta_premarket.json").exists())
                self.assertTrue((logs / "fetch_meta.json").exists())
                pre_meta = json.loads((logs / "fetch_meta_premarket.json").read_text(encoding="utf-8"))
                self.assertEqual(pre_meta["metrics"]["session"], "premarket")
                pre_ctx = (logs / "last_context.txt").read_text(encoding="utf-8")
                self.assertIn("=== FETCH_PREMARKET_OK ===", pre_ctx)
                self.assertIn("=== CONTEXT_BEGIN ===", pre_ctx)
                self.assertIn("=== CONTEXT_END ===", pre_ctx)
                self.assertIn("场次模式：开盘前瞻", pre_ctx)
                self.assertIn("标普收涨", pre_ctx)
                self.assertIn("前日收涨", pre_ctx)

                # 2. Close happy path
                close_quotes = _make_a_share_quotes("20261117150000", "2026-11-16 16:00:00")
                buf_cls = io.StringIO()
                with patch.object(asr, "datetime", _FakeCloseDatetime), \
                     patch.object(asr, "fetch_gtimg_quotes", return_value=close_quotes), \
                     redirect_stdout(buf_cls):
                    rc_cls = asr.run_fetch("close")

                self.assertEqual(rc_cls, 0)
                self.assertIn("=== FETCH_CLOSE_OK ===", buf_cls.getvalue())
                self.assertTrue((logs / "fetch_meta_close.json").exists())
                self.assertTrue((logs / "fetch_meta.json").exists())
                cls_meta = json.loads((logs / "fetch_meta_close.json").read_text(encoding="utf-8"))
                self.assertEqual(cls_meta["metrics"]["session"], "close")
                cls_ctx = (logs / "last_context.txt").read_text(encoding="utf-8")
                self.assertIn("=== FETCH_CLOSE_OK ===", cls_ctx)
                self.assertIn("=== CONTEXT_BEGIN ===", cls_ctx)
                self.assertIn("=== CONTEXT_END ===", cls_ctx)
                self.assertIn("场次模式：收盘复盘", cls_ctx)


class TestRunPyHealthLevel1RepairCharacterization(unittest.TestCase):
    def test_run_health_check_triggers_level1_resend_when_draft_fresh(self):
        now_dt = real_datetime(2026, 11, 20, 10, 0, 0)
        today = now_dt.strftime("%Y-%m-%d")

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            logs_dir = fake_root / "AI Daily News Bot" / "logs"
            logs_dir.mkdir(parents=True)
            log_file = logs_dir / "run.log"
            draft_file = logs_dir / "report_draft.txt"

            log_file.write_text(
                f"{today} 09:05  [FAIL]  飞书推送失败: ConnectionError timeout\n",
                encoding="utf-8",
            )
            draft_file.write_text('<b>📋 AI 产业日报</b>\n<a href="https://example.com">x</a>', encoding="utf-8")
            fresh_ts = bot_utils.bot_timestamp(now_dt - timedelta(minutes=5))
            os.utime(draft_file, (fresh_ts, fresh_ts))

            def _fake_resend(bot_key, mode, extra_args=None, *, repo_root=None):
                with log_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"{today} 09:06  [OK]  Level 1 重发成功\n")
                return 0

            buf = io.StringIO()
            with patch.object(runner, "run_bot_mode", side_effect=_fake_resend) as mock_run, \
                 patch.dict(os.environ, {"REPAIR_RETRY_DELAY": "0"}), \
                 redirect_stdout(buf):
                rc = runner.run_health_check(
                    "ai-news",
                    now_dt=now_dt,
                    missed_lookback=0,
                    missing_wait_sec=0,
                    repo_root=fake_root,
                )

            self.assertEqual(rc, 0)
            mock_run.assert_called_once_with("ai-news", "send", [], repo_root=fake_root)
            self.assertIn("Level 1 重发自愈成功", buf.getvalue())

    def test_run_health_check_skips_level1_when_draft_stale(self):
        now_dt = real_datetime(2026, 11, 20, 10, 0, 0)
        today = now_dt.strftime("%Y-%m-%d")

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            logs_dir = fake_root / "AI Daily News Bot" / "logs"
            logs_dir.mkdir(parents=True)
            log_file = logs_dir / "run.log"
            draft_file = logs_dir / "report_draft.txt"

            log_file.write_text(
                f"{today} 09:05  [FAIL]  飞书推送失败: ConnectionError timeout\n",
                encoding="utf-8",
            )
            draft_file.write_text('<b>📋 AI 产业日报</b>\n<a href="https://example.com">x</a>', encoding="utf-8")
            # Older than 2h and from prior calendar day -> _drafts_fresh returns False
            stale_ts = bot_utils.bot_timestamp(now_dt - timedelta(hours=24))
            os.utime(draft_file, (stale_ts, stale_ts))

            buf = io.StringIO()
            with patch.object(runner, "run_bot_mode") as mock_run, \
                 patch.dict(os.environ, {"REPAIR_RETRY_DELAY": "0"}), \
                 redirect_stdout(buf):
                rc = runner.run_health_check(
                    "ai-news",
                    now_dt=now_dt,
                    missed_lookback=0,
                    missing_wait_sec=0,
                    repo_root=fake_root,
                )

            self.assertEqual(rc, 1)
            mock_run.assert_not_called()
            self.assertIn("需人工或 Agent 介入", buf.getvalue())


class TestBotUtilsFetchHelpersCharacterization(unittest.TestCase):
    def test_update_zero_streak_increments_and_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            streak_path = Path(tmp) / ".zero_streak.json"
            all_srcs = ["src_a", "src_b"]

            self.assertEqual(bot_utils.update_zero_streak(streak_path, ["src_a"], all_srcs, threshold=3), {})
            self.assertEqual(bot_utils.update_zero_streak(streak_path, ["src_a"], all_srcs, threshold=3), {})
            self.assertEqual(
                bot_utils.update_zero_streak(streak_path, ["src_a"], all_srcs, threshold=3),
                {"src_a": 3},
            )

            # Non-zero day resets streak
            self.assertEqual(bot_utils.update_zero_streak(streak_path, [], all_srcs, threshold=3), {})
            self.assertEqual(json.loads(streak_path.read_text(encoding="utf-8")), {})

            # Next zero day starts back at 1
            self.assertEqual(bot_utils.update_zero_streak(streak_path, ["src_a"], all_srcs, threshold=3), {})
            self.assertEqual(json.loads(streak_path.read_text(encoding="utf-8")), {"src_a": 1})

    def test_fetch_article_text_extracts_paragraphs_and_caps_chars(self):
        html_doc = (
            "<html><head><style>body { color: red; }</style></head><body>"
            '<script>console.log("ignore_me");</script>'
            "<p>Nav</p>"
            "<p>First substantive paragraph describing distributed inference optimization in production clusters.</p>"
            "<p>Second substantive paragraph explaining memory bandwidth bottlenecks and quantization gains across GPUs.</p>"
            "</body></html>"
        ).encode("utf-8")

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        mock_resp.encoding = "utf-8"
        mock_resp.is_redirect = False
        mock_resp.iter_content.return_value = [html_doc]
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_resp
        mock_cm.__exit__.return_value = False

        with patch("_bot_core.network._open_article", return_value=mock_cm):
            text = bot_utils.fetch_article_text(
                "https://example.com/article",
                max_chars=120,
                min_chars=50,
            )

        self.assertEqual(len(text), 120)
        self.assertIn("First substantive paragraph", text)
        self.assertNotIn("ignore_me", text)
        self.assertNotIn("color: red", text)
        self.assertNotIn("Nav", text)


if __name__ == "__main__":
    unittest.main()
