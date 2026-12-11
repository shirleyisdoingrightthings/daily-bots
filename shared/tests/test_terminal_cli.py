from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

BOTS_DIR = Path(__file__).resolve().parent.parent.parent
SHARED_DIR = BOTS_DIR / "shared"
if str(BOTS_DIR) not in sys.path:
    sys.path.insert(0, str(BOTS_DIR))
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import bot_utils  # noqa: E402
import run as run_cli  # noqa: E402
from _bot_core import progress as prog_mod  # noqa: E402
from _bot_core import terminal as term  # noqa: E402


class TestTerminalRendererAndFilters(unittest.TestCase):
    def test_render_html_for_terminal_ansi_osc8_and_plain(self):
        sample = (
            '<b>🔥 X 热点 &amp; AI Builder · 2026-12-07</b>\n\n'
            '<b>1.</b> <a href="https://x.com/alice/status/123?a=1&amp;b=2"><b>Alice 发布工具</b></a>\n'
            '正文引用 <a href="https://example.com/post">技术博客</a> 与 <b>重点词</b>。'
        )
        rich_out = term.render_html_for_terminal(sample, color=True, hyperlinks=True)
        self.assertIn("\x1b]8;;https://x.com/alice/status/123?a=1&b=2\x1b\\", rich_out)
        self.assertIn("Alice 发布工具", rich_out)
        self.assertIn("&", rich_out)
        self.assertNotIn("&amp;", rich_out)

        plain_out = term.render_html_for_terminal(sample, color=False, hyperlinks=False)
        self.assertNotIn("\x1b", plain_out)
        self.assertIn("Alice 发布工具 (https://x.com/alice/status/123?a=1&b=2)", plain_out)
        self.assertIn("技术博客 (https://example.com/post)", plain_out)
        self.assertIn("重点词", plain_out)

    def test_filter_report_sections_us_and_us_news(self):
        combined = (
            "<b>📊 美股收盘 &amp; 加密行情 · 2026-12-04</b>\n\n"
            "📈 <b>核心指数</b>：标普 500 7,297 (-1.47%)\n"
            "🧭 <b>宽度与信用</b>：11 大板块 5 涨 6 跌\n"
            "🍰 <b>AI 自选股</b>：29 只 2 涨 27 跌\n\n"
            "<b>🔭 盘面核心定性与主线</b>\n"
            "1. 宏观主线说明。\n\n"
            "<b>🎯 交易台风控与执行框架</b>\n"
            "· 信号灯：防守\n\n"
            "<b>🔥 领涨/抗跌 Top 3 板块 &amp; ❄️ 领跌 Top 3 板块</b>\n"
            "<b>1. 医疗 (XLV) (+1.57%)</b>\n"
            "· <b>领涨 Top 3</b>：LLY\n\n"
            "<b>⚡ 焦点异动个股</b>\n"
            "· NVDA (-4%)\n\n"
            "<b>🍰 AI 自选股明细</b>\n"
            "⚡ 能源层：CEG\n\n"
            "---\n\n"
            "<b>📋 美股要闻 · 2026-12-04</b>\n\n"
            "<b>⚡ 30秒速览</b>\n"
            "- 要闻一\n"
        )
        us_short = term.filter_report_sections(combined, "us", full=False)
        self.assertIn("核心指数", us_short)
        self.assertIn("盘面核心定性与主线", us_short)
        self.assertIn("领涨/抗跌 Top 3", us_short)
        self.assertIn("1. 医疗 (XLV)", us_short)
        self.assertNotIn("交易台风控与执行框架", us_short)
        self.assertNotIn("焦点异动个股", us_short)
        self.assertNotIn("AI 自选股明细", us_short)
        self.assertNotIn("美股要闻", us_short)

        us_full = term.filter_report_sections(combined, "us", full=True)
        self.assertIn("交易台风控与执行框架", us_full)
        self.assertIn("AI 自选股明细", us_full)
        self.assertNotIn("美股要闻", us_full)

        news_only = term.filter_report_sections(combined, "us-news")
        self.assertIn("📋 美股要闻", news_only)
        self.assertIn("要闻一", news_only)
        self.assertNotIn("核心指数", news_only)

    def test_filter_report_sections_cn_pre_cn_close_and_github_hn(self):
        cn_pre = (
            "<b>🌅 🇨🇳 A股开盘前瞻 · 2026-12-07</b>\n\n"
            "📊 <b>前日 A 股收盘</b>：上证 3,618\n\n"
            "<b>🔭 盘前核心定性与早盘主线</b>\n"
            "1. 定性。\n\n"
            "<b>🎯 早盘交易台风控与 T+1 执行框架 (09:15–10:00)</b>\n"
            "· 竞价纪律\n\n"
            "<b>⚡ 开盘前瞻三大核心看点</b>\n"
            "<b>1. 盘后至盘前国内政策与产业催化</b>\n"
            "· 看点一\n"
        )
        pre_filtered = term.filter_report_sections(cn_pre, "cn-pre", full=False)
        self.assertIn("盘前核心定性与早盘主线", pre_filtered)
        self.assertIn("开盘前瞻三大核心看点", pre_filtered)
        self.assertIn("盘后至盘前国内政策与产业催化", pre_filtered)
        self.assertNotIn("早盘交易台风控与 T+1 执行框架", pre_filtered)
        self.assertIn("早盘交易台风控与 T+1 执行框架", term.filter_report_sections(cn_pre, "cn-pre", full=True))

        cn_close = (
            "<b>🇨🇳 A股收盘复盘 · 2026-12-04</b>\n\n"
            "📊 <b>核心指数</b>：上证 3618\n\n"
            "<b>🔭 盘面核心定性与主线</b>\n"
            "1. 主线。\n\n"
            "<b>🎯 交易台风控与 T+1 执行框架 (下周一 12-07)</b>\n"
            "· 防守位\n\n"
            "<b>🔥 领涨 Top 3 主线 &amp; ❄️ 领跌 Top 3 主线</b>\n"
            "1. 银行\n\n"
            "<b>⚡ 焦点异动与盘外补充</b>\n"
            "· 补充\n"
        )
        close_filtered = term.filter_report_sections(cn_close, "cn-close", full=False)
        self.assertIn("盘面核心定性与主线", close_filtered)
        self.assertIn("领涨 Top 3 主线", close_filtered)
        self.assertIn("焦点异动与盘外补充", close_filtered)
        self.assertNotIn("交易台风控与 T+1 执行框架", close_filtered)

        gh_hn = (
            "<b>🐙 GitHub Trending &amp; Hacker News 早报 · 2026-12-07</b>\n\n"
            "<b>⚡ 30秒速览</b>\n- 速览\n\n"
            "<b>🚀 一、GitHub 今日新星榜（Daily 新面孔）</b>\n"
            "<b>1.</b> <a href=\"https://github.com/a/b\"><b>a/b</b></a>\n\n"
            "<b>🔁 持续霸榜熟面孔</b>\n· c/d\n\n"
            "<b>📰 二、Hacker News 热榜 Top 8</b>\n"
            "<b>1.</b> <a href=\"https://news.ycombinator.com/item?id=1\"><b>HN Story</b></a>\n"
        )
        gh_only = term.filter_report_sections(gh_hn, "gh", include_familiar=False)
        self.assertIn("🚀 一、GitHub", gh_only)
        self.assertNotIn("持续霸榜熟面孔", gh_only)
        self.assertNotIn("Hacker News 热榜", gh_only)
        self.assertNotIn("ycombinator", gh_only)

        gh_all = term.filter_report_sections(gh_hn, "gh", include_familiar=True)
        self.assertIn("持续霸榜熟面孔", gh_all)
        self.assertNotIn("Hacker News 热榜", gh_all)

        hn_only = term.filter_report_sections(gh_hn, "hn")
        self.assertIn("📰 二、Hacker News", hn_only)
        self.assertNotIn("GitHub 今日新星榜", hn_only)


