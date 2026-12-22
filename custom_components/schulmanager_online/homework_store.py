"""Remember which homework was ticked off or deleted in Home Assistant.

Schulmanager has no completion state for homework, so both live here only.
Data per student (store version 1.2)::

    {"<student>": {"completed": {"<uid>": "<ISO time>"}, "deleted": {"<uid>": "<ISO time>"}}}

Version 1.1 stored a plain list of completed UIDs per student; those items
count as completed at the time of the migration.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORE_VERSION = 1
STORE_MINOR_VERSION = 2


class HomeworkStore(Store):
    """Homework store with the migration from plain UID lists."""

    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        if old_major_version == 1 and old_minor_version < 2:
            return migrate_v1(old_data)
        return old_data


def migrate_v1(old_data: Any) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    data: dict[str, Any] = {}
    for student, value in (old_data or {}).items() if isinstance(old_data, dict) else ():
        if isinstance(value, list):
            data[student] = {
                "completed": {uid: now for uid in value if isinstance(uid, str)},
                "deleted": {},
            }
        elif isinstance(value, dict):
            data[student] = value
    return data


def student_records(all_data: dict[str, Any], student: Any) -> dict[str, dict[str, str]]:
    """The (mutable) records of one student, created and normalized on demand."""
    records = all_data.get(str(student))
    if not isinstance(records, dict):
        records = migrate_v1({"x": records}).get("x") if isinstance(records, list) else {}
        all_data[str(student)] = records
    for key in ("completed", "deleted"):
        if not isinstance(records.get(key), dict):
            records[key] = {}
    return records


def homework_store(hass: HomeAssistant, entry_id: str) -> HomeworkStore:
    """Completed and deleted homework per student of a config entry."""
    return HomeworkStore(
        hass, STORE_VERSION, f"{DOMAIN}.homework.{entry_id}", minor_version=STORE_MINOR_VERSION
    )
