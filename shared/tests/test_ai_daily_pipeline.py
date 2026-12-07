import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "shared"))
sys.path.insert(0, str(REPO_ROOT / "AI Daily News Bot"))
sys.path.insert(0, str(REPO_ROOT / "ai-builder-bot"))


def _load_mod(name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(name, str(file_path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


import bot_utils as bu
import daily_report as dr
import builder_report as br


class TestBotUtilsCoreUpgrades(unittest.TestCase):
    def test_failed_atomic_replace_keeps_previous_json_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            bu.atomic_json_write(path, {"value": 1})
            with patch.object(os, "replace", side_effect=OSError("write failed")):
                with self.assertRaises(OSError):
                    bu.atomic_json_write(path, {"value": 2})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"value": 1})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_ledger_republishing_replaces_one_bots_links_only(self):
        today = datetime.now().strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            for bot, url in [("news", "https://example.org/old"), ("builder", "https://example.org/keep"),
                             ("news", "https://twitter.com/Test/status/123?tracking=1")]:
                bu.record_daily_ledger(bot, "", [url], date_str=today, ledger_path=path)
            day = bu.load_daily_ledger(date_str=today, ledger_path=path)
            self.assertEqual(day["urls"], {"https://example.org/keep", "https://x.com/test/status/123"})
            self.assertEqual(day["x_status_ids"], {"123"})
            self.assertEqual({entry["bot"] for entry in day["entries"]}, {"news", "builder"})

    def test_redact_secrets_masks_feishu_webhook_token(self):
        raw = "ConnectionError: Max retries exceeded with url: /open-apis/bot/v2/hook/00000000-fake-test-token-1234 (Caused by...)"
        redacted = bu.redact_secrets(raw)
        self.assertIn("/open-apis/bot/v2/hook/***", redacted)
        self.assertNotIn("fake-test-token", redacted)

    def test_url_key_normalization_across_x_hn_reddit_http(self):
        self.assertEqual(
            bu.url_key("https://twitter.com/RealAstropulse/status/2126119408997466389?s=20"),
            bu.url_key("http://www.x.com/realastropulse/status/2126119408997466389/"),
        )
        self.assertEqual(
            bu.url_key("https://news.ycombinator.com/item?id=50663089&p=2"),
            "https://news.ycombinator.com/item?id=50663089",
        )
        self.assertNotEqual(
            bu.url_key("https://news.ycombinator.com/item?id=111"),
            bu.url_key("https://news.ycombinator.com/item?id=222"),
        )
        self.assertEqual(
            bu.url_key("https://old.reddit.com/r/LocalLLaMA/comments/abc123/long_slug/?rdt=1"),
            bu.url_key("https://www.reddit.com/r/localllama/comments/abc123/"),
        )
        self.assertEqual(
            bu.url_key("http://huggingface.co/llamaindex/OCRia-1/"),
            bu.url_key("https://huggingface.co/llamaindex/OCRia-1?utm_source=x"),
        )

    def test_decode_http_bytes_prevents_utf8_mojibake(self):
        utf8_html = "<p>There’s a 《声生不息》 UTF-8 test.</p>".encode("utf-8")
        decoded = bu._decode_http_bytes(utf8_html, content_type="text/html", resp_encoding="ISO-8859-1")
        self.assertIn("There’s", decoded)
        self.assertIn("《声生不息》", decoded)

    def test_html_to_lark_md_preserves_bold_on_unnumbered_link_and_sections(self):
        lines = bu.html_to_lark_md(
            '<b><a href="https://example.com">Headline</a></b>\n\n<b>🗣️ Reddit 实测与吐槽</b>\n内容'
        )
        self.assertEqual(lines[0], "**[Headline](https://example.com)**")
        self.assertIn("**🗣️ Reddit 实测与吐槽**", lines)

    def test_extract_report_headlines_keeps_long_titles_and_numbered(self):
        long_title = "OpenAI 披露内部 Astra 代理越权访问研究基础设施，已移除共享软件库 Artifactory 并改用离线快照评测机制（超长标题测试）"
        draft = (
            "<b>📋 AI 产业日报 · 2026-11-28</b>\n\n"
            f'<a href="https://openai.com/x"><b>{long_title}</b></a>\n\n'
            "<b>1. 16 台 GB10 跑满血 Kimi-K3.1-Pro 实测</b>\n"
        )
        heads = bu.extract_report_headlines(draft)
        self.assertTrue(any("Astra" in h for h in heads))
        self.assertTrue(any("Kimi-K3.1-Pro" in h for h in heads))

    def test_validate_draft_freshness_rejects_stale_draft_and_wrong_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            draft = tdir / "report_draft.txt"
            meta = tdir / "fetch_meta.json"
            today = datetime.now().strftime("%Y-%m-%d")
            draft.write_text(f'<b>📋 AI 产业日报 · {today}</b>\n<a href="https://a.com">x</a>', encoding="utf-8")
            meta.write_text(json.dumps({"fetch_date": today}), encoding="utf-8")
            # Make draft older than fetch_meta by 10 seconds
            old_t = time.time() - 20
            new_t = time.time()
            os.utime(draft, (old_t, old_t))
            os.utime(meta, (new_t, new_t))
            with patch.dict(os.environ, {"FORCE_RUN": ""}):
                ok, reason = bu.validate_draft_freshness_and_identity(
                    draft, draft.read_text(encoding="utf-8"),
                    fetch_meta_path=meta, webhook="https://open.feishu.cn/open-apis/bot/v2/hook/test",
                    expected_title_markers=("AI 产业日报",),
                )
                self.assertFalse(ok)
                self.assertIn("旧稿", reason)

                # Touch draft newer than meta, but wrong title
                os.utime(draft, (new_t + 5, new_t + 5))
                ok2, reason2 = bu.validate_draft_freshness_and_identity(
                    draft, f'<b>🛠 AI Builder · {today}</b>\n<a href="https://a.com">x</a>',
                    fetch_meta_path=meta, webhook="https://open.feishu.cn/open-apis/bot/v2/hook/test",
                    expected_title_markers=("AI 产业日报",),
                )
                self.assertFalse(ok2)
                self.assertIn("身份标识", reason2)

    def test_recent_self_headlines_and_atomic_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger_p = Path(tmp) / "ledger.json"
            yest = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            today = datetime.now().strftime("%Y-%m-%d")
            bu.record_daily_ledger(
                "🤖 AI 产业日报",
                f'<b>📋 AI 产业日报 · {yest}</b>\n<a href="https://a.com"><b>SpaceX 获批百万卫星</b></a>',
                date_str=yest,
                ledger_path=ledger_p,
            )
            bu.record_daily_ledger(
                "🐙 GitHub & HN",
                f'<b>🐙 GitHub · {today}</b>\n<b>1.</b> <a href="https://github.com/a/b"><b>a/b</b></a>',
                date_str=today,
                ledger_path=ledger_p,
            )
            recent = bu.format_recent_self_headlines("🤖 AI 产业日报", days=3, date_str=today, ledger_path=ledger_p)
            self.assertIn("SpaceX 获批百万卫星", recent)
            # exclude_bots prevents GitHub & HN from polluting Builder
            led = bu.load_daily_ledger(date_str=today, exclude_bots=("🛠️ AI Builder", "🐙 GitHub & HN"), ledger_path=ledger_p)
            self.assertEqual(led["entries"], [])

    def test_ledger_functions_honor_patched_daily_ledger_file_and_historical_date_cutoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_ledger = Path(tmp) / "patched_ledger.json"
            with patch.object(bu, "DAILY_LEDGER_FILE", tmp_ledger):
                bu.record_daily_ledger(
                    "🤖 AI 产业日报",
                    '<b>📋 AI 产业日报 · 2025-05-01</b>\n<a href="https://example.com/p1"><b>历史隔离测试标题</b></a>',
                    date_str="2025-05-01",
                )
                self.assertTrue(tmp_ledger.exists())
                saved = json.loads(tmp_ledger.read_text(encoding="utf-8"))
                self.assertIn("2025-05-01", saved)

                recent = bu.load_recent_bot_headlines("🤖 AI 产业日报", days=3, date_str="2025-05-03")
                self.assertEqual([d for d, _ in recent], ["2025-05-01"])
                self.assertTrue(any("历史隔离测试标题" in h for h in recent[0][1]))

                ctx = bu.format_recent_self_headlines("🤖 AI 产业日报", days=3, date_str="2025-05-03")
                self.assertIn("历史隔离测试标题", ctx)
                self.assertIn("禁用「后续：」前缀", ctx)
                self.assertNotIn("则以「后续：」切入", ctx)

    def test_emit_fetch_output_prints_markers_only_when_saved_and_keeps_full_on_disk(self):
        big_body = "BODY_PAYLOAD_MARKER_" + ("X" * 60000)
        lines = [
            "=== FETCH_OK ===",
            "今天日期：2026-12-02",
            "=== SOURCE_ALERT ===",
            "example.com 已连续 3 天零产",
            "=== SOURCE_ALERT_END ===",
            "=== CONTEXT_BEGIN ===",
            big_body,
            "=== CONTEXT_END ===",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            save_path = Path(tmp) / "last_context.txt"
            buf = io.StringIO()
            with patch.dict(os.environ, {"BOT_PRINT_FULL_CONTEXT": ""}), contextlib.redirect_stdout(buf):
                ret = bu.emit_fetch_output(lines, save_to=save_path)
            stdout_text = buf.getvalue()
            self.assertIn("=== FETCH_OK ===", stdout_text)
            self.assertIn("=== SOURCE_ALERT ===", stdout_text)
            self.assertIn("example.com 已连续 3 天零产", stdout_text)
            self.assertIn(f"=== CONTEXT_SAVED === {save_path}", stdout_text)
            self.assertNotIn("BODY_PAYLOAD_MARKER_", stdout_text)
            self.assertNotIn("=== CONTEXT_BEGIN ===", stdout_text)
            self.assertIn("BODY_PAYLOAD_MARKER_", ret)
            disk_text = save_path.read_text(encoding="utf-8")
            self.assertIn(big_body, disk_text)

            # Post-CONTEXT_END SOURCE_ALERT should also be preserved in summary stdout
            trailing_alert_lines = [
                "=== FETCH_OK ===",
                "=== CONTEXT_BEGIN ===",
                big_body,
                "=== CONTEXT_END ===",
                "=== SOURCE_ALERT ===",
                "trailing-source.com 连续 3 天零产",
                "=== SOURCE_ALERT_END ===",
            ]
            buf_trail = io.StringIO()
            with patch.dict(os.environ, {"BOT_PRINT_FULL_CONTEXT": ""}), contextlib.redirect_stdout(buf_trail):
                bu.emit_fetch_output(trailing_alert_lines, save_to=save_path)
            self.assertIn("trailing-source.com 连续 3 天零产", buf_trail.getvalue())
            self.assertNotIn("BODY_PAYLOAD_MARKER_", buf_trail.getvalue())

            # BOT_PRINT_FULL_CONTEXT=1 prints full body
            buf_full = io.StringIO()
            with patch.dict(os.environ, {"BOT_PRINT_FULL_CONTEXT": "1"}), contextlib.redirect_stdout(buf_full):
                bu.emit_fetch_output(lines, save_to=save_path)
            self.assertIn(big_body, buf_full.getvalue())

            # Marker-only lines print verbatim
            buf_skip = io.StringIO()
            with patch.dict(os.environ, {"BOT_PRINT_FULL_CONTEXT": ""}), contextlib.redirect_stdout(buf_skip):
                bu.emit_fetch_output(["=== SKIP_ALREADY_RAN ==="], save_to=save_path)
            self.assertEqual(buf_skip.getvalue().strip(), "=== SKIP_ALREADY_RAN ===")


class TestAIDailyAndCrossPlatformUpgrades(unittest.TestCase):
    def test_strip_tldr_read_time_and_clean_link(self):
        self.assertEqual(
            dr._strip_tldr_read_time("Using peers' work to gain access (13 minute read)"),
            "Using peers' work to gain access",
        )
        self.assertEqual(
            dr._strip_tldr_read_time("Matrix mult exponent (6 hour read)"),
            "Matrix mult exponent",
        )
        self.assertEqual(
            dr._clean_tldr_link("https://news.ycombinator.com/item?id=12345&amp;utm_source=tldr"),
            "https://news.ycombinator.com/item?id=12345",
        )

    def test_feishu_secret_hmac_signing_attached_when_configured(self):
        p_unsigned = bu._card_payload("hello")
        self.assertNotIn("sign", p_unsigned)
        p_signed = bu._card_payload("hello", secret="my-secret", timestamp="1700000000")
        self.assertEqual(p_signed["timestamp"], "1700000000")
        self.assertTrue(len(p_signed["sign"]) > 20)
        # Verify send_feishu forwards FEISHU_SECRET from env
        captured = []
        with patch.object(bu, "_feishu_send_card", lambda hook, md, secret="": captured.append((hook, secret))), \
             patch.dict(os.environ, {"FEISHU_SECRET": "env-secret-123"}):
            n = bu.send_feishu("<b>测试</b>", webhook="https://open.feishu.cn/open-apis/bot/v2/hook/test")
        self.assertEqual(n, 1)
        self.assertEqual(captured[0][1], "env-secret-123")

    def test_atomic_json_update_works_without_fcntl_windows_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            with patch.object(bu, "fcntl", None):
                out = bu.atomic_json_update(target, lambda d: {**d, "ok": True}, indent=2)
            self.assertEqual(out, {"ok": True})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})

    def test_load_daily_ledger_multiday_catches_recent_cross_bot_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger_p = Path(tmp) / "ledger.json"
            bu.record_daily_ledger(
                "🤖 AI 产业日报",
                '<b>📋 AI 产业日报 · 2026-11-25</b>\n<a href="https://research.google/blog/dca/"><b>Google DCA</b></a>',
                date_str="2026-11-25",
                ledger_path=ledger_p,
            )
            # Single-day lookup on 11-28 misses 11-25
            one_day = bu.load_daily_ledger(date_str="2026-11-28", days=1, exclude_bot="🐙 GitHub & HN", ledger_path=ledger_p)
            self.assertEqual(one_day["urls"], set())
            # 4-day lookup catches 11-25 URL cleanly!
            four_day = bu.load_daily_ledger(date_str="2026-11-28", days=4, exclude_bot="🐙 GitHub & HN", ledger_path=ledger_p)
            self.assertIn("https://research.google/blog/dca", four_day["urls"])


