"""Offline unit test baseline for bots/shared/notion_archive.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SHARED_DIR = Path(__file__).resolve().parent.parent
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import notion_archive as na  # noqa: E402


def _block_plain(block: dict) -> str:
    btype = block["type"]
    if btype == "divider":
        return "---"
    items = block[btype].get("rich_text", [])
    return "".join(it["text"]["content"] for it in items)


class TestRichText(unittest.TestCase):
    def test_plain_and_inline_formatting(self):
        self.assertEqual(
            na.rich_text("hello"),
            [{"type": "text", "text": {"content": "hello"}}],
        )
        bold_md = na.rich_text("**加粗**")
        self.assertEqual(bold_md[0]["annotations"], {"bold": True})
        self.assertEqual(bold_md[0]["text"]["content"], "加粗")

        bold_html = na.rich_text("<b>加粗</b>")
        self.assertEqual(bold_html[0]["annotations"], {"bold": True})
        self.assertEqual(bold_html[0]["text"]["content"], "加粗")

        md_link = na.rich_text("[OpenAI](https://openai.com)")
        self.assertEqual(md_link[0]["text"]["link"], {"url": "https://openai.com"})

        md_bold_link = na.rich_text("**[OpenAI](https://openai.com)**")
        self.assertEqual(md_bold_link[0]["annotations"], {"bold": True})
        self.assertEqual(md_bold_link[0]["text"]["link"], {"url": "https://openai.com"})

        html_bold_link = na.rich_text('<a href="https://openai.com"><b>标题</b></a>')
        self.assertEqual(html_bold_link[0]["annotations"], {"bold": True})
        self.assertEqual(html_bold_link[0]["text"]["link"], {"url": "https://openai.com"})
        self.assertEqual(html_bold_link[0]["text"]["content"], "标题")

    def test_nested_numbered_repo_link_normalization(self):
        items = na.rich_text('<b>1. <a href="https://github.com/a/b">a/b</a></b>')
        self.assertEqual("".join(it["text"]["content"] for it in items), "1. a/b")
        link_items = [it for it in items if it["text"].get("link")]
        self.assertEqual(len(link_items), 1)
        self.assertEqual(link_items[0]["text"]["link"]["url"], "https://github.com/a/b")
        self.assertTrue(link_items[0]["annotations"]["bold"])

    def test_non_http_links_stripped(self):
        items = na.rich_text('<a href="javascript:alert(1)">click</a>')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"], {"content": "click"})
        self.assertNotIn("link", items[0]["text"])

    def test_long_text_chunks_under_limit(self):
        long_str = "A" * (na.TEXT_LIMIT * 2 + 17)
        items = na.rich_text(long_str)
        self.assertEqual(len(items), 3)
        self.assertTrue(all(len(it["text"]["content"]) <= na.TEXT_LIMIT for it in items))
        self.assertEqual("".join(it["text"]["content"] for it in items), long_str)

    def test_parenthesized_markdown_url_and_italics(self):
        wiki = na.rich_text("[Wiki](https://en.wikipedia.org/wiki/Foo_(bar))")
        self.assertEqual(wiki[0]["text"]["content"], "Wiki")
        self.assertEqual(
            wiki[0]["text"]["link"]["url"],
            "https://en.wikipedia.org/wiki/Foo_(bar)",
        )

        bold_wiki = na.rich_text("**[BoldWiki](https://en.wikipedia.org/wiki/Foo_(bar))**")
        self.assertEqual(bold_wiki[0]["annotations"], {"bold": True})
        self.assertEqual(
            bold_wiki[0]["text"]["link"]["url"],
            "https://en.wikipedia.org/wiki/Foo_(bar)",
        )

        md_bad = na.rich_text("[bad](javascript:alert(1))")
        self.assertEqual(md_bad[0]["text"]["content"], "bad")
        self.assertNotIn("link", md_bad[0]["text"])

        it_i = na.rich_text("<i>斜体</i>与<em>强调</em>")
        self.assertEqual(it_i[0]["text"]["content"], "斜体")
        self.assertEqual(it_i[0]["annotations"], {"italic": True})
        self.assertEqual(it_i[2]["text"]["content"], "强调")
        self.assertEqual(it_i[2]["annotations"], {"italic": True})

        bold_it = na.rich_text("<b><i>粗斜体</i></b>")
        self.assertEqual(bold_it[0]["text"]["content"], "粗斜体")
        self.assertEqual(bold_it[0]["annotations"], {"bold": True, "italic": True})

        link_it = na.rich_text('<a href="https://a.com"><i>链接斜体</i></a>')
        self.assertEqual(link_it[0]["text"]["link"]["url"], "https://a.com")
        self.assertEqual(link_it[0]["annotations"], {"italic": True})


class TestHeadingHelpers(unittest.TestCase):
    def test_format_a_share_heading(self):
        self.assertEqual(
            na._format_a_share_heading("🌅 🇨🇳 A股开盘前瞻 · 2026年11月13日"),
            "🌅 🇨🇳 A股开盘前瞻 · 2026-11-13",
        )
        self.assertEqual(
            na._format_a_share_heading("🇨🇳 A股收盘复盘 · 2026年11月9日"),
            "🇨🇳 A股收盘复盘 · 2026-11-09",
        )

    def test_is_star_line(self):
        self.assertTrue(na._is_star_line("⭐⭐⭐⭐⭐ #AI模型 #AI产品"))
        self.assertTrue(na._is_star_line("⭐⭐⭐"))
        self.assertFalse(na._is_star_line("⭐⭐⭐ 推荐"))

    def test_is_x_builder_topic_heading(self):
        self.assertTrue(
            na._is_x_builder_topic_heading("<b>1. 硅谷多位 CEO 联署声援黄仁勋</b>")
        )
        self.assertFalse(
            na._is_x_builder_topic_heading("1. 这只是普通列表说明文字。")
        )

    def test_standalone_headline_link_helper(self):
        self.assertTrue(na._is_standalone_headline_link('<a href="https://a.com"><b>标题</b></a>'))
        self.assertTrue(na._is_standalone_headline_link("**[标题](https://a.com)**"))
        self.assertFalse(na._is_standalone_headline_link('<b>前缀</b>：<a href="https://a.com">引用</a>'))


class TestConvertToBlocksBySource(unittest.TestCase):
    def test_ai_daily_layout_and_legacy_star_reorder(self):
        draft = """<b>📋 AI 产业日报 · 2026-11-13</b>

<b>⚡ 30秒速览</b>

- 第一条要点
- 第二条要点

<a href="https://example.com/1"><b>Google 发布新模型</b></a>

⭐⭐⭐⭐⭐ #AI模型

📄 The Details：
完整叙事段落内容。

⭐⭐⭐⭐ #Agent

<a href="https://example.com/2"><b>旧版先星级后标题</b></a>

📄 The Details：
第二段完整内容。
"""
        blocks = na.convert_to_blocks(draft, source="🤖 AI 产业日报")
        types_texts = [(b["type"], _block_plain(b)) for b in blocks]
        # Top title and redundant 30s summary are stripped
        self.assertFalse(any("AI 产业日报" in txt for _, txt in types_texts))
        self.assertFalse(any("第一条要点" in txt for _, txt in types_texts))
        # Both headlines become heading_2 BEFORE their star line
        h2_indices = [idx for idx, (bt, _) in enumerate(types_texts) if bt == "heading_2"]
        self.assertEqual(len(h2_indices), 2)
        self.assertEqual(types_texts[h2_indices[0]][1], "Google 发布新模型")
        self.assertEqual(types_texts[h2_indices[0] + 1], ("paragraph", "⭐⭐⭐⭐⭐ #AI模型"))
        self.assertEqual(types_texts[h2_indices[1]][1], "旧版先星级后标题")
        self.assertEqual(types_texts[h2_indices[1] + 1], ("paragraph", "⭐⭐⭐⭐ #Agent"))

    def test_x_builder_strip_top_intro_and_promote_topics(self):
        draft = """<b>🔥 X 热点 & AI Builder · 2026-11-29</b>

今天 X List 上的核心争论聚焦在模型评测与定价分歧。

<b>1.</b> <a href="https://x.com/foo/status/123456"><b>模型实测分歧</b></a>
👤 研究员 @foo｜🔥 1200 赞 · 💬 80 评

· <b>这帖在聊啥</b>：正文描述与讨论。

<b>⚡ 短讯雷达</b>

- <a href="https://x.com/bar/status/789"><b>@bar（500 赞 · 30 评）</b></a>：一条高赞快讯。
"""
        blocks = na.convert_to_blocks(draft, source="🔥 X 热点 & AI Builder")
        types_texts = [(b["type"], _block_plain(b)) for b in blocks]
        self.assertEqual(types_texts[0], ("heading_2", "1. 模型实测分歧"))
        self.assertIn(("heading_2", "⚡ 短讯雷达"), types_texts)
        self.assertFalse(any("X 热点 & AI Builder" in t for _, t in types_texts))
        self.assertFalse(any("核心争论聚焦" in t for _, t in types_texts))

    def test_github_hn_hierarchy_h2_and_h3(self):
        draft = """<b>🐙 GitHub Trending & Hacker News 早报 · 2026年11月14日</b>

<b>⚡ 30秒速览</b>
- 🛠️ <b>今日立即可用轮子</b>：foo/bar

<b>🚀 一、GitHub 今日飙升榜（Daily Top 10）</b>
<b>1.</b> <a href="https://github.com/foo/bar"><b>foo/bar</b></a>（Python · ★ 1,000 · 今日 +200）
🏷️ <b>场景定位</b>：#Agent

<b>📰 二、Hacker News 热榜 Top 8（Best 高赞 & Top 实时热议）</b>
### 1. [某个热门讨论](https://news.ycombinator.com/item?id=1)
Original: Some title
"""
        blocks = na.convert_to_blocks(draft, source="🐙 GitHub & HN")
        types_texts = [(b["type"], _block_plain(b)) for b in blocks]
        self.assertFalse(any("GitHub Trending & Hacker News 早报" in t for _, t in types_texts))
        self.assertFalse(any("今日立即可用轮子" in t for _, t in types_texts))
        self.assertIn(("heading_2", "🚀 一、GitHub 今日飙升榜（Daily Top 10）"), types_texts)
        self.assertIn(("heading_3", "1. foo/bar（Python · ★ 1,000 · 今日 +200）"), types_texts)
        self.assertIn(("heading_2", "📰 二、Hacker News 热榜 Top 8（Best 高赞 & Top 实时热议）"), types_texts)
        self.assertIn(("heading_3", "1. 某个热门讨论"), types_texts)

    def test_a_share_auto_embed_toggle_under_h1(self):
        draft = """<b>🇨🇳 A股收盘复盘 · 2026-11-27</b>

