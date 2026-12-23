"""Diagnostics support for Schulmanager Online."""
from __future__ import annotations

import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

from . import module_status
from aioschulmanager import SchulmanagerAPIError, failure_reason
from aioschulmanager.exceptions import valid_api_status
from .const import (
    CONF_LOOKAHEAD_WEEKS,
    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
    OPT_SCHEDULE_HIGHLIGHT,
)
from .models import SchulmanagerConfigEntry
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
SOURCE_MODULES = (
    "schedule", "homework", "grades", "exams", "class_hours", "letters", "unread_letters", "unread_messages",
)
BUNDLE_SOURCES = (
    "not_detected",
    "detected",
    "last_api_success",
    "previous_detection",
    "emergency_fallback",
)
SOURCE_STATES = ("ok", "stale", "not_loaded", "unavailable")
# Release stages and the module names Schulmanager uses; anything else is not exported.
GRADE_STAGES = (
    module_status.STAGE_NONE, module_status.STAGE_GRADES, module_status.STAGE_FINAL,
    module_status.STAGE_ALL, module_status.STAGE_UNKNOWN,
)
MODULE_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,39}")


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _active_modules(info: Any) -> list[str] | None:
    """Sorted module names of a school (fixed shape only), None when unknown."""
    modules = info.get("active_modules") if isinstance(info, dict) else None
    if not isinstance(modules, (set, frozenset, list, tuple)):
        return None
    return sorted(
        name for name in modules if isinstance(name, str) and MODULE_NAME_PATTERN.fullmatch(name)
    )


def _release(info: Any) -> dict[str, Any] | None:
    """What the school's settings say about releasing grades and homework."""
    settings = info.get("settings") if isinstance(info, dict) else None
    if settings is None:
        return None
    grades = module_status.grade_release(settings)
    return {
        "homework_visible_for_students": module_status.homework_released(settings),
        "grades_stage": grades["stage"] if grades["stage"] in GRADE_STAGES else "unknown",
        "grades_delay_days": _count(grades["delay_days"]),
    }


def _school_sources(student_sources: list[Any]) -> tuple[dict, dict]:
    """Counts of source status and availability over a school's students."""
    status: dict[str, dict[str, int]] = {}
    availability: dict[str, dict[str, int]] = {}
    for sources in student_sources:
        if not isinstance(sources, dict):
            continue
        for module in SOURCE_MODULES:
            entry = sources.get(module)
            if not isinstance(entry, dict):
                continue
            state = entry.get("status")
            if state in SOURCE_STATES:
                status.setdefault(module, {}).setdefault(state, 0)
                status[module][state] += 1
            avail = entry.get("availability")
            if avail in module_status.AVAILABILITY_STATES:
                availability.setdefault(module, {}).setdefault(avail, 0)
                availability[module][avail] += 1
    return status, availability


def _schools(api_instances: dict[Any, Any], students: list[Any], coordinator: Any) -> list[dict[str, Any]]:
    """Per school, in setup order and without its ID or name: modules, release, sources."""
    module_info = getattr(coordinator, "_module_info", None)
    module_info = module_info if isinstance(module_info, dict) else {}
    data = getattr(coordinator, "data", None)
    student_data = data.get("students") if isinstance(data, dict) else None
    student_data = student_data if isinstance(student_data, dict) else {}
    result = []
    for school_id, api in api_instances.items():
        own = [
            s for s in students if isinstance(s, dict)
            and (s.get("_institution_id") == school_id or len(api_instances) == 1)
        ]
        sources = []
        for student in own:
            entry = student_data.get(student.get("_key") or student.get("id"))
            sources.append(entry.get("_sources") if isinstance(entry, dict) else None)
        status, availability = _school_sources(sources)
        info = module_info.get(school_id)
        bundle_source = getattr(api, "bundle_version_source", None)
        result.append({
            "students": len(own),
            "active_modules": _active_modules(info),
            "release": _release(info),
            "source_status": status,
            "availability": availability,
            "bundle_version_source": (
                bundle_source if type(bundle_source) is str and bundle_source in BUNDLE_SOURCES
                else "unknown"
            ),
            "logins_since_start": _count(getattr(api, "login_count", None)),
            "token_renewals_since_start": _count(getattr(api, "token_renewals", None)),
        })
    return result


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
    hass: HomeAssistant, entry: SchulmanagerConfigEntry
) -> dict[str, Any]:
    """Export only explicitly selected technical status and aggregate counts."""
    # Absent while the entry is not loaded (for example after a failed setup).
    runtime = getattr(entry, "runtime_data", None)
    coordinator = getattr(runtime, "coordinator", None)
    students = getattr(runtime, "students", None) or []
    api_instances = getattr(runtime, "api_instances", None) or {}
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

    error_reason: str | None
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
        "schools": _schools(api_instances, students, coordinator),
        "coordinator": {
            "last_update_success": last_update_success if type(last_update_success) is bool else None,
            "last_error_reason": error_reason,
            "source_api_status_counts": _source_api_status_counts(
                getattr(coordinator, "data", None)
            ),
        },
    }
