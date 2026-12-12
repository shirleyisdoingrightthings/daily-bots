import json
import os
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "shared"))
sys.path.insert(0, str(REPO_ROOT / "a-share-bot"))

import a_share_report as asr
import bot_utils as bu
import notion_archive as na
import quant_utils as qu


class TestAShareTimeWindowsAndIsolation(unittest.TestCase):
    def test_premarket_and_close_windows(self):
        # premarket: strictly 08:30 - 09:24
        self.assertFalse(asr._is_in_window(datetime(2026, 11, 27, 8, 29), "premarket")[0])
        self.assertTrue(asr._is_in_window(datetime(2026, 11, 27, 8, 30), "premarket")[0])
        self.assertTrue(asr._is_in_window(datetime(2026, 11, 27, 9, 24), "premarket")[0])
        self.assertFalse(asr._is_in_window(datetime(2026, 11, 27, 9, 25), "premarket")[0])
        # close: strictly >= 15:00
        self.assertFalse(asr._is_in_window(datetime(2026, 11, 27, 14, 59), "close")[0])
        self.assertTrue(asr._is_in_window(datetime(2026, 11, 27, 15, 0), "close")[0])
        self.assertTrue(asr._is_in_window(datetime(2026, 11, 27, 16, 15), "close")[0])

    def test_validate_draft_session_blocks_cross_session_mixup(self):
        pre_txt = "<b>🌅 🇨🇳 A股开盘前瞻 · 2026-11-27</b>\n正文"
        cls_txt = "<b>🇨🇳 A股收盘复盘 · 2026-11-27</b>\n正文"
        self.assertTrue(asr._validate_draft_session(pre_txt, "premarket")[0])
        self.assertFalse(asr._validate_draft_session(pre_txt, "close")[0])
        self.assertTrue(asr._validate_draft_session(cls_txt, "close")[0])
        self.assertFalse(asr._validate_draft_session(cls_txt, "premarket")[0])

    def test_run_send_rejects_missing_webhook_and_wrong_session_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            (logs / "report_cn_close.txt").write_text("<b>🌅 🇨🇳 A股开盘前瞻 · 2026-11-27</b>\n错稿", encoding="utf-8")
            (logs / "fetch_meta_close.json").write_text(
                json.dumps({"metrics": {"session": "close"}}), encoding="utf-8"
            )
            with patch.object(asr, "BASE", tdir), \
                 patch.object(asr, "LOG_FILE", logs / "run.log"), \
                 patch.object(asr, "write_log", lambda *a, **kw: None), \
                 patch.object(asr, "FETCH_META", logs / "fetch_meta.json"), \
                 patch.object(asr, "DRAFT_CN", logs / "report_cn.txt"), \
                 patch.object(asr, "FEISHU_WEBHOOK_CN", ""), \
                 patch.dict(os.environ, {"FEISHU_WEBHOOK_CN": "", "FORCE_RUN": "1"}):
                rc_no_wh = asr.run_send("close")
                self.assertEqual(rc_no_wh, 1)

            with patch.object(asr, "BASE", tdir), \
                 patch.object(asr, "LOG_FILE", logs / "run.log"), \
                 patch.object(asr, "write_log", lambda *a, **kw: None), \
                 patch.object(asr, "FETCH_META", logs / "fetch_meta.json"), \
                 patch.object(asr, "DRAFT_CN", logs / "report_cn.txt"), \
                 patch.dict(os.environ, {"FEISHU_WEBHOOK_CN": "https://example.test/hook", "FORCE_RUN": "1"}):
                rc_wrong = asr.run_send("close")
                self.assertEqual(rc_wrong, 1)

    def test_send_failure_keeps_pending_and_logs_inferred_premarket(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp) / "logs"
            logs.mkdir()
            meta = logs / "fetch_meta.json"
            meta.write_text(json.dumps({"metrics": {"session": "premarket"}}), encoding="utf-8")
            today = bu.bot_today()
            (logs / "report_cn_premarket.txt").write_text(f"🌅 A股开盘前瞻 · {today}", encoding="utf-8")
            pending = logs / "pending.json"
            with patch.object(asr, "BASE", Path(tmp)), patch.object(asr, "LOG_FILE", logs / "run.log"), \
                 patch.object(asr, "FETCH_META", meta), \
                 patch.object(asr, "DRAFT_CN", logs / "report_cn.txt"), \
                 patch.object(asr, "_session_ran_today", return_value=False), \
                 patch.object(asr, "CACHE_FILE", pending), \
                 patch.object(asr, "save_pending", bu.make_pending_saver(pending)), \
                 patch.dict(os.environ, {"FEISHU_WEBHOOK_CN": "https://example.test/hook"}), \
                 patch.object(asr, "send_feishu", side_effect=TimeoutError("timeout")), \
                 patch.object(asr, "archive_and_sync_notion") as archive, patch.object(asr, "write_log") as log:
                self.assertEqual(asr.run_send(), 1)
            self.assertTrue(pending.exists())
            archive.assert_not_called()
            log.assert_called_once()
            self.assertEqual(log.call_args.args[0], "FAIL")
            self.assertIn("(premarket)", log.call_args.args[1])
            self.assertEqual(log.call_args.kwargs["metrics"]["session"], "premarket")

    def test_session_draft_path_prefers_newer_plain_draft(self):
        import time as _time
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            sess_draft = logs / "report_cn_close.txt"
            plain_draft = logs / "report_cn.txt"
            sess_draft.write_text("old", encoding="utf-8")
            plain_draft.write_text("new", encoding="utf-8")
            now_ts = _time.time()
            os.utime(sess_draft, (now_ts - 60, now_ts - 60))
            os.utime(plain_draft, (now_ts, now_ts))
            with patch.object(asr, "BASE", tdir), patch.object(asr, "DRAFT_CN", plain_draft):
                picked = asr._session_draft_path("close")
            self.assertEqual(picked, plain_draft)

    def test_run_send_rejects_mismatched_draft_date_when_not_forced(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            draft = logs / "report_cn_close.txt"
            meta = logs / "fetch_meta_close.json"
            today = bu.bot_now().date()
            old = (today - timedelta(days=1)).isoformat()
            draft.write_text(f"<b>🇨🇳 A股收盘复盘 · {old}</b>\n旧稿正文", encoding="utf-8")
            meta.write_text(
                json.dumps({"metrics": {"session": "close"}, "snapshot": {"date": today.isoformat()}}),
                encoding="utf-8",
            )
            logged = []
            with patch.object(asr, "BASE", tdir), \
                 patch.object(asr, "LOG_FILE", logs / "run.log"), \
                 patch.object(asr, "write_log", lambda s, m, metrics=None: logged.append((s, m, metrics))), \
                 patch.object(asr, "FETCH_META", logs / "fetch_meta.json"), \
                 patch.object(asr, "DRAFT_CN", logs / "report_cn.txt"), \
                 patch.object(asr, "FEISHU_WEBHOOK_CN", "https://example.test/hook"), \
                 patch.object(asr, "_session_ran_today", return_value=False), \
                 patch.object(asr, "send_feishu") as mock_send, \
                 patch.dict(os.environ, {"FEISHU_WEBHOOK_CN": "https://example.test/hook", "FORCE_RUN": ""}):
                rc = asr.run_send("close")
                self.assertIn("稿件日期", logged[-1][1])
                meta.write_text(json.dumps({"metrics": {"session": "close"}, "snapshot": {"date": old}}), encoding="utf-8")
                self.assertEqual(asr.run_send("close"), 1)
                self.assertIn("快照日期", logged[-1][1])
            self.assertEqual(rc, 1)
            mock_send.assert_not_called()
            self.assertTrue(any(s == "FAIL" and old in m and today.isoformat() in m for s, m, _ in logged))


class TestAShareQuantMathAndHolidayCrossCheck(unittest.TestCase):
    def test_wilder_rsi_flat_series_returns_50(self):
        flat = [100.0] * 25
        self.assertEqual(asr._calc_wilder_rsi(flat, 14), 50.0)
        rising = [100.0 + i for i in range(25)]
        self.assertEqual(asr._calc_wilder_rsi(rising, 14), 100.0)

    def test_us_and_a_share_quant_math_parity(self):
        us_dir = str(REPO_ROOT / "us stock bot")
        if us_dir not in sys.path:
            sys.path.insert(0, us_dir)
        import stock_report as sr

        flat_20 = [100.0] * 20
        self.assertEqual(sr._compute_rsi14(flat_20), 50.0)
        self.assertEqual(asr._calc_wilder_rsi(flat_20, 14), 50.0)
        self.assertIsNone(sr._compute_bollinger_20(flat_20))
        self.assertIsNone(asr._calc_bollinger_pct_b(flat_20, 20, 2.0))

        series = [100.0 + (i % 5) * 1.5 - (i % 3) * 0.7 for i in range(30)]
        self.assertAlmostEqual(sr._compute_rsi14(series), asr._calc_wilder_rsi(series, 14), places=9)
        self.assertAlmostEqual(sr._compute_hv20(series), asr._calc_hv20(series), places=9)
        us_bb = sr._compute_bollinger_20(series)
        cn_bb = asr._calc_bollinger_pct_b(series, 20, 2.0)
        self.assertIsNotNone(us_bb)
        self.assertIsNotNone(cn_bb)
        self.assertAlmostEqual(us_bb[3], cn_bb[0], places=9)
        self.assertAlmostEqual(us_bb[1], cn_bb[1], places=9)
        self.assertAlmostEqual(us_bb[2], cn_bb[2], places=9)

    def test_fetch_ma_trend_detail_z_vol_and_intraday_rvol_scaling(self):
        # Build 60 synthetic daily bars ending on 2026-11-27
        bars = []
        base_dt = datetime(2026, 9, 1)
        px = 3500.0
        for i in range(60):
            d = (base_dt + timedelta(days=i)).strftime("%Y-%m-%d")
            px += (8.0 if i % 2 == 0 else -5.0)
            vol = 100000.0 if i < 59 else 60000.0  # midday half-day volume = 0.6x raw -> 1.2x scaled
            bars.append([d, f"{px - 5:.2f}", f"{px:.2f}", f"{px + 10:.2f}", f"{px - 10:.2f}", f"{vol:.0f}"])
        bars[-1][0] = "2026-11-27"

        class _FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": {"sh000001": {"qfqday": bars}}}

        with patch.object(asr.DIRECT_SESSION, "get", return_value=_FakeResp()):
            res_intraday = asr.fetch_ma_trend_detail(
                "sh000001",
                {"last": px, "high": px + 10, "low": px - 10},
                today_str="2026-11-27",
                live_date_compact="20261127",
                strict_prior_close=False,
                intraday_minutes=120,
            )
            self.assertIn("Z_vol=", res_intraday["text"])
            self.assertIn("1σ日波±", res_intraday["text"])
            self.assertIn("实体半柱=", res_intraday["text"])
            self.assertIn("RVOL=1.20x(折算全天)", res_intraday["text"])

            # strict_prior_close=True must strip today's 2026-11-27 bar!
            res_prior = asr.fetch_ma_trend_detail(
                "sh000001",
                {"last": px, "high": px + 10, "low": px - 10},
                today_str="2026-11-27",
                live_date_compact="20261127",
                strict_prior_close=True,
            )
            self.assertNotEqual(res_prior["bar"]["date"], "2026-11-27")
            self.assertNotIn("折算全天", res_prior["text"])

    def test_archive_escaped_title_still_rejects_stale_us_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "logs" / "archive"
            archive.mkdir(parents=True)
            path = archive / "2026-11-25.txt"
            path.write_text("<b>美股收盘 &amp; 加密行情 · 2026-11-25</b>\n旧正文", encoding="utf-8")
            now = datetime(2026, 11, 27, 8, 30)
            now_ts = bu.bot_timestamp(now, "Asia/Shanghai")
            os.utime(path, (now_ts, now_ts))
            with patch.object(asr, "US_BOT_DIR", Path(tmp)):
                _, market, news, warn = asr._load_latest_us_report(now, us_inx_date="20261126")
            self.assertEqual((market, news), ("", ""))
            self.assertIn("2026-11-25", warn)
            self.assertIn("未更新", warn)

    def test_eastmoney_missing_counts_do_not_discard_independent_fields(self):
        def response(url, **kwargs):
            if "stock/emotion" in url:
                return Mock(json=lambda: {"data": {
                    "market_degree": "26",
                    "up_down_dis": {"rise_num": 2200, "fall_num": 800, "flat_num": "-"},
                }})
            if "getTopicZTPool" in url:
                return Mock(json=lambda: {"data": {"tc": "-", "pool": [{"lbc": "-"}, {"lbc": 4}]}})
            if "getTopicDTPool" in url:
                return Mock(json=lambda: {"data": {"tc": 0}})
            if "getTopicZBPool" in url:
                return Mock(json=lambda: {"data": {"tc": 12}})
            if "limit_up_pool" in url:
                return Mock(json=lambda: {"status_code": 0, "data": {"page": {"total": 51}}})
            return Mock(json=lambda: {})

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=response):
            result = asr.fetch_cn_breadth_and_limits("20261126")
        self.assertEqual(result, {
            "up": 2200, "down": 800, "breadth_exchanges": 3,
            "breadth_source": "财联社全市场", "market_degree": 26,
            "zt": 51, "max_lbc": 4, "dt": 0, "zb": 12,
        })

    def test_breadth_falls_back_to_cls_home_and_ths_limits_when_primary_fails(self):
        def response(url, **kwargs):
            if "stock/emotion" in url or "push2ex.eastmoney.com" in url:
                raise RuntimeError("primary down")
            if "index/home" in url:
                return Mock(json=lambda: {"data": {"up_down_dis": {"rise_num": 1534, "fall_num": 3555, "flat_num": 135}}})
            if "limit_up_pool" in url:
                return Mock(json=lambda: {"status_code": 0, "data": {"page": {"total": 51}}})
            if "lower_limit_pool" in url:
                return Mock(json=lambda: {"status_code": 0, "data": {"page": {"total": 42}}})
            if "open_limit_pool" in url:
                return Mock(json=lambda: {"status_code": 0, "data": {"page": {"total": 23}}})
            if "continuous_limit_up" in url:
                return Mock(json=lambda: {"status_code": 0, "data": [{"height": 4}, {"height": 2}]})
            return Mock(json=lambda: {})

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=response):
            result = asr.fetch_cn_breadth_and_limits("20261207")
        self.assertEqual(result["up"], 1534)
        self.assertEqual(result["down"], 3555)
        self.assertEqual(result["flat"], 135)
        self.assertEqual(result["breadth_exchanges"], 2)
        self.assertEqual(result["breadth_source"], "财联社沪深A股")
        self.assertEqual((result["zt"], result["dt"], result["zb"], result["max_lbc"]), (51, 42, 23, 4))

    def test_eastmoney_sector_missing_counts_skip_only_that_row(self):
        rows = [
            {"secu_name": "缺失行业", "limit_up": "-", "limit_down": 10, "change": 0.01},
            {"secu_name": "迷你行业", "limit_up": 4, "limit_down": 1, "change": 0.03},
            {
                "secu_code": "cls82001", "secu_name": "银行", "limit_up": 10, "limit_down": 0,
                "change": 0.02, "main_fund_diff": 5e8,
                "first_stock": {"secu_name": "招商银行", "change": 0.035},
            },
        ]
        with patch.object(asr.DIRECT_SESSION, "get",
                          return_value=Mock(json=lambda: {"data": {"plate_data": rows}})):
            result = asr.fetch_cn_sectors_top3()
        self.assertEqual(result["source"], "财联社细分行业")
        self.assertEqual([item["name"] for item in result["gainers"]], ["银行"])
        self.assertEqual(result["gainers"][0]["main_net_yi"], 5.0)
        self.assertEqual(result["gainers"][0]["lead_stock"], {"name": "招商银行", "pct": 3.5})
        self.assertEqual(result["losers"], [])

    def test_sector_fallback_to_tencent_sw_and_format_block(self):
        tx_payload = {
            "code": 0,
            "data": {
                "rank_list": [
                    {
                        "code": "pt01801120", "name": "食品饮料", "zdf": "2.73",
                        "turnover": "4875108", "zgb": "85/122", "zljlr": "190787.43",
                        "lzg": {"name": "古越龙山", "zdf": "10.06"},
                    },
                    {
                        "code": "pt01801121", "name": "通信", "zdf": "-4.47",
                        "turnover": "9000000", "zgb": "10/100", "zljlr": "-350000",
                        "lzg": {"name": "中兴通讯", "zdf": "-3.10"},
                    },
                    {
                        "code": "pt01809999", "name": "小行业", "zdf": "5.00",
                        "turnover": "100000", "zgb": "3/5",
                    },
                ]
            },
        }
        def fake_get(url, **kwargs):
            if "x-quote.cls.cn" in url:
                raise RuntimeError("cls down")
            if "proxy.finance.qq.com" in url:
                return Mock(json=lambda: tx_payload)
            raise AssertionError(f"unexpected url: {url}")

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=fake_get):
            res = asr.fetch_cn_sectors_top3()
        self.assertEqual(res["source"], "腾讯申万行业")
        self.assertEqual([x["name"] for x in res["gainers"]], ["食品饮料"])
        self.assertAlmostEqual(res["gainers"][0]["amount_yi"], 487.5, places=1)
        self.assertEqual((res["gainers"][0]["up"], res["gainers"][0]["down"]), (85, 37))
        self.assertEqual([x["name"] for x in res["losers"]], ["通信"])
        formatted = "\n".join(asr._format_sector_block("盘外热点", res["gainers"], is_gainer=True))
        self.assertIn("腾讯申万行业", formatted)
        self.assertIn("主力净流入 +19.1 亿", formatted)
        self.assertIn("领涨股 古越龙山 (+10.06%)", formatted)

    def test_us_holiday_vs_us_bot_failure_crosscheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            us_dir = Path(tmp) / "us stock bot"
            (us_dir / "logs").mkdir(parents=True)
            (us_dir / "logs" / "report_market.txt").write_text(
                "<b>📊 美股收盘 & 加密行情 · 2026-11-25</b>\n旧内容",
                encoding="utf-8",
            )
            now_fri = datetime(2026, 11, 27, 9, 10)
            with patch.object(asr, "US_BOT_DIR", us_dir):
                # Case 1: us.INX date is 2026-11-25 (< expected 2026-11-26) -> real US holiday
                _, mkt1, _, warn1 = asr._load_latest_us_report(now_fri, us_inx_date="2026-11-25 16:00:00")
                self.assertIn("隔夜美股休市提示", warn1)
                self.assertEqual(mkt1, "")
                # Case 2: us.INX date is 2026-11-26 (US traded!) but report is 2026-11-25 -> US bot stale, NOT holiday
                _, mkt2, _, warn2 = asr._load_latest_us_report(now_fri, us_inx_date="2026-11-26 16:00:00")
                self.assertIn("正常收盘", warn2)
                self.assertIn("未更新", warn2)
                self.assertEqual(mkt2, "")


