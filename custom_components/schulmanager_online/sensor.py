"""Sensor platform for Schulmanager Online."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    SENSOR_SCHOOL_END,
    SENSOR_SCHOOL_START,
    ATTR_CLASS_NAME,
    ATTR_STUDENT_ID,
    ATTR_STUDENT_NAME,
    DOMAIN,
    ICON_CALENDAR,
    ICON_CALENDAR_TODAY,
    ICON_CALENDAR_WEEK,
    ICON_CLOCK,
    ICON_CLOCK_ALERT,
    ICON_HOMEWORK,
    ICON_HOMEWORK_DUE,
    ICON_HOMEWORK_OVERDUE,
    ICON_HOMEWORK_UPCOMING,
    ICON_EXAM_TODAY,
    ICON_EXAM_UPCOMING,
    ICON_EXAM_WEEK,
    ICON_PLAY_CIRCLE,
    ICON_SCHOOL,
    ICON_SWAP_HORIZONTAL,
    SENSOR_CHANGES_DETECTED,
    SENSOR_CURRENT_LESSON,
    SENSOR_HOMEWORK_DUE_TODAY,
    SENSOR_HOMEWORK_DUE_TOMORROW,
    SENSOR_HOMEWORK_OVERDUE,
    SENSOR_HOMEWORK_OVERVIEW,
    SENSOR_HOMEWORK_UPCOMING,
    SENSOR_EXAMS_TODAY,
    SENSOR_EXAMS_THIS_WEEK,
    SENSOR_EXAMS_NEXT_WEEK,
    SENSOR_EXAMS_UPCOMING,
    SENSOR_NEXT_LESSON,
    SENSOR_NEXT_WEEK,
    SENSOR_THIS_WEEK,
    SENSOR_TODAY_CHANGES,
    SENSOR_TODAY_LESSONS,
    SENSOR_TOMORROW_LESSONS,
    SENSOR_NEXT_SCHOOL_DAY,
)
from .coordinator import SchulmanagerDataUpdateCoordinator
from .entity_utils import SchoolBoundEntityMixin
from .school_day_sensors import get_school_day_bounds
from .student_utils import student_key
from . import module_status
from . import schedule_sensors
from . import homework_sensors
from . import exam_sensors

_LOGGER = logging.getLogger(__name__)


def _module_of(sensor: str) -> str:
    """The Schulmanager module a sensor gets its data from."""
    return next((module for module in ("homework", "exams") if sensor.startswith(module)), "schedule")


SENSOR_DESCRIPTIONS = [
    SensorEntityDescription(
        key=SENSOR_SCHOOL_START, translation_key=SENSOR_SCHOOL_START, name="School Start", icon=ICON_CLOCK,
    ),
    SensorEntityDescription(
        key=SENSOR_SCHOOL_END, translation_key=SENSOR_SCHOOL_END, name="School End", icon=ICON_CLOCK,
    ),
    SensorEntityDescription(
        key=SENSOR_CURRENT_LESSON, translation_key=SENSOR_CURRENT_LESSON,
        name="Current Lesson",
        icon=ICON_PLAY_CIRCLE,
    ),
    SensorEntityDescription(
        key=SENSOR_NEXT_LESSON, translation_key=SENSOR_NEXT_LESSON,
        name="Next Lesson",
        icon=ICON_CLOCK,
    ),
    SensorEntityDescription(
        key=SENSOR_TODAY_LESSONS, translation_key=SENSOR_TODAY_LESSONS,
        name="Lessons Today",
        icon=ICON_CALENDAR_TODAY,
    ),
    SensorEntityDescription(
        key=SENSOR_TODAY_CHANGES, translation_key=SENSOR_TODAY_CHANGES,
        name="Changes Today",
        icon=ICON_CLOCK_ALERT,
    ),
    SensorEntityDescription(
        key=SENSOR_TOMORROW_LESSONS, translation_key=SENSOR_TOMORROW_LESSONS,
        name="Lessons Tomorrow",
        icon=ICON_CALENDAR,
    ),
    SensorEntityDescription(
        key=SENSOR_NEXT_SCHOOL_DAY, translation_key=SENSOR_NEXT_SCHOOL_DAY,
        name="Lessons Next School Day",
        icon=ICON_CALENDAR,
    ),
    SensorEntityDescription(
        key=SENSOR_THIS_WEEK, translation_key=SENSOR_THIS_WEEK,
        name="Lessons This Week",
        icon=ICON_CALENDAR_WEEK,
    ),
    SensorEntityDescription(
        key=SENSOR_NEXT_WEEK, translation_key=SENSOR_NEXT_WEEK,
        name="Lessons Next Week",
        icon=ICON_CALENDAR_WEEK,
    ),
    SensorEntityDescription(
        key=SENSOR_CHANGES_DETECTED, translation_key=SENSOR_CHANGES_DETECTED,
        name="Changes Detected",
        icon=ICON_SWAP_HORIZONTAL,
    ),
]

HOMEWORK_SENSOR_DESCRIPTIONS = [
    SensorEntityDescription(
        key=SENSOR_HOMEWORK_DUE_TODAY, translation_key=SENSOR_HOMEWORK_DUE_TODAY,
        name="Homework Due Today",
        icon=ICON_HOMEWORK_DUE,
    ),
    SensorEntityDescription(
        key=SENSOR_HOMEWORK_DUE_TOMORROW, translation_key=SENSOR_HOMEWORK_DUE_TOMORROW,
        name="Homework Due Tomorrow",
        icon=ICON_HOMEWORK_UPCOMING,
    ),
    SensorEntityDescription(
        key=SENSOR_HOMEWORK_OVERDUE, translation_key=SENSOR_HOMEWORK_OVERDUE,
        name="Homework Overdue",
        icon=ICON_HOMEWORK_OVERDUE,
    ),
    SensorEntityDescription(
        key=SENSOR_HOMEWORK_UPCOMING, translation_key=SENSOR_HOMEWORK_UPCOMING,
        name="Homework Upcoming",
        icon=ICON_HOMEWORK,
    ),
    SensorEntityDescription(
        key=SENSOR_HOMEWORK_OVERVIEW, translation_key=SENSOR_HOMEWORK_OVERVIEW,
        name="Homework Overview",
        icon=ICON_HOMEWORK,
    ),
]

EXAM_SENSOR_DESCRIPTIONS = [
    SensorEntityDescription(
        key=SENSOR_EXAMS_TODAY, translation_key=SENSOR_EXAMS_TODAY,
        name="Exams Today",
        icon=ICON_EXAM_TODAY,
    ),
    SensorEntityDescription(
        key=SENSOR_EXAMS_THIS_WEEK, translation_key=SENSOR_EXAMS_THIS_WEEK,
        name="Exams This Week",
        icon=ICON_EXAM_WEEK,
    ),
    SensorEntityDescription(
        key=SENSOR_EXAMS_NEXT_WEEK, translation_key=SENSOR_EXAMS_NEXT_WEEK,
        name="Exams Next Week",
        icon=ICON_EXAM_WEEK,
    ),
    SensorEntityDescription(
        key=SENSOR_EXAMS_UPCOMING, translation_key=SENSOR_EXAMS_UPCOMING,
        name="Exams Upcoming",
        icon=ICON_EXAM_UPCOMING,
    ),
]


def _empty_student_data(student_info: Dict[str, Any], status: str = "not_loaded") -> Dict[str, Any]:
    """Return stable empty student data for sensor rendering."""
    return {
        "info": student_info,
        "schedule": [],
        "current_lesson": None,
        "next_lesson": None,
        "today_lessons": [],
        "today_changes": [],
        "tomorrow_lessons": [],
        "next_school_day": [],
        "this_week": [],
        "next_week": [],
        "changes_detected": {
            "has_changes": False,
            "changes": [],
            "change_count": 0,
        },
        "homework": {"homeworks": []},
        "grades": {"grades": []},
        "exams": {"exams": [], "data": []},
        "_data_status": status,
        "_last_error": "",
    }


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensor platform."""
    data = hass.data[DOMAIN][config_entry.entry_id]
    coordinator = data["coordinator"]
    students = data["students"]
    
    entities: List[SensorEntity] = []
    
    # Create sensors for each student
    for student in students:
        student_id = student_key(student)
        if not student_id:
            continue
        
        # Get institution info from student data (supports multi-school)
        student_institution_id = student.get("_institution_id")
        student_institution_name = student.get("_institution_name")
        student_institution_name_short = student.get("_institution_name_short")
        student_institution_city = student.get("_institution_city")
        student_institution_address = student.get("_institution_address")
            
        # Schedule sensors
        for description in (
            [] if coordinator.module_blocked(student_id, "schedule") else SENSOR_DESCRIPTIONS
        ):
            entities.append(
                SchulmanagerOnlineSensor(
                    coordinator=coordinator,
                    description=description,
                    student_id=student_id,
                    student_info=student,
                    institution_id=student_institution_id,
                    institution_name=student_institution_name,
                    institution_name_short=student_institution_name_short,
                    institution_city=student_institution_city,
                    institution_address=student_institution_address,
                )
            )
        
        # Homework sensors (if enabled)
        if config_entry.options.get("include_homework", True) and not coordinator.module_blocked(
            student_id, "homework"
        ):
            for description in HOMEWORK_SENSOR_DESCRIPTIONS:
                entities.append(
                    SchulmanagerOnlineSensor(
                        coordinator=coordinator,
                        description=description,
                        student_id=student_id,
                        student_info=student,
                        institution_id=student_institution_id,
                        institution_name=student_institution_name,
                        institution_name_short=student_institution_name_short,
                        institution_city=student_institution_city,
                        institution_address=student_institution_address,
                    )
                )
        
        # Exam sensors (if enabled)
        if config_entry.options.get("include_exams", True) and not coordinator.module_blocked(
            student_id, "exams"
        ):
            for description in EXAM_SENSOR_DESCRIPTIONS:
                entities.append(
                    SchulmanagerOnlineSensor(
                        coordinator=coordinator,
                        description=description,
                        student_id=student_id,
                        student_info=student,
                        institution_id=student_institution_id,
                        institution_name=student_institution_name,
                        institution_name_short=student_institution_name_short,
                        institution_city=student_institution_city,
                        institution_address=student_institution_address,
                    )
                )

        # Grade sensors (if enabled)
        if config_entry.options.get("include_grades", False):
            subjects_map = _collect_grade_subjects(
                coordinator.get_student_data(student_id, student.get("_institution_id"))
            )
            for subject_key, subject_names in subjects_map.items():
                entities.append(
                    GradeSubjectAverageSensor(
                        coordinator=coordinator,
                        student_id=student_id,
                        student_info=student,
                        subject_key=subject_key,
                        subject_abbrev=subject_names.get("abbrev") or subject_key,
                        subject_name=subject_names.get("name") or subject_key,
                    )
                )
            entities.append(
                GradesOverallAverageSensor(
                    coordinator=coordinator,
                    student_id=student_id,
                    student_info=student,
                )
            )
            entities.append(
                GradesOverviewSensor(
                    coordinator=coordinator,
                    student_id=student_id,
                    student_info=student,
                )
            )
    
    # Unread letters and messages belong to the parent's account at a school.
    for school_id in data["api_instances"]:
        school_name = next((
            student.get("_institution_name_short") for student in students
            if student.get("_institution_id") == school_id
        ), None)
        for kind, option in (("letters", "include_letters"), ("messages", "include_messages")):
            if config_entry.options.get(option, True) and not coordinator.account_source_blocked(
                f"unread_{kind}", school_id
            ):
                entities.append(UnreadCountSensor(
                    coordinator, config_entry.entry_id, school_id,
                    school_name if len(data["api_instances"]) > 1 else None, kind,
                ))

    # Next parent-teacher meeting and (opt-in) new learning units
    from .meetings import meeting_sensor_entities

    entities.extend(meeting_sensor_entities(hass, config_entry, coordinator))

    # Traffic light per student and the entry's "Last fetch" diagnostic sensor
    from .school_calendar import get_school_calendar
    from .status_sensors import LastFetchSensor, SchoolStatusSensor

    get_school_calendar(hass, config_entry)  # shared with the binary sensors; follow its updates

    entities.extend(
        SchoolStatusSensor(coordinator, student) for student in students if student_key(student)
    )
    entities.append(LastFetchSensor(coordinator, config_entry.entry_id, data))

    # Opt-in sensitive sensors and a teacher's own lessons (imported here: they span platforms)
    from . import sensitive_entities, teacher_entities

    entities += sensitive_entities.sensor_entities(coordinator)
    entities += teacher_entities.sensor_entities(coordinator)
    async_add_entities(entities)