class TestAIBuilderHNStyleUpgrades(unittest.TestCase):
    def test_discussion_heat_prioritizes_high_like_high_reply_and_penalizes_icymi(self):
        rauchg = {"likes": 3509, "replies": 186, "retweets": 258, "quotes": 40, "has_article": False, "is_repeat_ext": False, "is_icymi": False}
        icymi_cold = {"likes": 119, "replies": 4, "retweets": 12, "quotes": 1, "has_article": False, "is_repeat_ext": True, "is_icymi": True}
        active_debate = {"likes": 300, "replies": 80, "retweets": 20, "quotes": 15, "has_article": False, "is_repeat_ext": False, "is_icymi": False}
        self.assertGreater(br._calc_discussion_heat(rauchg), br._calc_discussion_heat(active_debate))
        self.assertGreater(br._calc_discussion_heat(active_debate), br._calc_discussion_heat(icymi_cold) * 10)

    def test_fetch_tweet_top_replies_filters_root_ads_and_caps_author_self_replies(self):
        fake_payload = {
            "tweets": [
                {"id": "100", "isReply": False, "conversationId": "100", "author": {"userName": "trq212", "name": "Thariq"}, "text": "root tweet", "likeCount": 5000, "replyCount": 270},
                {"id": "999", "isReply": False, "conversationId": "999", "author": {"userName": "Supermicro", "name": "Supermicro"}, "text": "Introducing Supermicro's promoted ad with 11k likes!", "likeCount": 11071, "replyCount": 908},
                {"id": "101", "isReply": True, "conversationId": "100", "inReplyToId": "100", "author": {"userName": "spam", "name": "Spam"}, "text": "@trq212 wow!", "likeCount": 500, "replyCount": 0},
                {"id": "102", "isReply": True, "conversationId": "100", "inReplyToId": "100", "author": {"userName": "trq212", "name": "Thariq"}, "text": "Author self reply #1 comparing Claude vs Codex on creativity and alignment.", "likeCount": 512, "replyCount": 63},
                {"id": "103", "isReply": True, "conversationId": "100", "inReplyToId": "100", "author": {"userName": "trq212", "name": "Thariq"}, "text": "Author self reply #2 this is also a call for better multidimensional evals.", "likeCount": 273, "replyCount": 17},
                {"id": "104", "isReply": True, "conversationId": "100", "inReplyToId": "100", "author": {"userName": "trq212", "name": "Thariq"}, "text": "Author self reply #3 pokemon joke garchomp plus tyranitar abuser.", "likeCount": 35, "replyCount": 3},
                {"id": "105", "isReply": True, "conversationId": "100", "inReplyToId": "100", "author": {"userName": "ext_builder1", "name": "Builder One"}, "text": "@trq212 Real external critique on RPG stat sheets needing task-calibrated weights.", "likeCount": 20, "replyCount": 2},
                {"id": "106", "isReply": True, "conversationId": "100", "inReplyToId": "100", "author": {"userName": "ext_builder2", "name": "Builder Two"}, "text": "@trq212 Another external perspective about latency vs accuracy tradeoffs in agents.", "likeCount": 15, "replyCount": 1},
            ]
        }
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = fake_payload
        with patch.object(br, "_twitterapi_get", return_value=mock_resp):
            reps = br._fetch_tweet_top_replies("100", "trq212", "fake-key", max_replies=3)
        self.assertEqual(len(reps), 3)
        self.assertEqual(sum(1 for r in reps if r["is_author"]), 1)
        self.assertEqual(sum(1 for r in reps if not r["is_author"]), 2)
        self.assertFalse(any(r["handle"] == "Supermicro" for r in reps))

    def test_notion_preserves_all_hn_style_builder_linked_headings(self):
        import notion_archive as na
        draft = (
            "<b>🔥 X 热点 & AI Builder · 2026-11-28</b>\n\n"
            "这批讨论来自 2026-11-27 12:42 ~ 11-28 07:41 UTC（北京时间 11月27日 20:42），聚焦沙盒与蒸馏。\n\n"
            '<b>1.</b> <a href="https://x.com/ClementDelangue/status/2126322165364719677"><b>Hugging Face CEO 力挺蒸馏：防能力与权力极端集中</b></a>\n'
            "👤 Clem（@ClementDelangue）｜🔥 5775 赞 · 💬 228 评\n"
            "· <b>这帖在聊啥</b>：内容一。\n\n"
            '<b>2.</b> <a href="https://x.com/OfficialLoganK/status/2126434025292144821"><b>不用装新 App：短信交互把 Agent 上手压到分钟级</b></a>\n'
            "👤 Logan（@OfficialLoganK）｜🔥 2122 赞 · 💬 236 评\n"
            "· <b>这帖在聊啥</b>：内容二。\n\n"
            "<b>⚡ 短讯雷达</b>\n"
            '- <a href="https://x.com/swyx/status/2126352854394790172"><b>@swyx</b></a>：短讯。\n'
        )
        blocks = na.convert_to_blocks(draft, source="🔥 X 热点 & AI Builder")
        h2s = ["".join(rt["text"]["content"] for rt in b["heading_2"]["rich_text"]) for b in blocks if b["type"] == "heading_2"]
        self.assertEqual(len(h2s), 3)
        self.assertTrue(h2s[0].startswith("1. Hugging Face"))
        self.assertTrue(h2s[1].startswith("2. 不用装新 App"))
        self.assertEqual(h2s[2], "⚡ 短讯雷达")
        self.assertEqual(na.build_clean_title("🔥 X 热点 & AI Builder", "2026-11-28"), "2026-11-28 X 热点 & AI Builder")
        summary = na.extract_summary(draft, source="🔥 X 热点 & AI Builder")
        self.assertNotIn("2026-11-27 12:42", summary)
        self.assertNotIn("聚焦沙盒与蒸馏", summary)
        self.assertNotIn("本期焦点：", summary)
        summary_lines = summary.splitlines()
        self.assertEqual(len(summary_lines), 2)
        self.assertTrue(summary_lines[0].startswith("① Hugging Face"))
        self.assertTrue(summary_lines[1].startswith("② 不用装新 App"))

    def test_format_context_caps_tweets_and_excerpts(self):
        rows = []
        for idx in range(45):
            rows.append({
                "id": str(1000 + idx),
                "handle": f"builder{idx}",
                "name": f"Builder {idx}",
                "bio": "AI engineer",
                "url": f"https://x.com/builder{idx}/status/{1000 + idx}",
                "text": f"Tweet body {idx}",
                "createdAt": "2026-12-02T01:00:00+00:00",
                "likes": 100 - idx,
                "replies": 10,
                "retweets": 5,
                "quotes": 1,
                "heat_score": 200 - idx,
                "isQuote": False,
                "has_article": idx == 0,
                "article_title": "Long Art" if idx == 0 else "",
                "article_full_text": ("A" * 5000) if idx == 0 else "",
                "ext_excerpts": [("https://example.com/blog", "B" * 3000)] if idx == 1 else [],
                "top_replies": [],
                "is_repeat_ext": False,
                "is_icymi": False,
            })
        stats = {
            "backend": "twitterapi.io",
            "list_id": 123,
            "builders": 45,
            "scanned": 60,
            "dropped_rt": 5,
            "dropped_reply": 5,
            "dropped_old": 5,
            "dropped_dup": 0,
            "dropped_low_signal": 0,
            "dropped_cluster": 0,
            "dropped_cap": 0,
            "enriched_replies": 0,
            "enriched_articles": 1,
            "enriched_blogs": 1,
            "fetched_at": datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc),
        }
        ctx = br._format_context(rows, stats)
        self.assertIn("--- 40. @builder39", ctx)
        self.assertNotIn("--- 41. @builder40", ctx)
        self.assertIn("其余 5 条低热度推文已省略", ctx)
        self.assertIn("A" * 3500, ctx)
        self.assertNotIn("A" * 3501, ctx)
        self.assertIn("B" * 1500, ctx)
        self.assertNotIn("B" * 1501, ctx)

    def test_quality_funnel_filters_low_signal_and_exempts_links_articles_cjk(self):
        raw = [
            {
                "id": "1", "handle": "alice", "url": "https://x.com/alice/status/1",
                "text": "Agree\n[引用 @bob (https://x.com/bob/status/9)]: Original insight",
                "isQuote": True, "has_article": False, "ext_urls": [], "likes": 19, "replies": 2, "heat_score": 43,
            },
            {
                "id": "2", "handle": "bob", "url": "https://x.com/bob/status/2",
                "text": "this is incredible\n[引用 @carol (https://x.com/carol/status/8)]: Something",
                "isQuote": True, "has_article": False, "ext_urls": [], "likes": 0, "replies": 0, "heat_score": 0,
            },
            {
                "id": "3", "handle": "carol", "url": "https://x.com/carol/status/3",
                "text": "Great Bay Area sunset!",
                "isQuote": False, "has_article": False, "ext_urls": [], "likes": 18, "replies": 1, "heat_score": 36,
            },
            {
                "id": "4", "handle": "dave", "url": "https://x.com/dave/status/4",
                "text": "Read https://dave.dev/notes/agent-harness",
                "isQuote": False, "has_article": False, "ext_urls": ["https://dave.dev/notes/agent-harness"], "likes": 5, "replies": 1, "heat_score": 17,
            },
            {
                "id": "5", "handle": "eve", "url": "https://x.com/eve/status/5",
                "text": "Article",
                "isQuote": False, "has_article": True, "ext_urls": [], "likes": 8, "replies": 0, "heat_score": 188,
            },
            {
                "id": "6", "handle": "frank", "url": "https://x.com/frank/status/6",
                "text": "Agents are shipping!",
                "isQuote": False, "has_article": False, "ext_urls": [], "likes": 2000, "replies": 120, "heat_score": 3440,
            },
            {
                "id": "7", "handle": "grace", "url": "https://x.com/grace/status/7",
                "text": "实测新版推理缓存命中率提升明显但并发长尾延迟仍然偏高",
                "isQuote": False, "has_article": False, "ext_urls": [], "likes": 45, "replies": 6, "heat_score": 117,
            },
        ]
        kept, drops = br._apply_quality_funnel(raw, per_builder_cap=2)
        kept_ids = {r["id"] for r in kept}
        self.assertEqual(kept_ids, {"4", "5", "6", "7"})
        self.assertEqual(drops, {"dropped_low_signal": 3, "dropped_cluster": 0, "dropped_cap": 0})

    def test_quality_funnel_collapses_same_author_self_quotes_and_cross_author_spam(self):
        raw = [
            # a16z episode 1 main + 2 promo tweets with same specific ext_url -> collapse to highest heat
            {
                "id": "10", "handle": "podhost", "url": "https://x.com/podhost/status/10",
                "text": "Full podcast episode with founder discussing reasoning scaling laws",
                "isQuote": False, "has_article": False, "ext_urls": ["https://example.com/podcasts/ep42"],
                "qt_url": "", "likes": 500, "replies": 40, "heat_score": 980,
            },
            {
                "id": "11", "handle": "podhost", "url": "https://x.com/podhost/status/11",
                "text": "Clip 1 quoting our main announcement thread with timestamps\n[引用 @podhost (https://x.com/podhost/status/10)]: ...",
                "isQuote": True, "has_article": False, "ext_urls": ["https://example.com/podcasts/ep42"],
                "qt_url": "https://x.com/podhost/status/10", "likes": 200, "replies": 20, "heat_score": 440,
            },
            {
                "id": "12", "handle": "podhost", "url": "https://x.com/podhost/status/12",
                "text": "Clip 2 another snippet from the same episode talking about chips",
                "isQuote": False, "has_article": False, "ext_urls": ["https://example.com/podcasts/ep42"],
                "qt_url": "", "likes": 120, "replies": 10, "heat_score": 240,
            },
            # Exempt X Article even if referencing an earlier URL
            {
                "id": "13", "handle": "podhost", "url": "https://x.com/podhost/status/13",
                "text": "Deep written companion essay for the episode",
                "isQuote": False, "has_article": True, "ext_urls": ["https://example.com/podcasts/ep42"],
                "qt_url": "", "likes": 100, "replies": 8, "heat_score": 376,
            },
            # Third independent post from podhost -> dropped by per_builder_cap=2
            {
                "id": "14", "handle": "podhost", "url": "https://x.com/podhost/status/14",
                "text": "Separate benchmark breakdown on open weights latency and cost curves",
                "isQuote": False, "has_article": False, "ext_urls": ["https://example.com/notes/open-weights"],
                "qt_url": "", "likes": 80, "replies": 5, "heat_score": 140,
            },
            # Bare homepage links must NOT falsely collapse
            {
                "id": "20", "handle": "shipper", "url": "https://x.com/shipper/status/20",
                "text": "Released edge caching upgrade today on the main platform homepage",
                "isQuote": False, "has_article": False, "ext_urls": ["https://vercel.com"],
                "qt_url": "", "likes": 400, "replies": 20, "heat_score": 640,
            },
            {
                "id": "21", "handle": "shipper", "url": "https://x.com/shipper/status/21",
                "text": "Launching runtime sandbox verifier with 20k integration tests",
                "isQuote": False, "has_article": False, "ext_urls": ["https://vercel.com/"],
                "qt_url": "", "likes": 300, "replies": 15, "heat_score": 480,
            },
            # 3 distinct authors quoting the exact same qt_url -> cross_author_target_cap=2 drops lowest heat
            {
                "id": "30", "handle": "builderA", "url": "https://x.com/builderA/status/30",
                "text": "Detailed architecture breakdown of the new kernel release\n[引用 @target (https://x.com/target/status/999)]: ...",
                "isQuote": True, "has_article": False, "ext_urls": [], "qt_url": "https://x.com/target/status/999",
                "likes": 600, "replies": 30, "heat_score": 960,
            },
            {
                "id": "31", "handle": "builderB", "url": "https://x.com/builderB/status/31",
                "text": "Measured actual throughput gains on our internal training cluster\n[引用 @target (https://x.com/target/status/999)]: ...",
                "isQuote": True, "has_article": False, "ext_urls": [], "qt_url": "https://x.com/target/status/999",
                "likes": 450, "replies": 25, "heat_score": 750,
            },
            {
                "id": "32", "handle": "builderC", "url": "https://x.com/builderC/status/32",
                "text": "Sharing additional benchmarks on memory usage for this release\n[引用 @target (https://x.com/target/status/999)]: ...",
                "isQuote": True, "has_article": False, "ext_urls": [], "qt_url": "https://x.com/target/status/999",
                "likes": 150, "replies": 10, "heat_score": 270,
            },
        ]
        kept, drops = br._apply_quality_funnel(raw, per_builder_cap=2, cross_author_target_cap=2)
        kept_ids = {r["id"] for r in kept}
        self.assertEqual(kept_ids, {"10", "13", "20", "21", "30", "31"})
        self.assertEqual(drops, {"dropped_low_signal": 0, "dropped_cluster": 3, "dropped_cap": 1})

    def test_select_diverse_context_rows_guarantees_one_per_builder_before_second_slot(self):
        rows = [
            {"id": "a1", "handle": "alice", "heat_score": 5000, "likes": 3000, "is_icymi": False, "is_repeat_ext": False},
            {"id": "a2", "handle": "alice", "heat_score": 4000, "likes": 2500, "is_icymi": False, "is_repeat_ext": False},
            {"id": "b1", "handle": "bob", "heat_score": 3000, "likes": 1500, "is_icymi": False, "is_repeat_ext": False},
            {"id": "b2", "handle": "bob", "heat_score": 2500, "likes": 1200, "is_icymi": False, "is_repeat_ext": False},
            {"id": "c_icymi", "handle": "carol", "heat_score": 2000, "likes": 900, "is_icymi": True, "is_repeat_ext": False},
            {"id": "c_fresh", "handle": "carol", "heat_score": 600, "likes": 200, "is_icymi": False, "is_repeat_ext": False},
        ]
        picked = br._select_diverse_context_rows(rows, limit=3)
        self.assertEqual([r["id"] for r in picked], ["a1", "b1", "c_fresh"])
        self.assertGreaterEqual(picked[0]["heat_score"], picked[1]["heat_score"])
        self.assertGreaterEqual(picked[1]["heat_score"], picked[2]["heat_score"])

    def test_pick_diverse_reply_candidates_prefers_distinct_authors_before_second_slot(self):
        rows = [
            {"id": "a1", "handle": "alice", "replies": 90, "is_icymi": False, "is_repeat_ext": False},
            {"id": "a2", "handle": "alice", "replies": 80, "is_icymi": False, "is_repeat_ext": False},
            {"id": "b1", "handle": "bob", "replies": 40, "is_icymi": False, "is_repeat_ext": False},
            {"id": "c_low", "handle": "carol", "replies": 2, "is_icymi": False, "is_repeat_ext": False},
            {"id": "d1", "handle": "dave", "replies": 20, "is_icymi": False, "is_repeat_ext": False},
        ]
        picked_3 = br._pick_diverse_reply_candidates(rows, limit=3, min_replies=5)
        self.assertEqual([r["id"] for r in picked_3], ["a1", "b1", "d1"])
        picked_4 = br._pick_diverse_reply_candidates(rows, limit=4, min_replies=5)
        self.assertEqual([r["id"] for r in picked_4], ["a1", "b1", "d1", "a2"])


