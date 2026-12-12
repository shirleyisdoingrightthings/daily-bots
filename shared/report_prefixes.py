"""Shared market metric labels and story metadata used by Feishu and Notion."""

# Notion detects metric rows by icon and a delimiter. Feishu uses full labels for spacing.
MARKET_METRIC_LABELS = {
    "📊": ("核心指数", "前日 A 股收盘", "前日A股收盘"),
    "📈": ("核心指数",),
    "🧭": ("市场宽度", "宽度与信用", "宽度与情绪", "加密情绪"),
    "📐": ("趋势与乖离", "趋势与波动", "量化技术锚点", "前日收盘"),
    "💰": ("两市量能", "量能与资金"),
    "🌍": ("海外市场映射", "外围与流动性", "隔夜外围"),
    "🇺🇸": ("隔夜中概",),
    "🌡": ("宏观指标",),
    "🪙": ("加密",),
    "📅": ("Financial Events", "盘前宏观与事件", "近期宏观与日程", "宏观与日程"),
    "🍰": ("AI 自选股",),
    "💸": (),
}

import re

STORY_METADATA_PREFIXES = ("🏷️", "🛠️", "👤", "Original:", "Original：")
SOURCE_LINK_PREFIXES = ("原帖：", "原帖:", "原推：", "原推:")

_HEADING_INSTRUCTION_RE = re.compile(
    r"(?:≤\s*\d+\s*字|禁止仓位|下单指令|不重复上方|仅列硬催化|核心标的|严禁)",
)
_TRAILING_PAREN_RE = re.compile(r"^(?P<head>.+?)\s*(?P<open>[（(])(?P<inner>[^()（）]+)(?P<close>[）)])\s*$")


def strip_heading_instructions(text: str) -> str:
    """Strip leaked agent-prompt instructions from market section headings while preserving dates."""
    if not text:
        return text
    s = text.strip()
    m = _TRAILING_PAREN_RE.match(s)
    if not m or not _HEADING_INSTRUCTION_RE.search(m.group("inner")):
        return text
    kept = [
        seg.strip()
        for seg in re.split(r"\s*[·•]\s*", m.group("inner"))
        if seg.strip() and not _HEADING_INSTRUCTION_RE.search(seg)
    ]
    head = m.group("head").rstrip()
    if not kept:
        return head
    return f"{head}{m.group('open')}{' · '.join(kept)}{m.group('close')}"
