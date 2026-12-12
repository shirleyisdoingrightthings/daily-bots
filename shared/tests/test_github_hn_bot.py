import importlib.util
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "shared"))


def _load_mod(name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(name, str(file_path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


import bot_utils as bu
import notion_archive as na

gh_sources = _load_mod("github_hn_sources_test", REPO_ROOT / "github-hn-bot" / "sources.py")
sys.modules["sources"] = gh_sources
ghr = _load_mod("github_hn_report_test", REPO_ROOT / "github-hn-bot" / "github_hn_report.py")
sys.modules.pop("sources", None)


SAMPLE_TRENDING_HTML = """
<article class="Box-row">
  <h2 class="h3 lh-condensed"><a href="/sponsors/some-promo">Sponsor</a></h2>
</article>
<article class="Box-row">
  <h2 class="h3 lh-condensed"><a href="/obra/superpowers">obra / superpowers</a></h2>
  <p class="col-9 color-fg-muted">Old recurring repo</p>
  <span itemprop="programmingLanguage">Shell</span>
  <a href="/obra/superpowers/stargazers">328,443</a>
  <a href="/obra/superpowers/forks">12,000</a>
  <span class="d-inline-block float-sm-right">922 stars today</span>
</article>
<article class="Box-row">
  <h2 class="h3 lh-condensed"><a href="/acme/fresh-agent">acme / fresh-agent</a></h2>
  <p class="col-9 color-fg-muted">Brand new AI tool</p>
  <span itemprop="programmingLanguage">Python</span>
  <a href="/acme/fresh-agent/stargazers">4,200</a>
  <a href="/acme/fresh-agent/forks">300</a>
  <span class="d-inline-block float-sm-right">810 stars today</span>
</article>
"""


class TestGitHubHNSourcesAndReport(unittest.TestCase):
    def test_parse_trending_skips_sponsor_and_keeps_continuous_rank(self):
        seen = {"https://github.com/obra/superpowers": "11月20日"}
        parsed = gh_sources._parse_trending_html(SAMPLE_TRENDING_HTML, seen)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["rank"], 1)
        self.assertEqual(parsed[0]["repo"], "obra/superpowers")
        self.assertEqual(parsed[0]["prev_date"], "11月20日")
        self.assertEqual(parsed[1]["rank"], 2)
        self.assertEqual(parsed[1]["repo"], "acme/fresh-agent")
        self.assertIsNone(parsed[1]["prev_date"])

    def test_clean_readme_strips_all_html_and_entities(self):
        raw = """
        <!-- comment -->
        <picture><source media="(prefers-color-scheme: dark)" srcset="x.png"><img src="y.png"></picture>
        <table><tr><td align="center"><strong>Fast&nbsp;Agent</strong></td></tr></table>
        <details><summary>Details</summary>Runs local agents cleanly &amp; reliably.</details>
        """
        cleaned = gh_sources._clean_readme(raw)
        self.assertNotIn("<source", cleaned)
        self.assertNotIn("<td", cleaned)
        self.assertNotIn("&nbsp;", cleaned)
        self.assertIn("Fast Agent", cleaned)
        self.assertIn("Runs local agents cleanly & reliably.", cleaned)

    def test_hn_dedups_against_x_status_ids_and_duplicate_ext_urls(self):
        fake_algolia = {
            "hits": [
                {
                    "objectID": "5001",
                    "title": "Claude sabotaging ML?",
                    "url": "https://twitter.com/RealAstropulse/status/2126119408997466389",
                    "points": 400,
                    "num_comments": 200,
                    "author": "alice",
                },
                {
                    "objectID": "5002",
                    "title": "Duplicate URL submission",
                    "url": "https://example.com/post?utm_source=hn",
                    "points": 300,
                    "num_comments": 50,
                    "author": "bob",
                },
                {
                    "objectID": "5003",
                    "title": "Duplicate URL submission lower",
                    "url": "https://www.example.com/post/",
                    "points": 120,
                    "num_comments": 10,
                    "author": "carol",
                },
            ]
        }
        def get_feed(url, **kwargs):
            parts = urlsplit(url)
            if parts.path in ("/v0/topstories.json", "/v0/beststories.json"):
                payload = []
            else:
                tag = parse_qs(parts.query)["tags"][0]
                payload = {"story": fake_algolia, "front_page": {"hits": []}}[tag]
            response = MagicMock(status_code=200)
            response.json.return_value = payload
            return response

        with patch.object(gh_sources._HTTP_SESSION, "get", side_effect=get_feed), \
             patch.object(gh_sources, "_fetch_hn_item_details", return_value=None):
            res = gh_sources.fetch_hn_top8(
                limit=8,
                today_ledger_x_ids={"2126119408997466389"},
            )
        items = res["items"]
        self.assertEqual(len(items), 2)  # 5003 deduped by ext_url
        by_id = {it["id"]: it for it in items}
        self.assertTrue(by_id["5001"]["in_today_ledger"])
        self.assertFalse(by_id["5002"]["in_today_ledger"])

    def test_run_send_only_records_published_urls_and_logs_fail_on_feishu_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            today = bu.bot_today()
            draft = tdir / "report_draft.txt"
            meta = tdir / "fetch_meta.json"
            seen_p = tdir / "seen_history.json"
            log_p = tdir / "run.log"
            draft.write_text(
                f'<b>🐙 GitHub Trending & Hacker News 早报 · {today}</b>\n'
                '<b>1.</b> <a href="https://example.com/published"><b>已发条目</b></a>\n'
                'Original: Pub（💬 <a href="https://news.ycombinator.com/item?id=101">50 条评论</a>）',
                encoding="utf-8",
            )
            meta.write_text(
                json.dumps({
                    "date_str": today,
                    "fetch_date": today,
                    "log_summary": "test",
                    "metrics": {
                        "since": "daily",
                        "hn_url_pairs": {
                            "https://example.com/published": ["https://news.ycombinator.com/item?id=101", "https://example.com/published"],
                            "https://example.com/unpublished-9": ["https://news.ycombinator.com/item?id=109", "https://example.com/unpublished-9"],
                        },
                    },
                }),
                encoding="utf-8",
            )
            logs = []
            with patch.object(ghr, "DRAFT_FILE", draft), \
                 patch.object(ghr, "FETCH_META", meta), \
                 patch.object(ghr, "SEEN_HISTORY", seen_p), \
                 patch.object(ghr, "LOG_FILE", log_p), \
                 patch.object(ghr, "CACHE_FILE", tdir / "pending.json"), \
                 patch.object(ghr, "ARCHIVE_DIR", tdir / "archive"), \
                 patch.object(ghr, "FEISHU_WEBHOOK", "https://open.feishu.cn/open-apis/bot/v2/hook/test"), \
                 patch.object(ghr, "already_ran_today", return_value=False), \
                 patch.object(ghr, "write_log", lambda s, m, **kw: logs.append((s, m))), \
                 patch.object(ghr, "save_pending", lambda *a: None), \
                 patch.object(ghr, "archive_and_sync_notion", return_value={"notion_ok": True}), \
                 patch.object(ghr, "record_daily_ledger", lambda *a, **kw: None), \
                 patch.dict(os.environ, {"FORCE_RUN": "1"}):
                # 1. Feishu failure writes [FAIL] and returns 1
                with patch.object(ghr, "send_feishu", side_effect=RuntimeError("timeout /open-apis/bot/v2/hook/fake-tok")):
                    rc_fail = ghr.run_send("daily")
                self.assertEqual(rc_fail, 1)
                self.assertEqual(logs[-1][0], "FAIL")
                self.assertNotIn("fake-tok", logs[-1][1])

                # 2. Feishu success records ONLY published #101, NOT unpublished #109
                with patch.object(ghr, "send_feishu", return_value=1):
                    rc_ok = ghr.run_send("daily")
                self.assertEqual(rc_ok, 0)
                seen_data = json.loads(seen_p.read_text(encoding="utf-8"))
                self.assertIn("https://news.ycombinator.com/item?id=101", seen_data)
                self.assertIn("https://example.com/published", seen_data)
                self.assertNotIn("https://news.ycombinator.com/item?id=109", seen_data)
                self.assertNotIn("https://example.com/unpublished-9", seen_data)

    def test_notion_weekly_toggle_counts_bullet_items_and_avoids_long_h3(self):
        weekly_txt = (
            "<b>🐙 GitHub Weekly 周榜 & Hacker News 早报 · 2026-11-22</b>\n\n"
            "<b>🔥 持续霸榜（本周反复上榜常客）</b>\n"
            '· <a href="https://github.com/obra/superpowers"><b>obra/superpowers</b></a>（Shell）—— 技能库。<b>（见 11月15日 推送）</b>\n'
            '· <a href="https://github.com/firecrawl/firecrawl"><b>firecrawl/firecrawl</b></a>（TS）—— 网页清洗。<b>（见 11月15日 推送）</b>\n'
        )
        blocks = na.convert_to_blocks(weekly_txt, source="🐙 GitHub & HN")
        toggles = [
            b for b in blocks
            if b["type"] == "heading_3" and b["heading_3"].get("is_toggleable") is True
        ]
        self.assertEqual(len(toggles), 1)
        title = "".join(rt["text"]["content"] for rt in toggles[0]["heading_3"]["rich_text"])
        self.assertIn("共 2 项", title)
        self.assertEqual(len(toggles[0]["heading_3"]["children"]), 2)
        self.assertTrue(all(c["type"] == "bulleted_list_item" for c in toggles[0]["heading_3"]["children"]))

    def test_notion_daily_recurring_h3_toggle_and_hn_prose_inline_link(self):
        daily_txt = (
            "<b>🐙 GitHub Trending & Hacker News 早报 · 2026-12-01</b>\n\n"
            "<b>🚀 一、GitHub 今日新星榜（Daily 新面孔）</b>\n"
            '<b>1.</b> <a href="https://github.com/foo/bar"><b>foo/bar</b></a>（Python · ★ 500 · 今日 +120）\n'
            "· <b>它是干嘛的</b>：轻量工具。\n\n"
            "<b>🔁 持续霸榜熟面孔</b>\n"
            '· <a href="https://github.com/obra/superpowers"><b>obra/superpowers</b></a>（Shell · 今日 +90）—— 技能库。<b>（见 11月15日 推送）</b>\n\n'
            "<b>📰 二、Hacker News 热榜 Top 8</b>\n"
            '<b>1.</b> <a href="https://example.com/nvdriver"><b>开源 Rust 内核驱动 nvdriver 兼容 NVIDIA 用户态</b></a>\n'
            'nvdriver 声称可用 Rust 替换闭源内核驱动，CUDA 与 PyTorch 可沿用。在 <a href="https://news.ycombinator.com/item?id=999">HN 评论区（399 条）</a> 中，@diydsp 追问未公开硬件细节的处理方式。\n'
        )
        blocks = na.convert_to_blocks(daily_txt, source="🐙 GitHub & HN")
        h3_toggles = [
            b for b in blocks
            if b["type"] == "heading_3" and b["heading_3"].get("is_toggleable") is True
        ]
        self.assertEqual(len(h3_toggles), 1)
        t_title = "".join(rt["text"]["content"] for rt in h3_toggles[0]["heading_3"]["rich_text"])
        self.assertEqual(t_title, "🔁 持续霸榜熟面孔（共 1 项，点击展开）")
        hn_paras = [
            b for b in blocks
            if b["type"] == "paragraph"
            and any(rt.get("text", {}).get("link", {}).get("url") == "https://news.ycombinator.com/item?id=999" for rt in b["paragraph"]["rich_text"])
        ]
        self.assertEqual(len(hn_paras), 1)

    def test_fetch_hn_item_details_firebase_primary_and_algolia_fallback(self):
        def _fake_resp(payload, status=200):
            r = MagicMock(status_code=status)
            r.json.return_value = payload
            return r

        # 1. Firebase primary: ranks kids by sub-replies, skips deleted/short comments
        fb_responses = {
            "https://hacker-news.firebaseio.com/v0/item/6001.json": _fake_resp(
                {"id": 6001, "kids": [11, 12, 13, 14]}
            ),
            "https://hacker-news.firebaseio.com/v0/item/11.json": _fake_resp(
                {"id": 11, "deleted": True, "by": "ghost", "text": "Long deleted comment " * 5}
            ),
            "https://hacker-news.firebaseio.com/v0/item/12.json": _fake_resp(
                {"id": 12, "by": "alice", "text": "Short"}
            ),
            "https://hacker-news.firebaseio.com/v0/item/13.json": _fake_resp(
                {
                    "id": 13,
                    "by": "bob",
                    "text": "Good baseline architecture note explaining why standard MoE scales cleanly here.",
                    "kids": [],
                }
            ),
            "https://hacker-news.firebaseio.com/v0/item/14.json": _fake_resp(
                {
                    "id": 14,
                    "by": "carol",
                    "text": "Wait until you measure Trainium3 throughput vs Hopper under batch load in production.",
                    "kids": [141, 142],
                }
            ),
        }
        item_fb = {
            "id": "6001",
            "url": "https://news.ycombinator.com/item?id=6001",
            "article_excerpt": "",
            "top_comments": [],
        }
        with patch.object(gh_sources._HTTP_SESSION, "get", side_effect=lambda u, **kw: fb_responses[u]):
            gh_sources._fetch_hn_item_details(item_fb)

        self.assertEqual(len(item_fb["top_comments"]), 2)
        self.assertTrue(item_fb["top_comments"][0].startswith("@carol（2 条追评）："))
        self.assertTrue(item_fb["top_comments"][1].startswith("@bob："))

        # 2. Fallback to lightweight Algolia flat comment search when Firebase returns 0 comments
        def _fallback_get(url, **kw):
            if "firebaseio.com/v0/item/6002.json" in url:
                return _fake_resp({"id": 6002, "kids": []}, status=200)
            if "hn.algolia.com/api/v1/search?tags=comment,story_6002" in url:
                return _fake_resp(
                    {
                        "hits": [
                            {
                                "author": "dave",
                                "points": 25,
                                "comment_text": "Actual benchmark shows streaming bitrates dropped below Blu-ray levels.",
                            }
                        ]
                    },
                    status=200,
                )
            return _fake_resp({}, status=404)

        item_alg = {
            "id": "6002",
            "url": "https://news.ycombinator.com/item?id=6002",
            "article_excerpt": "",
            "top_comments": [],
        }
        with patch.object(gh_sources._HTTP_SESSION, "get", side_effect=_fallback_get):
            gh_sources._fetch_hn_item_details(item_alg)

        self.assertEqual(len(item_alg["top_comments"]), 1)
        self.assertTrue(item_alg["top_comments"][0].startswith("@dave："))

    def test_notion_gh_prose_with_scene_in_title_and_hn_countless_link(self):
        daily_txt = (
            "<b>🐙 GitHub Trending & Hacker News 早报 · 2026-12-02</b>\n\n"
            "<b>🚀 一、GitHub 今日新星榜（Daily 新面孔）</b>\n"
            '<b>1.</b> <a href="https://github.com/samuelgursky/davinci-resolve-mcp"><b>samuelgursky/davinci-resolve-mcp</b></a>（视频剪辑 MCP · Python · ★ 4,534 · 今日 +21）\n'
            "以前剪片调色只能手点菜单，它把 DaVinci Resolve Studio Scripting API 包装成带安全护栏的 MCP 服务器。付费 Studio 用户用 npx 配好本地脚本就能批量审片，免费版直接劝退。\n\n"
            "<b>📰 二、Hacker News 热榜 Top 8</b>\n"
            '<b>1.</b> <a href="https://www.mediaplaynews.com/4k"><b>Best Buy 停售三年后重新上架 4K 蓝光光盘</b></a>\n'
            '受诺兰新片带动，Best Buy 重新铺货 4K 蓝光。在 <a href="https://news.ycombinator.com/item?id=50707866">HN 讨论</a> 中，@aljgz 吐槽流媒体低码率压缩出现重影，@1970-01-01 则对比了 Redbox 倒闭与买盘回暖的反差。\n'
        )
        blocks = na.convert_to_blocks(daily_txt, source="🐙 GitHub & HN")
        h3_titles = [
            "".join(rt["text"]["content"] for rt in b["heading_3"]["rich_text"])
            for b in blocks
            if b["type"] == "heading_3"
        ]
        self.assertTrue(any("davinci-resolve-mcp（视频剪辑 MCP · Python" in t for t in h3_titles))
        # Ensure zero bulleted blocks and zero legacy metadata prefixes remain
        self.assertFalse(any(b["type"] == "bulleted_list_item" for b in blocks))
        para_texts = [
            "".join(rt["text"]["content"] for rt in b["paragraph"]["rich_text"])
            for b in blocks
            if b["type"] == "paragraph"
        ]
        self.assertFalse(any(t.startswith(("🏷️", "🛠️")) for t in para_texts))
        hn_links = [
            rt["text"]["content"]
            for b in blocks
            if b["type"] == "paragraph"
            for rt in b["paragraph"]["rich_text"]
            if rt.get("text", {}).get("link", {}).get("url") == "https://news.ycombinator.com/item?id=50707866"
        ]
        self.assertEqual(hn_links, ["HN 讨论"])

    def test_render_separates_strict_today_vs_recent_ledger_and_hn_firebase_fallback(self):
        payload = {
            "since": "daily",
            "gh_data": {"repos": [
                {"rank": 1, "repo": "acme/today-repo", "url": "https://github.com/acme/today-repo", "total_stars": 100, "forks": 10, "period_stars": 10, "language": "Python", "description": "today"},
                {"rank": 2, "repo": "acme/recent-repo", "url": "https://github.com/acme/recent-repo", "total_stars": 200, "forks": 20, "period_stars": 20, "language": "Go", "description": "recent"},
            ]},
            "hn_data": {"items": [
                {"id": "101", "title": "Today HN", "url": "https://example.com/today-hn", "hn_url": "https://news.ycombinator.com/item?id=101", "points": 90, "num_comments": 10, "author": "alice", "top_comments": []},
                {"id": "102", "title": "Recent HN", "url": "https://example.com/recent-hn", "hn_url": "https://news.ycombinator.com/item?id=102", "points": 80, "num_comments": 5, "author": "bob", "top_comments": []},
            ]},
        }
        ledger_4d = {
            "date": "2026-12-12",
            "urls": {
                ghr.url_key("https://github.com/acme/today-repo"),
                ghr.url_key("https://github.com/acme/recent-repo"),
                ghr.url_key("https://example.com/today-hn"),
                ghr.url_key("https://example.com/recent-hn"),
            },
            "x_status_ids": set(),
        }
        ledger_1d = {
            "date": "2026-12-12",
            "urls": {
                ghr.url_key("https://github.com/acme/today-repo"),
                ghr.url_key("https://example.com/today-hn"),
            },
            "x_status_ids": set(),
        }
        with tempfile.TemporaryDirectory() as tmp:
            meta_path = Path(tmp) / "fetch_meta.json"
            with patch.object(ghr, "FETCH_META", meta_path), patch.object(ghr, "emit_fetch_output") as mock_emit:
                rc = ghr._render_from_payload(payload, ledger=ledger_4d, today_ledger=ledger_1d, now=datetime(2026, 12, 12, 9, 0))
            self.assertEqual(rc, 0)
            rendered = "\n".join(mock_emit.call_args.args[0])
        self.assertIn("今日 09:00 前序 AI 日报已播", rendered)
        self.assertIn("近 3 日前序 AI 日报已播", rendered)

        import time as _t

        def _resp(payload, status=200):
            r = MagicMock(status_code=status)
            r.json.return_value = payload
            return r

        def _firebase_only_get(url, **kwargs):
            if "topstories" in url or "beststories" in url:
                return _resp([7001])
            if "hn.algolia.com" in url:
                return _resp({"hits": []})
            if "/v0/item/7001.json" in url:
                return _resp({
                    "id": 7001,
                    "type": "story",
                    "title": "Firebase Fallback Story",
                    "url": "https://example.org/fb-story",
                    "score": 180,
                    "descendants": 12,
                    "by": "alice",
                    "time": int(_t.time()) - 300,
                })
            return _resp({}, status=404)

        with patch.object(gh_sources._HTTP_SESSION, "get", side_effect=_firebase_only_get), \
             patch.object(gh_sources, "_fetch_hn_item_details"):
            hn_res = gh_sources.fetch_hn_top8()
        self.assertEqual([it["id"] for it in hn_res["items"]], ["7001"])
        self.assertEqual(hn_res["items"][0]["title"], "Firebase Fallback Story")


if __name__ == "__main__":
    unittest.main()
