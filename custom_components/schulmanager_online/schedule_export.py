"""Structured week plan (`schulmanager_online.get_schedule`) and excluded subjects.

The response follows the "get_schedule" contract (schema_version 1) that the
Stundenplan Suite by fabel-smith reads (its `schulmanager_schedule.py`): one
entry per student with status, fetch time, range, period table and one entry
per day with its lessons. The action only reads data the integration already
has; it never calls Schulmanager.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DEFAULT_LOOKAHEAD_WEEKS, DOMAIN
from .free_hours_utils import is_free_hour
from .schedule_filter import OPT_EXCLUDED_SUBJECTS, filter_excluded  # noqa: F401  re-export

SCHEMA_VERSION = 1
SERVICE_GET_SCHEDULE = "get_schedule"
CHANGE_TYPES = {
    "changedLesson", "substitution", "specialLesson", "teacherChange", "roomChange",
    "irregularLesson",
}

GET_SCHEDULE_SCHEMA = vol.Schema({
    vol.Optional("config_entry_id"): cv.string,
    vol.Optional("student_id"): cv.string,
})


# --- get_schedule --------------------------------------------------------------

def _hhmm(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return time.fromisoformat(value).strftime("%H:%M")
    except ValueError:
        return None


def _aware(day: str, clock: Any) -> str | None:
    if not isinstance(clock, str):
        return None
    try:
        moment = datetime.combine(date.fromisoformat(day), time.fromisoformat(clock))
    except ValueError:
        return None
    return moment.replace(tzinfo=dt_util.get_default_time_zone()).isoformat()


def _teachers(value: Any) -> list[str]:
    names = []
    for teacher in value if isinstance(value, list) else []:
        if isinstance(teacher, dict):
            name = teacher.get("abbreviation") or teacher.get("name") or " ".join(
                part for part in (teacher.get("firstname"), teacher.get("lastname")) if part
            )
        else:
            name = teacher
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return names


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def export_lesson(lesson: dict[str, Any]) -> dict[str, Any] | None:
    """One processed lesson in the contract's lesson format; free hours are left out."""
    day = lesson.get("date")
    if is_free_hour(lesson) or not isinstance(day, str):
        return None
    source_type = _text(lesson.get("type")) or "regularLesson"
    subject = _text(lesson.get("subject_abbreviation")) or _text(lesson.get("subject"))
    subject_full = _text(lesson.get("subject_name")) or _text(lesson.get("subject"))
    rooms = [_text(lesson.get("room"))] if _text(lesson.get("room")) else []
    teachers = _teachers(lesson.get("teachers"))

    kind, status, changes = "lesson", "scheduled", []
    if source_type == "event":
        kind = "event"
    elif source_type == "cancelledLesson":
        status, changes = "cancelled", ["cancellation"]
    elif source_type in CHANGE_TYPES or lesson.get("is_substitution"):
        status = "changed"
        if source_type == "substitution" or lesson.get("is_substitution"):
            changes.append("substitution")
        if source_type == "specialLesson":
            changes.append("special")
    elif source_type != "regularLesson":
        kind, status = "unknown", "unknown"

    original = None
    if source_type != "regularLesson":
        before = {
            "subject": _text(lesson.get("original_subject_abbreviation")) or _text(lesson.get("original_subject")),
            "subject_full": _text(lesson.get("original_subject")),
            "teachers": _teachers(lesson.get("original_teachers")),
            "rooms": [_text(lesson.get("original_room"))] if _text(lesson.get("original_room")) else [],
        }
        if any(before.values()):
            original = before
            if status == "changed":
                for key, change, current in (("subject", "subject", subject),
                                             ("teachers", "teacher", teachers),
                                             ("rooms", "room", rooms)):
                    if before[key] and before[key] != current and change not in changes:
                        changes.append(change)
            if status == "cancelled" and not subject:
                subject, subject_full = before["subject"], before["subject_full"]

    hour = lesson.get("class_hour_number")
    period = "" if hour is None else str(hour)
    lesson_id = lesson.get("id")
    course_id = lesson.get("course_id")
    notes = [text for text in (_text(lesson.get("comment")),) if text]
    return {
        "id": f"{day}-{lesson_id}" if lesson_id not in (None, "") else f"{day}-{period}-{subject}",
        "date": day,
        "period": period,
        "start": _aware(day, lesson.get("start_time")),
        "end": _aware(day, lesson.get("end_time")),
        "subject": subject,
        "subject_full": subject_full,
        "subject_label": "",
        "group": None,
        "course_id": str(course_id) if course_id not in (None, "") else None,
        "teachers": teachers,
        "rooms": rooms,
        "kind": kind,
        "status": status,
        "changes": changes,
        "notes": notes,
        "original": original,
        "source_type": source_type,
    }


