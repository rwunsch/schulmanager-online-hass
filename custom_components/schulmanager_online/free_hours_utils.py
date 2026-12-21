"""Utility functions for handling free hours in Schulmanager Online."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional, Set

_LOGGER = logging.getLogger(__name__)

# Built-in period times. Only the fallback for an hour the school's class hours
# (the authoritative grid from the API) do not provide, or provide without a value.
DEFAULT_PERIOD_TIMES: Dict[int, tuple[str, str]] = {
    1: ("08:00:00", "08:45:00"),
    2: ("08:48:00", "09:33:00"),
    3: ("09:53:00", "10:38:00"),
    4: ("10:43:00", "11:28:00"),
    5: ("11:38:00", "12:23:00"),
    6: ("12:28:00", "13:13:00"),
    7: ("14:08:00", "14:53:00"),
    8: ("14:58:00", "15:43:00"),
    9: ("15:48:00", "16:33:00"),
    10: ("16:38:00", "17:23:00"),
    11: ("17:28:00", "18:13:00"),
}
_FALLBACK_PERIOD_TIMES = ("08:00:00", "08:45:00")


def resolve_period_times(
    period_num: Any, class_hour: Optional[Dict[str, Any]] = None
) -> tuple[str, str]:
    """Start and end time of a period: the school's class hour first, then the built-in table.

    Each value is resolved on its own, so a class hour that only has "until" still
    gets its start from the built-in table.
    """
    try:
        default_start, default_end = DEFAULT_PERIOD_TIMES.get(int(period_num), _FALLBACK_PERIOD_TIMES)
    except (ValueError, TypeError):
        default_start, default_end = _FALLBACK_PERIOD_TIMES
    class_hour = class_hour if isinstance(class_hour, dict) else {}
    return class_hour.get("from") or default_start, class_hour.get("until") or default_end


def class_hour_for_date(class_hour: Dict[str, Any], lesson_date: Any) -> Dict[str, Any]:
    """Apply the times a school set for single weekdays (``fromByDay``/``untilByDay``).

    Both are lists with one entry per weekday, starting with Sunday. Empty
    entries mean the normal time of the period.
    """
    try:
        weekday = date.fromisoformat(str(lesson_date)[:10]).isoweekday() % 7
    except ValueError:
        return class_hour
    result = dict(class_hour)
    for field in ("from", "until"):
        by_day = class_hour.get(f"{field}ByDay")
        if isinstance(by_day, list) and weekday < len(by_day) and isinstance(by_day[weekday], str):
            result[field] = by_day[weekday] or class_hour.get(field)
    return result


def find_class_hour(class_hours: Any, period_num: Any) -> Optional[Dict[str, Any]]:
    """The class hour of a period in a school's grid."""
    for class_hour in class_hours if isinstance(class_hours, list) else []:
        if isinstance(class_hour, dict) and str(class_hour.get("number", "")) == str(period_num):
            return class_hour
    return None


def find_period_times(
    class_hours: Any, period_num: Any, lesson_date: Any = None
) -> tuple[str, str]:
    """Times of one period from a school's class hours, with the built-in table as fallback."""
    class_hour = find_class_hour(class_hours, period_num)
    if class_hour is not None:
        class_hour = class_hour_for_date(class_hour, lesson_date)
    return resolve_period_times(period_num, class_hour)


def is_free_hour(lesson: Dict[str, Any]) -> bool:
    """Check if a lesson is a free hour."""
    return (
        lesson.get("type") == "freeHour" or 
        lesson.get("is_free_hour", False)
    )


