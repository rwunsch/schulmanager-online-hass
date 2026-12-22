"""Manual refresh, shared by the `refresh` action and the Refresh button."""
from __future__ import annotations

from datetime import datetime
import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)

# At most one manual refresh per entry in this time, to protect the school's server.
COOLDOWN_SECONDS = 300


async def async_manual_refresh(coordinator: Any) -> bool:
    """Refresh one entry unless it was refreshed manually within the cooldown.

    Returns True when a refresh was requested.
    """
    now = datetime.now()
    last = getattr(coordinator, "_last_manual_refresh", None)
    if last and (now - last).total_seconds() < COOLDOWN_SECONDS:
        return False
    try:
        await coordinator.async_request_refresh()
        setattr(coordinator, "_last_manual_refresh", now)
    except Exception:
        _LOGGER.debug("Manual refresh failed")
        return False
    return True
