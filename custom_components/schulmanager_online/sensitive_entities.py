"""Entities of the opt-in sensitive modules (see ``sensitive.py``).

Every entity belongs to a student's device and is created only when its option is
on. Long lists (notes, entries, per-subject rows) are kept out of the recorder.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.util import dt as dt_util

from .entity import SchulmanagerStudentEntity, entity_unique_id
from .sensitive import enabled_sources, note_covering
from .student_utils import student_key

# How many notes or entries an attribute lists at most.
MAX_LISTED = 50


def _students(coordinator: Any) -> List[Dict[str, Any]]:
    return [s for s in coordinator.get_all_students() if student_key(s) is not None]


def _skip(coordinator: Any, student: Dict[str, Any], module: str) -> bool:
    """Not created when the school is known not to offer the module."""
    return coordinator.school_module_inactive(student.get("_institution_id"), module)


def binary_sensor_entities(coordinator: Any) -> List[Any]:
    if "sick_notes" not in enabled_sources(coordinator.options):
        return []
    return [SickTodaySensor(coordinator, s) for s in _students(coordinator) if not _skip(coordinator, s, "sick")]


def calendar_entities(coordinator: Any) -> List[Any]:
    sources = enabled_sources(coordinator.options)
    entities: List[Any] = []
    for student in _students(coordinator):
        if "sick_notes" in sources and not _skip(coordinator, student, "sick"):
            entities.append(SickNotesCalendar(coordinator, student))
        if "classbook" in sources and not _skip(coordinator, student, "classbook"):
            entities.append(ClassbookCalendar(coordinator, student))
    return entities


def sensor_entities(coordinator: Any) -> List[Any]:
    sources = enabled_sources(coordinator.options)
    entities: List[Any] = []
    for student in _students(coordinator):
        if "classbook" in sources and not _skip(coordinator, student, "classbook"):
            entities.append(ClassbookCountSensor(coordinator, student))
        if "absences" in sources and not _skip(coordinator, student, "classbook"):
            entities.append(AbsencesSensor(coordinator, student))
    return entities


class _SensitiveEntity(SchulmanagerStudentEntity):
    """Bound to one student and one source; unavailable until the source delivered."""

    _source = ""
    _key = ""

    def __init__(self, coordinator: Any, student: Dict[str, Any]) -> None:
        super().__init__(coordinator)
        self.student_id = student_key(student)
        self.institution_id = student.get("_institution_id")
        self._attr_translation_key = self._key
        self._attr_unique_id = entity_unique_id(self._key, self.student_id)

    def _payload(self) -> Optional[Dict[str, Any]]:
        sensitive = (self.coordinator.data or {}).get("sensitive")
        payload = (sensitive or {}).get(self._source, {}).get(self.student_id)
        return payload if isinstance(payload, dict) else None

    def _availability(self) -> Optional[str]:
        status = ((self.coordinator.data or {}).get("sensitive") or {}).get("status") or {}
        return (status.get(self._source) or {}).get(self.institution_id)

    @property
    def available(self) -> bool:
        return super().available and self._payload() is not None


class SickTodaySensor(_SensitiveEntity, BinarySensorEntity):
    """On while a sick note covers today."""

    _source = "sick_notes"
    _key = "sick_today"
    _attr_icon = "mdi:emoticon-sick-outline"
    _unrecorded_attributes = frozenset({"notes"})

    def _notes(self) -> List[Dict[str, Any]]:
        notes = (self._payload() or {}).get("notes")
        return notes if isinstance(notes, list) else []

    @property
    def is_on(self) -> bool:
        return note_covering(self._notes(), dt_util.now().date()) is not None

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        today = note_covering(self._notes(), dt_util.now().date()) or {}
        return {
            "unexcused_count": (self._payload() or {}).get("unexcused_count"),
            "start_date": today.get("start_date"),
            "end_date": today.get("end_date"),
            "start_time": today.get("start_time"),
            "excused": today.get("excused"),
            "availability": self._availability(),
            "notes": self._notes()[:MAX_LISTED],
        }


class ClassbookCountSensor(_SensitiveEntity, SensorEntity):
    """Number of class book entries in the current school year."""

    _source = "classbook"
    _key = "classbook_entries"
    _attr_icon = "mdi:book-alert-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"entries"})

    @property
    def native_value(self) -> Optional[int]:
        count = (self._payload() or {}).get("count")
        return count if isinstance(count, int) else None

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        entries = (self._payload() or {}).get("entries") or []
        by_type: Dict[str, int] = {}
        for entry in entries:
            by_type[entry.get("type") or ""] = by_type.get(entry.get("type") or "", 0) + 1
        return {
            "by_type": by_type,
            "latest_date": entries[0].get("date") if entries else None,
            "availability": self._availability(),
            "entries": entries[:MAX_LISTED],
        }


class AbsencesSensor(_SensitiveEntity, SensorEntity):
    """Days absent in the current school year, with lesson totals as attributes."""

    _source = "absences"
    _key = "absences"
    _attr_icon = "mdi:account-clock-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"by_subject"})

    _days_seen = False

    def _state_counts(self) -> Optional[str]:
        """What the state counts: days, or lessons for a school that gives no day totals.

        Once day totals were delivered, a refresh without them leaves the state
        unknown instead of switching to lessons, so one statistic never mixes both.
        """
        payload = self._payload() or {}
        if isinstance(payload.get("absent_days"), (int, float)):
            self._days_seen = True
            return "days"
        if not self._days_seen and isinstance(payload.get("absent_lessons"), (int, float)):
            return "lessons"
        return None

    @property
    def native_value(self) -> Optional[float]:
        counts = self._state_counts()
        if counts is None:
            return None
        value = (self._payload() or {}).get(f"absent_{counts}")
        return value if isinstance(value, (int, float)) else None

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        payload = self._payload() or {}
        return {
            **{k: payload.get(k) for k in (
                "absent_days", "excused_days", "unexcused_days",
                "absent_lessons", "excused_lessons", "unexcused_lessons", "total_lessons",
            )},
            "state_counts": self._state_counts(),
            "availability": self._availability(),
            "by_subject": payload.get("by_subject") or [],
        }


class _AllDayCalendar(_SensitiveEntity, CalendarEntity):
    """Calendar of all-day events built from the source's payload."""

    def _events(self) -> List[CalendarEvent]:
        raise NotImplementedError

    @property
    def event(self) -> Optional[CalendarEvent]:
        today = dt_util.now().date()
        upcoming = [e for e in self._events() if e.end > today]
        return min(upcoming, key=lambda e: e.start) if upcoming else None

    async def async_get_events(self, hass: Any, start_date: datetime, end_date: datetime) -> List[CalendarEvent]:
        first, last = dt_util.as_local(start_date).date(), dt_util.as_local(end_date).date()
        return [e for e in self._events() if e.start <= last and e.end > first]


