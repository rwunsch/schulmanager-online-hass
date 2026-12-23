"""Refresh button on the account device."""
from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import account_device_info
from .manual_refresh import async_manual_refresh
from .models import SchulmanagerConfigEntry


async def async_setup_entry(
    hass: HomeAssistant, entry: SchulmanagerConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([RefreshButton(entry.runtime_data.coordinator, entry.entry_id)])


class RefreshButton(ButtonEntity):
    """Fetch new data now; limited like the `refresh` action (once per 5 minutes)."""

    _attr_has_entity_name = True
    _attr_translation_key = "refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: Any, entry_id: str) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"schulmanager_refresh_{entry_id}"
        self._attr_device_info = account_device_info(entry_id)

    async def async_press(self) -> None:
        await async_manual_refresh(self._coordinator)
