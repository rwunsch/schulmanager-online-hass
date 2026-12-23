"""Calendar platform for Schulmanager Online."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, time
from typing import Any, Dict, List, Optional

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    OPT_SCHEDULE_HIGHLIGHT,
    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
)
from .coordinator import SchulmanagerDataUpdateCoordinator
from .entity_utils import SchoolBoundEntityMixin
from .student_utils import student_key
from aioschulmanager.parsing import (
    homework_subject,
    homework_text,
    is_free_hour,
    items_or_empty,
    resolve_period_times,
)

_LOGGER = logging.getLogger(__name__)



def _zone():
    """Home Assistant's time zone: lesson times are local wall-clock times of the school."""
    return dt_util.get_default_time_zone()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Schulmanager Online calendar entities."""
    coordinator: SchulmanagerDataUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    
    entities = []
    
    # Create calendar entities for each student
    students = coordinator.get_all_students()
    for student in students:
        student_id = student_key(student)
        student_name = f"{student.get('firstname', '')} {student.get('lastname', '')}".strip()
        
        # Create schedule calendar
        if not coordinator.module_blocked(student_id, "schedule"):
            entities.append(
                SchulmanagerOnlineCalendar(
                    coordinator=coordinator,
                    student_id=student_id,
                    student_name=student_name,
                    institution_id=student.get("_institution_id"),
                    calendar_type="schedule",
                )
            )
        
        # Create homework calendar if enabled
        if coordinator.options.get("include_homework", True) and not coordinator.module_blocked(
            student_id, "homework"
        ):
            entities.append(
                SchulmanagerOnlineCalendar(
                    coordinator=coordinator,
                    student_id=student_id,
                    student_name=student_name,
                    institution_id=student.get("_institution_id"),
                    calendar_type="homework",
                )
            )
        
        # Create exams calendar if enabled
        if coordinator.options.get("include_exams", True) and not coordinator.module_blocked(
            student_id, "exams"
        ):
            entities.append(
                SchulmanagerOnlineCalendar(
                    coordinator=coordinator,
                    student_id=student_id,
                    student_name=student_name,
                    institution_id=student.get("_institution_id"),
                    calendar_type="exams",
                )
            )
    
    # Events and holidays of the school
    from .school_calendar import calendar_entities, get_school_calendar

    entities.extend(calendar_entities(coordinator, get_school_calendar(hass, config_entry)))

    # Parent-teacher meetings, parent talks and conferences
    from .meetings import meeting_calendar_entities

    entities.extend(meeting_calendar_entities(hass, config_entry, coordinator))
    # Opt-in sensitive calendars and a teacher's own timetable
    from . import sensitive_entities, teacher_entities

    entities.extend(sensitive_entities.calendar_entities(coordinator))
    entities.extend(teacher_entities.calendar_entities(coordinator))
    async_add_entities(entities)

class SchulmanagerOnlineCalendar(SchoolBoundEntityMixin, CoordinatorEntity, CalendarEntity):
    """Representation of a Schulmanager Online calendar."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        student_id: int,
        student_name: str,
        calendar_type: str,
        institution_id: Any = None,
    ) -> None:
        """Initialize the calendar."""
        super().__init__(coordinator)
        self.institution_id = institution_id
        self.student_id = student_id
        self.student_name = student_name
        self.calendar_type = calendar_type
        self._module = calendar_type
        
        # Short translated name ("Lessons", "Homework", "Exams"); Home Assistant puts
        # the student's device name in front of it.
        self._attr_translation_key = calendar_type
        # unique_id is keyed by the stable student_id (not the name, which can
        # collide between siblings or change) - see the migration in __init__.py
        # for entities created before this fix.
        self._attr_unique_id = f"schulmanager_{calendar_type}_{student_id}"
        
        # Set icons
        icons = {
            "schedule": "mdi:school",
            "homework": "mdi:book-open-page-variant",
            "exams": "mdi:clipboard-text"
        }
        self._attr_icon = icons[calendar_type]
        # Built events of the current data: (source, options, zone, events). The minute
        # clock writes the state every minute; the events only change with new data.
        self._events_cache: Optional[tuple] = None

    @property
    def device_info(self) -> Dict[str, Any]:
        """Link to the student's device; its name is set in devices.py only."""
        return {"identifiers": {(DOMAIN, str(self.student_id))}}

    @property
    def student_info(self) -> Dict[str, Any]:
        """Get student information."""
        student_data = self.coordinator.get_student_data(self.student_id, self.institution_id)
        if student_data:
            return student_data.get("info", {})
        return {}

    @property
    def event(self) -> Optional[CalendarEvent]:
        """Return the next upcoming event or current event."""
        try:
            now = dt_util.now()
            
            # Look ahead 30 days to find the next event
            events = self._get_events(now, now + timedelta(days=30))
            
            if not events:
                return None
            
            # Find current event (happening now)
            for event in events:
                if event.start <= now <= event.end:
                    return event
            
            # Find next upcoming event
            for event in events:
                if event.start > now:
                    return event
            
            return None
            
        except Exception as e:
            _LOGGER.error("Error getting next event (%s)", type(e).__name__)
            return None

    # CalendarEntity.state is final in Home Assistant; this override predates the check.
    @property  # type: ignore[misc]
    def state(self) -> str:
        """Return the state of the calendar."""
        try:
            now = dt_util.now()
            # Check for events in a small window around now
            events = self._get_events(now - timedelta(minutes=1), now + timedelta(minutes=1))
            
            # Check if any event is currently active
            for event in events:
                if event.start <= now <= event.end:
                    return "on"
            
            return "off"
            
        except Exception as e:
            _LOGGER.error("Error getting calendar state (%s)", type(e).__name__)
            return "off"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        attributes = {
            "calendar_type": self.calendar_type,
            "student_name": self.student_name,
        }
        
        try:
            # Get the next or current event
            event = self.event
            if event:
                attributes.update({
                    "message": event.summary,
                    "description": event.description or "",
                    "start_time": event.start.isoformat(),
                    "end_time": event.end.isoformat(),
                    "all_day": getattr(event, 'all_day', False),
                    "location": getattr(event, 'location', ""),
                })
            else:
                # No events found
                attributes.update({
                    "message": "No upcoming events",
                    "description": "",
                    "start_time": None,
                    "end_time": None,
                    "all_day": False,
                    "location": "",
                })
        
        except Exception as e:
            _LOGGER.error("Error getting calendar attributes (%s)", type(e).__name__)
            attributes.update({
                "message": "Error loading events",
                "description": str(e),
                "start_time": None,
                "end_time": None,
                "all_day": False,
                "location": "",
            })
        
        return attributes

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> List[CalendarEvent]:
        """Return calendar events within a datetime range."""
        try:
            return self._get_events(start_date, end_date)
            
        except Exception as e:
            _LOGGER.error("Error in async_get_events (%s)", type(e).__name__)
            return []

    def _source_key(self, student_data: Dict[str, Any]) -> tuple:
        """What the events of this calendar are built from, and how."""
        field = {"schedule": "schedule", "homework": "homework", "exams": "exams"}[self.calendar_type]
        opts = self.coordinator.config_entry.options if hasattr(self.coordinator, "config_entry") else {}
        options = (
            bool(opts.get(OPT_SCHEDULE_HIGHLIGHT, True)),
            bool(opts.get(OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT, False)),
        )
        return student_data.get(field), options, str(_zone())

    def _get_events(self, start_date: datetime, end_date: datetime) -> List[CalendarEvent]:
        """Events in the range, from the events built once per data update."""
        student_data = self.coordinator.get_student_data(self.student_id, self.institution_id)
        if not student_data:
            _LOGGER.debug("No student data available for calendar")
            return []
        source, options, zone = self._source_key(student_data)
        cached = self._events_cache
        # Identity, not equality: new data from the coordinator is always a new object,
        # while the minute clock keeps it. Comparing contents would cost as much as building.
        if cached is None or cached[0] is not source or cached[1:3] != (options, zone):
            cached = (source, options, zone, self._build_events(student_data))
            self._events_cache = cached
        return [event for event in cached[3] if self._event_in_range(event, start_date, end_date)]

    def _build_events(self, student_data: Dict[str, Any]) -> List[CalendarEvent]:
        """All events of this calendar from the student's data, sorted by start."""
        start_date = end_date = None
        try:
            events = []
            
            if self.calendar_type == "schedule":
                schedule_data = student_data.get("schedule", [])
                _LOGGER.debug(f"Found {len(schedule_data)} schedule items")
                events.extend(self._get_schedule_events(student_data, start_date, end_date))
            elif self.calendar_type == "homework":
                homework_data = items_or_empty(student_data.get("homework", []), "homeworks")
                _LOGGER.debug(f"Found {len(homework_data)} homework items")
                events.extend(self._get_homework_events(student_data, start_date, end_date))
            elif self.calendar_type == "exams":
                exam_list = items_or_empty(student_data.get("exams", {}), "exams")
                _LOGGER.debug(f"Found {len(exam_list)} exam items")
                events.extend(self._get_exam_events(student_data, start_date, end_date))
            
            # Sort events by start time
            events.sort(key=lambda x: x.start)
            
            _LOGGER.debug(f"Created {len(events)} calendar events for {self.calendar_type}")
            
            return events
            
        except Exception as e:
            _LOGGER.error("Error getting events (%s)", type(e).__name__)

            return []

    def _get_schedule_events(
        self, 
        student_data: Dict[str, Any], 
        start_date: datetime, 
        end_date: datetime
    ) -> List[CalendarEvent]:
        """Get schedule events."""
        events = []
        schedule = student_data.get("schedule", [])
        
        _LOGGER.debug(f"Processing {len(schedule)} schedule items for date range {start_date} to {end_date}")
        
        # Read highlighting options from config entry options
        opts = self.coordinator.config_entry.options if hasattr(self.coordinator, "config_entry") else {}
        highlight = bool(opts.get(OPT_SCHEDULE_HIGHLIGHT, True))
        hide_cancelled_no_highlight = bool(opts.get(OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT, False))

        for lesson in self._schedule_lessons_to_show(schedule, hide_cancelled_no_highlight and not highlight):
            try:
                event = self._create_lesson_event(lesson, highlight=highlight)
            except Exception as e:
                _LOGGER.warning("Failed to create lesson event (%s)", type(e).__name__)
                continue
            if event and self._event_in_range(event, start_date, end_date):
                events.append(event)

        _LOGGER.debug(f"Created {len(events)} schedule events")
        return events

    @staticmethod
    def _hour_key(lesson: Dict[str, Any]) -> str:
        """Hour number as the coordinator exposes it; empty for unnumbered lessons (AGs)."""
        hour = lesson.get("class_hour_number")
        if hour is None or str(hour).strip() == "":
            return ""
        try:
            return str(int(hour))
        except (TypeError, ValueError):
            return str(hour).strip()

    @staticmethod
    def _is_replacement(lesson: Dict[str, Any]) -> bool:
        return lesson.get("type") == "substitution" or bool(lesson.get("is_substitution"))

    def _lesson_signature(self, lesson: Dict[str, Any]) -> tuple:
        """Identity of one schedule entry (same appointment), to drop exact repeats.

        Date, hour and lesson ID are part of it: the same subject on another day or in
        another hour, or an independent course with its own lesson ID, is a different entry.
        """
        teachers = tuple(
            str(t.get("name") or t.get("abbreviation") or "")
            for t in (lesson.get("teachers") or []) if isinstance(t, dict)
        )
        return (
            str(lesson.get("date") or "")[:10], self._hour_key(lesson), lesson.get("id"),
            lesson.get("type"), bool(lesson.get("is_substitution")),
            lesson.get("subject") or lesson.get("subject_name") or "",
            lesson.get("original_subject") or "", lesson.get("room") or "",
            lesson.get("start_time") or "", lesson.get("end_time") or "", teachers,
        )

    def _schedule_lessons_to_show(
        self, schedule: List[Dict[str, Any]], hide_cancelled: bool
    ) -> List[Dict[str, Any]]:
        """Select the processed lessons that become calendar events.

        Lessons are the coordinator's output, which carries the period in
        ``class_hour_number``. Order of steps:

        1. Exact repeats of one entry (same day, hour, lesson ID and content) collapse.
        2. In each day and period, a cancellation is dropped when a replacement covers
           it: the replacement names the cancelled subject as its original subject.
           A replacement without any original subject covers the one remaining
           cancellation, but only when exactly one of each is left. A replacement that
           names a different original subject never hides an unrelated cancellation.
        3. Everything else stays its own entry: parallel courses in one period,
           lessons with different lesson IDs, and unnumbered lessons (AGs).
        4. A cancellation without a replacement follows the display options.
        """
        seen = set()
        by_slot: Dict[tuple, List[Dict[str, Any]]] = {}
        shown: List[Dict[str, Any]] = []
        for lesson in schedule:
            if not isinstance(lesson, dict) or is_free_hour(lesson):
                continue
            signature = self._lesson_signature(lesson)
            if signature in seen:
                continue
            seen.add(signature)
            hour = self._hour_key(lesson)
            if hour:
                by_slot.setdefault((str(lesson.get("date") or "")[:10], hour), []).append(lesson)
            else:
                shown.append(lesson)

        for lessons in by_slot.values():
            unreplaced = [l for l in lessons if l.get("type") == "cancelledLesson"]
            replacements = [l for l in lessons if l.get("type") != "cancelledLesson" and self._is_replacement(l)]
            without_original = []
            for replacement in replacements:
                original = str(replacement.get("original_subject") or "")
                if not original:
                    without_original.append(replacement)
                    continue
                match = next(
                    (c for c in unreplaced if original == str(c.get("subject") or c.get("subject_name") or "")),
                    None,
                )
                if match is not None:
                    unreplaced.remove(match)
            if len(unreplaced) == 1 and len(without_original) == 1:
                unreplaced.clear()
            shown.extend(l for l in lessons if l.get("type") != "cancelledLesson")
            shown.extend(unreplaced)

        return [
            lesson for lesson in shown
            if not (hide_cancelled and lesson.get("type") == "cancelledLesson")
        ]

    def _get_homework_events(
        self, 
        student_data: Dict[str, Any], 
        start_date: datetime, 
        end_date: datetime
    ) -> List[CalendarEvent]:
        """Get homework events."""
        events = []
        homeworks = items_or_empty(student_data.get("homework", []), "homeworks")
        
        _LOGGER.debug(f"Processing {len(homeworks)} homework items for date range {start_date} to {end_date}")
        
        for homework in homeworks:
            try:
                event = self._create_homework_event(homework)
                if event and self._event_in_range(event, start_date, end_date):
                    events.append(event)
            except Exception as err:
                _LOGGER.warning("Failed to create homework event (%s)", type(err).__name__)

        _LOGGER.debug(f"Created {len(events)} homework events")
        return events

    def _get_exam_events(
        self, 
        student_data: Dict[str, Any], 
        start_date: datetime, 
        end_date: datetime
    ) -> List[CalendarEvent]:
        """Get exam events."""
        events = []
        exams = items_or_empty(student_data.get("exams", {}), "exams")
        
        for exam in exams:
            try:
                event = self._create_exam_event(exam)
                if event and self._event_in_range(event, start_date, end_date):
                    events.append(event)
            except Exception as e:
                _LOGGER.warning("Failed to create exam event (%s)", type(e).__name__)
                continue
        
        return events

    def _event_in_range(self, event: CalendarEvent, start_date: datetime, end_date: datetime) -> bool:
        """Check if event is within the date range; no range (None) takes every event."""
        if start_date is None or end_date is None:
            return True
        try:
            return event.start <= end_date and event.end >= start_date
        except Exception as e:
            _LOGGER.warning("Error checking event range (%s)", type(e).__name__)
            return False

    def _create_lesson_event(self, lesson: Dict[str, Any], *, highlight: bool = True) -> Optional[CalendarEvent]:
        """Create a calendar event from a lesson (processed data structure)."""
        try:
            # Skip free hours - they don't need calendar entries
            if is_free_hour(lesson):
                return None
                
            # Parse date - format is "2025-09-11"
            date_str = lesson.get("date")
            if not date_str:
                return None
            
            # Parse date
            lesson_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            
            # Get class hour number (from processed structure)
            class_hour_raw = lesson.get("class_hour_number")
            class_hour_number = ""
            if class_hour_raw is None or class_hour_raw == "":
                # For lessons without hour number (like AGs), use actual times from lesson data
                start_time_str = lesson.get("start_time", "08:00:00")[:5]  # Extract HH:MM
                end_time_str = lesson.get("end_time", "08:45:00")[:5]      # Extract HH:MM
            else:
                class_hour_number = str(class_hour_raw)
                # The coordinator already resolved start and end from the class hours of
                # this student's own school (and kept explicit API times). Never look the
                # hour up in coordinator.data["class_hours"] here: that is the grid of
                # whichever school was processed last. Only a lesson that arrives without
                # a value gets the built-in time for its hour.
                default_start, default_end = resolve_period_times(class_hour_raw)
                start_time_str = (lesson.get("start_time") or default_start)[:5]
                end_time_str = (lesson.get("end_time") or default_end)[:5]
            
            # Create datetime objects
            start_datetime = datetime.combine(
                lesson_date, 
                datetime.strptime(start_time_str, "%H:%M").time()
            ).replace(tzinfo=_zone())
            
            end_datetime = datetime.combine(
                lesson_date, 
                datetime.strptime(end_time_str, "%H:%M").time()
            ).replace(tzinfo=_zone())
            
            # Get subject information (from processed structure)
            subject = (
                lesson.get("subject")
                or lesson.get("subject_name")
                or "Lesson"
            )
            
            # Get room information (from processed structure)
            room = lesson.get("room", "")
            
            # Check lesson type
            lesson_type = lesson.get("type", "regularLesson")
            is_substitution = lesson.get("is_substitution", False)
            
            # Create title
            if lesson_type == "cancelledLesson":
                title = f"❌ {subject} (Cancelled)" if highlight else f"X {subject} (Cancelled)"
            elif lesson_type == "substitution" or is_substitution:
                title = f"🔄 {subject}" if highlight else subject
            else:
                title = subject
            
            if room:
                title += f" ({room})"
            
            # Create description
            description_parts = []
            description_parts.append(f"Subject: {subject}")
            if class_hour_number:
                description_parts.append(f"Class Hour: {class_hour_number}")
            
            if room:
                description_parts.append(f"Room: {room}")
            
            # Add teacher information (from processed structure)
            teachers = lesson.get("teachers", [])
            if teachers:
                if isinstance(teachers, list):
                    # Handle list of teacher objects
                    teacher_names = []
                    for teacher in teachers:
                        if isinstance(teacher, dict):
                            name = teacher.get("name", teacher.get("abbreviation", ""))
                            if name:
                                teacher_names.append(name)
                        elif isinstance(teacher, str):
                            teacher_names.append(teacher)
                    if teacher_names:
                        description_parts.append(f"Teacher: {', '.join(teacher_names)}")
                elif isinstance(teachers, str):
                    description_parts.append(f"Teacher: {teachers}")
            
            # Add lesson type info
            if lesson_type != "regularLesson":
                description_parts.append(f"Type: {lesson_type}")
            
            # Add comment if available
            comment = lesson.get("comment", "")
            if comment:
                description_parts.append(f"Comment: {comment}")
            
            description = "\n".join(description_parts)
            
            return CalendarEvent(
                start=start_datetime,
                end=end_datetime,
                summary=title,
                description=description,
            )
            
        except Exception as e:
            _LOGGER.warning("Failed to create lesson event (%s)", type(e).__name__)

            return None

    def _create_homework_event(self, homework: Dict[str, Any]) -> Optional[CalendarEvent]:
        """Create a calendar event from homework."""
        try:
            # Parse date - API format is "date": "2025-08-28"
            date_str = homework.get("date")
            if not date_str:
                return None
            
            # Parse date
            hw_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            
            # Fixed display slot of 6 PM. The date is the lesson date of the entry, not a due
            # date, and Schulmanager sends no time; the slot only places the event in the day.
            start_datetime = datetime.combine(
                hw_date, 
                time(18, 0)
            ).replace(tzinfo=_zone())
            end_datetime = start_datetime + timedelta(hours=1)
            
            # Subject and task text: plain text, subject objects and nested homework objects
            subject = homework_subject(homework) or "Homework"
            hw_title = homework_text(homework)
            
            # Create event title
            title = f"📝 {subject}"
            if hw_title:
                title += f" - {hw_title}"
            else:
                title += " - Homework"
            
            # Create description
            description_parts = []
            
            # Homework task/title
            if hw_title:
                description_parts.append(f"Task: {hw_title}")
            
            # Subject
            description_parts.append(f"Subject: {subject}")
            
            # Lesson date of the entry; Schulmanager provides no due date.
            description_parts.append(f"Date: {date_str} (lesson date, no due date provided)")
            
            description = "\n".join(description_parts)
            
            return CalendarEvent(
                start=start_datetime,
                end=end_datetime,
                summary=title,
                description=description,
            )
            
        except Exception as e:
            _LOGGER.warning("Failed to create homework event (%s)", type(e).__name__)
            return None

    def _create_exam_event(self, exam: Dict[str, Any]) -> Optional[CalendarEvent]:
        """Create a calendar event from an exam."""
        try:
            # Parse exam date
            date_str = exam.get("date")
            if not date_str:
                return None
            
            # Parse date
            exam_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            
            # Get time from startClassHour
            start_class_hour = exam.get("startClassHour", {})
            if isinstance(start_class_hour, dict) and start_class_hour.get("from"):
                time_from = start_class_hour.get("from", "08:00:00")
                time_until = start_class_hour.get("until", "09:00:00")
                
                # Parse time (format: "11:41:00")
                start_time = datetime.strptime(time_from[:5], "%H:%M").time()
                end_time = datetime.strptime(time_until[:5], "%H:%M").time()
                
                start_datetime = datetime.combine(exam_date, start_time).replace(tzinfo=_zone())
                end_datetime = datetime.combine(exam_date, end_time).replace(tzinfo=_zone())
            else:
                # Default to 2-hour exam starting at 8 AM
                start_datetime = datetime.combine(exam_date, time(8, 0)).replace(tzinfo=_zone())
                end_datetime = start_datetime + timedelta(hours=2)
            
            # Create event title
            subject = exam.get("subject", {})
            if isinstance(subject, dict):
                subject_name = subject.get("name", "Unknown Subject")
            else:
                subject_name = str(subject)
            
            exam_type = exam.get("type", {})
            if isinstance(exam_type, dict):
                type_name = exam_type.get("name", "Exam")
            else:
                type_name = str(exam_type)
            
            title = f"📝 {subject_name} - {type_name}"
            
            # Create description
            description_parts = []
            description_parts.append(f"Subject: {subject_name}")
            description_parts.append(f"Type: {type_name}")
            
            # Add class hour info
            class_hour = exam.get("classHour", {})
            if class_hour:
                class_hour_number = class_hour.get("number")
                if class_hour_number:
                    description_parts.append(f"Class Hour: {class_hour_number}")
            
            # Add color
            color = exam.get("color")
            if color:
                description_parts.append(f"Color: {color}")
            
            description = "\n".join(description_parts)
            
            return CalendarEvent(
                start=start_datetime,
                end=end_datetime,
                summary=title,
                description=description,
            )
            
        except Exception as e:
            _LOGGER.warning("Failed to create exam event (%s)", type(e).__name__)
            return None