class TestAShareTelegraphExaAndNotion(unittest.TestCase):
    def test_telegraph_blocks_minor_country_in_tag4_and_pins_tier0_policy(self):
        fake_feed = {
            "result": {
                "data": {
                    "feed": {
                        "list": [
                            {
                                "create_time": "2026-11-27 08:20:00",
                                "rich_text": "哥斯达黎加将基准利率从3%下调至2.75%，符合当地市场预期。",
                            },
                            {
                                "create_time": "2026-11-27 08:10:00",
                                "rich_text": "【国常会：加力发挥“国家队”稳市作用，进一步优化中央汇金公司的类“平准基金”功能】" + "内容细则" * 90,
                            },
                            {
                                "create_time": "2026-11-27 11:32:00",
                                "rich_text": "【午评：沪指半日涨1%】不应混入盘前电报。",
                            },
                        ]
                    }
                }
            }
        }

        class _FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return fake_feed

        with patch.object(asr.DIRECT_SESSION, "get", return_value=_FakeResp()):
            teles = asr.fetch_sina_telegraph(
                limit=10,
                session_mode="premarket",
                now_dt=datetime(2026, 11, 27, 9, 10),
            )
        joined = "\n".join(teles)
        self.assertNotIn("哥斯达黎加", joined)
        self.assertNotIn("午评", joined)
        self.assertIn("平准基金", joined)
        # Tier-0 policy should retain > 350 chars (not cut at 260)
        self.assertGreater(len(teles[0]), 350)

    def test_exa_agent_blocks_untrusted_a_share_scraper_domains(self):
        fake_create = type("R", (), {"json": lambda self: {"id": "run_cn_1", "status": "completed", "output": {"structured": {"items": [
            {
                "symbol": "300502.SZ",
                "name": "新易盛",
                "verdict": "confirmed",
                "catalyst_type": "product_or_order",
                "catalyst_summary": "1.6T光模块四季度逐步放量，订单交付有信心。",
                "source_title": "爱股网问答",
                "source_url": "http://www.igu888.com/stockask/300502.html",
            },
            {
                "symbol": "688012.SH",
                "name": "中微公司",
                "verdict": "confirmed",
                "catalyst_type": "product_or_order",
                "catalyst_summary": "子公司超微量测装备研发产业化项目在南昌正式签约落地。",
                "source_title": "财联社电报",
                "source_url": "https://www.cls.cn/detail/2545210",
            },
        ]}}}})()
        with patch.object(bu, "_exa_request", return_value=fake_create), \
             patch.dict(os.environ, {"EXA_API_KEY": "test_key"}):
            res = bu.exa_agent_verify_catalysts(
                [
                    {"symbol": "300502.SZ", "name": "新易盛", "pct_change": "+9.40%"},
                    {"symbol": "688012.SH", "name": "中微公司", "pct_change": "+5.49%"},
                ],
                market_label="中国A股",
                session_date="2026-11-27",
            )
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["symbol"], "688012.SH")

    def test_notion_a_share_premarket_and_close_hierarchy_and_us_date_propagation(self):
        # 1) A-share premarket with space in "A 股" + ⚡ 三大看点 -> heading_3 (no 1./1./1. reset)
        pre_md = (
            "<b>🌅 🇨🇳 A 股开盘前瞻 · 2026-11-27</b>\n\n"
            "🌍 <b>海外市场映射</b>：富时 A50 12,612 (+0.79%) | 离岸人民币 (USDCNH) 6.6633 (+0.03%) | 美股休市（前收 11-25） | 伦敦金 (24h 实时) 3,634.81 (+1.92%) | 比特币 (24h 实时) $61,442 (+0.89%)\n"
            "📊 <b>前日 A 股收盘</b>：上证指数 3,476.88 (+0.01%) | 创业板指 2,189.82 (+0.29%) | 两市成交 13,173.8 亿元\n"
            "📅 <b>盘前宏观与事件</b>：今日 国家统计局规模以上工业企业利润 | 11-30 官方制造业 PMI\n\n"
            "<b>🔭 盘前核心定性与早盘主线</b>\n"
            "1. 国常会定调优化中央汇金类平准基金功能叠加 A50 走强，早盘情绪偏暖。\n\n"
            "<b>🎯 早盘交易台风控与 T+1 执行框架（09:15–10:00）</b>\n"
            "· <b>信号灯与 Regime</b>：🟢 高开进攻 — 政策与汇率共振。\n\n"
            "<b>⚡ 开盘前瞻三大核心看点</b>\n"
            "<b>1. 盘后至盘前国内政策与产业催化</b>\n"
            "· 国常会部署平准基金稳市。\n"
            "<b>2. 海外先导锚与产业链映射</b>\n"
            "· 美股休市，聚焦 A50 与黄金。\n"
        )
        blocks = na.convert_to_blocks(pre_md, "🇨🇳 A股")
        self.assertEqual(blocks[0]["type"], "heading_1")
        h3s = [b for b in blocks if b["type"] == "heading_3"]
        self.assertGreaterEqual(len(h3s), 2)
        summ = na.extract_summary(pre_md, "🇨🇳 A股", report_type="开盘前瞻")
        self.assertIn("🟢 偏多", summ)
        self.assertIn("国常会定调", summ)
        self.assertNotIn("盘后至盘前国内政策与产业催化", summ)

        # 2) A-share close combined 🔥 & ❄️ sector extraction
        cls_md = (
            "<b>🇨🇳 A股收盘复盘 · 2026-11-27</b>\n\n"
            "📊 <b>核心指数</b>：上证指数 3,520.00 (+1.24%) | 创业板指 2,272.00 (+3.79%)\n"
            "🧭 <b>宽度与情绪</b>：全市场 4600 涨 / 600 跌 | 涨停 106 家 — 普涨修复\n"
            "💰 <b>量能与资金</b>：沪深成交 18,500 亿元 — 放量突破\n\n"
            "<b>🎯 交易台风控与 T+1 执行框架</b>\n"
            "· <b>信号灯与 Regime</b>：🟡 震荡分化 — 放量反弹但仍处年线下方。\n\n"
            "<b>🔥 领涨/抗跌 Top 3 主线 & ❄️ 领跌 Top 3 主线</b>\n"
            "<b>1. 海外AI算力与光模块 (+5.53%)</b>：中际旭创、新易盛领涨。\n"
            "<b>2. 国产算力与半导体芯片 (+4.16%)</b>：中微公司签约。\n"
            "<b>3. AI应用与计算机软件 (+3.20%)</b>：无独立催化。\n"
            "<b>4. 煤炭电力与高股息红利 (-2.69%)</b>：中国神华回调。\n"
            "<b>5. 纯银行与四大行权重 (-1.15%)</b>：资金切向成长。\n"
        )
        cls_summ = na.extract_summary(cls_md, "🇨🇳 A股", report_type="收盘复盘")
        self.assertIn("领涨 海外 AI 算力与光模块", cls_summ)
        self.assertIn("领跌 煤炭电力与高股息红利", cls_summ)

        # 3) US Financial Events date propagation ("12-01 BHP、盘后 ★MRVL | 12-02 盘前 BMO、盘后 ★CRM")
        us_md = (
            "<b>📊 美股收盘 & 加密行情 · 2026-11-25</b>\n\n"
            "📈 <b>核心指数</b>：标普 500 7,182.78 (-0.25%) | 10 年期美债 4.864% | VIX 28.29 | 伦敦金 3,575 (-0.15%)\n"
            "📅 <b>Financial Events</b>：宏观日程：12-02 ISM 制造业 PMI | 财报预告：12-01 BHP ($175B)、盘后 ★MRVL ($115B) | 12-02 盘前 BMO ($112B)、盘后 ★CRM ($159B)\n"
        )
        us_summ = na.extract_summary(us_md, "🗽 美股与加密")
        self.assertIn("12-01 BHP、盘后 ★MRVL、12-02 盘后 ★CRM", us_summ)

    def test_next_trading_day_industry_family_dedup_and_turnover_history(self):
        # Friday 2026-11-27 -> Monday 2026-11-30
        fri = datetime(2026, 11, 27, 16, 15)
        nxt = asr._next_cn_trading_day(fri)
        self.assertEqual(nxt.strftime("%Y-%m-%d"), "2026-11-30")
        self.assertEqual(asr._fmt_cn_weekday(fri), "周五")
        self.assertEqual(asr._fmt_cn_weekday(nxt), "周一")
        # National Day 2026-09-30 -> 2026-10-08
        self.assertEqual(asr._next_cn_trading_day(datetime(2026, 9, 30)).strftime("%Y-%m-%d"), "2026-10-08")

        # Industry family dedup
        self.assertEqual(asr._industry_family_key("城商行Ⅲ"), "银行")
        self.assertEqual(asr._industry_family_key("股份制银行Ⅲ"), "银行")
        self.assertEqual(asr._industry_family_key("银行Ⅱ"), "银行")
        self.assertEqual(asr._industry_family_key("半导体设备"), "半导体")
        self.assertEqual(asr._industry_family_key("集成电路制造"), "半导体")

        # CLS 2-market RMB turnover aggregation (business_balance)
        fake_sh = {"data": [
            {"date": 20261126, "open_px": 3490, "close_px": 3476, "high_px": 3497, "low_px": 3455, "business_amount": 100, "business_balance": 613330000000},
            {"date": 20261127, "open_px": 3482, "close_px": 3606, "high_px": 3610, "low_px": 3467, "business_amount": 200, "business_balance": 929780000000},
        ]}
        fake_sz = {"data": [
            {"date": 20261126, "open_px": 10184, "close_px": 10084, "high_px": 10235, "low_px": 9979, "business_amount": 100, "business_balance": 704040000000},
            {"date": 20261127, "open_px": 10121, "close_px": 10814, "high_px": 10814, "low_px": 10075, "business_amount": 200, "business_balance": 1070020000000},
        ]}
        def get_market(url, **kwargs):
            secu = parse_qs(urlsplit(url).query)["secu_code"][0]
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {"sh000001": fake_sh, "sz399001": fake_sz}[secu]
            return resp

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=get_market):
            hist = asr.fetch_cn_turnover_history()
        self.assertAlmostEqual(hist["2026-11-26"], 13173.7, places=1)
        self.assertAlmostEqual(hist["2026-11-27"], 19998.0, places=1)

    def test_unified_run_cli_lists_a_share_and_normalizes_session_args(self):
        sys.path.insert(0, str(REPO_ROOT))
        import run as runner
        key, spec = runner.resolve_bot("a-share-bot")
        self.assertEqual(key, "a-share")
        self.assertEqual(spec["script"], "a_share_report.py")
        self.assertEqual(runner._normalize_bot_extra_args("a-share", "fetch", ["premarket"]), ["--session", "premarket"])
        self.assertEqual(runner._normalize_bot_extra_args("a-share", "fetch", []), ["--session", "close"])

    def test_quant_utils_hv60_regime_hints_and_signal_calibration(self):
        closes = [100.0 * (1.005 if i % 2 == 0 else 0.996) for i in range(70)]
        hv60 = qu.calc_hv60(closes)
        self.assertIsNotNone(hv60)
        self.assertIn("HV20/60=", qu.format_vol_regime(hv60 * 1.3, hv60))
        self.assertIn("扩张", qu.format_vol_regime(hv60 * 1.3, hv60))
        self.assertIn("收敛", qu.format_vol_regime(hv60 * 0.7, hv60))
        self.assertIn("平稳", qu.format_vol_regime(hv60, hv60))

        us_red = qu.compute_us_regime_hint(
            spx_above_ma200=False, ixic_above_ma200=False,
            vix_ratio=1.02, vix_val=24.0, hyg_iei=-0.3, sec_up=2, sec_total=11,
        )
        self.assertTrue(us_red.startswith("🔴 防守观察"))
        cn_green = qu.compute_cn_regime_hint(
            above_ma200_count=3, ma200_total=3,
            up_count=4000, down_count=1000, sec_up=12, sec_total=16, im_basis_pct=-0.1,
        )
        self.assertTrue(cn_green.startswith("🟢 顺风偏多"))

        rows = [
            {"date": "2026-12-01", "indices": "上证 3650 (+0.5%)", "signal": "🟡 震荡分化"},
            {"date": "2026-12-02", "indices": "上证 3680 (+0.8%)", "signal": "🟢 顺风偏多"},
            {"date": "2026-12-03", "indices": "上证 3700 (+0.5%)", "signal": "🔴 防守观察"},
            {"date": "2026-12-04", "sh_close": 3620.0, "signal": "🔴 防守观察"},
        ]
        self.assertIn("样本积累中", qu.format_signal_calibration(rows[:2], close_field="sh_close"))
        cal_str = qu.format_signal_calibration(rows, close_field="sh_close")
        self.assertIn("近 3 笔 T+1", cal_str)
        self.assertIn("🟢 n=1 胜率100%", cal_str)
        self.assertIn("🔴 n=1 命中100%", cal_str)

    def test_sina_sector_fallback_margin_balance_and_status_ruler_extract(self):
        sina_body = (
            'var S_Finance_bankuai_sinaindustry = {'
            '"new_ys":"new_ys,有色金属,20,10,0.3,2.50,100,9000000000,sh601899",'
            '"new_qc":"new_qc,汽车整车,15,10,-0.2,-1.80,100,8000000000,sh600104",'
            '"new_small":"new_small,小行业,3,10,0.1,4.00,100,9000000000,sh600000"'
            '};'
        )
        sina_resp = MagicMock()
        sina_resp.text = sina_body

        def fake_get(url, **kwargs):
            if "sina" in url:
                return sina_resp
            raise RuntimeError("primary sector source down")

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=fake_get):
            fb = asr.fetch_cn_sectors_top3()
        self.assertIsNotNone(fb)
        self.assertEqual(fb["source"], "新浪行业")
        self.assertEqual([x["name"] for x in fb["gainers"]], ["有色金属"])
        self.assertEqual([x["name"] for x in fb["losers"]], ["汽车整车"])

        margin_resp = MagicMock()
        margin_resp.json.return_value = {
            "result": {
                "data": [
                    {"DIM_DATE": "2026-12-04 00:00:00", "RZYE": 2.1e12, "RQYE": 3e10, "RZRQYE": 2.13e12, "RZJME": -1.4e10},
                    {"DIM_DATE": "2026-12-03 00:00:00", "RZYE": 2.12e12, "RQYE": 3e10, "RZRQYE": 2.15e12, "RZJME": 5e9},
                ]
            }
        }
        with patch.object(asr.DIRECT_SESSION, "get", return_value=margin_resp):
            mg = asr.fetch_cn_margin_balance()
        self.assertEqual(mg["date"], "2026-12-04")
        self.assertAlmostEqual(mg["rzrqye_yi"], 21300.0, places=1)
        self.assertAlmostEqual(mg["delta_yi"], -200.0, places=1)

        report_cn = (
            "<b>🇨🇳 A股收盘复盘 · 2026-12-07</b>\n\n"
            "<b>🚦 状态定档与观察标尺（周二 12-08）</b>\n"
            "· <b>信号灯与 Regime</b>：🔴 防守观察 — 跌破年线\n"
            "· <b>📏 客观价位标尺</b>：上证 3481 → 3605\n"
            "· <b>👀 前日关注验证 &amp; 🚨 风险观察清单</b>：医械逆势守涨，回避高波光模块\n"
        )
        sig_cn, focus_cn = asr._extract_signal_and_focus(report_cn)
        self.assertTrue(sig_cn.startswith("🔴 防守观察"))
        self.assertIn("医械逆势守涨", focus_cn)

        us_bot_dir = str(REPO_ROOT / "us stock bot")
        if us_bot_dir not in sys.path:
            sys.path.insert(0, us_bot_dir)
        import stock_report as sr
        report_us = (
            "<b>📊 美股收盘 &amp; 加密行情 · 2026-12-04</b>\n\n"
            "<b>🚦 状态定档与观察标尺</b>\n"
            "· <b>信号灯与 Regime</b>：🔴 防守观察 — 失守年线\n"
            "· <b>👀 前日关注验证 &amp; 🚨 风险观察清单</b>：电力基建回落，关注 FOMC 风险\n"
        )
        sig_us, focus_us = sr._extract_us_signal_and_focus(report_us)
        self.assertTrue(sig_us.startswith("🔴 防守观察"))
        self.assertIn("电力基建回落", focus_us)
        self.assertNotEqual(focus_us, "未知")

    def test_wscn_telegraph_fallback_and_cls_kline_fallback(self):
        # 1) WSCN fallback when Sina telegraph returns empty
        ts_ok = int(bu.bot_timestamp(datetime(2026, 12, 7, 8, 30), "Asia/Shanghai"))
        ts_late = int(bu.bot_timestamp(datetime(2026, 12, 7, 10, 30), "Asia/Shanghai"))
        wscn_resp = Mock(json=lambda: {"data": {"items": [
            {"display_time": ts_ok, "content_text": "【央行开展逆回购操作维护银行体系流动性合理充裕，推动内需修复】"},
            {"display_time": ts_late, "content_text": "【午间快讯：盘中不应混入盘前窗口的测试消息内容】"},
        ]}})
        def fake_tele_get(url, **kwargs):
            if "zhibo.sina.com.cn" in url:
                raise RuntimeError("sina down")
            return wscn_resp

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=fake_tele_get):
            teles = asr.fetch_sina_telegraph(
                limit=5, session_mode="premarket", now_dt=datetime(2026, 12, 7, 9, 10)
            )
        self.assertEqual(len(teles), 1)
        self.assertIn("华尔街见闻", teles[0])
        self.assertIn("央行", teles[0])

        # 2) CLS K-line fallback in fetch_ma_trend_detail when Tencent ifzq returns empty
        cls_bars = [
            [f"2026-01-{i+1:02d}", "3500", f"{3500 + i * 2}", f"{3510 + i * 2}", f"{3490 + i * 2}", "100000", "500000000000"]
            for i in range(25)
        ]
        with patch.object(asr, "fetch_gtimg_kline_bars", return_value=[]), \
             patch.object(asr, "fetch_cls_kline_bars", return_value=cls_bars) as mock_cls:
            detail = asr.fetch_ma_trend_detail("sh000001")
        mock_cls.assert_called_once()
        self.assertIn("MA20=", detail["text"])

    def test_loser_sector_hides_positive_lead_stock_and_shows_negative_reference(self):
        import market_context_cn as mcn

        pos_lines = "\n".join(mcn._format_sector_block(
            "领跌 Top 3",
            [{"name": "半导体", "pct": -2.3, "up": 2, "down": 18, "lead_stock": {"name": "逆势妖股", "pct": 20.0}}],
            is_gainer=False,
        ))
        self.assertNotIn("领涨股", pos_lines)
        self.assertNotIn("逆势妖股", pos_lines)

        neg_lines = "\n".join(mcn._format_sector_block(
            "领跌 Top 3",
            [{"name": "光伏", "pct": -3.1, "up": 1, "down": 19, "lead_stock": {"name": "权重龙头", "pct": -9.5}}],
            is_gainer=False,
        ))
        self.assertIn("领跌参考股 权重龙头 (-9.50%)", neg_lines)

    def test_run_send_premarket_fails_closed_when_session_meta_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            today_str = bu.bot_today()
            (logs / "fetch_meta.json").write_text(
                json.dumps({"metrics": {"session": "close"}, "fetch_date": today_str}),
                encoding="utf-8",
            )
            (logs / "report_cn_premarket.txt").write_text(
                f"<b>🌅 🇨🇳 A股开盘前瞻 · {today_str}</b>\n盘前正文",
                encoding="utf-8",
            )
            log_mock = Mock()
            with patch.object(asr, "BASE", tdir), \
                 patch.object(asr, "LOG_FILE", logs / "run.log"), \
                 patch.object(asr, "JSONL_FILE", logs / "run.jsonl"), \
                 patch.object(asr, "FETCH_META", logs / "fetch_meta.json"), \
                 patch.object(asr, "write_log", log_mock), \
                 patch.dict(os.environ, {"FORCE_RUN": "", "FEISHU_WEBHOOK_CN": "https://example.test/hook"}, clear=False):
                rc = asr.run_send("premarket")
        self.assertEqual(rc, 1)
        self.assertIn("缺少今日 premarket fetch 元数据", log_mock.call_args.args[1])

    def test_telegraph_keeps_tier0_cap_and_backfills_only_when_under_limit(self):
        ts_ok = int(bu.bot_timestamp(datetime(2026, 12, 7, 8, 30), "Asia/Shanghai"))
        tier0_items = [
            {"display_time": ts_ok + i, "content_text": f"【央行重磅第 {i:02d} 条】央行开展逆回购操作维护市场流动性合理充裕与稳增长"}
            for i in range(14)
        ]
        normal_items = [
            {"display_time": ts_ok + 20 + i, "content_text": f"【上市公司动态第 {i:02d} 条】某制造业公司公告收到大额订单并扩大产能规模"}
            for i in range(4)
        ]

        def _make_get(payload):
            def _get(url, **kwargs):
                if "zhibo.sina.com.cn" in url:
                    raise RuntimeError("sina down")
                return Mock(json=lambda: {"data": {"items": payload}})
            return _get

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=_make_get(tier0_items + normal_items)):
            capped = asr.fetch_sina_telegraph(limit=15, session_mode="premarket", now_dt=datetime(2026, 12, 7, 9, 10))
        self.assertEqual(len(capped), 15)
        self.assertEqual(sum("★政策/宏观" in x for x in capped), 12)

        with patch.object(asr.DIRECT_SESSION, "get", side_effect=_make_get(tier0_items)):
            backfilled = asr.fetch_sina_telegraph(limit=15, session_mode="premarket", now_dt=datetime(2026, 12, 7, 9, 10))
        self.assertEqual(len(backfilled), 14)

    def test_quant_calibration_gap_cap_and_cls_invalid_close_skip(self):
        rows = [
            {"date": "2026-11-01", "close": 100.0, "signal": "🟢 顺势做多"},
            {"date": "2026-11-20", "close": 110.0, "signal": "🟢 顺势做多"},
            {"date": "2026-11-21", "close": 121.0, "signal": "🟢 顺势做多"},
        ]
        cal = qu.compute_signal_calibration(rows, id_field="date", close_field="close")
        self.assertEqual([round(x, 4) for x in cal["t1"]["green"]], [10.0])

        long_rows = [
            {"date": "2026-09-01", "close": 100.0, "signal": "🟢"},
            {"date": "2026-09-10", "close": 101.0, "signal": "🟢"},
            {"date": "2026-09-20", "close": 102.0, "signal": "🟢"},
            {"date": "2026-10-01", "close": 103.0, "signal": "🟢"},
            {"date": "2026-10-10", "close": 104.0, "signal": "🟢"},
            {"date": "2026-10-20", "close": 120.0, "signal": "🟢"},
        ]
        cal_long = qu.compute_signal_calibration(long_rows, id_field="date", close_field="close")
        self.assertEqual(cal_long["t5"]["green"], [])

        resp = Mock()
        resp.json.return_value = {"data": [
            {"secu_code": "sh000001", "date": "20261201", "open_px": "3400", "close_px": "N/A", "high_px": "3410", "low_px": "3390"},
            {"secu_code": "sh000001", "date": "20261202", "open_px": "3410", "close_px": "3420", "high_px": "3430", "low_px": "3400"},
        ]}
        sess = Mock()
        sess.get.return_value = resp
        bars = qu.fetch_cls_kline_bars("sh000001", session=sess)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0][0], "2026-12-02")


if __name__ == "__main__":
    unittest.main()
