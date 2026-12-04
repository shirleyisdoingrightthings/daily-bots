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

STORY_METADATA_PREFIXES = ("🏷️", "🛠️", "👤", "Original:", "Original：")
SOURCE_LINK_PREFIXES = ("原帖：", "原帖:", "原推：", "原推:")