📊 <b>核心指数</b>：上证指数 3,606.49 (+3.73%) | 深证成指 10,814.02 (+7.24%)
🧭 <b>宽度与情绪</b>：全市场 5,456 涨 / 182 跌 — 普涨
"""
        embed_url = "https://example.com/cn-dashboard.html?theme=light&compact=1"
        blocks = na.convert_to_blocks(draft, source="🇨🇳 A股", cn_embed_url=embed_url)
        self.assertEqual(blocks[0]["type"], "heading_1")
        self.assertEqual(_block_plain(blocks[0]), "🇨🇳 A 股收盘复盘 · 2026-11-27")
        self.assertEqual(blocks[1]["type"], "toggle")
        self.assertEqual(_block_plain(blocks[1]), "📈 实时交互行情看板（点击展开）")
        self.assertEqual(
            blocks[1]["toggle"]["children"],
            [{"object": "block", "type": "embed", "embed": {"url": embed_url}}],
        )
        self.assertEqual(blocks[2]["type"], "table")

        no_embed = na.convert_to_blocks(draft, source="🇨🇳 A股", cn_embed_url="")
        self.assertFalse(any(b["type"] == "toggle" for b in no_embed))

    def test_dot_bullets_become_bulleted_list_items(self):
        draft = """<b>🇨🇳 A股收盘复盘 · 2026年11月13日</b>
<b>🎯 决策仪表盘</b>
· <b>信号灯状态</b>：🔴 防守控仓 — 科技成长退潮
• 条目二
- 条目三
"""
        blocks = na.convert_to_blocks(draft, source="🇨🇳 A股", cn_embed_url="")
        types_texts = [(b["type"], _block_plain(b)) for b in blocks]
        self.assertIn(("bulleted_list_item", "信号灯状态：🔴 防守控仓 — 科技成长退潮"), types_texts)
        self.assertIn(("bulleted_list_item", "条目二"), types_texts)
        self.assertIn(("bulleted_list_item", "条目三"), types_texts)

    def test_details_bold_lead_stays_paragraph_and_gh_leading_blanks_stripped(self):
        ai_draft = """<b>📋 AI 产业日报 · 2026-11-14</b>

<a href="https://a.com"><b>第一条新闻</b></a>

⭐⭐⭐⭐⭐ #AI

📄 The Details：
<b>核心分歧点</b>：短句加粗引导段落不应升级为标题

<a href="https://b.com"><b>第二条新闻</b></a>

⭐⭐⭐⭐ #Agent

📄 The Details：
第二段详情。
"""
        blocks = na.convert_to_blocks(ai_draft, source="🤖 AI 产业日报")
        types_texts = [(b["type"], _block_plain(b)) for b in blocks]
        h2s = [txt for bt, txt in types_texts if bt == "heading_2"]
        self.assertEqual(h2s, ["第一条新闻", "第二条新闻"])
        self.assertIn(("paragraph", "核心分歧点：短句加粗引导段落不应升级为标题"), types_texts)

        gh_draft = "\n" * 6 + """<b>🐙 GitHub Trending & Hacker News 早报 · 2026年11月14日</b>

<b>🚀 一、GitHub 今日飙升榜（Daily Top 10）</b>
"""
        gh_blocks = na.convert_to_blocks(gh_draft, source="🐙 GitHub & HN")
        gh_texts = [_block_plain(b) for b in gh_blocks]
        self.assertFalse(any("GitHub Trending" in t for t in gh_texts))
        self.assertEqual(gh_texts, ["🚀 一、GitHub 今日飙升榜（Daily Top 10）"])

    def test_us_stock_keeps_h1_strips_news_summary_and_promotes_h2(self):
        draft = """<b>📊 美股收盘 & 加密行情 · 2026-11-13</b>

📈 <b>核心指数</b>：标普500 6000 (+0.5%)

---

<b>📋 美股要闻 · 2026-11-13</b>

<b>⚡ 30秒速览</b>

- 要闻速览条1

<a href="https://cnbc.com/1"><b>美股重大财报超预期</b></a>

⭐⭐⭐⭐⭐ #财报

📄 The Details：
财报具体数字与分析。
"""
        blocks = na.convert_to_blocks(draft, source="🗽 美股与加密", us_embed_url="")
        types_texts = [(b["type"], _block_plain(b)) for b in blocks]
        self.assertIn(("heading_1", "📊 美股收盘 & 加密行情 · 2026-11-13"), types_texts)
        self.assertIn(("divider", "---"), types_texts)
        self.assertIn(("heading_1", "📋 美股要闻 · 2026-11-13"), types_texts)
        self.assertFalse(any("要闻速览条1" in t for _, t in types_texts))
        self.assertIn(("heading_2", "美股重大财报超预期"), types_texts)
        self.assertFalse(any(b["type"] == "toggle" for b in blocks))

    def test_us_stock_auto_embed_toggle_under_h1(self):
        draft = """<b>📊 美股收盘 & 加密行情 · 2026-11-25</b>

📈 <b>核心指数</b>：标普 500 7,182.78 (-0.25%) | 纳斯达克 23,585.80 (-0.62%)
🧭 <b>市场宽度</b>：11 大板块 8 涨 3 跌

---

<b>📋 美股要闻 · 2026-11-25</b>

<a href="https://cnbc.com/1"><b>头条新闻</b></a>

⭐⭐⭐⭐⭐ #宏观

📄 The Details：
正文。
"""
        embed_url = "https://example.com/tv-dashboard.html?theme=light&compact=1"
        blocks = na.convert_to_blocks(draft, source="🗽 美股与加密", us_embed_url=embed_url)
        self.assertEqual(blocks[0]["type"], "heading_1")
        self.assertEqual(_block_plain(blocks[0]), "📊 美股收盘 & 加密行情 · 2026-11-25")
        self.assertEqual(blocks[1]["type"], "toggle")
        self.assertEqual(_block_plain(blocks[1]), "📈 实时交互行情看板（点击展开）")
        children = blocks[1]["toggle"]["children"]
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0], {"object": "block", "type": "embed", "embed": {"url": embed_url}})
        self.assertEqual(blocks[2]["type"], "table")
        # 仅在美股收盘 H1 下插入一次，不在美股要闻 H1 下重复插入
        self.assertEqual(sum(1 for b in blocks if b["type"] == "toggle"), 1)


class TestExtractSummaryBySource(unittest.TestCase):
    def test_a_share_close_and_premarket_summary_no_mid_sentence_cut(self):
        close_doc = """<b>🇨🇳 A股收盘复盘 · 2026-11-27</b>
📊 <b>核心指数</b>：上证指数 3634.35 (-0.59%) | 创业板 2426.08 (-3.32%)
🧭 <b>宽度与情绪</b>：全市场 800 涨 / 4700 跌 — 普跌退潮
💰 <b>量能与资金</b>：沪深成交 15,200 亿 (-8.2%) — 缩量
<b>🔥 领涨/抗跌 Top 3 主线 & ❄️ 领跌 Top 3 主线</b>
<b>1. 食品饮料 (+2.15%)</b>：贵州茅台 (+2.15%) — 防御抗跌
<b>4. AI 算力 (-4.27%)</b>：中际旭创 (-4.27%) — 资金流出
<b>🎯 交易台风控</b>
· <b>信号灯与 Regime</b>：🔴 防守控仓 — 科技成长退潮
"""
        s = na.extract_summary(close_doc, source="🇨🇳 A股", report_type="收盘复盘")
        self.assertTrue(s.startswith("① 信号灯：🔴 防守承压\n② 核心指数："))
        self.assertIn("③ 量能与宽度：", s)
        self.assertIn("全市场 800 涨 / 4700 跌", s)
        self.assertIn("④ 板块轮动：领涨 食品饮料 (+2.15%) ｜ 领跌 AI 算力 (-4.27%)", s)

        premarket_doc = """<b>🌅 🇨🇳 A股开盘前瞻 · 2026-11-27</b>
🌍 <b>海外市场映射</b>：富时 A50 (-0.25%) | 纳指 (-0.39%)
📊 <b>前日 A 股收盘</b>：上证 3663.71 (-0.59%)
<b>⚡ 开盘前瞻三大核心看点</b>
· 海外科技映射承压，关注低波红利防守。
<b>🎯 早盘交易台风控</b>
· <b>信号灯与 Regime</b>：🔴 承压防守 — 谨慎追高
"""
        sp = na.extract_summary(premarket_doc, source="🇨🇳 A股", report_type="开盘前瞻")
        self.assertTrue(sp.startswith("① 早盘信号灯：🔴 防守承压\n② 海外映射："))
        self.assertIn("纳指 (-0.39%)", sp)

        close_mentioning_pre = close_doc + "\n· <b>👀 复盘</b>：今早开盘前瞻预警已兑现。\n"
        sc = na.extract_summary(close_mentioning_pre, source="🇨🇳 A股", report_type="收盘复盘")
        self.assertTrue(sc.startswith("① 信号灯：🔴 防守承压\n② 核心指数："))

    def test_ai_daily_and_github_and_builder_summary(self):
        ai_doc = """<b>📋 AI 产业日报 · 2026-11-14</b>

<b>⚡ 30秒速览</b>

- 事实一：指标提升 20%
- 事实二：成本下降 50%

<a href="https://example.com"><b>标题</b></a>
"""
        self.assertEqual(
            na.extract_summary(ai_doc, source="🤖 AI 产业日报"),
            "① 事实一：指标提升 20%\n② 事实二：成本下降 50%",
        )

        gh_doc = """<b>🐙 GitHub Trending</b>
<b>⚡ 30秒速览</b>
- 🛠️ <b>今日立即可用轮子</b>：foo/bar 好用