class UnreadCountSensor(CoordinatorEntity, SensorEntity):
    """Number of unread letters or messages at one school."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        entry_id: str,
        school_id: Any,
        school_name: Optional[str],
        kind: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._school_id = school_id
        self._kind = kind
        self._attr_unique_id = f"schulmanager_unread_{kind}_{entry_id}_{school_id}"
        # Account-level: lives on the account's service device, named after the school
        # only when the account has several schools.
        if school_name:
            self._attr_translation_key = f"unread_{kind}_school"
            self._attr_translation_placeholders = {"school": school_name}
        else:
            self._attr_translation_key = f"unread_{kind}"
        self._attr_icon = "mdi:email-alert-outline" if kind == "letters" else "mdi:message-badge-outline"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"service_{entry_id}")})

    @property
    def available(self) -> bool:
        """Unavailable while the count could not be read."""
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> Optional[int]:
        """Return the number of unread items."""
        return (self.coordinator.data or {}).get("unread", {}).get(self._kind, {}).get(self._school_id)


class SchulmanagerOnlineSensor(SchoolBoundEntityMixin, CoordinatorEntity, SensorEntity):
    """Representation of a Schulmanager Online sensor."""

    _attr_has_entity_name = True

    # Large lists for dashboards and the per-source status (new timestamps on every
    # refresh): live in the state machine, kept out of the recorder database. Small
    # scalar attributes (counts, times, subject, room, ...) stay recorded.
    _unrecorded_attributes = frozenset({
        "by_date", "homework", "exams", "lessons", "lessons_by_hour", "lessons_by_day",
        "free_hours", "events", "event_periods", "scheduled_periods",
        "scheduled_periods_by_day", "cancelled_lessons", "cancelled_periods", "changes",
        "source_status",
    })

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        description: SensorEntityDescription,
        student_id: int,
        student_info: Dict[str, Any],
        institution_id: Optional[int] = None,
        institution_name: Optional[str] = None,
        institution_name_short: Optional[str] = None,
        institution_city: Optional[str] = None,
        institution_address: Optional[str] = None,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        
        self.entity_description = description
        self._module = _module_of(description.key)
        self.student_id = student_id
        self.student_info = student_info
        self.institution_id = institution_id
        self.institution_name = institution_name
        self.institution_name_short = institution_name_short
        self.institution_city = institution_city
        self.institution_address = institution_address
        
        # unique_id is keyed by the stable student_id (not the name, which can
        # collide between siblings or change) - see student_utils/migration
        # in __init__.py for entities created before this fix. The entity name is
        # the short translated name; Home Assistant puts the student's device name
        # in front of it.

        self._attr_unique_id = f"schulmanager_{description.key}_{student_id}"

    @property
    def device_info(self) -> DeviceInfo:
        """Link to the student's device; its name is set in devices.py only."""
        return DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    @property
    def native_value(self) -> Optional[str]:
        """Return the state of the sensor."""
        student_data = self.coordinator.get_student_data(self.student_id, self.institution_id)
        if not student_data:
            student_data = _empty_student_data(self.student_info)

        # Schedule sensors
        if self.entity_description.key in (SENSOR_SCHOOL_START, SENSOR_SCHOOL_END):
            bounds = get_school_day_bounds(student_data, dt_util.now())
            return bounds[
                "start_time" if self.entity_description.key == SENSOR_SCHOOL_START else "end_time"
            ]
        elif self.entity_description.key == SENSOR_CURRENT_LESSON:
            return schedule_sensors.get_current_lesson_state(student_data)
        elif self.entity_description.key == SENSOR_NEXT_LESSON:
            return schedule_sensors.get_next_lesson_state(student_data)
        elif self.entity_description.key == SENSOR_TODAY_LESSONS:
            return schedule_sensors.get_today_lessons_count(student_data)
        elif self.entity_description.key == SENSOR_TODAY_CHANGES:
            return schedule_sensors.get_today_changes_count(student_data)
        elif self.entity_description.key == SENSOR_TOMORROW_LESSONS:
            return schedule_sensors.get_tomorrow_lessons_count(student_data)
        elif self.entity_description.key == SENSOR_NEXT_SCHOOL_DAY:
            return schedule_sensors.get_next_school_day_lessons_count(student_data)
        elif self.entity_description.key == SENSOR_THIS_WEEK:
            return schedule_sensors.get_this_week_summary(student_data)
        elif self.entity_description.key == SENSOR_NEXT_WEEK:
            return schedule_sensors.get_next_week_summary(student_data)
        elif self.entity_description.key == SENSOR_CHANGES_DETECTED:
            return schedule_sensors.get_changes_detected_state(student_data)
        
        # Homework sensors
        elif self.entity_description.key == SENSOR_HOMEWORK_DUE_TODAY:
            return homework_sensors.get_homework_due_today_count(student_data)
        elif self.entity_description.key == SENSOR_HOMEWORK_DUE_TOMORROW:
            return homework_sensors.get_homework_due_tomorrow_count(student_data)
        elif self.entity_description.key == SENSOR_HOMEWORK_OVERDUE:
            return homework_sensors.get_homework_overdue_count(student_data)
        elif self.entity_description.key == SENSOR_HOMEWORK_UPCOMING:
            return homework_sensors.get_homework_upcoming_count(student_data)
        elif self.entity_description.key == SENSOR_HOMEWORK_OVERVIEW:
            return homework_sensors.get_homework_overview_count(student_data)
        
        # Exam sensors
        elif self.entity_description.key == SENSOR_EXAMS_TODAY:
            return exam_sensors.get_exams_today_count(student_data)
        elif self.entity_description.key == SENSOR_EXAMS_THIS_WEEK:
            return exam_sensors.get_exams_this_week_count(student_data)
        elif self.entity_description.key == SENSOR_EXAMS_NEXT_WEEK:
            return exam_sensors.get_exams_next_week_count(student_data)
        elif self.entity_description.key == SENSOR_EXAMS_UPCOMING:
            return exam_sensors.get_exams_upcoming_count(student_data)
        
        return None

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        """Return the state attributes."""
        student_data = self.coordinator.get_student_data(self.student_id, self.institution_id)
        if not student_data:
            student_data = _empty_student_data(self.student_info)

        attributes = {
            ATTR_STUDENT_ID: self.student_info.get("id", self.student_id),
            ATTR_STUDENT_NAME: f"{self.student_info.get('firstname', '')} {self.student_info.get('lastname', '')}",
        }
        
        # Add institution information if available
        if self.institution_id is not None:
            attributes["institution_id"] = self.institution_id
        if self.institution_name:
            attributes["institution_name"] = self.institution_name
        if self.institution_name_short:
            attributes["institution_name_short"] = self.institution_name_short
        if self.institution_city:
            attributes["institution_city"] = self.institution_city
        if self.institution_address:
            attributes["institution_address"] = self.institution_address

        # NOTE: schedule_config removed - timing now comes from API class_hours data

        # Add student class info
        if "info" in student_data:
            student_info = student_data["info"]
            attributes[ATTR_CLASS_NAME] = student_info.get("classId", "")

        attributes["data_status"] = student_data.get("_data_status", "loaded")
        attributes["last_error"] = student_data.get("_last_error", "")
        # Per-source status (schedule, homework, grades, exams) with last success time.
        attributes["source_status"] = student_data.get("_sources", {})
        if self._module == "homework":
            # Why the value is empty when the school does not offer or release homework.
            attributes["availability"] = (
                (student_data.get("_sources") or {}).get("homework") or {}
            ).get("availability")

        # Schedule sensors
        if self.entity_description.key in (SENSOR_SCHOOL_START, SENSOR_SCHOOL_END):
            bounds = get_school_day_bounds(student_data, dt_util.now())
            attributes.update(
                {key: bounds[key] for key in ("school_date", "schedule_source", "lesson_count")}
            )
        elif self.entity_description.key == SENSOR_CURRENT_LESSON:
            attributes.update(schedule_sensors.get_current_lesson_attributes(student_data))
        elif self.entity_description.key == SENSOR_NEXT_LESSON:
            attributes.update(schedule_sensors.get_next_lesson_attributes(student_data))
        elif self.entity_description.key == SENSOR_TODAY_LESSONS:
            attributes.update(schedule_sensors.get_today_lessons_attributes(student_data))
        elif self.entity_description.key == SENSOR_TODAY_CHANGES:
            attributes.update(schedule_sensors.get_today_changes_attributes(student_data))
        elif self.entity_description.key == SENSOR_TOMORROW_LESSONS:
            attributes.update(schedule_sensors.get_tomorrow_lessons_attributes(student_data))
        elif self.entity_description.key == SENSOR_NEXT_SCHOOL_DAY:
            attributes.update(schedule_sensors.get_next_school_day_lessons_attributes(student_data))
        elif self.entity_description.key == SENSOR_THIS_WEEK:
            attributes.update(schedule_sensors.get_this_week_attributes(student_data))
        elif self.entity_description.key == SENSOR_NEXT_WEEK:
            attributes.update(schedule_sensors.get_next_week_attributes(student_data))
        elif self.entity_description.key == SENSOR_CHANGES_DETECTED:
            attributes.update(schedule_sensors.get_changes_detected_attributes(student_data))
        
        # Homework sensors
        elif self.entity_description.key == SENSOR_HOMEWORK_DUE_TODAY:
            attributes.update(homework_sensors.get_homework_due_today_attributes(student_data))
        elif self.entity_description.key == SENSOR_HOMEWORK_DUE_TOMORROW:
            attributes.update(homework_sensors.get_homework_due_tomorrow_attributes(student_data))
        elif self.entity_description.key == SENSOR_HOMEWORK_OVERDUE:
            attributes.update(homework_sensors.get_homework_overdue_attributes(student_data))
        elif self.entity_description.key == SENSOR_HOMEWORK_UPCOMING:
            attributes.update(homework_sensors.get_homework_upcoming_attributes(student_data))
        elif self.entity_description.key == SENSOR_HOMEWORK_OVERVIEW:
            attributes.update(homework_sensors.get_homework_overview_attributes(student_data))
        
        # Exam sensors
        elif self.entity_description.key == SENSOR_EXAMS_TODAY:
            attributes.update(exam_sensors.get_exams_today_attributes(student_data))
        elif self.entity_description.key == SENSOR_EXAMS_THIS_WEEK:
            attributes.update(exam_sensors.get_exams_this_week_attributes(student_data))
        elif self.entity_description.key == SENSOR_EXAMS_NEXT_WEEK:
            attributes.update(exam_sensors.get_exams_next_week_attributes(student_data))
        elif self.entity_description.key == SENSOR_EXAMS_UPCOMING:
            attributes.update(exam_sensors.get_exams_upcoming_attributes(student_data))

        return attributes