class TestFindReportRoutingAndLocalDelivery(unittest.TestCase):
    def test_find_report_text_cn_auto_and_archive_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_arch = root / "a-share-bot" / "logs" / "archive"
            a_arch.mkdir(parents=True)
            (a_arch / "2026-12-04_close.txt").write_text("<b>🇨🇳 A股收盘复盘 · 2026-12-04</b>", encoding="utf-8")
            (a_arch / "2026-12-07_premarket.txt").write_text("<b>🌅 🇨🇳 A股开盘前瞻 · 2026-12-07</b>", encoding="utf-8")

            morning = datetime(2026, 12, 7, 9, 45)
            txt_m, info_m = term.find_report_text(root, "cn", now_dt=morning)
            self.assertEqual(info_m["view"], "cn-pre")
            self.assertEqual(info_m["date"], "2026-12-07")
            self.assertIn("开盘前瞻", txt_m or "")

            evening = datetime(2026, 12, 7, 16, 30)
            txt_e, info_e = term.find_report_text(root, "cn", now_dt=evening)
            self.assertEqual(info_e["view"], "cn-close")
            self.assertEqual(info_e["date"], "2026-12-04")
            self.assertIn("收盘复盘", txt_e or "")
            self.assertIn("最近归档", info_e["note"])

    def test_run_py_shortcut_routing_and_backward_compatibility(self):
        with patch.object(run_cli, "run_terminal_view", return_value=0) as mock_view:
            for argv in (["cn-pre"], ["cn-close"], ["cn", "-pre"], ["cn", "-close"], ["cn", "--pre"], ["gh-hn", "--plain"], ["fin"], ["builder", "--json"]):
                rc = run_cli.main(argv)
                self.assertEqual(rc, 0)
            self.assertEqual(mock_view.call_count, 8)
        self.assertEqual(run_cli.main(["cn", "-pre", "-close"]), 2)

        with patch.object(run_cli, "run_bot_mode", return_value=0) as mock_mode:
            for argv in (["us", "fetch"], ["cn", "send", "--session", "close"], ["gh-hn", "fetch", "--since", "daily"], ["ai-news", "send", "--local-only"]):
                rc = run_cli.main(argv)
                self.assertEqual(rc, 0)
            self.assertEqual(mock_mode.call_count, 4)

    def test_deliver_report_local_only_works_without_feishu_or_notion(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            logs = tdir / "logs"
            logs.mkdir()
            draft = logs / "report_draft.txt"
            log_file = logs / "run.log"
            jsonl_file = logs / "run.jsonl"
            fetch_meta = logs / "fetch_meta.json"
            sent_urls = logs / "sent_urls.json"
            cache_file = tdir / "pending_messages.json"
            ledger_file = logs / "daily_topic_ledger.json"

            today_iso = datetime.now().strftime("%Y-%m-%d")
            fetch_meta.write_text(
                json.dumps({"fetch_date": today_iso, "log_summary": "local test", "metrics": {"rss_kept": 3}}),
                encoding="utf-8",
            )
            draft.write_text(
                f'<b>📋 AI 产业日报 · {today_iso}</b>\n\n<a href="https://example.org/story"><b>Story</b></a>',
                encoding="utf-8",
            )

            import notion_archive

            with patch.dict(os.environ, {"BOT_LOCAL_ONLY": "1", "FEISHU_WEBHOOK": ""}, clear=False), \
                 patch.object(notion_archive, "get_notion_api_key", return_value=""), \
                 patch.object(notion_archive, "get_notion_database_id", return_value=""), \
                 patch.object(bot_utils, "DAILY_LEDGER_FILE", ledger_file), \
                 patch.object(bot_utils, "send_feishu", side_effect=AssertionError("Feishu must not be called in local-only mode")):
                rc = bot_utils.deliver_report(
                    draft,
                    log_file=log_file,
                    cache_file=cache_file,
                    fetch_meta=fetch_meta,
                    webhook="",
                    source_name="🤖 AI 产业日报",
                    write_log=bot_utils.make_logger(log_file, jsonl_file),
                    save_pending=bot_utils.make_pending_saver(cache_file),
                    expected_title_markers=("AI 产业日报",),
                    sent_urls=sent_urls,
                )
            self.assertEqual(rc, 0)
            self.assertTrue((logs / "archive" / f"{today_iso}.txt").is_file())
            self.assertIn("--local-only", log_file.read_text(encoding="utf-8"))
            jsonl_rows = [json.loads(ln) for ln in jsonl_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(jsonl_rows), 1)
            self.assertTrue(jsonl_rows[0]["local_only"])
            self.assertTrue(jsonl_rows[0]["notion_skipped"])


class TestDraftBackendsAndDoctor(unittest.TestCase):
    def test_draft_with_backend_agent_cli_and_rest_apis(self):
        fake_proc = MagicMock(returncode=0, stdout="```html\n<b>OK</b>\n```", stderr="")
        with patch.object(term.subprocess, "run", return_value=fake_proc) as mock_run:
            out = term.draft_with_backend("PROMPT", "CTX", {"BOT_AGENT_CMD": "claude -p"})
        self.assertEqual(out, "<b>OK</b>")
        self.assertEqual(mock_run.call_args.args[0], ["claude", "-p"])

        oa_resp = MagicMock()
        oa_resp.json.return_value = {"choices": [{"message": {"content": "<b>OA</b>"}}]}
        with patch.object(term.requests, "post", return_value=oa_resp) as mock_post:
            out_oa = term.draft_with_backend("PROMPT", "CTX", {"BOT_LLM_API_KEY": "sk-test", "BOT_LLM_MODEL": "gpt-4.1-mini"})
        self.assertEqual(out_oa, "<b>OA</b>")
        self.assertTrue(mock_post.call_args.args[0].endswith("/chat/completions"))

        gem_resp = MagicMock()
        gem_resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": "<b>GEM</b>"}]}}]}
        with patch.object(term.requests, "post", return_value=gem_resp) as mock_post_gem:
            out_gem = term.draft_with_backend("PROMPT", "CTX", {"BOT_LLM_API_KEY": "gm-secret", "BOT_LLM_MODEL": "gemini-2.5-flash"})
        self.assertEqual(out_gem, "<b>GEM</b>")
        call_url = mock_post_gem.call_args.args[0]
        call_headers = mock_post_gem.call_args.kwargs["headers"]
        self.assertNotIn("gm-secret", call_url)
        self.assertEqual(call_headers["x-goog-api-key"], "gm-secret")

        with self.assertRaises(RuntimeError):
            term.draft_with_backend("PROMPT", "CTX", {})

    def test_doctor_and_status_table_redact_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / ".env").write_text(
                "FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/secret-hook-xyz\n"
                "NOTION_ARCHIVE_API_KEY=ntn_super_secret_token\n"
                "TWITTERAPI_IO_KEY=tw_secret_token\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            clean_env = {k: v for k, v in os.environ.items() if k not in ("BOT_AGENT_CMD", "BOT_AGENT_CMD_COMPOSITE", "BOT_LLM_API_KEY")}
            clean_env["BOT_PLIST_PREFIX"] = ""
            with patch.dict(os.environ, clean_env, clear=True), redirect_stdout(buf):
                rc = term.run_doctor(root, online=False)
            self.assertEqual(rc, 0)
            output = buf.getvalue()
            self.assertNotIn("secret-hook-xyz", output)
            self.assertNotIn("ntn_super_secret_token", output)
            self.assertNotIn("tw_secret_token", output)
            status_txt = term.format_status_table(root, color=False)
            self.assertIn("cn-pre", status_txt)
            self.assertIn("cn-close", status_txt)

    def test_doctor_detects_per_bot_feishu_webhook_and_keeps_indent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / "AI Daily News Bot").mkdir()
            (root / "us stock bot").mkdir()
            (root / "AI Daily News Bot" / ".env").write_text(
                "FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/bot-only-secret\n",
                encoding="utf-8",
            )
            (root / "us stock bot" / ".env").write_text(
                "FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/bot-only-secret\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            clean_env = {k: v for k, v in os.environ.items() if k != "FEISHU_WEBHOOK"}
            clean_env["BOT_PLIST_PREFIX"] = ""
            with patch.dict(os.environ, clean_env, clear=True), redirect_stdout(buf):
                rc = term.run_doctor(root, online=False)
            self.assertEqual(rc, 0)
            output = buf.getvalue()
            self.assertIn("[OK] FEISHU_WEBHOOK:", output)
            self.assertIn("2/4", output)
            self.assertNotIn("bot-only-secret", output)
            self.assertIn("\n  [OK] 依赖 requests", output)

    def test_market_fresh_deduplicates_us_stock_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            us_dir = root / "us stock bot"
            cn_dir = root / "a-share-bot"
            (us_dir / "logs").mkdir(parents=True)
            (cn_dir / "logs").mkdir(parents=True)
            for p in (
                us_dir / "prompt_market.md",
                us_dir / "prompt_news.md",
                cn_dir / "prompt_premarket.md",
                cn_dir / "prompt_close.md",
            ):
                p.write_text("prompt", encoding="utf-8")

            def fake_fetch(bkey, extra=None, *, force_run=False, repo_root=root):
                target = us_dir if bkey == "us-stock" else cn_dir
                (target / "logs" / "last_context.txt").write_text(
                    "=== CONTEXT_BEGIN ===\nctx\n=== CONTEXT_END ===\n",
                    encoding="utf-8",
                )
                if bkey == "a-share":
                    sess = "premarket" if extra and "premarket" in extra else "close"
                    (target / "logs" / "fetch_meta.json").write_text(
                        json.dumps({"metrics": {"session": sess}}),
                        encoding="utf-8",
                    )
                return 0, "=== FETCH_OK ===\n", ""

            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "_run_fetch_captured", side_effect=fake_fetch) as mock_fetch, \
                 patch.object(run_cli, "draft_with_backend", return_value="<b>OK</b>") as mock_draft:
                buf1 = io.StringIO()
                with redirect_stdout(buf1):
                    rc1 = run_cli.run_terminal_view("market", ["--fresh", "--plain"], repo_root=root)
                self.assertEqual(rc1, 0)
                self.assertEqual(mock_fetch.call_count, 2)
                self.assertEqual([c.args[0] for c in mock_fetch.call_args_list], ["us-stock", "a-share"])
                self.assertEqual(mock_draft.call_count, 3)

                mock_fetch.reset_mock()
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = run_cli.run_terminal_view("market", ["--raw", "--fresh", "--plain"], repo_root=root)
                self.assertEqual(rc2, 0)
                self.assertEqual(mock_fetch.call_count, 2)
                self.assertEqual([c.args[0] for c in mock_fetch.call_args_list], ["us-stock", "a-share"])

    def test_format_raw_context_splits_gh_hn_and_us_news(self):
        gh_hn_ctx = (
            "=== CONTEXT_BEGIN ===\n\n"
            "榜单模式：GitHub Daily + Hacker News Top 8\n\n"
            "==========================================\n"
            "【第一部分：GitHub Trending】\n"
            "==========================================\n"
            "[GitHub 新星 #1] owner/repo\n\n"
            "==========================================\n"
            "【第二部分：Hacker News 热榜】\n"
            "==========================================\n"
            "[HN #1] Some Story\n"
            "=== CONTEXT_END ===\n"
        )
        gh_raw = term.format_raw_context("gh", gh_hn_ctx)
        self.assertIn("[GitHub 新星 #1]", gh_raw)
        self.assertNotIn("【第二部分：Hacker News", gh_raw)
        self.assertNotIn("[HN #1]", gh_raw)

        hn_raw = term.format_raw_context("hn", gh_hn_ctx)
        self.assertTrue(hn_raw.startswith("==========================================\n【第二部分：Hacker News"))
        self.assertIn("[HN #1]", hn_raw)
        self.assertNotIn("[GitHub 新星 #1]", hn_raw)

        us_ctx = (
            "=== CONTEXT_BEGIN ===\n"
            "【核心跨资产指数】\n"
            "标普 500 7,297\n\n"
            "----------------\n\n"
            "[原始英文标题] Story A\n"
            "[发布日期] 2026-12-04\n"
            "=== CONTEXT_END ===\n"
        )
        us_raw = term.format_raw_context("us", us_ctx)
        self.assertIn("【核心跨资产指数】", us_raw)
        self.assertNotIn("[原始英文标题]", us_raw)

        news_raw = term.format_raw_context("us-news", us_ctx)
        self.assertTrue(news_raw.startswith("[原始英文标题] Story A"))
        self.assertNotIn("【核心跨资产指数】", news_raw)

    def test_status_ruler_heading_filters_and_notion_compatibility(self):
        import notion_archive as na

        us_ruler = (
            "<b>📊 美股收盘 &amp; 加密行情 · 2026-12-04</b>\n\n"
            "📈 <b>核心指数</b>：标普 500 7,297 (-1.47%)\n\n"
            "<b>🔭 盘面核心定性与主线</b>\n1. 主线。\n\n"
            "<b>🚦 状态定档与观察标尺</b>\n"
            "· <b>信号灯与 Regime</b>：🔴 防守观察 — 失守年线\n"
            "· <b>👀 前日关注验证 &amp; 🚨 风险观察清单</b>：电力回落\n\n"
            "<b>🔥 领涨/抗跌 Top 3 板块 &amp; ❄️ 领跌 Top 3 板块</b>\n"
            "<b>1. 医疗 (XLV) (+1.57%)</b>\n· <b>领涨 Top 3</b>：LLY\n· <b>驱动催化</b>：创新日\n"
        )
        us_short = term.filter_report_sections(us_ruler, "us", full=False)
        self.assertNotIn("状态定档与观察标尺", us_short)
        self.assertIn("状态定档与观察标尺", term.filter_report_sections(us_ruler, "us", full=True))
        self.assertEqual(na.extract_market_signal(us_ruler, source="🗽 美股与加密"), "🔴 防守承压")

        cn_ruler = (
            "<b>🇨🇳 A股收盘复盘 · 2026-12-07</b>\n\n"
            "📊 <b>核心指数</b>：上证 3618\n\n"
            "<b>🔭 盘面核心定性与主线</b>\n1. 主线。\n\n"
            "<b>🚦 状态定档与观察标尺（周二 12-08）</b>\n"
            "· <b>信号灯与 Regime</b>：🟡 震荡分化 — 缩量回踩\n\n"
            "<b>🔥 领涨 Top 3 主线 &amp; ❄️ 领跌 Top 3 主线</b>\n"
            "<b>1. 银行 (+1.0%)</b>\n· <b>领涨 Top 3</b>：建行\n· <b>催化分层</b>：护盘\n"
        )
        cn_short = term.filter_report_sections(cn_ruler, "cn-close", full=False)
        self.assertNotIn("状态定档与观察标尺", cn_short)
        self.assertIn("状态定档与观察标尺", term.filter_report_sections(cn_ruler, "cn-close", full=True))
        self.assertEqual(na.extract_market_signal(cn_ruler, source="🇨🇳 A股"), "🟡 震荡分化")
        blks = na.convert_to_blocks(cn_ruler, source="🇨🇳 A股")
        h2_texts = [
            "".join(rt["text"]["content"] for rt in b["heading_2"]["rich_text"])
            for b in blks if b.get("type") == "heading_2"
        ]
        self.assertTrue(any("🚦 状态定档与观察标尺" in h for h in h2_texts))

    def test_doctor_and_help_print_quick_commands_without_hidden_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()

            self.assertEqual(term._display_repo_path(Path.home() / "demo-bots"), "~/demo-bots")

            buf_plain = io.StringIO()
            clean_env = {k: v for k, v in os.environ.items() if k not in ("BOT_AGENT_CMD", "BOT_AGENT_CMD_COMPOSITE", "BOT_LLM_API_KEY")}
            clean_env["BOT_PLIST_PREFIX"] = ""
            with patch.dict(os.environ, clean_env, clear=True), redirect_stdout(buf_plain):
                rc = term.run_doctor(root, online=False, color=False)
            self.assertEqual(rc, 0)
            out_plain = buf_plain.getvalue()
            for expected in (
                "快捷指令与对应工作流",
                "dbot us-news",
                "dbot x",
                "dbot gh / hn / gh-hn",
                "python3 -m pip uninstall daily-bots",
            ):
                self.assertIn(expected, out_plain)
            for hidden in ("(fin)", "(builder)", "| fin", "| builder"):
                self.assertNotIn(hidden, out_plain)

            buf_color = io.StringIO()
            with patch.dict(os.environ, clean_env, clear=True), redirect_stdout(buf_color):
                rc_c = term.run_doctor(root, online=False, color=True)
            self.assertEqual(rc_c, 0)
            self.assertIn("\x1b[", buf_color.getvalue())

        buf_help = io.StringIO()
        with redirect_stdout(buf_help):
            rc_h = run_cli.main(["--help", "--plain"])
        self.assertEqual(rc_h, 0)
        help_out = buf_help.getvalue()
        for expected in ("dbot us-news", "dbot x", "python3 -m pip uninstall daily-bots"):
            self.assertIn(expected, help_out)
        for hidden in ("| fin", "| builder"):
            self.assertNotIn(hidden, help_out)

    def test_osc8_sanitizes_control_chars_and_file_lock_avoids_double_dot(self):
        from _bot_core.runtime import _file_lock

        dirty = '<a href="https://example.com/a\x1b]8;;\x07\r\n?x=1">链接</a>'
        rendered = term.render_html_for_terminal(dirty, color=False, hyperlinks=True)
        self.assertIn("\x1b]8;;https://example.com/a]8;;?x=1\x1b\\", rendered)
        self.assertNotIn("\r", rendered)
        self.assertNotIn("\n", rendered)
        self.assertNotIn("\x07", rendered)

        with tempfile.TemporaryDirectory() as tmp:
            dotfile = Path(tmp) / ".ok_streak.json"
            with _file_lock(dotfile):
                self.assertTrue((Path(tmp) / ".ok_streak.json.lock").exists())
                self.assertFalse((Path(tmp) / "..ok_streak.json.lock").exists())

    def test_cn_close_raw_refetches_when_fetch_meta_session_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cn_logs = root / "a-share-bot" / "logs"
            cn_logs.mkdir(parents=True)
            (cn_logs / "last_context.txt").write_text("=== CONTEXT_BEGIN ===\npremarket ctx\n=== CONTEXT_END ===\n", encoding="utf-8")
            (cn_logs / "fetch_meta.json").write_text(json.dumps({"metrics": {"session": "premarket"}}), encoding="utf-8")

            def fake_fetch(bkey, extra=None, *, force_run=False, repo_root=root):
                self.assertEqual(bkey, "a-share")
                self.assertEqual(extra, ["--session", "close"])
                (cn_logs / "last_context.txt").write_text("=== CONTEXT_BEGIN ===\nclose ctx\n=== CONTEXT_END ===\n", encoding="utf-8")
                (cn_logs / "fetch_meta.json").write_text(json.dumps({"metrics": {"session": "close"}}), encoding="utf-8")
                return 0, "=== FETCH_CLOSE_OK ===\n", ""

            buf = io.StringIO()
            with patch.object(run_cli, "_run_fetch_captured", side_effect=fake_fetch) as mock_fetch, \
                 redirect_stdout(buf):
                rc = run_cli.run_terminal_view("cn-close", ["--raw", "--plain"], repo_root=root)
            self.assertEqual(rc, 0)
            mock_fetch.assert_called_once()
            self.assertIn("close ctx", buf.getvalue())

    def test_gh_hn_fresh_uses_weekly_prompt_on_weekly_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gh_dir = root / "github-hn-bot"
            (gh_dir / "logs").mkdir(parents=True)
            (gh_dir / "prompt.md").write_text("DAILY PROMPT", encoding="utf-8")
            (gh_dir / "prompt_weekly.md").write_text("WEEKLY PROMPT", encoding="utf-8")

            def fake_fetch(bkey, extra=None, *, force_run=False, repo_root=root):
                (gh_dir / "logs" / "last_context.txt").write_text("=== CONTEXT_BEGIN ===\nweekly data\n=== CONTEXT_END ===\n", encoding="utf-8")
                return 0, "=== WEEKLY_OK ===\n", ""

            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "_run_fetch_captured", side_effect=fake_fetch), \
                 patch.object(run_cli, "draft_with_backend", return_value="<b>周榜</b>") as mock_draft:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = run_cli.run_terminal_view("gh-hn", ["--fresh", "--plain"], repo_root=root)
            self.assertEqual(rc, 0)
            self.assertEqual(mock_draft.call_args.args[0], "WEEKLY PROMPT")

    def test_doctor_handles_bad_agent_cmd_quotes_bot_python_timeout_and_per_bot_proxy(self):
        import subprocess as _sp

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / "ai-builder-bot").mkdir()
            (root / "ai-builder-bot" / ".env").write_text(
                'TWITTERAPI_IO_KEY=tw_secret\nX_LIST_ID=12345\nBOT_PYTHON=/custom/py\nHTTPS_PROXY=http://127.0.0.1:7890\n',
                encoding="utf-8",
            )
            (root / ".env").write_text('BOT_AGENT_CMD="unclosed\n', encoding="utf-8")

            buf = io.StringIO()
            with patch.dict(os.environ, {"BOT_PLIST_PREFIX": ""}, clear=True), \
                 patch.object(term, "proxy_ok", return_value=(True, "http://127.0.0.1:7890")), \
                 patch.object(term.subprocess, "run", side_effect=_sp.TimeoutExpired("x", 35)) as mock_run, \
                 redirect_stdout(buf):
                rc = term.run_doctor(root, online=True, color=False)
            self.assertEqual(rc, 1)
            out = buf.getvalue()
            self.assertIn("BOT_AGENT_CMD 语法无效", out)
            self.assertIn("代理已设置", out)
            self.assertIn("本地代理连通", out)
            self.assertIn("X List (twitterapi.io):", out)
            self.assertEqual(mock_run.call_args.args[0][0], "/custom/py")

    def test_status_table_distinguishes_warn_and_no_news_and_draft_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            today = datetime(2026, 12, 7, 10, 0)
            for bspec in run_cli.BOTS.values():
                (root / bspec["dir"] / "logs" / "archive").mkdir(parents=True, exist_ok=True)
            (root / "AI Daily News Bot" / "logs" / "run.log").write_text(
                "2026-12-07 09:00 [WARN] 未知告警内容\n", encoding="utf-8"
            )
            (root / "github-hn-bot" / "logs" / "run.log").write_text(
                "2026-12-07 09:00 [WARN] 均未抓到有效条目\n", encoding="utf-8"
            )
            table = term.format_status_table(root, now_dt=today, color=False)
            self.assertIn("WARN   ", table)
            self.assertIn("NO_NEWS", table)

            us_logs = root / "us stock bot" / "logs"
            (us_logs / "report_market.txt").write_text("m", encoding="utf-8")
            (us_logs / "report_news.txt").write_text("n", encoding="utf-8")
            paths = run_cli._draft_paths_for_run("us-stock", root / "us stock bot", [])
            self.assertEqual([p.name for p in paths], ["report_market.txt", "report_news.txt"])

    def test_draft_with_backend_prompt_placeholder_doctor_basename_and_no_news_fresh(self):
        fake_proc = MagicMock(returncode=0, stdout="<b>HN 早报</b>", stderr="")
        with patch.object(term.subprocess, "run", return_value=fake_proc) as mock_run:
            out = term.draft_with_backend(
                "PROMPT",
                "CTX",
                {"BOT_AGENT_CMD": "/opt/local/bin/agy --disable-slash-commands -p {prompt}"},
            )
        self.assertEqual(out, "<b>HN 早报</b>")
        call_argv = mock_run.call_args.args[0]
        self.assertEqual(call_argv[0], "/opt/local/bin/agy")
        self.assertEqual(call_argv[2], "-p")
        self.assertIn("PROMPT", call_argv[3])
        self.assertIn("禁止调用工具", call_argv[3])
        self.assertEqual(mock_run.call_args.kwargs["input"], "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / ".env").write_text(
                'BOT_AGENT_CMD="/opt/local/bin/agy --disable-slash-commands -p {prompt}"\n',
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch.dict(os.environ, {"BOT_PLIST_PREFIX": ""}, clear=True), redirect_stdout(buf):
                rc = term.run_doctor(root, online=False, color=False)
            self.assertEqual(rc, 0)
            doctor_out = buf.getvalue()
            self.assertIn("BOT_AGENT_CMD -> agy)", doctor_out)
            self.assertNotIn("/opt/local/bin/agy", doctor_out)

            ai_dir = root / "AI Daily News Bot"
            (ai_dir / "logs").mkdir(parents=True)
            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "fake-cli"}), \
                 patch.object(run_cli, "_run_fetch_captured", return_value=(0, "=== NO_NEWS ===\n", "")), \
                 patch.object(run_cli, "draft_with_backend") as mock_draft:
                rc2 = run_cli.run_terminal_view("ai", ["--fresh", "--plain"], repo_root=root)
            self.assertEqual(rc2, 0)
            mock_draft.assert_not_called()


