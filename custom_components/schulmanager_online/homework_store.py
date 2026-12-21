"""Remember which homework was ticked off in Home Assistant."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN


def homework_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, list[str]]]:
    """Completed homework UIDs per student; Schulmanager has no such state."""
    return Store(hass, 1, f"{DOMAIN}.homework.{entry_id}")
