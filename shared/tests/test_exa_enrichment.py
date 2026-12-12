"""Unit tests for Exa enrichment helpers in shared/bot_utils.py and stock_report.py."""

import os
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "us stock bot"))

import bot_utils
import stock_report


class TestExaHelpers(unittest.TestCase):
    def setUp(self):
        # Fake HTTP sessions must never probe a proxy inherited from the test host.
        proxy_lookup = patch("_bot_core.exa._resolve_proxy_cached", return_value=(None, False))
        proxy_lookup.start()
        self.addCleanup(proxy_lookup.stop)

    def test_exa_search_limits_results_and_normalizes_excerpts(self):
        session = MagicMock(proxies={})
        response = session.request.return_value
        response.status_code = 200
        response.json.return_value = {"results": [
            None, {}, {"title": " Report ", "url": "https://example.org/a",
                       "text": "short \n  excerpt", "publishedDate": "2026-11-19"},
        ]}
        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}):
            rows = bot_utils.exa_search_fallback("  rates  ", num_results=9, max_chars=8, session=session)
        payload = session.request.call_args.kwargs["json"]
        self.assertEqual(payload["numResults"], 5)
        self.assertEqual(payload["query"], "rates")
        self.assertEqual(rows, [{"title": "Report", "url": "https://example.org/a",
                                 "text": "short ex", "published_date": "2026-11-19"}])

    def test_effort_clamps_unsafe_modes(self):
        self.assertEqual(bot_utils._normalize_exa_effort("low"), "low")
        self.assertEqual(bot_utils._normalize_exa_effort("medium"), "medium")
        self.assertEqual(bot_utils._normalize_exa_effort("high"), "high")
        self.assertEqual(bot_utils._normalize_exa_effort("auto"), "high")
        self.assertEqual(bot_utils._normalize_exa_effort("ultra"), "high")

    def test_exa_enrich_enabled_switch(self):
        with patch.dict(os.environ, {"EXA_API_KEY": "test-key", "ENABLE_EXA_ENRICH": "0"}):
            self.assertFalse(bot_utils.exa_enrich_enabled(default_enabled=True))
        with patch.dict(os.environ, {"EXA_API_KEY": "test-key", "ENABLE_EXA_ENRICH": "1"}):
            self.assertTrue(bot_utils.exa_enrich_enabled(default_enabled=False))

    def test_stock_enrichment_requires_explicit_opt_in(self):
        for flag in (None, "", "invalid"):
            with self.subTest(flag=flag), patch.dict(os.environ, {"EXA_API_KEY": "test-key"}, clear=True):
                if flag is not None:
                    os.environ["ENABLE_EXA_ENRICH"] = flag
                self.assertFalse(bot_utils.exa_enrich_enabled())

    def test_paid_run_creation_is_never_replayed(self):
        def _post_send_ssl_eof():
            def getresponse():
                raise ssl.SSLEOFError(8, "EOF during response read")
            try:
                getresponse()
            except ssl.SSLEOFError as raw:
                return bot_utils.requests.exceptions.SSLError(raw)

        for outcome in (
            bot_utils.requests.Timeout(),
            bot_utils.requests.ReadTimeout(),
            bot_utils.requests.exceptions.SSLError("ambiguous ssl error"),
            _post_send_ssl_eof(),
            bot_utils.requests.ConnectionError("RemoteDisconnected"),
            503,
            307,
        ):
            session = MagicMock(proxies={"https": "https://proxy.example.org"})
            if isinstance(outcome, Exception):
                session.request.side_effect = outcome
            else:
                session.request.return_value.status_code = outcome
            with self.subTest(outcome=outcome), patch.dict(os.environ, {"EXA_API_KEY": "test-key"}), \
                 patch.object(bot_utils, "get_thread_session") as fallback:
                result = bot_utils.exa_agent_verify_catalysts(
                    [{"symbol": "AAA"}], market_label="美股", session_date="2026-11-19", session=session,
                )
                self.assertEqual(result, [])
                session.request.assert_called_once()
                self.assertFalse(session.request.call_args.kwargs["allow_redirects"])
                fallback.assert_not_called()

    def test_paid_run_creation_retries_once_on_pre_send_handshake_eof(self):
        def _handshake_ssl_eof():
            def do_handshake():
                raise ssl.SSLEOFError(8, "EOF occurred in violation of protocol")
            try:
                do_handshake()
            except ssl.SSLEOFError as raw:
                return bot_utils.requests.exceptions.SSLError(raw)

        for pre_send_err in (
            _handshake_ssl_eof(),
            bot_utils.requests.ConnectTimeout("connect timed out"),
            bot_utils.requests.exceptions.ProxyError("tunnel failed"),
        ):
            self.assertTrue(bot_utils._is_pre_send_network_error(pre_send_err))
            proxy_sess = MagicMock(proxies={"https": "http://127.0.0.1:1082"})
            proxy_sess.request.side_effect = pre_send_err

            direct_sess = MagicMock(proxies={})
            create_resp = MagicMock(status_code=200)
            create_resp.json.return_value = {"id": "run_retry_ok", "status": "completed", "output": {"structured": {"items": []}}}
            direct_sess.request.return_value = create_resp

            with self.subTest(err=type(pre_send_err).__name__), \
                 patch.dict(os.environ, {"EXA_API_KEY": "test-key"}), \
                 patch.object(bot_utils, "get_thread_session", return_value=direct_sess) as fallback, \
                 patch.object(bot_utils.time, "sleep"):
                result = bot_utils.exa_agent_verify_catalysts(
                    [{"symbol": "AAA"}], market_label="美股", session_date="2026-11-19", session=proxy_sess,
                )
            self.assertEqual(result, [])
            proxy_sess.request.assert_called_once()
            fallback.assert_called_once_with(direct=True, proxy_url=None)
            direct_sess.request.assert_called_once()
            self.assertFalse(direct_sess.request.call_args.kwargs["allow_redirects"])

    def test_paid_run_creation_caps_pre_send_retries_at_one(self):
        proxy_sess = MagicMock(proxies={"https": "http://127.0.0.1:1082"})
        proxy_sess.request.side_effect = bot_utils.requests.ConnectTimeout("proxy connect timeout")
        direct_sess = MagicMock(proxies={})
        direct_sess.request.side_effect = bot_utils.requests.ConnectTimeout("direct connect timeout")

        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}), \
             patch.object(bot_utils, "get_thread_session", return_value=direct_sess), \
             patch.object(bot_utils.time, "sleep"):
            result = bot_utils.exa_agent_verify_catalysts(
                [{"symbol": "AAA"}], market_label="美股", session_date="2026-11-19", session=proxy_sess,
            )
        self.assertEqual(result, [])
        proxy_sess.request.assert_called_once()
        direct_sess.request.assert_called_once()

    def test_exa_fetch_contents_maps_url_key(self):
        mock_sess = MagicMock()
        mock_sess.proxies = {}
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {
                    "url": "https://www.wsj.com/articles/test-story?mod=rss_markets_main",
                    "text": "A" * 400,
                },
                {
                    "url": "https://www.wsj.com/articles/too-short",
                    "text": "short",
                },
            ]
        }
        mock_sess.request.return_value = mock_resp

        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}):
            out = bot_utils.exa_fetch_contents(
                ["https://www.wsj.com/articles/test-story?mod=rss_markets_main"],
                max_chars=500,
                session=mock_sess,
            )

        self.assertIn(bot_utils.url_key("https://www.wsj.com/articles/test-story"), out)
        self.assertEqual(len(out), 1)

    def test_exa_agent_filters_only_confirmed(self):
        mock_sess = MagicMock()
        mock_sess.proxies = {}
        create_resp = MagicMock()
        create_resp.status_code = 200
        create_resp.json.return_value = {"id": "agent_run_test123", "status": "queued"}
        poll_resp = MagicMock()
        poll_resp.status_code = 200
        poll_resp.json.return_value = {
            "id": "agent_run_test123",
            "status": "completed",
            "costDollars": {"total": 0.1},
            "output": {
                "structured": {
                    "items": [
                        {
                            "symbol": "PDD",
                            "name": "拼多多",
                            "verdict": "confirmed",
                            "catalyst_type": "earnings",
                            "catalyst_summary": "拼多多发布三季报营收超预期并宣布股票回购计划",
                            "source_title": "Reuters",
                            "source_url": "https://www.reuters.com/example",
                        },
                        {
                            "symbol": "NKE",
                            "name": "耐克",
                            "verdict": "absent",
                            "catalyst_type": None,
                            "catalyst_summary": None,
                            "source_title": None,
                            "source_url": None,
                        },
                        {
                            "symbol": "UNH",
                            "name": "联合健康",
                            "verdict": "cannot_verify",
                            "catalyst_type": None,
                            "catalyst_summary": "should be ignored",
                            "source_title": None,
                            "source_url": None,
                        },
                    ]
                }
            },
        }
        mock_sess.request.side_effect = [create_resp, poll_resp]

        entities = [
            {"symbol": "PDD", "name": "拼多多", "pct_change": "+11.04%", "sector": "中概ADR"},
            {"symbol": "NKE", "name": "耐克", "pct_change": "-5.45%", "sector": "可选消费"},
            {"symbol": "UNH", "name": "联合健康", "pct_change": "-5.55%", "sector": "医疗"},
        ]
        with patch.dict(os.environ, {"EXA_API_KEY": "test-key", "EXA_AGENT_EFFORT": "medium"}):
            confirmed = bot_utils.exa_agent_verify_catalysts(
                entities,
                market_label="美股",
                session_date="2026-11-19",
                poll_interval=0.01,
                session=mock_sess,
            )

        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0]["symbol"], "PDD")
        self.assertEqual(confirmed[0]["pct_change"], "+11.04%")
        block = bot_utils.format_exa_catalyst_block(confirmed)
        self.assertIn("拼多多(PDD +11.04%)", block)
        self.assertIn("[财报业绩]", block)
        self.assertNotIn("未见明确催化", block)