def _date(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


class SickNotesCalendar(_AllDayCalendar):
    """Every sick note as an all-day event over its whole period."""

    _source = "sick_notes"
    _key = "sick_notes"
    _attr_icon = "mdi:emoticon-sick-outline"

    def _events(self) -> List[CalendarEvent]:
        events = []
        for note in (self._payload() or {}).get("notes") or []:
            start, end = _date(note.get("start_date")), _date(note.get("end_date"))
            if start is None:
                continue
            details = []
            if note.get("start_time"):
                details.append(f"from {note['start_time']}")
            if note.get("excused") is not None:
                details.append("excused" if note["excused"] else "not excused")
            if note.get("source"):
                details.append(f"reported by: {note['source']}")
            events.append(CalendarEvent(
                start=start, end=(end or start) + timedelta(days=1),
                summary="Sick", description="\n".join(details) or None,
            ))
        return events


class ClassbookCalendar(_AllDayCalendar):
    """Every class book entry as an all-day event on its date."""

    _source = "classbook"
    _key = "classbook"
    _attr_icon = "mdi:book-alert-outline"

    def _events(self) -> List[CalendarEvent]:
        events = []
        for entry in (self._payload() or {}).get("entries") or []:
            day = _date(entry.get("date"))
            if day is None:
                continue
            summary = " · ".join(p for p in (entry.get("type"), entry.get("subject")) if p) or "Class book"
            description = "\n".join(p for p in (entry.get("text"), entry.get("teacher")) if p) or None
            events.append(CalendarEvent(
                start=day, end=day + timedelta(days=1), summary=summary, description=description,
            ))
        return events
