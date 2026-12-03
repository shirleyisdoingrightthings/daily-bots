"""Regression fixtures shared by the Feishu and Notion renderers."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot_utils as bu
import notion_archive as na


class TestRenderingBoundaries(unittest.TestCase):
    def test_nested_headline_with_adjacent_bold_text(self):
        url = "https://example.org/post"
        line = f'<b>1. <a href="{url}"><b>标题</b></a>后记</b>。'
        content = bu.sanitize_html(line)
        self.assertEqual(bu.html_to_lark_md(content), [f"**1.** **[标题]({url})后记**。"])
        items = na.rich_text(content)
        self.assertEqual("".join(item["text"]["content"] for item in items), "1. 标题后记。")
        self.assertEqual([it["text"] for it in items if "link" in it["text"]],
                         [{"content": "标题", "link": {"url": url}}])
        self.assertEqual([bool(it.get("annotations", {}).get("bold")) for it in items],
                         [True, True, True, False])

    def test_quick_summary_stops_before_divider_and_bold_heading(self):
        for boundary in ("---\n**正文标题**", "**正文标题**"):
            with self.subTest(boundary=boundary):
                draft = f"导语\n<b>⚡ 30秒速览</b>\n- 要点一\n* 要点二\n\n{boundary}\n正文内容"
                blocks = na.convert_to_blocks(draft)
                self.assertEqual(any(b["type"] == "divider" for b in blocks), boundary.startswith("---"))
                body = "".join(it["text"]["content"] for block in blocks
                               for it in block[block["type"]].get("rich_text", []))
                self.assertIn("正文标题", body)
                self.assertNotIn("要点", body)
                self.assertEqual(na._extract_summary_bullets(draft), ["要点一", "要点二"])

    def test_event_dates_sort_across_new_year_and_ignore_non_dates(self):
        dated = ["12-31 盘前 甲", "12-31 盘后 乙", "01-02 丙"]
        undated = ["利率 4-5%", "报告 2026-12", "无效 02-31"]
        self.assertEqual(na._sort_dated_events(undated + dated[::-1])[:3], dated)
        for text in undated:
            self.assertEqual(na._earliest_mmdd(text), (99, 99))
        self.assertEqual(na._earliest_mmdd("01-02 丙 | 12-31 乙"), (12, 31))

    def test_event_categories_share_the_same_year_boundary(self):
        value = "宏观日程：01-02 制造业 | 财报预告：12-31 盘后 ★科技"
        for rendered in (na._format_us_metric_cell("Financial Events", value),
                         na._extract_us_market_brief("📅 Financial Events：" + value)):
            self.assertLess(rendered.index("12-31"), rendered.index("01-02"))