class TestSecurityDeliveryAndProxyHardening(unittest.TestCase):
    def test_feishu_secret_isolation_and_explicit_secret(self):
        captured = []

        def fake_send_card(webhook, md_content, secret="", timeout=15):
            captured.append((webhook, secret))

        with patch.dict(
            os.environ,
            {
                "FEISHU_WEBHOOK": "https://open.feishu.cn/open-apis/bot/v2/hook/group-a",
                "FEISHU_SECRET": "secret-group-a",
            },
            clear=False,
        ), patch.object(bu, "_feishu_send_card", side_effect=fake_send_card):
            # Default webhook inherits FEISHU_SECRET
            bu.send_feishu("<b>hello</b>")
            # Different webhook (e.g. A-share Group B) must NOT inherit Group A's FEISHU_SECRET
            bu.send_feishu("<b>hello</b>", webhook="https://open.feishu.cn/open-apis/bot/v2/hook/group-b")
            # Explicit secret is honored for custom webhook
            bu.send_feishu(
                "<b>hello</b>",
                webhook="https://open.feishu.cn/open-apis/bot/v2/hook/group-b",
                secret="secret-group-b",
            )

        self.assertEqual(
            captured,
            [
                ("https://open.feishu.cn/open-apis/bot/v2/hook/group-a", "secret-group-a"),
                ("https://open.feishu.cn/open-apis/bot/v2/hook/group-b", ""),
                ("https://open.feishu.cn/open-apis/bot/v2/hook/group-b", "secret-group-b"),
            ],
        )

    def test_feishu_rate_limit_code_raises_retryable_exception(self):
        resp_429 = MagicMock(ok=True, status_code=200, text='{"code": 11232}')
        resp_429.json.return_value = {"code": 11232, "msg": "frequency limited"}

        resp_ok = MagicMock(ok=True, status_code=200, text='{"code": 0}')
        resp_ok.json.return_value = {"code": 0, "msg": "ok"}

        with patch.object(bu._FEISHU_SESSION, "post", side_effect=[resp_429, resp_ok]) as mock_post, patch.object(
            bu.time, "sleep"
        ):
            bu._feishu_send_card("https://open.feishu.cn/open-apis/bot/v2/hook/test", "hi")
        self.assertEqual(mock_post.call_count, 2)

        resp_bad = MagicMock(ok=True, status_code=200, text='{"code": 19021}')
        resp_bad.json.return_value = {"code": 19021, "msg": "sign match fail"}
        with patch.object(bu._FEISHU_SESSION, "post", return_value=resp_bad):
            with self.assertRaises(ValueError):
                bu._feishu_send_card("https://open.feishu.cn/open-apis/bot/v2/hook/test", "hi")

    def test_html_to_lark_md_escapes_urls_and_preserves_nested_bold_links(self):
        md_wiki = "\n".join(bu.html_to_lark_md('<a href="https://en.wikipedia.org/wiki/Foo_(bar)"><b>Foo [v2]</b></a>'))
        self.assertIn("https://en.wikipedia.org/wiki/Foo_%28bar%29", md_wiki)
        self.assertIn(r"[Foo \[v2\]]", md_wiki)

        md_nested = "\n".join(bu.html_to_lark_md('<b>1. <a href="https://github.com/a/b">a/b</a> — fast tool</b>'))
        self.assertEqual(md_nested.strip(), "**1.** **[a/b](https://github.com/a/b)** **— fast tool**")

    def test_paginate_feishu_accounts_for_hmac_secret_overhead(self):
        base = bu._payload_bytes("hello", secret="")
        signed = bu._payload_bytes("hello", secret="my-secret")
        self.assertGreater(signed, base + 50)
        lines = ["A" * 400 for _ in range(3)]
        pages_unsigned = bu.paginate_feishu(lines, max_bytes=base + 1100, secret="")
        pages_signed = bu.paginate_feishu(lines, max_bytes=base + 1100, secret="my-secret")
        self.assertGreaterEqual(len(pages_signed), len(pages_unsigned))

    def test_resolve_proxy_prefers_configured_port_first_and_validates_status(self):
        probed = []

        def fake_probe(url, timeout=4):
            probed.append(url)
            return url == "http://127.0.0.1:9999"

        with patch.object(bu, "_probe", side_effect=fake_probe):
            res, switched = bu.resolve_proxy("http://127.0.0.1:9999")
        self.assertEqual((res, switched), ("http://127.0.0.1:9999", False))
        self.assertEqual(probed, ["http://127.0.0.1:9999"])

        # Remote corporate proxy should NOT trigger localhost port scanning (only itself + direct fallback)
        probed.clear()
        with patch.object(bu, "_probe", side_effect=lambda u, t=4: (probed.append(u), False)[1]):
            res_remote, switched_remote = bu.resolve_proxy("http://corp-proxy.internal:8080")
        self.assertEqual((res_remote, switched_remote), (None, False))
        self.assertEqual(probed, ["http://corp-proxy.internal:8080", None])

        # _probe rejects HTTP 407 proxy auth errors
        mock_sess = MagicMock()
        mock_sess.__enter__.return_value.get.return_value = MagicMock(status_code=407)
        with patch.object(bu.requests, "Session", return_value=mock_sess):
            self.assertFalse(bu._probe("http://127.0.0.1:1082"))

    def test_proxy_preserves_credentials_and_ipv6_and_probes_default_port(self):
        configured = "http://user:p%40ss@[::1]"
        expected = configured + ":12450"
        with patch.object(bu, "_probe", side_effect=lambda url, timeout: url == expected) as probe, contextlib.redirect_stderr(io.StringIO()) as output:
            self.assertEqual(bu.resolve_proxy(configured, candidates=("12450",)), (expected, True))
            self.assertEqual([c.args[0] for c in probe.call_args_list], [configured, expected])
            self.assertNotIn("p%40ss", output.getvalue())
        with patch.object(bu, "_probe", return_value=True) as probe:
            self.assertEqual(bu.resolve_proxy("https://corp.example"), ("https://corp.example", False))
            probe.assert_called_once_with("https://corp.example", 5)

    def test_get_thread_session_is_isolated_per_thread_and_reused_within_thread(self):
        from concurrent.futures import ThreadPoolExecutor

        s1 = bu.get_thread_session()
        s2 = bu.get_thread_session()
        self.assertIs(s1, s2)

        with ThreadPoolExecutor(max_workers=1) as pool:
            worker_sess = pool.submit(bu.get_thread_session).result(timeout=5)
        self.assertIsNot(s1, worker_sess)

        s_direct = bu.get_thread_session(direct=True)
        self.assertIsNot(s1, s_direct)
        self.assertFalse(s_direct.trust_env)
        self.assertEqual(s_direct.proxies, {})

    def test_resolve_proxy_cached_avoids_repeat_probes(self):
        bu.clear_proxy_cache()
        probed = []

        def fake_probe(url, timeout=4):
            probed.append(url)
            return url == "http://127.0.0.1:7890"

        try:
            with patch.object(bu, "_probe", side_effect=fake_probe):
                r1 = bu.resolve_proxy_cached("http://127.0.0.1:7890")
                r2 = bu.resolve_proxy_cached("http://127.0.0.1:7890")
            self.assertEqual(r1, ("http://127.0.0.1:7890", False))
            self.assertEqual(r2, r1)
            self.assertEqual(probed, ["http://127.0.0.1:7890"])
        finally:
            bu.clear_proxy_cache()

    def test_proxy_ok_syncs_lowercase_proxy_env_vars(self):
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(bu, "resolve_proxy", return_value=("http://127.0.0.1:1082", True)):
            ok, eff = bu.proxy_ok("http://127.0.0.1:7890")
            self.assertTrue(ok)
            self.assertEqual(eff, "http://127.0.0.1:1082")
            self.assertEqual(os.environ.get("HTTPS_PROXY"), "http://127.0.0.1:1082")
            self.assertEqual(os.environ.get("https_proxy"), "http://127.0.0.1:1082")
            self.assertEqual(os.environ.get("HTTP_PROXY"), "http://127.0.0.1:1082")
            self.assertEqual(os.environ.get("http_proxy"), "http://127.0.0.1:1082")

    def test_dashboards_have_zero_innerhtml_sinks(self):
        import re
        docs_dir = REPO_ROOT / "docs"
        sink_re = re.compile(r"\.(?:innerHTML|outerHTML)\b|\bdocument\.write\s*\(")
        for fname in ("dashboard-core.js", "tv-dashboard.html", "cn-dashboard.html"):
            content = (docs_dir / fname).read_text(encoding="utf-8")
            self.assertIsNone(sink_re.search(content), f"Unsafe DOM sink found in docs/{fname}")

    def test_redact_secrets_masks_proxy_bearer_and_query_keys(self):
        raw = (
            "proxy=http://alice:supersecret@127.0.0.1:1082 "
            "Authorization: Bearer tok_123.abc-XYZ== "
            "url=https://api.exa.ai/search?exaApiKey=exa-secret-999&q=llm "
            "next=https://x.test/cb?token=tok999"
        )
        redacted = bu.redact_secrets(raw)
        self.assertNotIn("alice", redacted)
        self.assertNotIn("supersecret", redacted)
        self.assertIn("http://***:***@127.0.0.1:1082", redacted)
        self.assertNotIn("tok_123.abc-XYZ==", redacted)
        self.assertIn("Authorization: Bearer ***", redacted)
        self.assertNotIn("exa-secret-999", redacted)
        self.assertIn("exaApiKey=***", redacted)
        self.assertNotIn("tok999", redacted)
        self.assertIn("token=***", redacted)

    def test_sanitize_html_strips_nul_bytes_without_index_error(self):
        out = bu.sanitize_html("\x000\x00<b>ok</b>")
        self.assertEqual(out, "0<b>ok</b>")

    def test_ai_builder_run_fetch_returns_1_and_logs_redacted_fail_on_gather_error(self):
        logged = []

        def fake_log(status, msg, metrics=None):
            logged.append((status, msg, metrics))

        with patch.object(br, "already_ran_today", return_value=False), \
             patch.object(br, "_proxy_ok", return_value=True), \
             patch.object(br, "gather", side_effect=RuntimeError("Bearer secret_tok_abc failed at https://u:p@proxy:8080")), \
             patch.object(br, "write_log", side_effect=fake_log):
            rc = br.run_fetch()
        self.assertEqual(rc, 1)
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0][0], "FAIL")
        self.assertNotIn("secret_tok_abc", logged[0][1])
        self.assertNotIn("u:p", logged[0][1])
        self.assertIn("Bearer ***", logged[0][1])
        self.assertIn("https://***:***@proxy:8080", logged[0][1])


