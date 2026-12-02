"""Shared Notion archive submodules behind the `notion_archive` facade."""

from __future__ import annotations

import sys
from typing import Any

DEFAULT_DATABASE_ID = ""
NOTION_VERSION = "2022-06-28"
TEXT_LIMIT = 2000
NOTION_MARKDOWN_VERSION = "2025-09-03"
TABLE_PAGE_WIDTH_PX = 708


def na_attr(name: str, default: Any) -> Any:
    """Resolve *name* from the `notion_archive` facade module when loaded."""
    mod = sys.modules.get("notion_archive")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default