<b>🚀 一、GitHub 今日飙升榜</b>
"""
        self.assertEqual(
            na.extract_summary(gh_doc, source="🐙 GitHub & HN"),
            "① 🛠️ 今日立即可用轮子：foo/bar 好用",
        )

        builder_doc = """<b>🛠 AI Builder 日报 · 2026-11-14</b>

这批推文来自 2026-11-13 09:04 ~ 2026-11-14 05:19 UTC，今天主要讨论 Agent 基建。

<b>1. 硅谷 CEO 联署</b>

正文。
"""
        b_sum = na.extract_summary(builder_doc, source="🔥 X 热点 & AI Builder")
        self.assertEqual(b_sum, "① 硅谷 CEO 联署")
        self.assertNotIn("今天主要讨论 Agent 基建", b_sum)
        self.assertNotIn("这批推文来自", b_sum)

        builder_fullwidth_utc = """<b>🔥 X 热点 & AI Builder · 2026-11-13</b>

这批推文来自 2026-11-12 至 11-13（UTC），今天多位一线 Builder 集中探讨了 UI 重构。

<b>1. Vercel 探讨 UI 抽象</b>
"""
        b_fw = na.extract_summary(builder_fullwidth_utc, source="🔥 X 热点 & AI Builder")
        self.assertEqual(b_fw, "① Vercel 探讨 UI 抽象")
        self.assertNotIn("（UTC）", b_fw)

    def test_us_stock_combined_market_and_news_summary(self):
        us_doc = """<b>📊 美股收盘 & 加密行情 · 2026-11-14</b>
📈 <b>核心指数</b>：标普500 6012 (+0.42%) | 纳指 19100 (+0.65%)
🪙 <b>加密核心 24h</b>：BTC $91,200 (+2.1%) | ETH $3,150 (+1.4%)
🌡️ <b>加密情绪</b>：恐贪指数 72 (贪婪)
· <b>信号灯</b>：🟢 温和偏多 — 权重股轮动支撑

---

<b>📋 美股要闻 · 2026-11-14</b>

<b>⚡ 30秒速览</b>

- 要闻一：美联储会议纪要偏鸽
- 要闻二：科技巨头资本开支维持高位

<a href="https://cnbc.com/1"><b>详细标题</b></a>
"""
        us_sum = na.extract_summary(us_doc, source="🗽 美股与加密")
        self.assertTrue(us_sum.startswith("信号灯：🟢 偏多｜【美股盘面】"))
        self.assertIn("BTC $91,200 (+2.1%) (恐贪指数 72 (贪婪))", us_sum)
        self.assertIn("要闻一：美联储会议纪要偏鸽", us_sum)
        self.assertIn("要闻二：科技巨头资本开支维持高位", us_sum)

    def test_us_stock_upgraded_dashboard_tables_and_30s_summary(self):
        us_doc = """<b>📊 美股收盘 & 加密行情 · 2026-11-25</b>

📈 <b>核心指数</b>：标普 500 7,182.78 (-0.25%) | 纳斯达克 23,585.80 (-0.62%) | 道琼斯 50,182.95 (+0.33%) | 罗素 2000 2,704.06 (+0.71%) | 10 年期美债 4.864% (-3.8bp) | VIX 28.29 (+7.32%) | 美元指数 103.75 (+0.08%) | 伦敦金 (24h 实时) 3,573.28 (-0.22%) | 布伦特原油 (24h 实时) 95.34 (+0.77%) | 比特币 (24h 实时) $60,795.00 (+3.09%)
🧭 <b>市场宽度</b>：11 大板块 8 涨 3 跌 | 28 只核心权重 12 涨 16 跌 | 等权标普 (RSP) +0.83% (RSP-SPX 剪刀差 +1.08%) | 费城半导体 (SOX) -0.65% | 高收益债 (HYG) +0.12% — 广度明显修复
📐 <b>趋势与乖离率</b>：标普 500 🔴 空头排列 · MA5 乖离率 +0.58% · RSI(14)=38.2 (偏弱) · 布林 %B=0.18 (近下轨) | 纳斯达克 🔴 空头排列 · RSI(14)=35.6 — 短线近支撑区
🪙 <b>加密货币</b>：恐贪指数 11 (Extreme Fear) | 总市值 $2,111B (-0.33%) | BTC 市占率 57.9% | BTC $60,795.00 (+3.09%) | ETH $1,700.15 (+2.87%) | BNB $557.38 (+3.19%) | SOL $71.12 (+3.52%) | XRP $0.95 (+4.51%) | HYPE $61.71 (+5.15%)
📅 <b>Financial Events</b>：宏观日程：11-26 美国 Core PCE | 11-26 美国 GDP | 财报预告：12-01 BHP | 12-01 盘后 ★MRVL | 12-02 盘后 ★CRM
🍰 <b>AI 自选股</b>：29 只 10 涨 19 跌 | ⚡ 能源 -1.39% · 🔌 芯片 -2.10% · 🏗️ 基建 -1.45% · 🧠 模型 +0.32% · 🚀 应用 +0.85% | 最强 META (+3.40%) · 最弱 ORCL (-5.13%)

<b>🍰 AI 自选股明细</b>
⚡ <b>能源层（均值 -1.39%）</b>：CEG 235.28 (-3.90%) | VST 121.32 (+0.50%) | GEV 715.00 (-0.78%)
🔌 <b>芯片层（均值 -2.10%）</b>：NVDA 149.30 (-3.91%) | TSM 210.10 (-1.20%)
🏗️ <b>基础设施层（均值 -1.45%）</b>：VRT 173.37 (-0.26%) | ORCL 103.88 (-5.13%)
🧠 <b>模型层（均值 +0.32%）</b>：ANT 82.79 (+1.08%) | META 609.89 (+3.40%)
🚀 <b>应用层（均值 +0.85%）</b>：CRM 197.21 (+2.04%) | AAPL 355.58 (+0.43%)

<b>🎯 决策仪表盘 & 💡 分析师观点</b>
· <b>信号灯状态</b>：🟡 震荡分化 — 广度修复但三大指数空头排列

---

<b>📋 美股要闻 · 2026-11-25</b>

<b>⚡ 30秒速览</b>

- 美国拟对14个经济体加征新关税
- 纳指深V反弹收跌0.62%
"""
        blocks = na.convert_to_blocks(us_doc, source="🗽 美股与加密", us_embed_url="")
        tables = [b for b in blocks if b.get("type") == "table"]
        self.assertEqual(len(tables), 2)
        # 表1：主指标表（表头 + 6行指标，右侧单元格按 bullet 分区）
        t1_rows = tables[0]["table"]["children"]
        self.assertEqual(len(t1_rows), 7)
        t1_keys = ["".join(rt["text"]["content"] for rt in r["table_row"]["cells"][0]) for r in t1_rows[1:]]
        self.assertEqual(
            t1_keys,
            ["📈 核心指数", "🧭 市场宽度", "📐 趋势与乖离率", "🪙 加密货币", "📅 Financial Events", "🍰 AI 自选股"],
        )
        t1_c0_val = "".join(rt["text"]["content"] for rt in t1_rows[1]["table_row"]["cells"][1])
        self.assertIn("① 股指：", t1_c0_val)
        self.assertIn("\n② 利率与波动：", t1_c0_val)
        self.assertIn("\n③ 大宗与加密：", t1_c0_val)
        # 表2：独立 AI 自选股明细表（表头 + 5层，且 Ticker 自动加粗）
        t2_rows = tables[1]["table"]["children"]
        self.assertEqual(len(t2_rows), 6)
        t2_hdr = ["".join(rt["text"]["content"] for rt in c) for c in t2_rows[0]["table_row"]["cells"]]
        self.assertEqual(t2_hdr, ["AI 自选股层级", "成分股收盘表现"])
        t2_r1_cells = t2_rows[1]["table_row"]["cells"][1]
        bold_tickers = [rt["text"]["content"] for rt in t2_r1_cells if rt.get("annotations", {}).get("bold")]
        self.assertEqual(bold_tickers, ["CEG", "VST", "GEV"])

        t1_crypto_val = "".join(rt["text"]["content"] for rt in t1_rows[4]["table_row"]["cells"][1])
        self.assertIn("① 情绪与结构：", t1_crypto_val)
        self.assertIn("\n② 主流币 (24h)：", t1_crypto_val)
        self.assertNotIn("活跃币", t1_crypto_val)
        self.assertIn("HYPE $61.71", t1_crypto_val)

        us_sum = na.extract_summary(us_doc, source="🗽 美股与加密")
        self.assertTrue(us_sum.startswith("① 信号灯：🟡 震荡分化\n② 核心资产："))
        self.assertIn("标普 -0.25% ｜ 纳指 -0.62%", us_sum)
        self.assertIn("10Y 美债 4.864%", us_sum)
        self.assertIn("伦敦金 -0.22%", us_sum)
        self.assertIn("布油 +0.77%", us_sum)
        self.assertIn("BTC $60,795 (+3.09%) 恐贪 11", us_sum)
        self.assertIn("\n③ AI 自选股：应用领涨 (+0.85%)、芯片承压 (-2.10%)", us_sum)
        self.assertIn(
            "\n④ 近期预告：宏观/央行：11-26 美国核心 PCE 公布、美国 GDP 公布 ｜ 财报发布：12-01 BHP、盘后 ★MRVL、12-02 盘后 ★CRM",
            us_sum,
        )
        self.assertIn("\n⑤ 核心要闻：美国拟对 14 个经济体加征新关税 ｜ 纳指深 V 反弹收跌 0.62%", us_sum)

    def test_a_share_only_premarket_table_and_circled_summary(self):
        cn_pre = """<b>🌅 🇨🇳 A股开盘前瞻 · 2026-11-27</b>

🌍 <b>海外市场映射</b>：标普 500 (-0.25%) | 纳斯达克 (-0.62%) | 10 年期美债 4.864% (-3.8bp) | VIX 28.29 | 中概互联 (KWEB) (+0.85%) | 伦敦金 (24h 实时) 3,573.28 (-0.22%)
📊 <b>前日 A 股收盘</b>：上证指数 3,520.10 (+0.45%) | 深证成指 10,820.50 (+0.62%) | 创业板指 2,210.30 (+0.88%) | 两市成交 16,200.5 亿元 | 12 大主线 8 涨 4 跌
📐 <b>量化技术锚点</b>：上证 🟡 均线缠绕 · MA5 乖离率 +0.35% · MA200 3,410.0 (+3.2%/站上年线) · RSI(14)=52.1 · 布林 %B=0.58 | 创业板 🟢 多头排列 · RSI(14)=58.4 — 站稳年线偏强震荡
📅 <b>盘前宏观与事件</b>：今日 09:30 中国工业企业利润数据公布