class TestParallelFetchHardening(unittest.TestCase):
    def test_parallel_map_enforces_total_timeout_without_blocking_on_hung_worker(self):
        unblock = threading.Event()
        errors = []

        def worker(item):
            if item == "slow":
                unblock.wait(3.0)
                return "late"
            return f"ok-{item}"

        t0 = time.monotonic()
        try:
            res = bu.parallel_map(
                worker,
                ["slow", "fast"],
                max_workers=2,
                total_timeout=0.15,
                default="TIMED_OUT",
                on_error=lambda item, exc: errors.append((item, type(exc).__name__)),
            )
            elapsed = time.monotonic() - t0
        finally:
            unblock.set()

        self.assertLess(elapsed, 0.6)
        self.assertEqual(res, ["TIMED_OUT", "ok-fast"])
        self.assertEqual(errors, [("slow", "TimeoutError")])

    def test_parallel_map_isolates_per_item_exceptions(self):
        errors = []

        def worker(x):
            if x == 2:
                raise ValueError("boom")
            return x * 10

        res = bu.parallel_map(
            worker,
            [1, 2, 3],
            max_workers=3,
            total_timeout=2.0,
            default=-1,
            on_error=lambda item, exc: errors.append((item, type(exc).__name__, str(exc))),
        )
        self.assertEqual(res, [10, -1, 30])
        self.assertEqual(errors, [(2, "ValueError", "boom")])

    def test_fetch_article_text_respects_wall_clock_deadline(self):
        clock = [1000.0]

        class _FakeTime:
            def __getattr__(self, name):
                return getattr(time, name)

            def monotonic(self):
                return clock[0]

        chunks_pulled = [0]
        first_para = b"<html><body><p>" + (b"alpha beta gamma " * 25) + b"</p>"

        def _trickle_chunks(chunk_size=65536):
            chunks_pulled[0] += 1
            clock[0] += 1.0
            yield first_para
            chunks_pulled[0] += 1
            clock[0] += 15.0  # sleeps past 10s deadline before yielding chunk 2
            yield b"<p>should not be appended after deadline</p>"
            chunks_pulled[0] += 1
            yield b"<p>must never be pulled</p>"

        mock_resp = MagicMock(
            status_code=200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            encoding="utf-8",
        )
        mock_resp.is_redirect = False
        mock_resp.iter_content.side_effect = _trickle_chunks
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_resp
        mock_cm.__exit__.return_value = False
        with patch.object(bu, "time", _FakeTime()), \
             patch("_bot_core.network._open_article", return_value=mock_cm):
            txt = bu.fetch_article_text("https://example.com/slow-stream", timeout=10, min_chars=50)

        self.assertEqual(chunks_pulled[0], 2)
        self.assertIn("alpha beta gamma", txt)
        self.assertNotIn("should not be appended", txt)

        # Also verify if chunk 1 itself arrives after deadline, reading aborts immediately
        clock[0] = 2000.0
        stalled_pulled = [0]

        def _stalled_first_chunk(chunk_size=65536):
            stalled_pulled[0] += 1
            clock[0] += 15.0
            yield first_para
            stalled_pulled[0] += 1
            yield b"<p>never reached</p>"

        mock_resp.iter_content.side_effect = _stalled_first_chunk
        with patch.object(bu, "time", _FakeTime()), \
             patch("_bot_core.network._open_article", return_value=mock_cm):
            txt2 = bu.fetch_article_text("https://example.com/stalled", timeout=10, min_chars=50)

        self.assertEqual(stalled_pulled[0], 1)
        self.assertEqual(txt2, "")


