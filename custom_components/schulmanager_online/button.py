"""Refresh button on the account device."""
from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .manual_refresh import async_manual_refresh
from .schedule_export import async_register_get_schedule


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    # The get_schedule action belongs to the integration, not to an entity. It is
    # registered here because __init__ must stay importable without these modules.
    async_register_get_schedule(hass)
    async_add_entities([RefreshButton(hass.data[DOMAIN][entry.entry_id]["coordinator"], entry.entry_id)])


class RefreshButton(ButtonEntity):
    """Fetch new data now; limited like the `refresh` action (once per 5 minutes)."""

    _attr_has_entity_name = True
    _attr_translation_key = "refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: Any, entry_id: str) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"schulmanager_refresh_{entry_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"service_{entry_id}")})

    async def async_press(self) -> None:
        await async_manual_refresh(self._coordinator)
