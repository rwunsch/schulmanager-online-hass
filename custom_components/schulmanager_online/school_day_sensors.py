"""School-day boundaries using the existing daily schedule data."""
from __future__ import annotations

from datetime import datetime, time
from typing import Any


def get_school_day_bounds(student_data: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Use today before 17:00, otherwise the coordinator's next school day.

    Free and cancelled lessons do not define school start/end. Missing times
    produce an unknown boundary rather than a plausible but incomplete time.
    The caller supplies the current time in Home Assistant's local time zone.
    """
    today = now.date().isoformat()

    def active(lessons):
        return [lesson for lesson in (lessons or [])
                if isinstance(lesson, dict)
                and lesson.get("type") not in ("freeHour", "cancelledLesson")
                and not lesson.get("is_free_hour")
                and not lesson.get("is_cancelled")]

    lessons = [lesson for lesson in active(student_data.get("today_lessons"))
               if lesson.get("date") == today]
    source = "today_lessons"
    if now.hour >= 17 or not lessons:
        source = "next_school_day"
        lessons = [lesson for lesson in active(student_data.get(source))
                   if isinstance(lesson.get("date"), str) and lesson["date"] > today]

    # Keep one date even if a future API response unexpectedly contains several.
    school_date = min((lesson["date"] for lesson in lessons), default=None)
    lessons = [lesson for lesson in lessons if lesson["date"] == school_date]

    def boundary(field, choose):
        parsed = []
        for lesson in lessons:
            value = lesson.get(field)
            if not isinstance(value, str):
                return None
            try:
                parsed_time = time.fromisoformat(value)
            except ValueError:
                return None
            if parsed_time.tzinfo is not None:
                return None
            parsed.append(parsed_time)
        return choose(parsed).strftime("%H:%M") if parsed else None

    return {
        "school_date": school_date,
        "schedule_source": source,
        "lesson_count": len(lessons),
        "start_time": boundary("start_time", min),
        "end_time": boundary("end_time", max),
    }