class TestEnvLoaderAndAtomicWrite(unittest.TestCase):
    def test_parse_dotenv_and_notion_read_dotenv_value_strip_export_and_quotes(self):
        import env_loader
        import notion_archive as na

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_shared = tmp_root / "shared"
            tmp_shared.mkdir()
            dotenv_file = tmp_shared / ".env"
            dotenv_file.write_bytes(
                b'# comment\r\nexport KEY_DOUBLE="val"\r\nexport KEY_SINGLE=\'single_val\'\r\nPLAIN=abc\r\n'
            )

            parsed = env_loader.parse_dotenv(dotenv_file)
            self.assertEqual(parsed["KEY_DOUBLE"], "val")
            self.assertEqual(parsed["KEY_SINGLE"], "single_val")
            self.assertEqual(parsed["PLAIN"], "abc")

            with patch.object(na, "__file__", str(tmp_shared / "notion_archive.py")), \
                 patch.dict(os.environ, {"KEY_DOUBLE": ""}, clear=False):
                self.assertEqual(na._read_dotenv_value("KEY_DOUBLE"), "val")
                self.assertEqual(na._read_dotenv_value("KEY_SINGLE"), "single_val")

    def test_atomic_json_write_writes_valid_json_and_leaves_no_tmp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            target = tdir / "nested" / "state.json"
            payload = {"ts": "2026-12-02", "items": ["中文", 123]}
            bu.atomic_json_write(target, payload, indent=2)

            self.assertTrue(target.is_file())
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)
            leftovers = [p.name for p in target.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

            # Failure during os.replace must clean up any .tmp file and keep original intact
            with patch.object(bu.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    bu.atomic_json_write(target, {"broken": True}, indent=2)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)
            leftovers_after = [p.name for p in target.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers_after, [])


if __name__ == "__main__":
    unittest.main()