class TestHurdleProgressAndTokenUsage(unittest.TestCase):
    def test_progress_display_width_and_render_frames(self):
        self.assertEqual(prog_mod.display_width("1.抓数 4.2s"), 11)
        self.assertEqual(prog_mod.display_width("\x1b[1;32m|✓|\x1b[0m"), 3)
        self.assertEqual(prog_mod.format_duration(4.23), "4.2s")
        self.assertEqual(prog_mod.format_duration(65.4), "1m05.4s")

        for stages in (
            [("fetch", "1.抓数"), ("format", "2.整理")],
            [("fetch", "1.抓数"), ("draft", "2.写稿"), ("render", "3.排版")],
            [(v, v) for v in ("ai", "x", "gh-hn", "us", "us-news", "cn")],
        ):
            hp = prog_mod.HurdleProgress("测试任务", stages, stream=io.StringIO(), animate=False, color=False)
            hp.start_stage(0, "正在抓取...")
            lines = hp.render_frame()
            self.assertEqual(len(lines), 6)
            for ln in lines:
                self.assertLessEqual(prog_mod.display_width(ln), 72)
            self.assertIn("o_>", lines[2])
            self.assertIn("|>".rstrip(), lines[2])
            self.assertIn("\\_/", lines[3])

            hp._jump_x = hp.hurdle_centers[0] - 1
            hp._jump_y = 1
            jump_lines = hp.render_frame()
            self.assertIn("o_>", jump_lines[1])
            self.assertIn("\\_/^^", jump_lines[2])
            hp._jump_x = None
            hp._jump_y = 0

            hp.complete_stage(0, status="done")
            done_lines = hp.render_frame()
            self.assertIn("|✓|", done_lines[3])

            final = hp.render_final(
                usage={"input_tokens": 1200, "output_tokens": 300, "total_tokens": 1500, "estimated": False},
                backend="agy",
            )
            self.assertEqual(len(final), 3)
            self.assertIn("总耗时", final[2])
            self.assertIn("Tokens 1,500 (in 1,200 / out 300)", final[2])
            self.assertIn("agy", final[2])

    def test_progress_plain_summary_and_json_silence(self):
        err_buf = io.StringIO()
        hp = prog_mod.HurdleProgress(
            "HN 热榜",
            [("fetch", "1.抓数"), ("draft", "2.写稿"), ("render", "3.排版")],
            stream=err_buf,
            animate=False,
            color=False,
            enabled=True,
        )
        hp.start_stage(0, "抓数")
        hp.complete_stage(0, status="done")
        hp.start_stage(1, "写稿")
        hp.complete_stage(1, status="done")
        hp.start_stage(2, "排版")
        hp.complete_stage(2, status="done")
        hp.finish(
            usage={"input_tokens": 500, "output_tokens": 200, "total_tokens": 700, "estimated": True},
            backend="claude",
        )
        summary = err_buf.getvalue()
        self.assertIn("✓ [HN 热榜]", summary)
        self.assertIn("总耗时", summary)
        self.assertIn("Tokens ~700 (估算: in ~500 / out ~200)", summary)
        self.assertIn("claude", summary)
        self.assertNotIn("\x1b", summary)

        silent_buf = io.StringIO()
        hp_off = prog_mod.HurdleProgress("Silent", [("fetch", "1.抓数")], stream=silent_buf, enabled=False)
        hp_off.start_stage(0)
        hp_off.complete_stage(0)
        hp_off.finish()
        self.assertEqual(silent_buf.getvalue(), "")

    def test_parse_agent_cli_output_and_rest_usage_extraction(self):
        agy_json = json.dumps({
            "status": "SUCCESS",
            "response": "```html\n<b>HN 早报</b>\n```",
            "usage": {
                "input_tokens": 18000,
                "output_tokens": 900,
                "thinking_tokens": 300,
                "cache_read_tokens": 12000,
                "total_tokens": 19200,
            },
        })
        fake_proc = MagicMock(returncode=0, stdout=agy_json, stderr="")
        meta: dict[str, object] = {}
        with patch.object(term.subprocess, "run", return_value=fake_proc):
            out = term.draft_with_backend(
                "PROMPT",
                "CTX",
                {"BOT_AGENT_CMD": "agy --disable-slash-commands --output-format json -p {prompt}"},
                meta_out=meta,
            )
        self.assertEqual(out, "<b>HN 早报</b>")
        self.assertEqual(meta["backend"], "agy")
        self.assertFalse(meta["usage"]["estimated"])
        self.assertEqual(meta["usage"]["total_tokens"], 19200)
        self.assertEqual(meta["usage"]["thinking_tokens"], 300)
        self.assertEqual(meta["usage"]["cache_read_tokens"], 12000)

        agy_err = MagicMock(returncode=0, stdout=json.dumps({"status": "ERROR", "error": "quota"}), stderr="")
        with patch.object(term.subprocess, "run", return_value=agy_err):
            with self.assertRaises(RuntimeError):
                term.draft_with_backend("PROMPT", "CTX", {"BOT_AGENT_CMD": "agy -p {prompt}"})

        claude_json = json.dumps({
            "result": "<b>Claude 稿件</b>",
            "is_error": False,
            "total_cost_usd": 0.042,
            "usage": {"input_tokens": 4000, "output_tokens": 800, "cache_read_input_tokens": 1500},
        })
        txt_cl, u_cl = term._parse_agent_cli_output(claude_json, combined_input="PROMPT CTX")
        self.assertEqual(txt_cl, "<b>Claude 稿件</b>")
        self.assertFalse(u_cl["estimated"])
        self.assertEqual(u_cl["cache_read_tokens"], 1500)
        self.assertAlmostEqual(u_cl["cost_usd"], 0.042, places=4)

        gem_cli_json = json.dumps({
            "response": "<b>Gemini CLI</b>",
            "stats": {"models": {"gemini-2.5-pro": {"tokens": {"prompt": 3000, "candidates": 600, "thoughts": 100, "cached": 500, "total": 3700}}}},
        })
        txt_gc, u_gc = term._parse_agent_cli_output(gem_cli_json, combined_input="PROMPT CTX")
        self.assertEqual(txt_gc, "<b>Gemini CLI</b>")
        self.assertFalse(u_gc["estimated"])
        self.assertEqual(u_gc["total_tokens"], 3700)

        txt_plain, u_plain = term._parse_agent_cli_output("<b>纯文本输出</b>", combined_input="PROMPT 中文素材")
        self.assertEqual(txt_plain, "<b>纯文本输出</b>")
        self.assertTrue(u_plain["estimated"])
        self.assertGreater(u_plain["total_tokens"], 0)

        gem_resp = MagicMock()
        gem_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "<b>GEM</b>"}]}}],
            "usageMetadata": {"promptTokenCount": 2100, "candidatesTokenCount": 420, "thoughtsTokenCount": 80, "totalTokenCount": 2600},
        }
        gem_meta: dict[str, object] = {}
        with patch.object(term.requests, "post", return_value=gem_resp):
            term.draft_with_backend("PROMPT", "CTX", {"BOT_LLM_API_KEY": "gm-test", "BOT_LLM_MODEL": "gemini-2.5-flash"}, meta_out=gem_meta)
        self.assertEqual(gem_meta["usage"]["total_tokens"], 2600)
        self.assertFalse(gem_meta["usage"]["estimated"])

        oa_resp = MagicMock()
        oa_resp.json.return_value = {
            "choices": [{"message": {"content": "<b>OA</b>"}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 250, "total_tokens": 1250},
        }
        oa_meta: dict[str, object] = {}
        with patch.object(term.requests, "post", return_value=oa_resp):
            term.draft_with_backend("PROMPT", "CTX", {"BOT_LLM_API_KEY": "sk-test", "BOT_LLM_MODEL": "gpt-4.1-mini"}, meta_out=oa_meta)
        self.assertEqual(oa_meta["usage"]["total_tokens"], 1250)
        self.assertFalse(oa_meta["usage"]["estimated"])

    def test_run_terminal_view_fresh_plain_summary_and_json_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ai_dir = root / "AI Daily News Bot"
            (ai_dir / "logs").mkdir(parents=True)
            (ai_dir / "prompt.md").write_text("AI PROMPT", encoding="utf-8")

            def fake_fetch(bkey, extra=None, *, force_run=False, repo_root=root):
                (ai_dir / "logs" / "last_context.txt").write_text("=== CONTEXT_BEGIN ===\nai\n=== CONTEXT_END ===\n", encoding="utf-8")
                return 0, "=== FETCH_OK ===\n", ""

            agy_stdout = json.dumps({
                "status": "SUCCESS",
                "response": "<b>🤖 AI 产业日报 · 2026-12-08</b>\n正文",
                "usage": {"input_tokens": 1500, "output_tokens": 300, "total_tokens": 1800},
            })
            fake_proc = MagicMock(returncode=0, stdout=agy_stdout, stderr="")

            with patch.object(run_cli, "_env_for_bot", return_value={"BOT_AGENT_CMD": "agy --output-format json -p {prompt}"}), \
                 patch.object(run_cli, "_run_fetch_captured", side_effect=fake_fetch), \
                 patch.object(term.subprocess, "run", return_value=fake_proc):
                out_plain, err_plain = io.StringIO(), io.StringIO()
                with redirect_stdout(out_plain), redirect_stderr(err_plain):
                    rc_p = run_cli.run_terminal_view("ai", ["--fresh", "--plain"], repo_root=root)
                self.assertEqual(rc_p, 0)
                self.assertIn("AI 产业日报", out_plain.getvalue())
                self.assertIn("总耗时", err_plain.getvalue())
                self.assertIn("Tokens 1,800 (in 1,500 / out 300)", err_plain.getvalue())
                self.assertNotIn("\x1b", err_plain.getvalue())

                out_json, err_json = io.StringIO(), io.StringIO()
                with redirect_stdout(out_json), redirect_stderr(err_json):
                    rc_j = run_cli.run_terminal_view("ai", ["--fresh", "--json"], repo_root=root)
                self.assertEqual(rc_j, 0)
                self.assertEqual(err_json.getvalue(), "")
                payload = json.loads(out_json.getvalue())
                self.assertEqual(payload[0]["usage"]["total_tokens"], 1800)

    def test_draft_timeout_defaults_to_300_and_respects_env_clamping(self):
        self.assertEqual(term._resolve_draft_timeout({}, None), 300)
        self.assertEqual(term._resolve_draft_timeout({"BOT_DRAFT_TIMEOUT": "420"}, None), 420)
        self.assertEqual(term._resolve_draft_timeout({"BOT_DRAFT_TIMEOUT": "5"}, None), 30)
        self.assertEqual(term._resolve_draft_timeout({"BOT_DRAFT_TIMEOUT": "9999"}, None), 900)
        self.assertEqual(term._resolve_draft_timeout({"BOT_DRAFT_TIMEOUT": "abc"}, None), 300)
        self.assertEqual(term._resolve_draft_timeout({"BOT_DRAFT_TIMEOUT": "420"}, 45), 45)

    def test_ai_daily_composite_view_and_tiered_model_routing(self):
        canon, views = term.resolve_view("ai-daily")
        self.assertEqual(canon, "ai-daily")
        self.assertEqual(views, ["ai", "x", "gh-hn"])

        with patch.object(run_cli, "run_bot_mode", return_value=0) as mock_mode:
            self.assertEqual(run_cli.main(["ai-daily", "fetch"]), 0)
            mock_mode.assert_called_once_with("ai-news", "fetch", [])

        self.assertEqual(term.format_agent_cmd_label(["agy", "-p", "{prompt}"]), "agy")
        self.assertEqual(
            term.format_agent_cmd_label(["/usr/local/bin/agy", "--model", "fast-tier", "-p", "{prompt}"]),
            "agy (fast-tier)",
        )
        self.assertEqual(
            term.format_agent_cmd_label(["claude", "--model=sonnet-tier", "-p"]),
            "claude (sonnet-tier)",
        )

        env_tiered = {
            "BOT_AGENT_CMD": "agy --model single-fast -p {prompt}",
            "BOT_AGENT_CMD_COMPOSITE": "agy --model composite-pro -p {prompt}",
        }
        fake_proc = MagicMock(
            returncode=0,
            stdout=json.dumps({"status": "SUCCESS", "response": "<b>OK</b>", "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}),
            stderr="",
        )
        with patch.object(term.subprocess, "run", return_value=fake_proc) as mock_run:
            m_single: dict[str, object] = {}
            term.draft_with_backend("P", "C", env_tiered, meta_out=m_single, composite=False)
            self.assertEqual(m_single["backend"], "agy (single-fast)")
            self.assertIn("禁止调用工具", mock_run.call_args.args[0][-1])

            m_comp: dict[str, object] = {}
            term.draft_with_backend("P", "C", env_tiered, meta_out=m_comp, composite=True)
            self.assertEqual(m_comp["backend"], "agy (composite-pro)")
            self.assertIn("自主编排子代理", mock_run.call_args.args[0][-1])

            m_fallback: dict[str, object] = {}
            term.draft_with_backend("P", "C", {"BOT_AGENT_CMD": env_tiered["BOT_AGENT_CMD"]}, meta_out=m_fallback, composite=True)
            self.assertEqual(m_fallback["backend"], "agy (single-fast)")

        rest_env = {"BOT_LLM_API_KEY": "sk-test", "BOT_LLM_MODEL": "model-lite", "BOT_LLM_MODEL_COMPOSITE": "model-pro"}
        oa_resp = MagicMock()
        oa_resp.json.return_value = {"choices": [{"message": {"content": "<b>REST</b>"}}]}
        with patch.object(term.requests, "post", return_value=oa_resp) as mock_post:
            term.draft_with_backend("P", "C", rest_env, composite=False)
            self.assertEqual(mock_post.call_args.kwargs["json"]["model"], "model-lite")
            term.draft_with_backend("P", "C", rest_env, composite=True)
            self.assertEqual(mock_post.call_args.kwargs["json"]["model"], "model-pro")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shared").mkdir()
            (root / ".env").write_text(
                'BOT_AGENT_CMD="agy --model single-fast -p {prompt}"\n'
                'BOT_AGENT_CMD_COMPOSITE="agy --model composite-pro -p {prompt}"\n',
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch.dict(os.environ, {"BOT_PLIST_PREFIX": ""}, clear=True), redirect_stdout(buf):
                rc_ok = term.run_doctor(root, online=False, color=False)
            self.assertEqual(rc_ok, 0)
            out_doc = buf.getvalue()
            self.assertIn("BOT_AGENT_CMD -> agy (single-fast)", out_doc)
            self.assertIn("BOT_AGENT_CMD_COMPOSITE -> agy (composite-pro)", out_doc)
            self.assertIn("dbot ai-daily", out_doc)

            (root / ".env").write_text(
                'BOT_AGENT_CMD="agy -p {prompt}"\nBOT_AGENT_CMD_COMPOSITE="unclosed\n',
                encoding="utf-8",
            )
            buf_bad = io.StringIO()
            with patch.dict(os.environ, {"BOT_PLIST_PREFIX": ""}, clear=True), redirect_stdout(buf_bad):
                rc_bad = term.run_doctor(root, online=False, color=False)
            self.assertEqual(rc_bad, 1)
            self.assertIn("BOT_AGENT_CMD_COMPOSITE 语法无效", buf_bad.getvalue())

            for bdir, pfile in (
                ("AI Daily News Bot", "prompt.md"),
                ("ai-builder-bot", "prompt.md"),
                ("github-hn-bot", "prompt.md"),
            ):
                (root / bdir / "logs").mkdir(parents=True)
                (root / bdir / pfile).write_text("P", encoding="utf-8")

            def fake_fetch_all(bkey, extra=None, *, force_run=False, repo_root=root):
                bdir = root / run_cli.BOTS[bkey]["dir"]
                (bdir / "logs" / "last_context.txt").write_text("=== CONTEXT_BEGIN ===\ndata\n=== CONTEXT_END ===\n", encoding="utf-8")
                return 0, "=== FETCH_OK ===\n", ""

            with patch.object(run_cli, "_env_for_bot", return_value=env_tiered), \
                 patch.object(run_cli, "_run_fetch_captured", side_effect=fake_fetch_all), \
                 patch.object(term.subprocess, "run", return_value=fake_proc) as mock_comp_run:
                buf_ai_daily = io.StringIO()
                with redirect_stdout(buf_ai_daily):
                    rc_ad = run_cli.run_terminal_view("ai-daily", ["--fresh", "--plain"], repo_root=root)
                self.assertEqual(rc_ad, 0)
                self.assertEqual(mock_comp_run.call_count, 3)
                for call in mock_comp_run.call_args_list:
                    self.assertIn("composite-pro", call.args[0])


class TestAuditCliAndSafetyFixes(unittest.TestCase):
    def test_split_agent_cmd_preserves_windows_backslashes(self):
        with patch.object(term.os, "name", "nt"):
            argv = term.split_agent_cmd(r'"C:\Tools\agy.exe" --model gemini -p {prompt}')
        self.assertEqual(argv, [r"C:\Tools\agy.exe", "--model", "gemini", "-p", "{prompt}"])

    def test_draft_with_backend_handles_missing_binary_and_timeout_without_leaking_prompt(self):
        env = {"BOT_AGENT_CMD": "agy --model gemini -p {prompt}", "BOT_AGENT_TIMEOUT_SEC": "5"}
        secret_prompt = "SECRET_PROMPT_MARKER"
        with patch.object(term.subprocess, "run", side_effect=FileNotFoundError("not found")):
            with self.assertRaises(RuntimeError) as ctx1:
                term.draft_with_backend(secret_prompt, "ctx", env)
        self.assertIn("找不到 BOT_AGENT_CMD 可执行文件", str(ctx1.exception))
        self.assertNotIn(secret_prompt, str(ctx1.exception))

        timeout_exc = term.subprocess.TimeoutExpired(cmd=["agy", secret_prompt], timeout=5)
        with patch.object(term.subprocess, "run", side_effect=timeout_exc):
            with self.assertRaises(RuntimeError) as ctx2:
                term.draft_with_backend(secret_prompt, "ctx", env, timeout=5)
        self.assertIn("BOT_AGENT_CMD 执行超时 (5s)", str(ctx2.exception))
        self.assertNotIn(secret_prompt, str(ctx2.exception))

    def test_filter_report_sections_gh_weekly_persistent_section(self):
        weekly = (
            "<b>🐙 GitHub Weekly · 2026-12-07</b>\n\n"
            "<b>🚀 一、GitHub 今日新星榜</b>\n新项目 A\n\n"
            "<b>🔥 持续霸榜（本周反复上榜常客）</b>\n常客项目 B\n\n"
            "<b>📰 二、Hacker News 热榜 Top 8</b>\nHN 条目 C"
        )
        default_out = term.filter_report_sections(weekly, "gh")
        self.assertIn("新项目 A", default_out)
        self.assertNotIn("持续霸榜", default_out)
        self.assertNotIn("HN 条目 C", default_out)

        fam_out = term.filter_report_sections(weekly, "gh", include_familiar=True)
        self.assertIn("持续霸榜", fam_out)
        self.assertIn("常客项目 B", fam_out)
        self.assertNotIn("HN 条目 C", fam_out)

        full_out = term.filter_report_sections(weekly, "gh", full=True)
        self.assertIn("持续霸榜", full_out)
        self.assertIn("常客项目 B", full_out)
        self.assertNotIn("HN 条目 C", full_out)

    def test_fresh_mode_never_drafts_from_stale_context_on_empty_or_feed_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bot_dir = root / "AI Daily News Bot"
            (bot_dir / "logs").mkdir(parents=True)
            (bot_dir / "prompt.md").write_text("PROMPT", encoding="utf-8")
            (bot_dir / "logs" / "last_context.txt").write_text("STALE_CONTEXT", encoding="utf-8")
            env = {"BOT_AGENT_CMD": "agy -p {prompt}"}

            for marker, expected_rc in (("=== NO_DATA ===", 0), ("=== FEED_ERROR ===", 1)):
                with self.subTest(marker=marker):
                    err_buf = io.StringIO()
                    with patch.object(run_cli, "_env_for_bot", return_value=env), \
                         patch.object(run_cli, "_run_fetch_captured", return_value=(0, f"{marker}\n", "")), \
                         patch.object(run_cli, "draft_with_backend") as mock_draft, \
                         redirect_stderr(err_buf):
                        rc = run_cli.run_terminal_view("ai", ["--fresh", "--plain"], repo_root=root)
                    self.assertEqual(rc, expected_rc)
                    mock_draft.assert_not_called()

    def test_us_news_raw_uses_live_news_on_holiday_without_llm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bot_dir = root / "us stock bot"
            (bot_dir / "logs").mkdir(parents=True)
            ctx_path = bot_dir / "logs" / "last_context.txt"
            ctx_path.write_text("OLD_CLOSE_CONTEXT", encoding="utf-8")
            old_ts = time.time() - 86400 * 2
            os.utime(ctx_path, (old_ts, old_ts))

            calls = []

            def fake_mode(bot_key, mode, extra=None, *, force_run=False, repo_root=root):
                calls.append((bot_key, mode))
                if mode == "fetch":
                    return 0, "=== SKIP_NO_NEW_SESSION === 2026-12-11\n", ""
                if mode == "news-raw":
                    return (
                        0,
                        "=== NEWS_RAW_OK ===\n[原始英文标题] Weekend Fed Remarks\n[发布日期] 2026-12-12\n"
                        "[链接] https://cnbc.com/live1\n[媒体] www.cnbc.com/100003114\n[正文/摘要（正文）] Live weekend update.\n----\n",
                        "",
                    )
                raise AssertionError(f"Unexpected mode: {mode}")

            out_buf = io.StringIO()
            with patch.object(run_cli, "_run_bot_mode_captured", side_effect=fake_mode), \
                 patch.object(run_cli, "draft_with_backend") as mock_draft, \
                 redirect_stdout(out_buf):
                rc = run_cli.run_terminal_view("us-news", ["--raw", "--plain"], repo_root=root)
            self.assertEqual(rc, 0)
            self.assertEqual(calls, [("us-stock", "fetch"), ("us-stock", "news-raw")])
            mock_draft.assert_not_called()
            self.assertIn("休市日实时新闻", out_buf.getvalue())
            self.assertIn("Weekend Fed Remarks", out_buf.getvalue())
            self.assertEqual(ctx_path.read_text(encoding="utf-8"), "OLD_CLOSE_CONTEXT")