class TestUsUncoveredSelection(unittest.TestCase):
    def test_select_uncovered_us_movers_skips_covered(self):
        quotes = {
            "XLK": {"change_pct": "-1.90%"},
            "XLY": {"change_pct": "-2.79%"},
            "XLE": {"change_pct": "-0.65%"},
            "XLU": {"change_pct": "-1.24%"},
            "XLP": {"change_pct": "-1.45%"},
            "XLC": {"change_pct": "-2.67%"},
            "XLB": {"change_pct": "-2.06%"},
            "AMD": {"change_pct": "-7.72%", "shortName": "AMD"},
            "NKE": {"change_pct": "-5.45%", "shortName": "Nike"},
            "UNH": {"change_pct": "-5.55%", "shortName": "UnitedHealth"},
            "INTC": {"change_pct": "+1.92%", "shortName": "Intel"},
        }
        news_lines = ["[原始英文标题] AMD dives on short seller report"]
        picked = stock_report._select_uncovered_us_movers(quotes, news_lines, max_total=6)
        syms = [p["symbol"] for p in picked]
        self.assertNotIn("AMD", syms)
        self.assertIn("NKE", syms)
        self.assertIn("UNH", syms)
        self.assertIn("INTC", syms)

    def test_noise_filter_and_watchlist_news_tagging(self):
        self.assertTrue(stock_report._NOISE_NEWS_TITLE_RE.search("AXIS: 3 Key Takeaways for Long-Term Investors"))
        self.assertTrue(stock_report._NOISE_NEWS_TITLE_RE.search("Inside India newsletter: Roaring economy and auto sales"))
        self.assertTrue(stock_report._NOISE_NEWS_TITLE_RE.search("K-beauty stocks rally ahead of Black Friday"))
        self.assertFalse(stock_report._NOISE_NEWS_TITLE_RE.search("S&P warns Nvidia credit rating could be cut"))
        self.assertFalse(stock_report._NOISE_NEWS_TITLE_RE.search("Aschenbrenner's Situational Awareness lost 65% in Q3"))

        hits = stock_report._match_watchlist_hits(
            "Nvidia and CoreWeave expand compute agreement",
            "Oracle also raised debt for data centers.",
            ["NVDA", "CRWV", "ORCL", "TSLA"],
        )
        self.assertEqual(hits, ["NVDA", "CRWV", "ORCL"])

    def test_select_uncovered_us_movers_prioritizes_watchlist_and_matches_direction(self):
        quotes = {
            "XLK": {"change_pct": "-1.50%"},
            "XLY": {"change_pct": "-0.20%"},
            "XLV": {"change_pct": "-0.56%"},
            "XLB": {"change_pct": "+2.07%"},
            "XLRE": {"change_pct": "+0.92%"},
            "XLC": {"change_pct": "+0.89%"},
            "AMZN": {"change_pct": "-3.12%", "shortName": "Amazon"},
            "TSLA": {"change_pct": "-1.18%", "shortName": "Tesla"},
            "MCD": {"change_pct": "+1.00%", "shortName": "McDonald's"},
            "CEG": {"change_pct": "-3.90%", "shortName": "Constellation Energy"},
            "NVDA": {"change_pct": "-3.91%", "shortName": "Nvidia"},
        }
        custom_wl = {
            "groups": [
                {"name": "能源层", "emoji": "⚡", "tickers": [{"symbol": "CEG", "name": "Constellation Energy"}]},
                {"name": "芯片层", "emoji": "🔌", "tickers": [{"symbol": "NVDA", "name": "英伟达"}]},
            ],
            "all_symbols": ["CEG", "NVDA"],
        }
        news_lines = ["[原始英文标题] Nvidia faces credit review"]
        picked = stock_report._select_uncovered_us_movers(
            quotes, news_lines, max_total=6, custom_wl=custom_wl
        )
        syms = [p["symbol"] for p in picked]
        self.assertIn("CEG", syms)
        self.assertNotIn("NVDA", syms)
        # XLY 为领跌板块，收涨的 MCD 不应进入领跌板块候选
        self.assertNotIn("MCD", syms)

    def test_fetch_financial_events_skips_published_macro_items(self):
        fake_econ = {
            "data": {
                "rows": [
                    {
                        "country": "United States",
                        "eventName": "Core PCE Price Index MoM",
                        "actual": "0.3%",
                        "consensus": "0.3%",
                        "previous": "0.3%",
                    },
                    {
                        "country": "United States",
                        "eventName": "GDP Growth Rate QoQ",
                        "actual": "",
                        "consensus": "3.4%",
                        "previous": "2.2%",
                    },
                    {
                        "country": "United States",
                        "eventName": "GDP Price Index QoQ",
                        "actual": "--",
                        "consensus": "2.5%",
                        "previous": "2.3%",
                    },
                ]
            }
        }
        fake_earn = {"data": {"rows": []}}

        def fake_get(url, **kwargs):
            resp = MagicMock(status_code=200)
            if "calendar/economic" in url:
                resp.json.return_value = fake_econ
            else:
                resp.json.return_value = fake_earn
            return resp

        with patch.object(stock_report.SESSION, "get", side_effect=fake_get):
            res = stock_report.fetch_financial_events("2026-11-25", {"MRVL"})
        macro_names = [m["event"] for m in res["macro"]]
        self.assertFalse(any("PCE" in n for n in macro_names))
        self.assertTrue(any("美国 GDP" == n for n in macro_names))
        # GDP 衍生子项应被主事件去重，且感恩节 2026-11-26 休市与 11-27 半日市应被提醒并跳过休市日
        self.assertTrue(any("11-26" in h and "感恩节" in h for h in res["holiday_alerts"]))
        self.assertTrue(any("11-27" in h and "提前收盘" in h for h in res["holiday_alerts"]))
        self.assertFalse(any(m["date"] == "2026-11-26" for m in res["macro"]))
        self.assertEqual(len([m for m in res["macro"] if m["date"] == "2026-11-27"]), 1)
        # 收盘日当日已公布实际值应进入 today_actuals
        self.assertTrue(any(a["event"] == "美国核心 PCE" and a["actual"] == "0.3%" for a in res["today_actuals"]))

    def test_quant_intraday_hv20_and_exa_skip_rules(self):
        # 1. Exa 跳过规则应屏蔽大盘综述与软文，放行 WSJ 独家
        self.assertTrue(stock_report._SKIP_EXA_TITLE_RE.search("Stock Market News, Nov. 25, 2026: Stocks Pare Losses"))
        self.assertTrue(stock_report._SKIP_EXA_TITLE_RE.search("Wall Street Can't Seem to Find Its Footing"))
        self.assertFalse(stock_report._SKIP_EXA_TITLE_RE.search("Aschenbrenner's Situational Awareness Lost 65% in Q3"))
        self.assertTrue(stock_report._NOISE_NEWS_TITLE_RE.search("Opinion: Why the Fed can't pause"))
        self.assertTrue(stock_report._NOISE_NEWS_TITLE_RE.search("Broadcom Stock Has Turned $10,000 Into $60,000"))

        # 2. 日内结构 CLV / 振幅 / 距 52W 高 / RVOL 计算
        spx_q = {"last": "7,182.78", "high": "7,199.31", "low": "6,970.11", "yrhiprice": "7,845.00"}
        intra = stock_report._fmt_intraday_structure(spx_q, rvol=1.35)
        self.assertIn("振幅 3.29%", intra)
        self.assertIn("CLV=0.93", intra)
        self.assertIn("RVOL=1.35x", intra)
        self.assertIn("距52W高 -8.44%", intra)

        # 3. US2Y 与 US10Y 均按 bp 格式化
        self.assertEqual(
            stock_report.fmt_quote({"symbol": "US2Y", "last": "4.65%", "change": "-0.021", "change_pct": "+0.04%"}),
            "4.65% (-2.1bp)",
        )

        # 4. HV20 与均衡 30 股宽度样本检查
        self.assertEqual(len(stock_report.CORE_BREADTH_30), 30)
        closes = [100.0 * (1.01 if i % 2 == 0 else 0.99) for i in range(25)]
        hv = stock_report._compute_hv20(closes)
        self.assertIsNotNone(hv)
        self.assertGreater(hv, 10.0)

        # 5. VIX 跨日串期防污染：11-26 实时 VIX 不覆盖 11-25 收盘口径
        v_num, v_disp = stock_report._resolve_session_vix(
            {".VIX": {"last": "26.72", "previous_day_closing": "28.29", "last_time": "2026-11-26T10:00:00-0500"}},
            "2026-11-25",
        )
        self.assertEqual(v_num, 28.29)
        self.assertIn("28.29", v_disp)
        self.assertIn("收盘口径", v_disp)