<b>⚡ 开盘前瞻三大核心看点</b>
<b>1. 前日 A 股收盘复盘与主线延续性</b>
· 前日放量修复，AI 算力与机器人领涨。

<b>2. 收盘后至开盘前宏观政策与行业催化</b>
· 央行开展逆回购呵护流动性。

<b>3. 海外市场与产业链映射</b>
· 美股应用软件抗跌而芯片承压，关注 A 股应用与国产替代分化。

<b>🎯 早盘决策仪表盘 & 💡 策略师观点（09:15–10:00 盯盘）</b>
· <b>早盘信号灯</b>：🟡 平开分化 — 海外科技偏弱但国内量能支撑
· <b>👀 早盘重点关注</b>：AI 应用与国产半导体设备
"""
        blocks = na.convert_to_blocks(cn_pre, source="🇨🇳 A股", cn_embed_url="")
        self.assertEqual(blocks[0]["type"], "heading_1")
        tables = [b for b in blocks if b["type"] == "table"]
        self.assertEqual(len(tables), 1)
        rows = tables[0]["table"]["children"]
        self.assertEqual(len(rows), 5)
        overseas_cell = "".join(rt["text"]["content"] for rt in rows[1]["table_row"]["cells"][1])
        self.assertIn("① 中国资产与汇率：", overseas_cell)
        self.assertIn("\n② 美股与产业链：", overseas_cell)
        self.assertIn("\n③ 利率与跨资产：", overseas_cell)
        tech_cell = "".join(rt["text"]["content"] for rt in rows[3]["table_row"]["cells"][1])
        self.assertIn("① 上证：", tech_cell)
        self.assertIn("\n② 创业板：", tech_cell)
        self.assertIn("\n③ 技术判定：", tech_cell)

        summary = na.extract_summary(cn_pre, source="🇨🇳 A股", report_type="开盘前瞻")
        self.assertTrue(summary.startswith("① 早盘信号灯：🟡 震荡分化\n② 海外映射："))
        self.assertIn("\n③ 前日收盘：", summary)
        self.assertIn("\n④ 盘前核心：", summary)
        self.assertNotIn("前日 A 股收盘复盘与主线延续性", summary)
        self.assertEqual(na.build_clean_title("🇨🇳 A股", "2026-11-27", "开盘前瞻"), "2026-11-27 A股开盘前瞻")

    def test_us_quant_upgraded_fields_and_signal_regime_parsing(self):
        doc = """<b>📊 美股收盘 & 加密行情 · 2026-11-25</b>

📈 <b>核心指数</b>：标普 500 7,182.78 (-0.25% · 振幅 3.29% · CLV 0.93) | 纳斯达克 23,585.80 (-0.62% · 振幅 4.40%) | 2 年期美债 4.65% (-2.1bp) | 10 年期美债 4.864% (-3.8bp) | 2s10s +21.4bp | VIX 26.78 (-5.34%) | VIX/VIX3M 1.02 (倒挂) | 伦敦金 (24h 实时) 3,573.28 (-0.22%) | 布伦特原油 (24h 实时) 95.32 (+0.75%) | 比特币 (24h 实时) $60,919.00 (+2.98%)
🧭 <b>宽度与信用</b>：11 大板块 8 涨 3 跌 | 30 只均衡权重 17 涨 13 跌 | 久期中性信用 (HYG-IEI -0.12%) — 广度修复但信用利差微扩
📐 <b>趋势与波动率</b>：标普 500 🔴 中期空头 · Z=-1.15σ | 罗素 2000(IWM) 🟡 中期修复 — 高波筑底
🪙 <b>加密货币</b>：恐贪指数 11 (Extreme Fear) | 总市值 $2,111B (-0.11%·口径延迟) | 永续杠杆 BTC +5.03%/OI +3.91% | BTC $60,919.00 (+2.98%) | ETH $1,698.93 (+2.41%)
📅 <b>Financial Events</b>：当日宏观实际：⚠️ 11-26 感恩节休市 | 宏观日程：12-02 ISM 制造业 PMI | 财报预告：12-01 盘后 ★MRVL

<b>🎯 交易台风控与执行框架</b>
· <b>信号灯与 Regime</b>：🟡 震荡分化 — VIX/VIX3M 倒挂

<b>🔥 领涨/抗跌 Top 3 板块 & ❄️ 领跌 Top 3 板块</b>
<b>1. 原材料 (XLB) (+2.07%)</b>：SHW (+2.40%)、NEM (+2.02%)、APD (+1.84%) — 随 10Y 下行高低切换，未见个股独立消息催化
"""
        blocks = na.convert_to_blocks(doc, source="🗽 美股与加密", us_embed_url="")
        # 紧凑单行板块点评不应被提升为巨型 heading_3
        self.assertFalse(any(b["type"] == "heading_3" and "未见个股独立消息催化" in _block_plain(b) for b in blocks))
        t = next(b for b in blocks if b["type"] == "table")
        rows = t["table"]["children"]
        idx_cell = "".join(rt["text"]["content"] for rt in rows[1]["table_row"]["cells"][1])
        self.assertIn("2s10s +21.4bp", idx_cell)
        self.assertIn("VIX/VIX3M 1.02", idx_cell)
        crypto_cell = "".join(rt["text"]["content"] for rt in rows[4]["table_row"]["cells"][1])
        self.assertIn("② 永续杠杆：", crypto_cell)
        self.assertIn("③ 主流币 (24h)：", crypto_cell)
        ev_cell = "".join(rt["text"]["content"] for rt in rows[5]["table_row"]["cells"][1])
        self.assertIn("① 当日实际与休市：", ev_cell)
        us_sum = na.extract_summary(doc, source="🗽 美股与加密")
        self.assertTrue(us_sum.startswith("① 信号灯：🟡 震荡分化\n② 核心资产：标普 -0.25% ｜ 纳指 -0.62%"))
        self.assertIn("伦敦金 -0.22%", us_sum)

    def test_us_summary_upcoming_events_chinese_dates_dot_sep_no_ellipsis(self):
        doc = """<b>📊 美股收盘 & 加密行情 · 2026-12-11</b>
📈 <b>核心指数</b>：标普 500 7,066.17 (+0.28%) | 纳斯达克 23,587.962 (+1.09%) | 10 年期美债 4.895% (-3.4bp) | VIX 23.25 (-11.36%) | 伦敦金 (24h 实时) 3,729.54 (UNCH) | 布伦特原油 (24h 实时) 84.77 (UNCH) | 比特币 (24h 实时) $47,376.00 (+0.68%)
📅 <b>Financial Events</b>：当日宏观实际：美国 11 月核心 CPI 环比 0.2% · 30 年期美债拍卖 5.300% | 宏观日程：12 月 16 日 FOMC 票委 Bowman 讲话 · 美国 PPI (前值 0.3%) · FOMC 票委 Williams 讲话 | 财报预告：12 月 14 日盘后 ★ORCL ($293B) · 12 月 15 日 BHP ($190B) · 12 月 17 日盘前 ACN ($161B) / CTAS ($87B) · 12 月 17 日盘后 ★MU ($804B) / NKE ($51B)
<b>🚦 状态定档与观察标尺</b>
· <b>信号灯与 Regime</b>：🔴 防守观察 — 得分 -4
"""
        us_sum = na.extract_summary(doc, source="🗽 美股与加密")
        ev_line = next(line for line in us_sum.splitlines() if "近期预告：" in line)
        self.assertIn("宏观/央行：", ev_line)
        self.assertIn("财报发布：", ev_line)
        self.assertIn("美国 PPI 公布", ev_line)
        self.assertIn("★ORCL", ev_line)
        self.assertIn("★MU", ev_line)
        self.assertNotIn("…", ev_line)
        self.assertNotIn("...", ev_line)
        self.assertNotIn("30 年期美债拍卖", ev_line)

    def test_heading_instructions_stripped_in_notion_feishu_and_prompts(self):
        import bot_utils

        draft = """<b>📊 美股收盘 & 加密行情 · 2026-12-11</b>

<b>🚦 状态定档与观察标尺（≤ 160 字 · 禁止仓位比例与下单指令）</b>
· <b>信号灯与 Regime</b>：🔴 防守观察 — 得分 -4
· <b>📏 客观价位标尺</b>：标普 支撑 6,977.5(下轨) → 现价 7,066.2 → 阻力 7,267.5(MA20) / 7,374.1(年线) / 7,509.7(MA50)

