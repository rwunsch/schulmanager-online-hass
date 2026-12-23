"""Binary sensors per student: school today, holiday, schedule changed."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity_utils import SchoolBoundEntityMixin
from aioschulmanager.parsing import is_active_lesson, is_free_hour
from .school_calendar import get_school_calendar, holidays_today, next_holiday, school_has_calendar
from .student_utils import student_key

# Lesson types that mean "not as planned"; cancelled lessons are counted apart.
CHANGE_TYPES = {
    "changedLesson", "substitution", "specialLesson", "teacherChange", "roomChange",
    "irregularLesson",
}
MAX_LISTED_CHANGES = 30


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    school_calendar = get_school_calendar(hass, entry)
    entities: list[BinarySensorEntity] = []
    for student in coordinator.get_all_students():
        key = student_key(student)
        if key is None:
            continue
        if not coordinator.module_blocked(key, "schedule"):
            entities += [SchoolTodaySensor(coordinator, student), ScheduleChangedSensor(coordinator, student)]
        if school_calendar is not None and school_has_calendar(coordinator, student.get("_institution_id")):
            entities.append(HolidaySensor(coordinator, student, school_calendar))
    from . import sensitive_entities  # opt-in sick notes; imported here: it spans platforms

    entities += sensitive_entities.binary_sensor_entities(coordinator)
    async_add_entities(entities)


def lesson_change(lesson: dict[str, Any]) -> str | None:
    """"cancelled", "changed" or None for a lesson as planned (free hours: None)."""
    if not isinstance(lesson, dict) or is_free_hour(lesson):
        return None
    if lesson.get("type") == "cancelledLesson":
        return "cancelled"
    if lesson.get("is_substitution") or lesson.get("type") in CHANGE_TYPES:
        return "changed"
    return None


def lessons_on(schedule: Any, day: date) -> list[dict[str, Any]]:
    day_id = day.isoformat()
    return [lesson for lesson in schedule or [] if isinstance(lesson, dict) and lesson.get("date") == day_id]


def days_until_next_school_day(schedule: Any, today: date) -> list[date]:
    """Days after today with lessons, up to the next one with a lesson that takes place.

    Within a week, as the sensors do. A day whose lessons are all cancelled comes
    before the next school day and is included.
    """
    days = []
    for offset in range(1, 8):
        day = today + timedelta(days=offset)
        lessons = [lesson for lesson in lessons_on(schedule, day) if not is_free_hour(lesson)]
        if lessons:
            days.append(day)
        if any(is_active_lesson(lesson) for lesson in lessons):
            break
    return days


class _StudentBinarySensor(SchoolBoundEntityMixin, CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _key = ""

    def __init__(self, coordinator: Any, student: dict[str, Any]) -> None:
        super().__init__(coordinator)
        self.student_id = student_key(student)
        self.institution_id = student.get("_institution_id")
        self._attr_translation_key = self._key
        self._attr_unique_id = f"schulmanager_{self._key}_{self.student_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    def _schedule(self) -> list[dict[str, Any]]:
        data = self.coordinator.get_student_data(self.student_id, self.institution_id) or {}
        schedule = data.get("schedule")
        return schedule if isinstance(schedule, list) else []


class SchoolTodaySensor(_StudentBinarySensor):
    """On when today has at least one lesson that takes place."""

    _key = "school_today"
    _attr_icon = "mdi:school"
    _module = "schedule"

    @property
    def is_on(self) -> bool:
        return any(is_active_lesson(lesson) for lesson in lessons_on(self._schedule(), dt_util.now().date()))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lessons = [lesson for lesson in lessons_on(self._schedule(), dt_util.now().date())
                   if not is_free_hour(lesson)]
        return {
            "lessons": sum(1 for lesson in lessons if is_active_lesson(lesson)),
            "cancelled": sum(1 for lesson in lessons if lesson_change(lesson) == "cancelled"),
        }


class ScheduleChangedSensor(_StudentBinarySensor):
    """On when a lesson today or up to the next school day is changed or cancelled."""

    _key = "schedule_changed"
    _attr_icon = "mdi:swap-horizontal"
    _module = "schedule"
    _unrecorded_attributes = frozenset({"changes"})

    def _changes(self) -> list[dict[str, Any]]:
        schedule = self._schedule()
        today = dt_util.now().date()
        days = [today, *days_until_next_school_day(schedule, today)]
        changes = []
        for day in days:
            for lesson in lessons_on(schedule, day):
                if (kind := lesson_change(lesson)) is None:
                    continue
                changes.append({
                    "date": lesson.get("date"),
                    "hour": lesson.get("class_hour_number"),
                    "start_time": lesson.get("start_time"),
                    "subject": lesson.get("subject") or lesson.get("original_subject") or "",
                    "change": kind,
                    "type": lesson.get("type"),
                    "room": lesson.get("room") or "",
                    "original_subject": lesson.get("original_subject"),
                    "original_room": lesson.get("original_room"),
                    "comment": lesson.get("comment") or "",
                })
        return changes

    @property
    def is_on(self) -> bool:
        return bool(self._changes())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        changes = self._changes()
        return {
            "count": len(changes),
            "cancelled": sum(1 for change in changes if change["change"] == "cancelled"),
            "changes": changes[:MAX_LISTED_CHANGES],
        }


class HolidaySensor(_StudentBinarySensor):
    """On when today is within a holiday of the school calendar."""

    _key = "holiday"
    _attr_icon = "mdi:beach"

    def __init__(self, coordinator: Any, student: dict[str, Any], school_calendar: Any) -> None:
        super().__init__(coordinator, student)
        self._school_calendar = school_calendar

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._school_calendar.async_add_listener(self.async_write_ha_state))

    def _today(self) -> list | None:
        return holidays_today(self._school_calendar, self.institution_id, dt_util.now().date())

    @property
    def available(self) -> bool:
        # Without calendar data, "no holiday" would be a guess. The calendar data is
        # fetched apart from the coordinator, so a failed data refresh does not count.
        return self._today() is not None and self.coordinator.student_school_matches(
            self.student_id, self.institution_id
        )

    @property
    def is_on(self) -> bool:
        return bool(self._today())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        today = dt_util.now().date()
        zone = dt_util.get_default_time_zone()
        current = sorted(self._today() or [], key=lambda event: event.last_day(zone), reverse=True)
        upcoming = next_holiday(self._school_calendar, self.institution_id, today)
        return {
            "holiday": current[0].summary if current else None,
            "holiday_end": current[0].last_day(zone).isoformat() if current else None,
            "next_holiday": upcoming.summary if upcoming else None,
            "next_holiday_start": upcoming.first_day(zone).isoformat() if upcoming else None,
        }
