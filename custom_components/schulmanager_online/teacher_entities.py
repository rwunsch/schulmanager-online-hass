"""Entities of a teacher's own timetable (see ``teacher.py``; UNTESTED with a real teacher).

The teacher gets an own device (model "Teacher") under the account device, with a
lessons calendar and current/next lesson sensors. They reuse the translation keys of
the student entities. Created only when the login answer lists teachers.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from aioschulmanager.parsing import is_active_lesson
from .teacher import account_teachers


def _teachers(coordinator: Any) -> List[Dict[str, Any]]:
    """The account's teachers, each with its device registered under the account device."""
    teachers = account_teachers(coordinator.api_instances)
    entry = coordinator.config_entry
    if not teachers or entry is None:
        return teachers
    registry = dr.async_get(coordinator.hass)
    service = registry.async_get_device_by_identifier((DOMAIN, f"service_{entry.entry_id}"), entry.entry_id)
    for teacher in teachers:
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, teacher["key"])},
            name=teacher["name"],
            manufacturer="Schulmanager Online",
            model="Teacher",
            via_device_id=service.id if service else None,
        )
    return teachers


def calendar_entities(coordinator: Any) -> List[Any]:
    return [TeacherScheduleCalendar(coordinator, t) for t in _teachers(coordinator)]


def sensor_entities(coordinator: Any) -> List[Any]:
    return [
        cls(coordinator, t)
        for t in _teachers(coordinator)
        for cls in (TeacherCurrentLessonSensor, TeacherNextLessonSensor)
    ]


def _when(lesson: Dict[str, Any], field: str) -> Optional[datetime]:
    try:
        naive = datetime.strptime(f"{lesson['date']} {lesson[field]}", "%Y-%m-%d %H:%M:%S")
    except (KeyError, TypeError, ValueError):
        return None
    return naive.replace(tzinfo=dt_util.get_default_time_zone())


class _TeacherEntity(CoordinatorEntity):
    _attr_has_entity_name = True
    _key = ""

    def __init__(self, coordinator: Any, teacher: Dict[str, Any]) -> None:
        super().__init__(coordinator)
        self.teacher_key = teacher["key"]
        self._attr_translation_key = self._key
        self._attr_unique_id = f"schulmanager_{self._key}_{self.teacher_key}"
        # The device itself is registered in _teachers().
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, self.teacher_key)})

    def _schedule(self) -> Optional[List[Dict[str, Any]]]:
        teacher = ((self.coordinator.data or {}).get("teachers") or {}).get(self.teacher_key) or {}
        schedule = teacher.get("schedule")
        return schedule if isinstance(schedule, list) else None

    def _lessons(self) -> List[Dict[str, Any]]:
        return [l for l in self._schedule() or [] if isinstance(l, dict) and is_active_lesson(l)]

    @property
    def available(self) -> bool:
        return super().available and self._schedule() is not None


class TeacherScheduleCalendar(_TeacherEntity, CalendarEntity):
    _key = "schedule"
    _attr_icon = "mdi:human-male-board"

    def _events(self) -> List[CalendarEvent]:
        events = []
        for lesson in self._schedule() or []:
            if not isinstance(lesson, dict) or lesson.get("type") == "freeHour":
                continue
            start, end = _when(lesson, "start_time"), _when(lesson, "end_time")
            if start is None or end is None or end <= start:
                continue
            summary = lesson.get("subject") or lesson.get("original_subject") or "Lesson"
            if lesson.get("type") == "cancelledLesson":
                summary = f"❌ {summary}"
            elif lesson.get("is_substitution"):
                summary = f"🔁 {summary}"
            details = [f"Room: {lesson['room']}"] if lesson.get("room") else []
            if lesson.get("comment"):
                details.append(str(lesson["comment"]))
            events.append(CalendarEvent(
                start=start, end=end, summary=summary,
                description="\n".join(details) or None, location=lesson.get("room") or None,
            ))
        return events

    @property
    def event(self) -> Optional[CalendarEvent]:
        now = dt_util.now()
        upcoming = [e for e in self._events() if e.end > now]
        return min(upcoming, key=lambda e: e.start) if upcoming else None

    async def async_get_events(self, hass: Any, start_date: datetime, end_date: datetime) -> List[CalendarEvent]:
        return [e for e in self._events() if e.start < end_date and e.end > start_date]


class _TeacherLessonSensor(_TeacherEntity, SensorEntity):
    _attr_icon = "mdi:human-male-board"

    def _lesson(self) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    @property
    def native_value(self) -> Optional[str]:
        lesson = self._lesson()
        return (lesson.get("subject") or None) if lesson else None

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        lesson = self._lesson() or {}
        return {k: lesson.get(k) for k in ("date", "start_time", "end_time", "room", "type", "is_substitution")}


class TeacherCurrentLessonSensor(_TeacherLessonSensor):
    _key = "lesson_current"

    def _lesson(self) -> Optional[Dict[str, Any]]:
        now = dt_util.now()
        for lesson in self._lessons():
            start, end = _when(lesson, "start_time"), _when(lesson, "end_time")
            if start and end and start <= now <= end:
                return lesson
        return None


class TeacherNextLessonSensor(_TeacherLessonSensor):
    _key = "lesson_next"

    def _lesson(self) -> Optional[Dict[str, Any]]:
        now = dt_util.now()
        upcoming = [(s, l) for l in self._lessons() if (s := _when(l, "start_time")) and s > now]
        return min(upcoming, key=lambda pair: pair[0])[1] if upcoming else None
