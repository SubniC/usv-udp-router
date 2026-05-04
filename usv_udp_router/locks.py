from __future__ import annotations

import asyncio

_apply_lock: asyncio.Lock | None = None


def get_apply_lock() -> asyncio.Lock:
    global _apply_lock
    if _apply_lock is None:
        _apply_lock = asyncio.Lock()
    return _apply_lock
