"""Diagnostics support for Schulmanager Online."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

from .api import SchulmanagerAPIError, failure_reason, valid_api_status
from .const import (
    CONF_LOOKAHEAD_WEEKS,
    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
    OPT_SCHEDULE_HIGHLIGHT,
)
from .sensitive import SOURCE_OPTIONS

BOOLEAN_OPTIONS = (
    "include_homework",
    "include_exams",
    "include_letters",
    "include_messages",
    "include_grades",
    OPT_SCHEDULE_HIGHLIGHT,
    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
    *SOURCE_OPTIONS.values(),  # only whether they are on; their data is never exported
)
# Fixed module names: only these are exported, never keys taken from data.
SOURCE_MODULES = ("schedule", "homework", "grades", "exams", "class_hours", "letters", "unread_letters", "unread_messages")
BUNDLE_SOURCES = (
    "not_detected",
    "detected",
    "last_api_success",
    "previous_detection",
    "emergency_fallback",
)


def _source_api_status_counts(coordinator_data: Any) -> dict[str, dict[str, int]]:
    """Count the last numeric API status per module, without any identifiers.

    Student and school IDs (the keys above the source entries) are never read
    into the result; only fixed module names and valid status codes are.
    """
    entries: dict[str, list[Any]] = {module: [] for module in SOURCE_MODULES}
    if isinstance(coordinator_data, dict):
        students = coordinator_data.get("students")
        for student in students.values() if isinstance(students, dict) else ():
            sources = student.get("_sources") if isinstance(student, dict) else None
            if isinstance(sources, dict):
                for module in SOURCE_MODULES:
                    entries[module].append(sources.get(module))
        account_sources = coordinator_data.get("sources")
        if isinstance(account_sources, dict):
            for module in ("class_hours", "letters", "unread_letters", "unread_messages"):
                per_school = account_sources.get(module)
                if isinstance(per_school, dict):
                    entries[module].extend(per_school.values())

    counts: dict[str, dict[str, int]] = {}
    for module, module_entries in entries.items():
        for entry in module_entries:
            code = valid_api_status(entry.get("last_api_status")) if isinstance(entry, dict) else None
            if code is not None:
                counts.setdefault(module, {}).setdefault(str(code), 0)
                counts[module][str(code)] += 1
    return {module: dict(sorted(codes.items())) for module, codes in counts.items()}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Export only explicitly selected technical status and aggregate counts."""
    runtime = hass.data.get(entry.domain, {}).get(entry.entry_id, {})
    coordinator = runtime.get("coordinator")
    students = runtime.get("students", [])
    api_instances = runtime.get("api_instances", {})
    schools = entry.data.get("schools")
    last_exception = getattr(coordinator, "last_exception", None)

    options: dict[str, bool | int] = {
        key: entry.options[key]
        for key in BOOLEAN_OPTIONS
        if type(entry.options.get(key)) is bool
    }
    weeks = entry.options.get(CONF_LOOKAHEAD_WEEKS)
    if type(weeks) is int and 1 <= weeks <= 4:
        options[CONF_LOOKAHEAD_WEEKS] = weeks

    services = []
    for api in api_instances.values():
        source = getattr(api, "bundle_version_source", None)
        services.append({
            "has_token": bool(getattr(api, "token", None)),
            "has_token_expiry": getattr(api, "token_expires", None) is not None,
            "has_bundle_version": bool(getattr(api, "bundle_version", None)),
            "bundle_version_source": (
                source if type(source) is str and source in BUNDLE_SOURCES else "unknown"
            ),
            "has_last_successful_bundle_version": bool(
                getattr(api, "last_successful_bundle_version", None)
            ),
        })

    if isinstance(last_exception, UpdateFailed):
        error_reason = "update_failed"
    elif isinstance(last_exception, SchulmanagerAPIError):
        error_reason = "api_error"
    else:
        error_reason = failure_reason(last_exception) if last_exception is not None else None

    last_update_success = getattr(coordinator, "last_update_success", None)
    return {
        "entry": {
            "version": entry.version if type(entry.version) is int else None,
            "options": options,
        },
        "multi_school": {
            "has_institution_id_in_config": entry.data.get("institution_id") is not None,
            "configured_school_count": len(schools) if isinstance(schools, list) else 0,
            "api_instances_count": len(api_instances),
        },
        "students": {
            "count": len(students),
            "with_institution_id_field": sum("institutionId" in student for student in students),
            "with_assigned_institution": sum(
                student.get("_institution_id") is not None for student in students
            ),
        },
        "service": services,
        "coordinator": {
            "last_update_success": last_update_success if type(last_update_success) is bool else None,
            "last_error_reason": error_reason,
            "source_api_status_counts": _source_api_status_counts(
                getattr(coordinator, "data", None)
            ),
        },
    }