def _collect_grade_subjects(student_data: Dict[str, Any] | None) -> Dict[str, Dict[str, str]]:
    """Collect subjects from grades payload into a dict: key -> {name, abbrev}."""
    subjects: Dict[str, Dict[str, str]] = {}
    if not student_data:
        return subjects
    grades_payload = student_data.get("grades", {}) or {}
    grade_items: List[Dict[str, Any]] = []
    if isinstance(grades_payload, dict):
        grade_items = grades_payload.get("grades", []) or []
    elif isinstance(grades_payload, list):
        grade_items = grades_payload
    for g in grade_items:
        subj = g.get("subject") or {}
        if isinstance(subj, dict):
            name = subj.get("name") or subj.get("longName") or "Subject"
            abbr = subj.get("abbreviation") or subj.get("shortName") or name
        else:
            name = str(subj)
            abbr = name
        key = (abbr or name).strip() or "subject"
        if key not in subjects:
            subjects[key] = {"name": name, "abbrev": abbr}
    return subjects


def _parse_german_grade(value: Any) -> float | None:
    """Parse German grade formats like '2+', '2-', '0~3' or numeric to float.
    Returns None if parsing fails.
    """
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except Exception:
            return None
    s = str(value).strip()
    if not s:
        return None
    if "~" in s:
        try:
            return float(s.split("~")[1])
        except Exception:
            return None
    if s.endswith("+") or s.endswith("-"):
        try:
            return float(s[:-1])
        except Exception:
            return None
    try:
        return float(s.replace(",", "."))
    except Exception:
        return None


