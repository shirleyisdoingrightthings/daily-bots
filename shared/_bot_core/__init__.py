"""Shared core submodules behind the backwards-compatible `bot_utils` facade."""

from __future__ import annotations

import sys
from typing import Any


def bu_attr(name: str, default: Any) -> Any:
    """Resolve *name* from the `bot_utils` facade module when loaded.

    Tests frequently monkeypatch attributes directly on `bot_utils` (e.g.
    `patch.object(bot_utils, "DAILY_LEDGER_FILE", ...)` or `resolve_proxy`).
    Looking up through `sys.modules.get("bot_utils")` preserves 100%
    compatibility while keeping implementation cleanly modularized.
    """
    mod = sys.modules.get("bot_utils")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default
