"""Runtime data of a loaded config entry (``entry.runtime_data``)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN

if TYPE_CHECKING:
    from aioschulmanager import SchulmanagerAPI
    from homeassistant.core import HomeAssistant

    from .coordinator import SchulmanagerDataUpdateCoordinator
    from .meetings import MeetingsData
    from .school_calendar import SchoolCalendarData


@dataclass
class SchulmanagerRuntimeData:
    """Everything one loaded entry holds; Home Assistant drops it when the entry unloads."""

    coordinator: SchulmanagerDataUpdateCoordinator
    # {school ID: client}; only schools whose login succeeded at setup.
    api_instances: dict[Any, SchulmanagerAPI]
    students: list[dict[str, Any]]
    schools: list[dict[str, Any]]
    # Compared by the update listener: only changed options or credentials reload.
    options: dict[str, Any]
    credentials: tuple[Any, Any]
    # Created and started by the first platform that needs them.
    meetings: MeetingsData | None = None
    school_calendar: SchoolCalendarData | None = None


type SchulmanagerConfigEntry = ConfigEntry[SchulmanagerRuntimeData]


def async_loaded_entries(hass: HomeAssistant) -> list[SchulmanagerConfigEntry]:
    """The loaded entries an action works on; ServiceValidationError when there is none."""
    entries: list[SchulmanagerConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_loaded_entry")
    return entries