def filter_actual_lessons(lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filter out free hours from a list of lessons, returning only actual lessons."""
    return [lesson for lesson in lessons if not is_free_hour(lesson)]


def is_active_lesson(lesson: Dict[str, Any]) -> bool:
    """Return whether a row represents a scheduled lesson or event that takes place."""
    return not is_free_hour(lesson) and lesson.get("type") != "cancelledLesson"


def create_free_hour_lesson(
    date_str: str, 
    period_num: int, 
    start_time: str, 
    end_time: str
) -> Dict[str, Any]:
    """Create a standardized free hour lesson object."""
    return {
        "id": f"free_{date_str}_{period_num}",
        "date": date_str,
        "class_hour_number": period_num,
        "start_time": start_time,
        "end_time": end_time,
        "subject": "",
        "subject_name": "",
        "subject_abbreviation": "",
        "room": "",
        "teacher": "",
        "teacher_abbreviation": "",
        "teacher_firstname": "",
        "teacher_lastname": "",
        "teachers": [],
        "type": "freeHour",
        "is_substitution": False,
        "comment": "",
        "is_cancelled": False,
        "is_free_hour": True,
    }


def get_available_periods_from_class_hours(
    class_hours: List[Dict[str, Any]]
) -> tuple[Set[int], Dict[int, tuple[str, str]]]:
    """
    Extract available periods and their times from class hours data.
    
    Returns:
        tuple: (available_periods_set, period_times_dict)
    """
    available_periods = set()
    period_times = {}  # period_number -> (start_time, end_time)
    
    for class_hour in class_hours if isinstance(class_hours, list) else []:
        try:
            period_num = int(class_hour.get("number", 0))
            if 1 <= period_num <= 12 and period_num not in period_times:  # Reasonable period range
                available_periods.add(period_num)
                period_times[period_num] = resolve_period_times(period_num, class_hour)
        except (ValueError, TypeError, AttributeError):
            continue
    
    return available_periods, period_times


def add_free_hours_to_schedule(
    processed_lessons: List[Dict[str, Any]],
    class_hours: List[Dict[str, Any]],
    start_date: date,
    end_date: date,
) -> List[Dict[str, Any]]:
    """Add gaps between active numbered periods from the school's own grid."""
    available_periods, _ = get_available_periods_from_class_hours(class_hours)
    if not available_periods:
        return processed_lessons

    first_date, last_date = start_date.isoformat(), end_date.isoformat()
    lessons_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for lesson in processed_lessons:
        lesson_date = lesson.get("date") or ""
        if first_date <= lesson_date <= last_date:
            lessons_by_date.setdefault(lesson_date, []).append(lesson)

    schedule = list(processed_lessons)
    for lesson_date, lessons in lessons_by_date.items():
        occupied_periods = set()
        active_periods = set()
        for lesson in lessons:
            period = lesson.get("class_hour_number")
            if isinstance(period, int) and period > 0:
                occupied_periods.add(period)
                if is_active_lesson(lesson):
                    active_periods.add(period)

        if len(active_periods) < 2:
            continue
        first_period, last_period = min(active_periods), max(active_periods)
        for period in available_periods - occupied_periods:
            if first_period < period < last_period:
                schedule.append(create_free_hour_lesson(
                    lesson_date, period, *find_period_times(class_hours, period, lesson_date)
                ))

    return sorted(schedule, key=lambda lesson: (lesson.get("date") or "", lesson.get("start_time") or ""))


def count_lessons_by_type(lessons: List[Dict[str, Any]]) -> Dict[str, int]:
    """Count lessons by type (actual vs free hours)."""
    actual_count = 0
    free_count = 0
    
    for lesson in lessons:
        if is_free_hour(lesson):
            free_count += 1
        else:
            actual_count += 1
    
    return {
        "total": len(lessons),
        "actual": actual_count,
        "free": free_count
    }


def get_subjects_from_lessons(lessons: List[Dict[str, Any]], exclude_free: bool = True) -> Set[str]:
    """Extract unique subjects from lessons."""
    subjects = set()
    
    for lesson in lessons:
        if exclude_free and is_free_hour(lesson):
            continue
            
        # Try different subject field names
        subject = (
            lesson.get("subject_abbreviation") or 
            lesson.get("subject") or 
            lesson.get("subject_name")
        )
        if subject:
            subjects.add(subject)
    
    return subjects


def get_teachers_from_lessons(lessons: List[Dict[str, Any]], exclude_free: bool = True) -> Set[str]:
    """Extract unique teachers from lessons."""
    teachers = set()
    
    for lesson in lessons:
        if exclude_free and is_free_hour(lesson):
            continue
            
        # Handle teachers list
        lesson_teachers = lesson.get("teachers", [])
        if lesson_teachers and isinstance(lesson_teachers, list):
            for teacher in lesson_teachers:
                if isinstance(teacher, dict):
                    teacher_name = teacher.get("abbreviation", teacher.get("name", ""))
                    if teacher_name:
                        teachers.add(teacher_name)
        
        # Fallback to single teacher fields
        teacher = lesson.get("teacher_abbreviation") or lesson.get("teacher")
        if teacher:
            teachers.add(teacher)
    
    return teachers


def format_lesson_summary(lessons: List[Dict[str, Any]], include_free_hours: bool = False) -> str:
    """Format a summary string for lessons."""
    if not lessons:
        return "No lessons"
    
    counts = count_lessons_by_type(lessons)
    subjects = get_subjects_from_lessons(lessons, exclude_free=True)
    
    if include_free_hours and counts["free"] > 0:
        return f"{counts['actual']} lessons, {counts['free']} free hours, {len(subjects)} subjects"
    else:
        return f"{counts['actual']} lessons, {len(subjects)} subjects"