def _grade_number(grade: Any) -> float | None:
    """Value of one grade on the German 1-6 scale, or None when it has none.

    Grades from the current API carry their grading system and a numeric value
    that already includes the school's tendency setting. Only the 1-6 system
    counts; points (0-15) and annotations are never mixed into a grade average.
    Entries without that information keep the earlier text parsing.
    """
    if not isinstance(grade, dict):
        return None
    system = grade.get("grading_system")
    if system is not None:
        if system != 0:
            return None
        value = grade.get("numeric_value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)
    return _parse_german_grade(grade.get("value"))


# Every average of this integration is its own calculation, never Schulmanager's. The
# web client weights grades, grade types and grading blocks according to course settings;
# the integration reads the weightings but does not apply them, so these values can differ
# from the school's. See documentation/Grades_API_Documentation.md.
AVERAGE_LABELS: Dict[str, Any] = {
    "average_type": "unweighted",
    "official_average": False,
    "grading_system": "grade_1_6",
}


def _average_release(student_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the school's settings say about showing averages to parents and students.

    The web client shows averages to them only when final grades are released
    (``finalGradesAreVisibleForParents``). The integration still shows its own
    calculated average and says so with ``average_released: false``; hiding a value
    computed from grades the parent can already see would only make it "unknown".
    """
    source = ((student_data or {}).get("_sources") or {}).get("grades") or {}
    stage = (source.get("release") or {}).get("stage")
    released = module_status.averages_released(stage) if isinstance(stage, str) else None
    return {"average_released": released, "release_stage": stage if isinstance(stage, str) else None}


def _grades_availability(student_data: Optional[Dict[str, Any]]) -> Optional[str]:
    """``availability`` of the grades source, e.g. ``not_released`` with an empty value."""
    source = ((student_data or {}).get("_sources") or {}).get("grades") or {}
    return source.get("availability")


class GradeSubjectAverageSensor(
    SchoolBoundEntityMixin, CoordinatorEntity[SchulmanagerDataUpdateCoordinator], SensorEntity
):
    """Average grade for a specific subject."""

    _attr_has_entity_name = True
    _attr_icon = ICON_SCHOOL
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        student_id: int,
        student_info: Dict[str, Any],
        subject_key: str,
        subject_abbrev: str,
        subject_name: str,
    ) -> None:
        super().__init__(coordinator)
        self.student_id = student_id
        self.student_info = student_info
        self.subject_key = subject_key
        self.subject_abbrev = subject_abbrev
        self.subject_name_full = subject_name
        safe_key = subject_key.lower().replace(" ", "_")
        self._attr_unique_id = f"schulmanager_grades_avg_{student_id}_{safe_key}"
        self._attr_translation_key = "grades_average_subject"
        self._attr_translation_placeholders = {"subject": subject_abbrev}

    @property
    def device_info(self) -> DeviceInfo:
        """Link to the student's device; its name is set in devices.py only."""
        return DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    @property
    def native_value(self) -> Optional[float]:
        student_data = self.coordinator.get_student_data(self.student_id, self.student_info.get("_institution_id"))
        if not student_data:
            return None
        grades_payload = student_data.get("grades", {}) or {}
        if isinstance(grades_payload, dict):
            items = grades_payload.get("grades", []) or []
        else:
            items = grades_payload or []
        values: List[float] = []
        for g in items:
            subj = g.get("subject") or {}
            if isinstance(subj, dict):
                abbr = subj.get("abbreviation") or subj.get("shortName") or subj.get("name")
            else:
                abbr = str(subj)
            if (abbr or "").strip() != self.subject_key:
                continue
            v = _grade_number(g)
            if v is not None and 1.0 <= v <= 6.0:
                values.append(v)
        if not values:
            return None
        return round(sum(values) / len(values), 2)

    @property
    def extra_state_attributes(self) -> Dict[str, Any] | None:
        student_data = self.coordinator.get_student_data(self.student_id, self.student_info.get("_institution_id"))
        if not student_data:
            return None
        grades_payload = student_data.get("grades", {}) or {}
        if isinstance(grades_payload, dict):
            items = grades_payload.get("grades", []) or []
        else:
            items = grades_payload or []
        count = 0
        for g in items:
            subj = g.get("subject") or {}
            if isinstance(subj, dict):
                abbr = subj.get("abbreviation") or subj.get("shortName") or subj.get("name")
            else:
                abbr = str(subj)
            if (abbr or "").strip() != self.subject_key:
                continue
            if _grade_number(g) is not None:
                count += 1
        return {
            "subject": self.subject_name_full,
            "subject_abbrev": self.subject_abbrev,
            "grades_count": count,
            **AVERAGE_LABELS,
            **_average_release(student_data),
            "availability": _grades_availability(student_data),
        }


# Cap of single grades in the overview attribute; the rest stays in the coordinator data.
OVERVIEW_MAX_GRADES = 150


def build_grades_overview(student_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Grades grouped by subject for dashboards, from the data of the last refresh.

    Each subject lists its single grades (individual grades and test grades, oldest first,
    with Notenbereich and weighting as the school delivered them) and its final grades.
    ``average`` is the integration's own unweighted mean of the 1-6 grades, also when
    the school does not release averages (``average_released`` false); see
    ``AVERAGE_LABELS``.
    """
    payload = (student_data or {}).get("grades") or {}
    items = payload.get("grades") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        items = []  # e.g. grades None while final grades are a list
    finals = payload.get("final_grades") if isinstance(payload, dict) else None
    release = _average_release(student_data)
    subjects: Dict[str, Dict[str, Any]] = {}

    def subject_entry(grade: Dict[str, Any]) -> Dict[str, Any]:
        subject = grade.get("subject") if isinstance(grade.get("subject"), dict) else {}
        name = subject.get("name") or subject.get("abbreviation") or ""
        key = subject.get("abbreviation") or name
        entry = subjects.get(key)
        if entry is None:
            entry = subjects[key] = {
                "subject": name, "abbreviation": subject.get("abbreviation") or "",
                "grades": [], "final_grades": [],
            }
        return entry

    shown = 0
    total = 0
    values: Dict[int, List[float]] = {}  # per subject entry, all grades (not only shown ones)
    for grade in items:
        if not isinstance(grade, dict):
            continue
        total += 1
        entry = subject_entry(grade)
        value = _grade_number(grade)
        if value is not None and 1.0 <= value <= 6.0:
            values.setdefault(id(entry), []).append(value)
        if shown >= OVERVIEW_MAX_GRADES:
            continue
        shown += 1
        block = grade.get("grading_block") if isinstance(grade.get("grading_block"), dict) else {}
        grade_type = grade.get("grade_type") if isinstance(grade.get("grade_type"), dict) else {}
        entry["grades"].append({
            "date": grade.get("date"),
            "value": grade.get("value"),
            "kind": grade.get("kind"),
            "grading_system": grade.get("grading_system"),
            "weighting": grade.get("weighting"),
            "block": block.get("name"),
            "type": grade_type.get("name"),
        })
    for final in finals if isinstance(finals, list) else []:
        if isinstance(final, dict):
            subject_entry(final)["final_grades"].append({
                "value": final.get("value"),
                "period": final.get("grading_period_type"),
                "authorized": final.get("is_authorized"),
            })
    for entry in subjects.values():
        entry_values = values.get(id(entry), [])
        # The integration's own average, also when the school does not release averages
        # (then ``average_released`` is false).
        entry["average"] = (
            round(sum(entry_values) / len(entry_values), 2) if entry_values else None
        )
        entry["grades_count"] = len(entry_values)
    ordered = sorted(subjects.values(), key=lambda e: (e["subject"] == "", e["subject"].lower()))
    return {
        "subjects": ordered,
        "grading_period_type": payload.get("grading_period_type") if isinstance(payload, dict) else None,
        "count": total,
        "shown_count": shown,
        "truncated": shown < total,
        **AVERAGE_LABELS,
        **release,
    }


class GradesOverviewSensor(SchoolBoundEntityMixin, CoordinatorEntity[SchulmanagerDataUpdateCoordinator], SensorEntity):
    """All grades of the selected period, grouped by subject, for dashboards."""

    _attr_has_entity_name = True
    _attr_icon = ICON_SCHOOL
    _attr_translation_key = "grades_overview"
    # Large list: live in the state machine, kept out of the recorder database.
    _unrecorded_attributes = frozenset({"subjects"})

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        student_id: int,
        student_info: Dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self.student_id = student_id
        self.student_info = student_info
        self._attr_unique_id = f"schulmanager_grades_overview_{student_id}"

    @property
    def device_info(self) -> DeviceInfo:
        """Link to the student's device; its name is set in devices.py only."""
        return DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    def _student_data(self) -> Optional[Dict[str, Any]]:
        return self.coordinator.get_student_data(self.student_id, self.student_info.get("_institution_id"))

    @property
    def native_value(self) -> Optional[int]:
        """Number of single grades (individual and test grades) in the selected period."""
        student_data = self._student_data()
        if not student_data:
            return None
        # Same count as build_grades_overview, without building the whole overview twice.
        payload = student_data.get("grades") or {}
        items = payload.get("grades") if isinstance(payload, dict) else payload
        return sum(1 for grade in items if isinstance(grade, dict)) if isinstance(items, list) else 0

    @property
    def extra_state_attributes(self) -> Dict[str, Any] | None:
        student_data = self._student_data()
        if not student_data:
            return None
        source = (student_data.get("_sources") or {}).get("grades") or {}
        return {
            **build_grades_overview(student_data),
            "availability": source.get("availability"),
            "source_status": source,
        }


class GradesOverallAverageSensor(
    SchoolBoundEntityMixin, CoordinatorEntity[SchulmanagerDataUpdateCoordinator], SensorEntity
):
    """Overall average grade for a student across subjects."""

    _attr_has_entity_name = True
    _attr_icon = ICON_SCHOOL
    _attr_suggested_display_precision = 2
    _attr_translation_key = "grades_overall_average"

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        student_id: int,
        student_info: Dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self.student_id = student_id
        self.student_info = student_info
        self._attr_unique_id = f"schulmanager_grades_overall_{student_id}"

    @property
    def device_info(self) -> DeviceInfo:
        """Link to the student's device; its name is set in devices.py only."""
        return DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    @property
    def native_value(self) -> Optional[float]:
        student_data = self.coordinator.get_student_data(self.student_id, self.student_info.get("_institution_id"))
        if not student_data:
            return None
        grades_payload = student_data.get("grades", {}) or {}
        if isinstance(grades_payload, dict):
            items = grades_payload.get("grades", []) or []
        else:
            items = grades_payload or []
        values: List[float] = []
        for g in items:
            v = _grade_number(g)
            if v is not None and 1.0 <= v <= 6.0:
                values.append(v)
        if not values:
            return None
        return round(sum(values) / len(values), 2)

    @property
    def extra_state_attributes(self) -> Dict[str, Any] | None:
        student_data = self.coordinator.get_student_data(self.student_id, self.student_info.get("_institution_id"))
        if not student_data:
            return None
        grades_payload = student_data.get("grades", {}) or {}
        if isinstance(grades_payload, dict):
            items = grades_payload.get("grades", []) or []
        else:
            items = grades_payload or []
        subject_values: Dict[str, List[float]] = {}
        for g in items:
            subj = g.get("subject") or {}
            if isinstance(subj, dict):
                abbr = subj.get("abbreviation") or subj.get("shortName") or subj.get("name")
            else:
                abbr = str(subj)
            v = _grade_number(g)
            if v is None or not (1.0 <= v <= 6.0):
                continue
            subject_values.setdefault(abbr, []).append(v)
        released = _average_release(student_data)
        subject_averages = {k: round(sum(vs) / len(vs), 2) for k, vs in subject_values.items() if vs}
        # Grades left out of every average: points (0-15) and annotations are not grades 1-6.
        excluded = sum(1 for g in items if isinstance(g, dict) and _grade_number(g) is None)
        return {
            "subjects": subject_averages,
            "total_numeric_grades": sum(len(vs) for vs in subject_values.values()),
            "excluded_grades": excluded,
            **AVERAGE_LABELS,
            **released,
            "availability": _grades_availability(student_data),
        }