def _periods(class_hours: Any) -> list[dict[str, Any]]:
    periods = []
    for hour in class_hours if isinstance(class_hours, list) else []:
        if not isinstance(hour, dict):
            continue
        number = hour.get("number")
        periods.append({
            "period": "" if number is None else str(number),
            "start": _hhmm(hour.get("from")),
            "end": _hhmm(hour.get("until")),
        })
    return sorted(periods, key=lambda p: (0, int(p["period"])) if p["period"].isdigit() else (1, 0))


def _fetched_at(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt_util.get_default_time_zone())


def export_student(
    entry_id: str,
    student: dict[str, Any],
    student_data: dict[str, Any] | None,
    *,
    weeks: int,
    class_hours: Any,
    update_ok: bool,
    school_name: str = "",
) -> dict[str, Any]:
    """The contract entry of one student."""
    key = student.get("_key") or student.get("id")
    base = {
        "config_entry_id": entry_id,
        "student_id": str(key),
        "name": f"{student.get('firstname', '')} {student.get('lastname', '')}".strip(),
        "school": school_name,
        "role": "student",
    }
    source = ((student_data or {}).get("_sources") or {}).get("schedule") or {}
    fetched = _fetched_at(source.get("last_success"))
    if not student_data or fetched is None:
        return {**base, "status": "unavailable", "fetched_at": None, "range": None,
                "periods": [], "days": []}
    status = "ok" if source.get("status") == "ok" and update_ok else "stale"
    # The range the coordinator requested at that time: Monday of that week + weeks.
    first = fetched.date() - timedelta(days=fetched.weekday())
    last = first + timedelta(days=7 * max(1, weeks) - 1)
    by_day: dict[str, list[dict[str, Any]]] = {}
    for lesson in student_data.get("schedule") or []:
        exported = export_lesson(lesson) if isinstance(lesson, dict) else None
        if exported is not None:
            by_day.setdefault(exported["date"], []).append(exported)
    days = []
    current = first
    while current <= last:
        lessons = by_day.get(current.isoformat(), [])
        seen: dict[str, int] = {}
        for lesson in lessons:
            count = seen.get(lesson["id"], 0)
            seen[lesson["id"]] = count + 1
            if count:
                lesson["id"] = f"{lesson['id']}-{count + 1}"
        lessons.sort(key=lambda lesson: (lesson["start"] or "", lesson["period"]))
        days.append({"date": current.isoformat(), "loaded": True, "lessons": lessons})
        current += timedelta(days=1)
    return {
        **base,
        "status": status,
        "fetched_at": fetched.isoformat(),
        "range": {"start": first.isoformat(), "end": last.isoformat()},
        "periods": _periods(class_hours),
        "days": days,
    }


def async_register_get_schedule(hass: HomeAssistant) -> None:
    """Register the response-only action (once)."""
    if hass.services.has_service(DOMAIN, SERVICE_GET_SCHEDULE):
        return

    async def get_schedule(call: ServiceCall) -> ServiceResponse:
        runtime = hass.data.get(DOMAIN, {})
        entry_id = call.data.get("config_entry_id")
        if entry_id is not None:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED \
                    or entry_id not in runtime:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="config_entry_not_loaded",
                    translation_placeholders={"entry_id": entry_id},
                )
            entry_ids = [entry_id]
        else:
            entry_ids = [eid for eid, data in runtime.items() if isinstance(data, dict) and "coordinator" in data]
        wanted = call.data.get("student_id")
        students = []
        for eid in entry_ids:
            coordinator = runtime[eid]["coordinator"]
            entry = hass.config_entries.async_get_entry(eid)
            schools = {school.get("id"): school.get("name") or "" for school in
                       (entry.data.get("schools") if entry else None) or []}
            weeks = coordinator.options.get("lookahead_weeks", DEFAULT_LOOKAHEAD_WEEKS)
            class_hours = getattr(coordinator, "_last_class_hours", {})
            for student in coordinator.get_all_students():
                key = student.get("_key") or student.get("id")
                if wanted is not None and str(key) != str(wanted):
                    continue
                school_id = student.get("_institution_id")
                students.append(export_student(
                    eid, student, coordinator.get_student_data(key, school_id),
                    weeks=weeks,
                    class_hours=class_hours.get(
                        school_id,
                        next(iter(class_hours.values())) if len(class_hours) == 1 else [],
                    ),
                    update_ok=bool(coordinator.last_update_success),
                    school_name=schools.get(school_id, ""),
                ))
        return {"schema_version": SCHEMA_VERSION, "source": DOMAIN, "students": students}

    hass.services.async_register(
        DOMAIN, SERVICE_GET_SCHEDULE, get_schedule,
        schema=GET_SCHEDULE_SCHEMA, supports_response=SupportsResponse.ONLY,
    )
