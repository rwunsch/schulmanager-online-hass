"""The "Last fetch" diagnostic sensor of an entry and the "School status" of a student.

Both only read what the coordinator, the meetings data, the school calendar and the
opt-in modules already keep; neither sends a request. The rules are in
``status_rules`` and documented in ``documentation/Sensors_Documentation.md``.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import exam_sensors, status_rules
from .const import DOMAIN
from .coordinator import SchulmanagerDataUpdateCoordinator
from .entity_utils import SchoolBoundEntityMixin
from .response_utils import homework_date, items_or_empty
from .sensitive import enabled_sources
from .student_utils import student_key

# Coordinator sources per student, with the option that switches each on (None: always).
STUDENT_SOURCES: Tuple[Tuple[str, Optional[str], bool], ...] = (
    ("schedule", None, True),
    ("homework", "include_homework", True),
    ("exams", "include_exams", True),
    ("grades", "include_grades", False),
)
MEETING_PARTS = ("meetings", "parenttalks", "conferences")
# Every source attribute the sensor can have; new timestamps on every refresh, so they are
# kept out of the recorder. ``failing`` stays recorded: it is small and worth a history.
SOURCE_ATTRIBUTES = frozenset({
    "schedule", "homework", "exams", "grades", "letters", "meetings", "learning",
    "school_calendar", "sick_notes", "classbook", "absences",
})


def _iso(value: Any) -> Optional[str]:
    """A time as local ISO text; naive times are local time of Home Assistant."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt_util.get_default_time_zone())
    return dt_util.as_local(value).isoformat(timespec="seconds")


def collect_sources(coordinator: Any, runtime: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Status and last success of every source of one entry, combined over students and schools."""
    options = coordinator.options or {}
    data = coordinator.data or {}
    schools = list(getattr(coordinator, "api_instances", {}) or {})
    sources: Dict[str, Dict[str, Any]] = {}

    def add(name: str, pairs: Iterable[Tuple[str, Any]]) -> None:
        sources[name] = status_rules.combine((state, _iso(moment)) for state, moment in pairs)

    students = [value for value in (data.get("students") or {}).values() if isinstance(value, dict)]
    for name, option, default in STUDENT_SOURCES:
        if option is not None and not options.get(option, default):
            add(name, [(status_rules.SKIPPED, None)])
            continue
        entries = [(student.get("_sources") or {}).get(name) for student in students]
        add(name, [
            (status_rules.coordinator_source_state(entry), (entry or {}).get("last_success"))
            for entry in entries
        ])

    if options.get("include_letters", True):
        letters = (data.get("sources") or {}).get("letters") or {}
        add("letters", [
            (status_rules.coordinator_source_state(entry), (entry or {}).get("last_success"))
            for entry in (letters.get(school) for school in schools)
        ])
    else:
        add("letters", [(status_rules.SKIPPED, None)])

    meetings = runtime.get("meetings")
    if meetings is None:
        add("meetings", [(status_rules.SKIPPED, None)])
    else:
        parts = list(MEETING_PARTS) + (["learning"] if meetings.include_learning else [])
        for name, members in (("meetings", MEETING_PARTS), ("learning", ("learning",))):
            if name not in parts:
                continue
            add(name, [
                (
                    status_rules.meetings_part_state((meetings.sources.get(school) or {}).get(part)),
                    ((meetings.schools.get(school) or {}).get(part) or {}).get("fetched"),
                )
                for school in schools for part in members
            ])

    calendar = runtime.get("school_calendar")
    if calendar is None:
        add("school_calendar", [(status_rules.SKIPPED, None)])
    else:
        add("school_calendar", [
            (
                status_rules.meetings_part_state(calendar.status.get(school)),
                (calendar.schools.get(school) or {}).get("fetched"),
            )
            for school in schools
        ])

    sensitive = getattr(coordinator, "sensitive", None)
    status = ((data.get("sensitive") or {}).get("status")) or {}
    for name in enabled_sources(options):
        add(name, [
            (
                status_rules.availability_state((status.get(name) or {}).get(school)),
                sensitive.last_success(name, school) if sensitive is not None else None,
            )
            for school in schools
        ])
    return sources


class LastFetchSensor(CoordinatorEntity, SensorEntity):
    """End of the last successful refresh, with the state of every source as attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_fetch"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:cloud-check-outline"
    _unrecorded_attributes = SOURCE_ATTRIBUTES
    coordinator: SchulmanagerDataUpdateCoordinator

    def __init__(self, coordinator: Any, entry_id: str, runtime: Dict[str, Any]) -> None:
        super().__init__(coordinator)
        self._runtime = runtime
        self._attr_unique_id = f"schulmanager_last_fetch_{entry_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"service_{entry_id}")})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Meetings and the school calendar are fetched apart from the coordinator.
        for key in ("meetings", "school_calendar"):
            if (source := self._runtime.get(key)) is not None:
                self.async_on_remove(source.async_add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        """Stays available when a refresh fails: that is what it reports."""
        return True

    @property
    def native_value(self) -> Optional[datetime]:
        return self.coordinator.last_success_time

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        sources = collect_sources(self.coordinator, self._runtime)
        return {**sources, "failing": status_rules.failing(sources)}


class SchoolStatusSensor(SchoolBoundEntityMixin, CoordinatorEntity, SensorEntity):
    """Traffic light of a student: red, yellow or green, with the reasons as keys."""

    _attr_has_entity_name = True
    _attr_translation_key = "school_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = status_rules.SCHOOL_STATUS_OPTIONS

    ICONS = {
        status_rules.RED: "mdi:alert-circle",
        status_rules.YELLOW: "mdi:alert",
        status_rules.GREEN: "mdi:check-circle",
    }

    def __init__(self, coordinator: Any, student: Dict[str, Any]) -> None:
        super().__init__(coordinator)
        self.student_id = student_key(student)
        self.student_info = student
        self.institution_id = student.get("_institution_id")
        self._attr_unique_id = f"schulmanager_school_status_{self.student_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    def _loaded(self, module: str, option: Optional[str] = None, default: bool = True) -> bool:
        """The module is switched on and delivered data at least once."""
        if option is not None and not (self.coordinator.options or {}).get(option, default):
            return False
        return bool(self.coordinator.module_loaded(self.student_id, module))

    def _result(self) -> Optional[Tuple[str, List[str]]]:
        data = self.coordinator.get_student_data(self.student_id, self.institution_id)
        if not data:
            return None
        changes: Optional[int] = None
        if self._loaded("schedule"):
            changes = len([item for item in data.get("today_changes") or [] if isinstance(item, dict)])
        homework: Optional[List[date]] = None
        if self._loaded("homework", "include_homework"):
            homework = [
                day for item in items_or_empty(data.get("homework"), "homeworks")
                if (day := homework_date(item)) is not None
            ]
        exams: Optional[List[date]] = None
        if self._loaded("exams", "include_exams"):
            exams = [
                day for exam in exam_sensors._extract_exams(data.get("exams"))
                if (day := status_rules.parse_day(exam.get("date"))) is not None
            ]
        return status_rules.school_status(
            dt_util.now().date(), changes_today=changes, homework_dates=homework, exam_dates=exams,
        )

    @property
    def native_value(self) -> Optional[str]:
        result = self._result()
        return result[0] if result else None

    @property
    def icon(self) -> str:
        return self.ICONS.get(self.native_value or "", "mdi:help-circle-outline")

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        result = self._result()
        return {"reasons": result[1] if result else []}