class TestAShareBotHelpers(unittest.TestCase):
    def test_a_share_losing_sector_excludes_positive_stocks_and_wilder_rsi(self):
        sys.path.insert(0, str(ROOT / "a-share-bot"))
        import a_share_report as asr

        pool = {
            "领涨板块": [("sh600001", "甲股"), ("sh600002", "乙股")],
            "领跌板块": [("sh600003", "丙股"), ("sh600004", "丁股"), ("sh600005", "戊股")],
        }
        quotes = {
            "sh600001": {"name": "甲股", "last": 10.0, "pct": 3.5, "amount_yi": 5.0, "turnover_rate": 2.0},
            "sh600002": {"name": "乙股", "last": 20.0, "pct": 1.2, "amount_yi": 4.0, "turnover_rate": 1.5},
            "sh600003": {"name": "丙股", "last": 15.0, "pct": -4.2, "amount_yi": 8.0, "turnover_rate": 3.0},
            "sh600004": {"name": "丁股", "last": 12.0, "pct": -1.5, "amount_yi": 3.0, "turnover_rate": 1.0},
            "sh600005": {"name": "戊股", "last": 30.0, "pct": 0.8, "amount_yi": 6.0, "turnover_rate": 1.2},
        }
        res = asr.compute_pool_sectors_top3(pool, quotes)
        loser_sec = next(s for s in res["losers"] if s["name"] == "领跌板块")
        loser_names = [st["name"] for st in loser_sec["stocks"]]
        self.assertEqual(loser_names, ["丙股", "丁股"])
        self.assertNotIn("戊股", loser_names)

        # Wilder RSI(14) 连续上涨应接近 100
        rsi_up = asr._calc_wilder_rsi([float(100 + i) for i in range(30)], 14)
        self.assertEqual(rsi_up, 100.0)

    def test_us_stock_rss_disambiguation_tip_aliases_rvol_lag_and_exa_filter(self):
        from _bot_core import exa_agent
        from _notion import summary as notion_summary

        self.assertEqual(
            stock_report._rss_source_label("https://www.cnbc.com/id/15839135/device/rss/rss.html"),
            "www.cnbc.com/15839135",
        )
        self.assertEqual(
            stock_report._rss_source_label("https://www.cnbc.com/id/100003114/device/rss/rss.html"),
            "www.cnbc.com/100003114",
        )
        self.assertEqual(
            stock_report._rss_source_label("https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness"),
            "feeds.content.dowjones.io/WSJcomUSBusiness",
        )
        self.assertEqual(
            stock_report.fmt_quote({"symbol": "US10YTIP", "last": "2.10%", "change": "+0.05", "change_pct": "+2.4%"}),
            "2.10% (+5.0bp)",
        )
        for sym in ("T", "MS", "DE", "CL", "DD", "D"):
            self.assertIn(sym, stock_report._US_BRAND_ALIASES)

        bars = [
            [f"2026-11-{i + 1:02d}", "5000", f"{5000 + i * 10}", f"{5010 + i * 10}", f"{4990 + i * 10}", "1000000"]
            for i in range(24)
        ] + [["2026-12-10", "5240", "5260", "5270", "5230", "2500000"]]
        with patch.object(stock_report, "fetch_gtimg_kline_bars", return_value=bars):
            ma_lag, rv_lag = stock_report.fetch_us_ma_trends_detail("2026-12-11")
            _, rv_cur = stock_report.fetch_us_ma_trends_detail("2026-12-10")
        self.assertIn("⚠️K线滞后(2026-12-10)", ma_lag[".SPX"])
        self.assertNotIn(".SPX", rv_lag)
        self.assertIn(".SPX", rv_cur)

        create_resp = MagicMock()
        create_resp.json.return_value = {
            "id": "run-1",
            "status": "completed",
            "output": {"structured": {"items": [
                {"symbol": "NVDA", "verdict": "confirmed", "catalyst_type": "earnings", "catalyst_summary": "MarketBeat analyst note", "source_url": "https://www.marketbeat.com/stocks/NVDA"},
                {"symbol": "NVDA", "verdict": "confirmed", "catalyst_type": "earnings", "catalyst_summary": "Motley Fool opinion piece", "source_url": "https://www.fool.com/investing/nvda"},
                {"symbol": "NVDA", "verdict": "confirmed", "catalyst_type": "earnings", "catalyst_summary": "Reuters confirms quarterly guidance raise", "source_url": "https://www.reuters.com/technology/nvda"},
            ]}},
        }
        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}), \
             patch("bot_utils._exa_request", return_value=create_resp):
            verified = exa_agent.exa_agent_verify_catalysts(
                [{"symbol": "NVDA", "name": "英伟达", "pct_change": "+5.1%"}],
                market_label="美股",
                session_date="2026-12-12",
            )
        self.assertEqual([item["source_url"] for item in verified], ["https://www.reuters.com/technology/nvda"])

        brief_a = notion_summary._extract_us_market_brief(
            "📊 核心指数：标普500 6000 (+1.0%)\n"
            "📅 Financial Events：财报预告：12-17 MU | 宏观日程：12-16 FOMC | 当日宏观实际：12-12 CPI 2.7%\n"
        )
        brief_b = notion_summary._extract_us_market_brief(
            "📊 核心指数：标普500 6000 (+1.0%)\n"
            "📅 Financial Events：宏观日程：12-16 FOMC | 财报预告：12-17 MU | 当日宏观实际：12-12 CPI 2.7%\n"
        )
        for brief in (brief_a, brief_b):
            self.assertIn("12-16 FOMC", brief)
            self.assertIn("12-17 MU", brief)
            self.assertNotIn("CPI 2.7%", brief)

    def test_price_ruler_and_expanded_us_exa_selection_and_stage1_stage2(self):
        from _bot_core import exa_agent
        from quant_utils import format_price_ruler

        # 1. Deterministic price ruler: support -> current price -> resistance
        bear_ruler = format_price_ruler(
            "标普", 7066.17, lower=6977.5, upper=7557.6, ma20=7267.54, ma50=7509.7, ma200=7374.1,
        )
        self.assertEqual(
            bear_ruler,
            "标普 支撑 6,977.5(下轨) → 现价 7,066.2 → 阻力 7,267.5(MA20) / 7,374.1(年线) / 7,509.7(MA50)",
        )
        self.assertNotIn("上轨", bear_ruler)

        break_down = format_price_ruler("标普", 6920.0, lower=6977.5, ma20=7267.5)
        self.assertIn("现价 6,920.0(破下轨)", break_down)
        self.assertIn("阻力 6,977.5(下轨) / 7,267.5(MA20)", break_down)

        # 2. Expanded mover selection balances gainers/losers and captures sharp sectors
        quotes = {
            "XLC": {"change_pct": "+1.32%"},
            "XLK": {"change_pct": "+1.21%"},
            "XLY": {"change_pct": "+0.80%"},
            "XLE": {"change_pct": "-4.81%"},
            "XLU": {"change_pct": "-2.50%"},
            "XLP": {"change_pct": "-0.70%"},
            "AVGO": {"change_pct": "+8.72%"},
            "MU": {"change_pct": "+6.62%"},
            "META": {"change_pct": "+5.85%"},
            "ASML": {"change_pct": "+5.30%"},
            "ANT": {"change_pct": "+4.68%"},
            "NFLX": {"change_pct": "+3.17%"},
            "CRWV": {"change_pct": "-7.24%"},
            "NBIS": {"change_pct": "-6.58%"},
            "MSTR": {"change_pct": "-6.48%"},
            "CVX": {"change_pct": "-5.53%"},
            "NOW": {"change_pct": "-5.50%"},
            "VST": {"change_pct": "-4.69%"},
        }
        custom_wl = {
            "name": "AI 自选股",
            "groups": [
                {"name": "芯片层", "tickers": [{"symbol": "AVGO"}, {"symbol": "MU"}, {"symbol": "ASML"}]},
                {"name": "模型层", "tickers": [{"symbol": "META"}, {"symbol": "ANT"}]},
                {"name": "基建层", "tickers": [{"symbol": "CRWV"}, {"symbol": "NBIS"}]},
                {"name": "应用层", "tickers": [{"symbol": "NOW"}]},
            ],
        }
        picked = stock_report._select_uncovered_us_movers(quotes, [], max_total=10, custom_wl=custom_wl)
        syms = [p["symbol"] for p in picked]
        for must_have in ("AVGO", "MU", "META", "ASML", "ANT", "CRWV", "NBIS", "MSTR"):
            self.assertIn(must_have, syms)

        sectors = stock_report._select_sharp_us_sectors(quotes, threshold=2.0, max_sectors=2)
        self.assertEqual([s["symbol"] for s in sectors], ["XLE", "XLU"])
        self.assertTrue(all(s["kind"] == "sector" for s in sectors))

        # 3. Stage-1 Finance Search filters robot recaps & quote pages
        fake_hits = [
            {"title": "Vistra underperforms Friday when compared to competitors", "url": "https://www.marketwatch.com/data-news/vst-123", "published_date": "2026-12-11", "highlights": ["robot"]},
            {"title": "Booking Quote", "url": "https://finance.yahoo.com/quote/BKNG/", "published_date": "2026-12-11", "highlights": ["quote"]},
            {"title": "Why Meta is rallying", "url": "https://www.investing.com/news/meta-rally", "published_date": "2026-12-11", "highlights": ["JPMorgan named Meta a top 2027 internet pick."]},
        ]
        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}), \
             patch.object(bot_utils, "exa_search_fallback", return_value=fake_hits):
            cands = bot_utils.exa_finance_search_candidates(
                [{"symbol": "META", "name": "Meta", "pct_change": "+5.85%", "kind": "stock"}],
                session_date="2026-12-11",
            )
        self.assertEqual(len(cands["META"]), 1)
        self.assertIn("JPMorgan", cands["META"][0]["snippet"])

        # 4. Stage-2 Exa Agent preserves verified sector catalysts & filters untrusted domains
        create_resp = MagicMock()
        create_resp.json.return_value = {
            "id": "run-hybrid",
            "status": "completed",
            "output": {"structured": {"items": [
                {
                    "symbol": "XLE",
                    "name": "能源板块",
                    "verdict": "confirmed",
                    "catalyst_type": "macro_or_sector",
                    "catalyst_summary": "12月11日原油价格暴跌约6%，以色列政局变动与美国国会限制动武削弱地缘溢价。",
                    "source_title": "CNBC",
                    "source_url": "https://www.cnbc.com/2026/12/11/oil-price-today-wti-brent.html",
                },
                {
                    "symbol": "ANT",
                    "name": "Anthropic",
                    "verdict": "confirmed",
                    "catalyst_type": "other",
                    "catalyst_summary": "低质聚合站猜测",
                    "source_title": "Tuncax",
                    "source_url": "https://tuncax.com/en/news/ant-up",
                },
            ]}},
        }
        captured_payload = {}

        def fake_exa_req(method, url, **kwargs):
            captured_payload.update(kwargs.get("json_body") or {})
            return create_resp

        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}), \
             patch("bot_utils._exa_request", side_effect=fake_exa_req):
            verified = exa_agent.exa_agent_verify_catalysts(
                [
                    {"symbol": "XLE", "name": "能源板块", "pct_change": "-4.81%", "kind": "sector"},
                    {"symbol": "ANT", "name": "Anthropic", "pct_change": "+4.68%", "kind": "stock"},
                ],
                market_label="美股",
                session_date="2026-12-11",
                prefetched_evidence={"XLE": [{"title": "Oil plunges", "url": "https://cnbc.com/oil", "snippet": "Oil fell 6%"}]},
            )
        self.assertEqual([v["symbol"] for v in verified], ["XLE"])
        self.assertIn("candidate_news", captured_payload["input"]["data"][0])
        block = exa_agent.format_exa_catalyst_block(verified)
        self.assertIn("[板块催化]", block)

    def test_exa_agent_grounding_filters_low_confidence_and_backfills_trusted_url(self):
        from _bot_core import exa_agent

        create_resp = MagicMock()
        create_resp.json.return_value = {
            "id": "run-grounding",
            "status": "completed",
            "output": {
                "structured": {
                    "items": [
                        {
                            "symbol": "META",
                            "name": "Meta",
                            "verdict": "confirmed",
                            "catalyst_type": "rating",
                            "catalyst_summary": "摩根大通将 Meta 列为 2027 年互联网首选股并看好其 AI 广告变现。",
                            "source_title": None,
                            "source_url": None,
                        },
                        {
                            "symbol": "NOW",
                            "name": "ServiceNow",
                            "verdict": "confirmed",
                            "catalyst_type": "other",
                            "catalyst_summary": "低置信度猜测该股随软件回调承压。",
                            "source_title": "CNBC",
                            "source_url": "https://www.cnbc.com/2026/12/11/software-dip.html",
                        },
                        {
                            "symbol": "MSTR",
                            "name": "Strategy",
                            "verdict": "confirmed",
                            "catalyst_type": "other",
                            "catalyst_summary": "仅命中低质 SEO 站点，缺乏权威来源。",
                            "source_title": None,
                            "source_url": None,
                        },
                    ]
                },
                "grounding": [
                    {
                        "field": "structured.items[0].catalyst_summary",
                        "confidence": "high",
                        "citations": [
                            {"url": "https://www.cnbc.com/2026/12/11/jpm-meta-top-pick.html", "title": "CNBC"}
                        ],
                    },
                    {
                        "field": "structured.items[1].catalyst_summary",
                        "confidence": "low",
                        "citations": [
                            {"url": "https://www.cnbc.com/2026/12/11/software-dip.html", "title": "CNBC"}
                        ],
                    },
                    {
                        "field": "structured.items[2].catalyst_summary",
                        "confidence": "medium",
                        "citations": [
                            {"url": "https://www.zacks.com/stock/news/mstr-moves", "title": "Zacks"}
                        ],
                    },
                ],
            },
        }
        captured_payload = {}

        def fake_exa_req(method, url, **kwargs):
            captured_payload.update(kwargs.get("json_body") or {})
            return create_resp

        with patch.dict(os.environ, {"EXA_API_KEY": "test-key"}, clear=False), \
             patch("bot_utils._exa_request", side_effect=fake_exa_req):
            os.environ.pop("EXA_AGENT_EFFORT", None)
            verified = exa_agent.exa_agent_verify_catalysts(
                [
                    {"symbol": "META", "name": "Meta", "pct_change": "+5.85%", "kind": "stock"},
                    {"symbol": "NOW", "name": "ServiceNow", "pct_change": "-5.50%", "kind": "stock"},
                    {"symbol": "MSTR", "name": "Strategy", "pct_change": "-6.48%", "kind": "stock"},
                ],
                market_label="美股",
                session_date="2026-12-11",
            )

        self.assertEqual(captured_payload.get("effort"), "high")
        self.assertEqual([v["symbol"] for v in verified], ["META"])
        self.assertEqual(verified[0]["source_url"], "https://www.cnbc.com/2026/12/11/jpm-meta-top-pick.html")
        self.assertEqual(verified[0]["source_title"], "CNBC")


if __name__ == "__main__":
    unittest.main()