<b>⚡ 焦点异动个股（不重复上方板块 Top 3 已详述标的 · 仅列硬催化或 |涨跌幅| ≥ 2.5% 核心标的）</b>
· <b>CRWV (-7.24%)</b> — 评级下调。
"""
        blocks = na.convert_to_blocks(draft, source="🗽 美股与加密", us_embed_url="")
        h2_texts = [_block_plain(b) for b in blocks if b["type"] == "heading_2"]
        self.assertEqual(h2_texts, ["🚦 状态定档与观察标尺", "⚡ 焦点异动个股"])
        bullets = [_block_plain(b) for b in blocks if b["type"] == "bulleted_list_item"]
        self.assertTrue(any(b.startswith("📏 客观价位标尺：标普 支撑 6,977.5") for b in bullets))

        feishu_lines = bot_utils.html_to_lark_md(draft)
        self.assertIn("**🚦 状态定档与观察标尺**", feishu_lines)
        self.assertIn("**⚡ 焦点异动个股**", feishu_lines)
        self.assertFalse(any("禁止仓位比例" in ln or "不重复上方" in ln for ln in feishu_lines))

        # Preserve legitimate date parentheticals on A-share close headings
        cn_draft = "<b>🚦 状态定档与观察标尺（12 月 14 日 周一 · ≤ 160 字 · 禁止仓位比例与下单指令）</b>\n"
        cn_blocks = na.convert_to_blocks(cn_draft, source="🇨🇳 A股", cn_embed_url="")
        self.assertEqual(_block_plain(cn_blocks[0]), "🚦 状态定档与观察标尺（12 月 14 日 周一）")

        # Legacy multiline ruler lines under an empty "📏 客观价位标尺：" bullet fold inline cleanly
        legacy_ruler = (
            "<b>📊 美股收盘 & 加密行情 · 2026-12-09</b>\n"
            "<b>🚦 状态定档与观察标尺</b>\n"
            "· <b>📏 客观价位标尺</b>：\n"
            "标普：7,006.2 下轨 → 7,322.5 MA20\n"
            "纳指：23,025.6 下轨 → 24,305.8 MA20\n"
            "罗素 2000(IWM)：260.5 下轨 → 272.0 MA20\n"
        )
        legacy_blocks = na.convert_to_blocks(legacy_ruler, source="🗽 美股与加密", us_embed_url="")
        legacy_bullets = [_block_plain(b) for b in legacy_blocks if b["type"] == "bulleted_list_item"]
        self.assertEqual(len(legacy_bullets), 1)
        self.assertIn("标普：7,006.2", legacy_bullets[0])
        self.assertIn(" | 纳指：23,025.6", legacy_bullets[0])
        self.assertIn(" | 罗素 2000", legacy_bullets[0])
        self.assertFalse(any(b["type"] == "paragraph" for b in legacy_blocks))

        # Verify tracked market prompts never bake agent constraints into <b>...</b> output headings
        repo_root = SHARED_DIR.parent
        for rel in (
            "us stock bot/prompt_market.md",
            "a-share-bot/prompt_premarket.md",
            "a-share-bot/prompt_close.md",
        ):
            text = (repo_root / rel).read_text(encoding="utf-8")
            for ln in text.splitlines():
                s = ln.strip()
                if s.startswith("<b>") and s.endswith("</b>"):
                    self.assertNotIn("禁止仓位", s, msg=f"Leaked instruction in {rel}: {s}")
                    self.assertNotIn("不重复上方", s, msg=f"Leaked instruction in {rel}: {s}")
                    self.assertNotIn("≤ 160", s, msg=f"Leaked instruction in {rel}: {s}")
                    self.assertNotIn("≤ 150", s, msg=f"Leaked instruction in {rel}: {s}")


class TestArchiveToNotionHttp(unittest.TestCase):
    def test_missing_api_key_returns_false_without_network(self):
        with patch.object(na, "get_notion_api_key", return_value=""), patch(
            "requests.Session.request"
        ) as mock_req:
            ok, msg = na.archive_to_notion("hello", "🤖 AI 产业日报", date_str="2026-11-14")
        self.assertFalse(ok)
        self.assertIn("NOTION_ARCHIVE_API_KEY", msg)
        mock_req.assert_not_called()

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value=""
        ), patch("requests.Session.request") as mock_req2:
            ok2, msg2 = na.archive_to_notion("hello", "🤖 AI 产业日报", date_str="2026-11-14")
        self.assertFalse(ok2)
        self.assertIn("NOTION_ARCHIVE_DATABASE_ID", msg2)
        mock_req2.assert_not_called()

    def test_single_chunk_post_properties_and_http_400(self):
        query_empty = MagicMock(status_code=200)
        query_empty.json.return_value = {"results": []}
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = {"id": "1234-5678", "url": "https://notion.so/12345678"}

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=[query_empty, ok_resp]) as mock_req, patch(
            "subprocess.run", side_effect=AssertionError("curl must not run")
        ):
            ok, url = na.archive_to_notion(
                "<b>📋 AI 产业日报 · 2026-11-14</b>\n\n<a href=\"https://a.com\"><b>头条</b></a>\n\n⭐⭐⭐⭐⭐ #AI\n\n📄 The Details：\n细节。",
                "🤖 AI 产业日报",
                date_str="2026-11-14",
            )
        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/12345678")
        self.assertEqual(mock_req.call_count, 2)
        self.assertEqual(
            mock_req.call_args_list[0].args[:2],
            ("POST", "https://api.notion.com/v1/databases/test-db-id/query"),
        )
        kwargs = mock_req.call_args_list[1].kwargs
        props = kwargs["json"]["properties"]
        self.assertEqual(props["日期"]["date"]["start"], "2026-11-14")
        self.assertEqual(props["周次"]["select"]["name"], "2026-W46")
        self.assertEqual(props["信源"]["select"]["name"], "🤖 AI 产业日报")
        self.assertEqual(props["类型"]["select"]["name"], "日报")
        self.assertEqual(props["标题"]["title"][0]["text"]["content"], "2026-11-14 AI 产业日报")

        bad_resp = MagicMock(status_code=400, text="validation error")
        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=[query_empty, bad_resp]):
            ok2, msg2 = na.archive_to_notion("body", "🤖 AI 产业日报", date_str="2026-11-14")
        self.assertFalse(ok2)
        self.assertIn("HTTP 400", msg2)

    def test_gt_90_blocks_splits_post_and_patch(self):
        draft = "\n\n".join(f"第 {n} 段测试文本" for n in range(1, 106))
        query_empty = MagicMock(status_code=200)
        query_empty.json.return_value = {"results": []}
        resp_post = MagicMock(status_code=200)
        resp_post.json.return_value = {"id": "page-abc", "url": "https://notion.so/pageabc"}
        resp_patch = MagicMock(status_code=200)
        resp_patch.json.return_value = {"results": []}

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=[query_empty, resp_post, resp_patch]) as mock_req, patch(
            "time.sleep"
        ):
            ok, url = na.archive_to_notion(draft, "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/pageabc")
        self.assertEqual(mock_req.call_count, 3)
        self.assertEqual(
            mock_req.call_args_list[0].args[:2],
            ("POST", "https://api.notion.com/v1/databases/test-db-id/query"),
        )
        self.assertEqual(mock_req.call_args_list[1].args[:2], ("POST", "https://api.notion.com/v1/pages"))
        self.assertEqual(len(mock_req.call_args_list[1].kwargs["json"]["children"]), 80)
        self.assertEqual(
            mock_req.call_args_list[2].args[:2],
            ("PATCH", "https://api.notion.com/v1/blocks/page-abc/children"),
        )
        self.assertEqual(len(mock_req.call_args_list[2].kwargs["json"]["children"]), 25)

    def test_upsert_updates_in_place_preserving_page_id_and_archiving_dups(self):
        calls = []

        def fake_req(method, url, **kwargs):
            calls.append((method, url, kwargs.get("json")))
            resp = MagicMock(status_code=200)
            if url.endswith("/query"):
                resp.json.return_value = {
                    "results": [
                        {"id": "page-new", "url": "https://notion.so/pagenew", "archived": False},
                        {"id": "page-old-dup", "url": "https://notion.so/pagedup", "archived": False},
                    ]
                }
            elif method == "GET" and "/blocks/page-new/children" in url:
                if "start_cursor=c2" not in url:
                    resp.json.return_value = {
                        "results": [{"id": "old-blk-1"}],
                        "has_more": True,
                        "next_cursor": "c2",
                    }
                else:
                    resp.json.return_value = {
                        "results": [{"id": "old-blk-2"}],
                        "has_more": False,
                        "next_cursor": None,
                    }
            elif method == "PATCH" and url.endswith("/blocks/page-new/children"):
                resp.json.return_value = {"results": [{"id": "new-blk-1"}]}
            elif method == "DELETE" and url.endswith("/blocks/old-blk-2"):
                # Verify harmless 404/already archived handling on second old block
                resp = MagicMock(status_code=404, text='{"code": "object_not_found"}')
            else:
                resp.json.return_value = {"id": "page-new"}
            return resp

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=fake_req), patch("time.sleep"):
            ok, url = na.archive_to_notion("新段落内容", "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/pagenew")
        endpoints = [(m, u) for m, u, _ in calls]
        self.assertFalse(any(m == "POST" and u.endswith("/v1/pages") for m, u in endpoints))
        patch_children_idx = endpoints.index(("PATCH", "https://api.notion.com/v1/blocks/page-new/children"))
        del1_idx = endpoints.index(("DELETE", "https://api.notion.com/v1/blocks/old-blk-1"))
        del2_idx = endpoints.index(("DELETE", "https://api.notion.com/v1/blocks/old-blk-2"))
        self.assertLess(patch_children_idx, del1_idx)
        self.assertLess(patch_children_idx, del2_idx)
        self.assertIn(
            ("PATCH", "https://api.notion.com/v1/pages/page-old-dup", {"archived": True}),
            calls,
        )

    def test_retries_http_429_respecting_retry_after(self):
        query_empty = MagicMock(status_code=200)
        query_empty.json.return_value = {"results": []}
        rate_limited = MagicMock(status_code=429, headers={"Retry-After": "2"}, text="rate_limited")
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = {"id": "page-429", "url": "https://notion.so/page429"}

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=[query_empty, rate_limited, ok_resp]) as mock_req, patch(
            "time.sleep"
        ) as mock_sleep:
            ok, url = na.archive_to_notion("正文", "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/page429")
        self.assertEqual(mock_req.call_count, 3)
        mock_sleep.assert_called_once_with(2.0)

    def test_append_chunk_failure_returns_false_and_preserves_old_blocks_on_update(self):
        draft_120 = "\n\n".join(f"第 {n} 段测试内容" for n in range(1, 121))

        # Case 1: Create path where chunk 2 (>90) hits persistent 500 -> returns False
        create_calls = []

        def fake_create_fail(method, url, **kwargs):
            create_calls.append((method, url))
            if url.endswith("/query"):
                r = MagicMock(status_code=200)
                r.json.return_value = {"results": []}
                return r
            if method == "POST" and url.endswith("/v1/pages"):
                r = MagicMock(status_code=200)
                r.json.return_value = {"id": "page-create", "url": "https://notion.so/pagecreate"}
                return r
            return MagicMock(status_code=500, text="server error")

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=fake_create_fail), patch("time.sleep"):
            ok_c, msg_c = na.archive_to_notion(draft_120, "🤖 AI 产业日报", date_str="2026-11-14")
        self.assertFalse(ok_c)
        self.assertIn("后续区块追加失败", msg_c)
        # Chunk 2 retried 4 times
        self.assertEqual(sum(1 for m, u in create_calls if m == "PATCH" and "/blocks/" in u), 4)

        # Case 2: Update path where chunk 1 succeeds and chunk 2 returns 400 -> rolls back chunk 1, keeps old-1
        update_calls = []
        chunk_idx = 0

        def fake_update_fail(method, url, **kwargs):
            nonlocal chunk_idx
            update_calls.append((method, url))
            r = MagicMock(status_code=200)
            if url.endswith("/query"):
                r.json.return_value = {"results": [{"id": "page-upd", "url": "https://notion.so/pageupd"}]}
                return r
            if method == "GET":
                r.json.return_value = {"results": [{"id": "old-keep-1"}], "has_more": False}
                return r
            if method == "PATCH" and url.endswith("/v1/pages/page-upd"):
                r.json.return_value = {"id": "page-upd"}
                return r
            if method == "PATCH" and url.endswith("/v1/blocks/page-upd/children"):
                chunk_idx += 1
                if chunk_idx == 1:
                    r.json.return_value = {"results": [{"id": "new-partial-1"}]}
                    return r
                return MagicMock(status_code=400, text="invalid block")
            r.json.return_value = {}
            return r

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=fake_update_fail), patch("time.sleep"):
            ok_u, msg_u = na.archive_to_notion(draft_120, "🤖 AI 产业日报", date_str="2026-11-14")
        self.assertFalse(ok_u)
        self.assertIn("更新追加区块失败", msg_u)
        self.assertIn(("DELETE", "https://api.notion.com/v1/blocks/new-partial-1"), update_calls)
        self.assertNotIn(("DELETE", "https://api.notion.com/v1/blocks/old-keep-1"), update_calls)

    def test_curl_fallback_parses_headers_for_bodyless_get_and_delete(self):
        curl_steps = []

        def fake_curl(cmd, input=None, encoding=None, capture_output=None, timeout=None):
            method = cmd[cmd.index("-X") + 1]
            self.assertEqual(encoding, "utf-8")
            url = cmd[cmd.index("--") + 1]
            hdr_file = Path(cmd[cmd.index("-D") + 1])
            has_body = "--data-binary" in cmd
            curl_steps.append((method, url, has_body))

            # Query: return 1 existing page
            if url.endswith("/query"):
                hdr_file.write_text("HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 200\r\n\r\n", encoding="utf-8")
                return MagicMock(
                    returncode=0,
                    stdout=json.dumps({"results": [{"id": "p-curl", "url": "https://notion.so/pcurl"}]}) + "\n200",
                    stderr="",
                )
            # First GET returns proxy CONNECT + 429 Retry-After: 1; second GET succeeds bodyless
            if method == "GET":
                get_count = sum(1 for m, _, _ in curl_steps if m == "GET")
                if get_count == 1:
                    hdr_file.write_text(
                        "HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 429 \r\nretry-after: 1\r\n\r\n",
                        encoding="utf-8",
                    )
                    return MagicMock(returncode=0, stdout='{"message":"rate_limited"}\n429', stderr="")
                hdr_file.write_text("HTTP/2 200\r\n\r\n", encoding="utf-8")
                return MagicMock(
                    returncode=0,
                    stdout=json.dumps({"results": [{"id": "old-c1"}], "has_more": False}) + "\n200",
                    stderr="",
                )
            hdr_file.write_text("HTTP/2 200\r\n\r\n", encoding="utf-8")
            return MagicMock(returncode=0, stdout=json.dumps({"results": [{"id": "new-c1"}]}) + "\n200", stderr="")

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=("http://127.0.0.1:1082", "")
        ), patch("os.path.exists", return_value=True), patch(
            "requests.Session.request", side_effect=na.requests.RequestException("LibreSSL EOF")
        ), patch("subprocess.run", side_effect=fake_curl), patch("time.sleep") as mock_sleep:
            ok, url = na.archive_to_notion("正文", "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/pcurl")
        # Both GET and DELETE ran bodyless via curl, and GET 429 slept 1.0s
        self.assertIn(("GET", "https://api.notion.com/v1/blocks/p-curl/children?page_size=100", False), curl_steps)
        self.assertIn(("DELETE", "https://api.notion.com/v1/blocks/old-c1", False), curl_steps)
        mock_sleep.assert_any_call(1.0)

    def test_overwrite_deletes_old_blocks_concurrently_and_closes_session(self):
        old_blocks = [{"id": f"old-blk-{i}"} for i in range(1, 9)]
        delete_lock = threading.Lock()
        deleted_ids = []

        def fake_req(method, url, **kwargs):
            r = MagicMock(status_code=200)
            if url.endswith("/query"):
                r.json.return_value = {
                    "results": [{"id": "page-conc", "url": "https://notion.so/pageconc", "archived": False}]
                }
            elif method == "GET" and "/blocks/page-conc/children" in url:
                r.json.return_value = {"results": old_blocks, "has_more": False}
            elif method == "PATCH" and url.endswith("/v1/pages/page-conc"):
                r.json.return_value = {"id": "page-conc"}
            elif method == "PATCH" and url.endswith("/v1/blocks/page-conc/children"):
                r.json.return_value = {"results": [{"id": "new-blk-1"}]}
            elif method == "DELETE":
                blk_id = url.rsplit("/", 1)[-1]
                with delete_lock:
                    deleted_ids.append(blk_id)
                if blk_id == "old-blk-3":
                    return MagicMock(status_code=404, text='{"code": "object_not_found"}')
                r.json.return_value = {"id": blk_id}
            else:
                r.json.return_value = {}
            return r

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch("bot_utils.resolve_proxy", return_value=(None, "")), patch(
            "requests.Session.request", side_effect=fake_req
        ), patch.object(na.requests.Session, "close", autospec=True) as mock_close, patch("time.sleep"):
            ok, url = na.archive_to_notion("更新后正文", "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/pageconc")
        self.assertEqual(sorted(deleted_ids), sorted(b["id"] for b in old_blocks))
        self.assertGreaterEqual(mock_close.call_count, 1)

    def test_post_page_read_timeout_requeries_before_recreating(self):
        calls = []

        def fake_req(method, url, **kwargs):
            calls.append((method, url))
            if url.endswith("/query"):
                q_count = sum(1 for _, u in calls if u.endswith("/query"))
                r = MagicMock(status_code=200)
                if q_count == 1:
                    r.json.return_value = {"results": []}
                else:
                    r.json.return_value = {
                        "results": [{"id": "page-created-on-timeout", "url": "https://notion.so/pagecreated"}]
                    }
                return r
            if method == "POST" and url.endswith("/v1/pages"):
                raise na.requests.exceptions.ReadTimeout("timed out after server accepted POST")
            raise AssertionError(f"Unexpected call: {method} {url}")

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch("bot_utils.resolve_proxy", return_value=(None, "")), patch(
            "requests.Session.request", side_effect=fake_req
        ), patch("subprocess.run", side_effect=AssertionError("curl must not run on ReadTimeout")), patch("time.sleep"):
            ok, url = na.archive_to_notion("新页面正文", "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/pagecreated")
        self.assertEqual(sum(1 for m, u in calls if m == "POST" and u.endswith("/v1/pages")), 1)
        self.assertEqual(sum(1 for m, u in calls if m == "POST" and u.endswith("/query")), 2)

    def test_malformed_json_response_returns_clean_false_tuple(self):
        bad_json_resp = MagicMock(status_code=200, text="{truncated-json")
        bad_json_resp.json.side_effect = json.JSONDecodeError("Expecting property name", "{truncated-json", 1)

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch("bot_utils.resolve_proxy", return_value=(None, "")), patch(
            "requests.Session.request", return_value=bad_json_resp
        ):
            ok, msg = na.archive_to_notion("正文", "🤖 AI 产业日报", date_str="2026-11-14")

        self.assertFalse(ok)
        self.assertIn("JSON", msg)


class TestTableFitWidth(unittest.TestCase):
    def test_build_fit_width_updates_handles_cn_dual_tables_and_idempotency(self):
        md_two = (
            "# 复盘\n"
            '<table header-row="true">\n<tr>\n<td>**指标维度**</td>\n<td>**核心数据与状态**</td>\n</tr>\n'
            '<tr>\n<td>**📊 核心指数**</td>\n<td>上证指数 3655.83 (-0.67%) \\| 创业板 2509.43 (-2.44%)</td>\n</tr>\n</table>\n'
            '<table header-row="true">\n<colgroup>\n<col width="320">\n<col width="320">\n</colgroup>\n'
            '<tr>\n<td>**指标维度**</td>\n<td>**核心数据与状态**</td>\n</tr>\n'
            '<tr>\n<td>**📊 核心指数**</td>\n<td>恒生指数 23981.00 (-1.38%) \\| 恒生科技 3925.62 (-2.52%)</td>\n</tr>\n</table>\n'
        )
        updates = na._build_fit_width_updates(md_two)
        self.assertEqual(len(updates), 2)
        for u in updates:
            self.assertIn('<table fit-page-width="true" header-row="true">', u["new_str"])
            self.assertIn('<colgroup>\n<col width="196">\n<col width="512">\n</colgroup>', u["new_str"])

        # Re-running on updated markdown is idempotent
        updated_md = md_two
        for u in updates:
            updated_md = updated_md.replace(u["old_str"], u["new_str"], 1)
        self.assertEqual(na._build_fit_width_updates(updated_md), [])

        # Three-column table splits 708px evenly
        md_three = '<table header-row="true">\n<tr><td>A</td><td>B</td><td>C</td></tr>\n</table>'
        u3 = na._build_fit_width_updates(md_three)
        self.assertEqual(len(u3), 1)
        self.assertIn('<col width="236">\n<col width="236">\n<col width="236">', u3[0]["new_str"])

    def test_archive_to_notion_applies_fit_width_only_when_tables_present(self):
        table_draft = (
            "<b>📊 美股收盘 & 加密行情 · 2026-11-14</b>\n\n"
            "📈 <b>核心指数</b>：标普500 6012 (+0.42%) | 纳指 19100 (+0.65%)\n"
            "🪙 <b>加密核心 24h</b>：BTC $91,200 (+2.1%)"
        )
        calls = []

        def fake_req(method, url, **kwargs):
            calls.append((method, url, dict(kwargs.get("headers") or {}), kwargs.get("json")))
            r = MagicMock(status_code=200)
            if url.endswith("/query"):
                r.json.return_value = {"results": []}
            elif method == "POST" and url.endswith("/v1/pages"):
                r.json.return_value = {"id": "page-tbl", "url": "https://notion.so/pagetbl"}
            elif method == "GET" and url.endswith("/v1/pages/page-tbl/markdown"):
                r.json.return_value = {
                    "markdown": '<table header-row="true">\n<tr><td>**指标维度**</td><td>**核心数据与状态**</td></tr>\n'
                    '<tr><td>**📈 核心指数**</td><td>标普500 6012 (+0.42%) \\| 纳指 19100 (+0.65%)</td></tr>\n</table>'
                }
            elif method == "PATCH" and url.endswith("/v1/pages/page-tbl/markdown"):
                r.json.return_value = {"markdown": "ok"}
            else:
                return MagicMock(status_code=500, text="unexpected")
            return r

        with patch.object(na, "get_notion_api_key", return_value="secret_test"), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch(
            "bot_utils.resolve_proxy", return_value=(None, "")
        ), patch("requests.Session.request", side_effect=fake_req), patch("time.sleep"):
            ok, url = na.archive_to_notion(table_draft, "🗽 美股与加密", date_str="2026-11-14")

        self.assertTrue(ok)
        self.assertEqual(url, "https://notion.so/pagetbl")
        md_calls = [(m, u, h, j) for m, u, h, j in calls if u.endswith("/markdown")]
        self.assertEqual(len(md_calls), 2)
        self.assertEqual(md_calls[0][0], "GET")
        self.assertEqual(md_calls[0][2].get("Notion-Version"), na.NOTION_MARKDOWN_VERSION)
        self.assertEqual(md_calls[1][0], "PATCH")
        self.assertEqual(md_calls[1][2].get("Notion-Version"), na.NOTION_MARKDOWN_VERSION)
        cu = md_calls[1][3]["update_content"]["content_updates"]
        self.assertEqual(len(cu), 1)
        self.assertIn('<col width="196">\n<col width="512">', cu[0]["new_str"])


class TestNotionStructurePolish(unittest.TestCase):
    def test_x_builder_unified_source_extracts_30s_summary_without_fluff_and_prose_body(self):
        self.assertEqual(
            na.build_clean_title("🔥 X 热点 & AI Builder", "2026-12-01"),
            "2026-12-01 X 热点 & AI Builder",
        )
        # 1. 带显式 30秒速览 + 整段正文（新版格式）：30秒速览仅保留重点要点，正文跳过 30秒速览直接从 H2 开始
        draft_v2 = (
            "<b>🔥 X 热点 & AI Builder · 2026-12-01</b>\n\n"
            "<b>⚡ 30秒速览</b>\n\n"
            "- Dario Amodei 主张立法限制 AI 递归自我改进速度\n"
            "- Hugging Face 放出 Inkling-2-Mini 的 Pi 适配版，解题提速超一倍\n\n"
            '<b>1.</b> <a href="https://x.com/a/status/1"><b>Dario Amodei 主张立法限制 AI 递归自我改进速度</b></a>\n'
            "Anthropic CEO Dario Amodei 在新政策长文中提出五条立法原则。\n"
            "@esrtweet 质疑既有厂商会借监管筑起准入壁垒。\n\n"
            '<b>2.</b> <a href="https://x.com/b/status/2"><b>Hugging Face 放出 Inkling-2-Mini 的 Pi 适配版</b></a>\n'
            "Hugging Face CEO Clément Delangue 分享了 Terminal-Bench 2.1 的 25 分钟实测结果。\n"
        )
        sm2 = na.extract_summary(draft_v2, source="🔥 X 热点 & AI Builder")
        self.assertTrue(sm2.startswith("① Dario Amodei 主张立法限制"))
        self.assertIn("② Hugging Face 放出 Inkling-2-Mini", sm2)
        self.assertNotIn("新政策长文中提出", sm2)
        blocks2 = na.convert_to_blocks(draft_v2, source="🔥 X 热点 & AI Builder")
        self.assertEqual(blocks2[0]["type"], "heading_2")
        self.assertIn("1. Dario Amodei", _block_plain(blocks2[0]))
        self.assertEqual(blocks2[1]["type"], "paragraph")
        self.assertIn("Anthropic CEO Dario Amodei", _block_plain(blocks2[1]))
        self.assertFalse(any("30秒速览" in _block_plain(b) for b in blocks2))

        # 2. 旧版兜底（无显式 30秒速览、带开篇时间导语）：也不再把导语塞进 30秒速览
        legacy = (
            "<b>🔥 X 热点 & AI Builder · 2026-11-29</b>\n\n"
            "本期来自自建 X List，推文发布于 2026-11-28 07:41 ~ 2026-11-29 04:13 UTC，三条主线交锋激烈。\n\n"
            '<b>1.</b> <a href="https://x.com/a/status/1"><b>实测反转争议</b></a>\n'
            "👤 Replit CEO（@amasad）｜🔥 5584 赞 · 💬 252 评\n"
            "· <b>这帖在聊啥</b>：测试内容。\n"
        )
        sm_legacy = na.extract_summary(legacy, source="🔥 X 热点 & AI Builder")
        self.assertEqual(sm_legacy, "① 实测反转争议")
        self.assertNotIn("UTC", sm_legacy)
        self.assertNotIn("自建 X List", sm_legacy)
        blocks_legacy = na.convert_to_blocks(legacy, source="🔥 X 热点 & AI Builder")
        self.assertEqual(blocks_legacy[0]["type"], "heading_2")
        self.assertEqual(blocks_legacy[1]["type"], "paragraph")
        self.assertEqual(blocks_legacy[1]["paragraph"]["rich_text"][0]["annotations"].get("color"), "gray")

    def test_github_merges_adjacent_scene_and_advice_into_single_gray_line(self):
        draft = (
            "<b>🐙 GitHub Trending & Hacker News 早报 · 2026-11-29</b>\n\n"
            "<b>🚀 一、GitHub 今日新星榜（Daily 新面孔）</b>\n"
            '<b>1.</b> <a href="https://github.com/foo/bar"><b>foo/bar</b></a>（Python · ★ 1,000）\n'
            "🏷️ <b>场景定位</b>：#个人Agent\n"
            "🛠️ <b>适用建议</b>：直接可用\n"
            "· <b>它是干嘛的</b>：自动化助手。\n"
        )
        blocks = na.convert_to_blocks(draft, source="🐙 GitHub & HN")
        self.assertEqual(blocks[1]["type"], "heading_3")
        self.assertEqual(blocks[2]["type"], "paragraph")
        merged = _block_plain(blocks[2])
        self.assertIn("🏷️ 场景定位", merged)
        self.assertIn("🛠️ 适用建议", merged)
        self.assertEqual(blocks[2]["paragraph"]["rich_text"][0]["annotations"].get("color"), "gray")
        self.assertEqual(blocks[3]["type"], "bulleted_list_item")

    def test_financial_sectors_keep_literal_numbers_and_nested_sub_bullets(self):
        draft = (
            "<b>🇨🇳 A股收盘复盘 · 2026-11-27</b>\n\n"
            "📊 <b>核心指数</b>：上证指数 3,606.49 (+3.73%) | 深证成指 10,814.02 (+7.24%) | "
            "创业板指 2,443.96 (+11.61%) | 科创 50 1,346.25 (+15.07%) | 沪深 300 +4.17% | 中证 1000 +8.15%\n"
            "🧭 <b>宽度与情绪</b>：全市场 5,456 涨 / 182 跌 | 自然涨停 417 家 · 跌停 0 家 — 极致普涨\n"
            "💰 <b>量能与资金</b>：沪深成交 19,997.9 亿 (+51.8% · 含北交所 20,175.7 亿) | 宽基 ETF 176.8 亿 — 放量\n\n"
            "<b>🎯 交易台风控与 T+1 执行框架</b>\n"
            "· <b>信号灯与 Regime</b>：🟡 震荡分化 — 修复\n"
            "· <b>📏 量化触发器</b>：\n"
            "  · 上证：防守 3,544 点\n"
            "  · 创业板：防守 2,323 点\n\n"
            "<b>🔥 领涨/抗跌 Top 3 主线 & ❄️ 领跌 Top 3 主线</b>\n"
            "<b>1. 海外 AI 算力与光模块 (+15.66% · 6 只样本龙头成交 1,022.7 亿)</b>\n"
            "· <b>领涨 Top 3</b>：新易盛、中际旭创\n"
            "<b>2. 国产算力与半导体芯片 (+15.35% · 6 只样本龙头成交 619.9 亿)</b>\n"
            "· <b>领涨 Top 3</b>：中微公司、寒武纪\n"
            "<b>3. 人形机器人与智驾硬件 (+9.65% · 样本成交 110.1 亿)</b>：绿的谐波 (+15.14%) — 共振大涨。\n"
            "<b>4. 煤炭电力与高股息红利 (-2.45% · 样本成交 129.0 亿)</b>：中国神华 (-4.04%) — 资金抽血。\n"
        )
        blocks = na.convert_to_blocks(draft, source="🇨🇳 A股")
        tbl = [b for b in blocks if b["type"] == "table"][0]
        idx_cell = "".join(rt["text"]["content"] for rt in tbl["table"]["children"][1]["table_row"]["cells"][1])
        self.assertIn("① 宽基指数：", idx_cell)
        self.assertIn("\n② 风格指数：", idx_cell)

        trig = [b for b in blocks if b["type"] == "bulleted_list_item" and "量化触发器" in _block_plain(b)][0]
        self.assertEqual(len(trig["bulleted_list_item"].get("children", [])), 2)

        h3s = [_block_plain(b) for b in blocks if b["type"] == "heading_3"]
        self.assertEqual(len(h3s), 2)
        self.assertTrue(h3s[0].startswith("1. 海外 AI 算力"))
        self.assertTrue(h3s[1].startswith("2. 国产算力"))
        p34 = [_block_plain(b) for b in blocks if b["type"] == "paragraph" and _block_plain(b).startswith(("3. ", "4. "))]
        self.assertEqual(len(p34), 2)
        self.assertFalse(any(b["type"] == "numbered_list_item" and "人形机器人" in _block_plain(b) for b in blocks))

        sm = na.extract_summary(draft, source="🇨🇳 A股", report_type="收盘复盘")
        self.assertIn("③ 量能与宽度：沪深成交 19,997.9 亿", sm)
        self.assertIn("全市场 5,456 涨 / 182 跌", sm)
        self.assertNotIn("样本龙头成交", sm)

    def test_us_all_green_watchlist_uses_lagging_and_strips_details_label(self):
        draft = (
            "<b>📊 美股收盘 & 加密行情 · 2026-11-27</b>\n\n"
            "📈 <b>核心指数</b>：标普 500 7,297.49 (+1.60%) | 纳斯达克 24,129.50 (+2.31%) | 10 年期美债 4.936% (+8.8bp) | VIX 23.81 (-11.16%) | 伦敦金 3,651.08 (+2.38%)\n"
            "🍰 <b>AI 自选股</b>：29 只 29 涨 0 跌 | ⚡ 能源 +1.71% · 🔌 芯片 +4.15% · 🚀 应用 +2.42% | 最强 ANT\n"
            "· <b>信号灯与 Regime</b>：🟡 震荡分化 — 反抽\n\n"
            "---\n\n"
            "<b>📋 美股要闻 · 2026-11-27</b>\n\n"
            "<b>⚡ 30秒速览</b>\n"
            "- 要闻一\n- 要闻二\n- 要闻三\n- 要闻四\n\n"
            '<a href="https://cnbc.com/1"><b>标题一</b></a>\n'
            "⭐⭐⭐⭐⭐ #宏观\n"
            "📄 The Details：\n"
            "<b>首句加粗。</b>后续正文。\n"
        )
        sm = na.extract_summary(draft, source="🗽 美股与加密")
        self.assertIn("芯片领涨 (+4.15%)、能源相对滞涨 (+1.71%)", sm)
        self.assertNotIn("能源承压", sm)
        self.assertIn("要闻三", sm)
        self.assertNotIn("要闻四", sm)
        blocks = na.convert_to_blocks(draft, source="🗽 美股与加密", us_embed_url="")
        self.assertFalse(any("The Details" in _block_plain(b) for b in blocks))
        self.assertTrue(any("首句加粗。后续正文。" in _block_plain(b) for b in blocks))

    def test_hardening_math_comparisons_strong_url_validation_and_no_1082_probe(self):
        # 1. _strip_tags_plain preserves math comparisons like "< 3850 ... > 35%"
        expr = "<b>触发器</b>：若沪指 < 3850 且仓位 > 35%，减仓"
        self.assertEqual(na._strip_tags_plain(expr), "触发器：若沪指 < 3850 且仓位 > 35%，减仓")

        # 2. <strong> renders bold in Notion rich_text
        rt = na.rich_text("<strong>重点</strong>说明")
        self.assertEqual(rt[0]["text"]["content"], "重点")
        self.assertTrue(rt[0]["annotations"]["bold"])

        # 3. _valid_http_url rejects whitespace & empty-host URLs
        self.assertIsNone(na._valid_http_url("https://example.com/has space"))
        self.assertIsNone(na._valid_http_url("https:///only-path"))
        self.assertEqual(na._valid_http_url("https://example.com/ok"), "https://example.com/ok")
        bad_link = na.rich_text('<a href="https://bad host/path">text</a>')
        self.assertNotIn("link", bad_link[0]["text"])

        # 4. 30秒速览 strips `·` and `*` bullets as well
        ai_draft = "<b>⚡ 30秒速览</b>\n· 要点一\n* 要点二\n\n<a href=\"https://a.com\"><b>正文标题</b></a>\n⭐⭐⭐⭐⭐ #AI\n正文。"
        blocks = na.convert_to_blocks(ai_draft, source="🤖 AI 产业日报")
        plains = [_block_plain(b) for b in blocks]
        self.assertFalse(any("要点一" in p or "要点二" in p for p in plains))
        self.assertIn("正文标题", plains)

        # 5. archive_to_notion curl fallback does NOT inject hardcoded 127.0.0.1:1082 when no proxy env var is set
        curl_cmds = []

        def fake_curl_no_proxy(cmd, input=None, encoding=None, capture_output=None, timeout=None):
            curl_cmds.append(cmd)
            hdr_file = Path(cmd[cmd.index("-D") + 1])
            hdr_file.write_text("HTTP/2 200\r\n\r\n", encoding="utf-8")
            self.assertEqual(encoding, "utf-8")
            url = cmd[cmd.index("--") + 1]
            if url.endswith("/query"):
                return MagicMock(returncode=0, stdout='{"results": []}\n200', stderr="")
            return MagicMock(returncode=0, stdout='{"id": "p1", "url": "https://notion.so/p1"}\n200', stderr="")

        with patch.dict("os.environ", {}, clear=True), patch.object(
            na, "get_notion_api_key", return_value="secret_test"
        ), patch.object(
            na, "get_notion_database_id", return_value="test-db-id"
        ), patch("os.path.exists", return_value=True), patch(
            "requests.Session.request", side_effect=na.requests.RequestException("LibreSSL EOF")
        ), patch("subprocess.run", side_effect=fake_curl_no_proxy):
            ok, url = na.archive_to_notion("正文", "🤖 AI 产业日报", date_str="2026-11-14")
        self.assertTrue(ok)
        self.assertGreaterEqual(len(curl_cmds), 1)
        for cmd in curl_cmds:
            self.assertNotIn("-x", cmd)
            self.assertNotIn("1082", " ".join(cmd))


class TestNotionClient(unittest.TestCase):
    def test_parse_curl_headers_resets_on_redirect_and_lowercases_keys(self):
        raw_hdrs = (
            "HTTP/1.1 200 Connection established\r\n"
            "Proxy-Agent: test\r\n"
            "\r\n"
            "HTTP/2 429\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Retry-After: 7\r\n"
            "X-Request-Id: req_123\r\n"
            "\r\n"
        )
        parsed = na.NotionClient._parse_curl_headers(raw_hdrs)
        self.assertNotIn("proxy-agent", parsed)
        self.assertEqual(parsed["content-type"], "application/json; charset=utf-8")
        self.assertEqual(parsed["retry-after"], "7")
        self.assertEqual(parsed["x-request-id"], "req_123")

    def test_context_manager_closes_tracked_sessions_on_exit(self):
        created_sessions = []

        def _fake_session():
            s = MagicMock()
            created_sessions.append(s)
            return s

        with patch.object(na.requests, "Session", side_effect=_fake_session):
            with na.NotionClient("secret_test") as client:
                extra = client._make_session("http://127.0.0.1:1082")
                self.assertEqual(len(created_sessions), 2)
                self.assertEqual(len(client._tracked_sessions), 2)
                self.assertIs(extra, created_sessions[1])

        for s in created_sessions:
            s.close.assert_called_once()
        self.assertEqual(client._tracked_sessions, {})
        client.close()
        for s in created_sessions:
            s.close.assert_called_once()

    def test_cli_main_mode_resolves_embed_urls_from_env(self):
        us_url = "https://example.com/tv-dashboard.html?theme=light"
        cn_url = "https://example.com/cn-dashboard.html?theme=light"
        env = dict(os.environ)
        env["US_STOCK_NOTION_EMBED_URL"] = us_url
        env["A_SHARE_NOTION_EMBED_URL"] = cn_url
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        # Case A: notion_archive.py loaded onto __main__ (exact `--async-notion` child-process condition)
        script_main = (
            "import json, pathlib, sys; "
            f"sdir = pathlib.Path({str(SHARED_DIR)!r}); "
            "sys.path.insert(0, str(sdir)); "
            "p = sdir / 'notion_archive.py'; "
            "ns = {'__name__': '__async_test__', '__file__': str(p)}; "
            "exec(compile(p.read_text(encoding='utf-8'), str(p), 'exec'), ns); "
            "main_mod = sys.modules['__main__']; "
            "main_mod.__dict__.update({k: v for k, v in ns.items() if k != '__name__'}); "
            "assert 'notion_archive' not in sys.modules; "
            "us_b = ns['convert_to_blocks']('<b>📊 美股收盘 &amp; 加密行情 · 2026-12-02</b>', source='🗽 美股与加密'); "
            "cn_b = ns['convert_to_blocks']('<b>🇨🇳 A股收盘复盘 · 2026-12-02</b>', source='🇨🇳 A股'); "
            "print(json.dumps({"
            "'us': [us_b[1]['type'], us_b[1]['toggle']['rich_text'][0]['text']['content'], "
            "us_b[1]['toggle']['children'][0]['embed']['url']], "
            "'cn': [cn_b[1]['type'], cn_b[1]['toggle']['children'][0]['embed']['url']]"
            "}, ensure_ascii=True))"
        )
        res_main = subprocess.run(
            [sys.executable, "-c", script_main],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        data_main = json.loads(res_main.stdout.strip())
        self.assertEqual(data_main["us"], ["toggle", "📈 实时交互行情看板（点击展开）", us_url])
        self.assertEqual(data_main["cn"], ["toggle", cn_url])

        # Case B: direct `_notion.blocks.convert_to_blocks` import without `notion_archive` in sys.modules
        script_direct = (
            "import json, pathlib, sys; "
            f"sys.path.insert(0, {str(SHARED_DIR)!r}); "
            "from _notion.blocks import convert_to_blocks; "
            "assert 'notion_archive' not in sys.modules; "
            "us_b = convert_to_blocks('<b>📊 美股收盘 &amp; 加密行情 · 2026-12-02</b>', source='🗽 美股与加密'); "
            "cn_b = convert_to_blocks('<b>🇨🇳 A股开盘前瞻 · 2026-12-02</b>', source='🇨🇳 A股'); "
            "print(json.dumps({"
            "'us': [us_b[1]['type'], us_b[1]['toggle']['children'][0]['embed']['url']], "
            "'cn': [cn_b[1]['type'], cn_b[1]['toggle']['children'][0]['embed']['url']]"
            "}, ensure_ascii=True))"
        )
        res_direct = subprocess.run(
            [sys.executable, "-c", script_direct],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        data_direct = json.loads(res_direct.stdout.strip())
        self.assertEqual(data_direct["us"], ["toggle", us_url])
        self.assertEqual(data_direct["cn"], ["toggle", cn_url])


if __name__ == "__main__":
    unittest.main()
