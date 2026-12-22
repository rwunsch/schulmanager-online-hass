"""Homework sensors for Schulmanager Online.

What the data says: a homework item from ``classbook/get-homework`` has a ``date``, a
``subject`` and a ``homework`` text. The ``date`` is the day of the lesson the homework
was entered for (the web client lists homework by that day; see
``documentation/Homework_API_Documentation.md``). Schulmanager delivers no due date and
no completion state for homework. These sensors therefore group items by that date and
never claim that something is due or overdue.

Entity IDs and names are unchanged. "Due today" and "Due tomorrow" count the items
dated today and tomorrow, "Upcoming" the items dated within the next 7 days. "Overdue"
cannot be determined from Schulmanager data and reports an unknown state.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from homeassistant.util import dt as dt_util

from .response_utils import (
    HOMEWORK_DATE_MEANING,
    homework_date,
    homework_subject,
    homework_text,
    items_or_empty,
)

# Why the overdue sensor has no value.
OVERDUE_UNKNOWN_REASON = "no_due_date_in_schulmanager_data"


def _extract_homeworks(homework_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract homework list from API response."""
    # data: [...], data: {homeworks: [...]} or homeworks: [...] on the top level
    return items_or_empty(homework_data, "homeworks")


def _today() -> date:
    """Today in Home Assistant's time zone, not the process's."""
    return dt_util.now().date()


def _dated(student_data: Dict[str, Any]) -> Tuple[List[Tuple[date, Dict[str, Any]]], int]:
    """Items with a valid date (as pairs), and the number of items without one."""
    dated: List[Tuple[date, Dict[str, Any]]] = []
    undated = 0
    for item in _extract_homeworks(student_data.get("homework", {})):
        day = homework_date(item)
        if day is None:
            undated += 1
        else:
            dated.append((day, item))
    return dated, undated


def _info(day: date, item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "subject": homework_subject(item) or "Unknown",
        "homework": homework_text(item) or "No homework description",
        "date": day.isoformat(),
    }


def _attributes(entries: List[Tuple[date, Dict[str, Any]]], undated: int) -> Dict[str, Any]:
    return {
        "homework": [_info(day, item) for day, item in entries],
        "count": len(entries),
        # Items of a malformed or missing date are not part of any day.
        "undated_count": undated,
        "date_meaning": HOMEWORK_DATE_MEANING,
        "due_date_available": False,
    }


def _on(student_data: Dict[str, Any], day: date) -> Tuple[List[Tuple[date, Dict[str, Any]]], int]:
    dated, undated = _dated(student_data)
    return sorted(
        ((d, i) for d, i in dated if d == day), key=lambda e: homework_subject(e[1])
    ), undated


def get_homework_due_today_count(student_data: Dict[str, Any]) -> str:
    """Count of homework items dated today."""
    return str(len(_on(student_data, _today())[0]))


def get_homework_due_today_attributes(student_data: Dict[str, Any]) -> Dict[str, Any]:
    """Attributes for the sensor of today's homework."""
    return _attributes(*_on(student_data, _today()))


def get_homework_due_tomorrow_count(student_data: Dict[str, Any]) -> str:
    """Count of homework items dated tomorrow."""
    return str(len(_on(student_data, _today() + timedelta(days=1))[0]))


def get_homework_due_tomorrow_attributes(student_data: Dict[str, Any]) -> Dict[str, Any]:
    """Attributes for the sensor of tomorrow's homework."""
    return _attributes(*_on(student_data, _today() + timedelta(days=1)))


def get_homework_overdue_count(student_data: Dict[str, Any]) -> Optional[str]:
    """Overdue homework cannot be known: Schulmanager sends neither a due date nor a state.

    Counting every past item (the earlier behaviour) would list all homework since the
    start of the school year as overdue. The state is unknown instead.
    """
    return None


def get_homework_overdue_attributes(student_data: Dict[str, Any]) -> Dict[str, Any]:
    """Attributes of the overdue sensor: why it has no value."""
    return {
        "homework": [],
        "count": None,
        "reason": OVERDUE_UNKNOWN_REASON,
        "date_meaning": HOMEWORK_DATE_MEANING,
        "due_date_available": False,
    }


def _upcoming(student_data: Dict[str, Any]) -> Tuple[List[Tuple[date, Dict[str, Any]]], int]:
    today = _today()
    dated, undated = _dated(student_data)
    entries = [(d, i) for d, i in dated if today < d <= today + timedelta(days=7)]
    entries.sort(key=lambda e: (e[0], homework_subject(e[1])))
    return entries, undated


def get_homework_upcoming_count(student_data: Dict[str, Any]) -> str:
    """Count of homework items dated within the next 7 days (after today)."""
    return str(len(_upcoming(student_data)[0]))


def get_homework_upcoming_attributes(student_data: Dict[str, Any]) -> Dict[str, Any]:
    """Attributes for the upcoming sensor, sorted by date."""
    entries, undated = _upcoming(student_data)
    attributes = _attributes(entries, undated)
    for info, (day, _) in zip(attributes["homework"], entries):
        info["days_until_date"] = calculate_days_until_due(day.isoformat())
        # Kept for existing templates; the value is the days until the item's date.
        info["days_until_due"] = info["days_until_date"]
    return attributes


def _recent(student_data: Dict[str, Any]) -> Tuple[List[Tuple[date, Dict[str, Any]]], int]:
    today = _today()
    dated, undated = _dated(student_data)
    entries = [(d, i) for d, i in dated if today - timedelta(days=7) <= d <= today]
    entries.sort(key=lambda e: (e[0], homework_subject(e[1])), reverse=True)
    return entries, undated


def get_homework_recent_count(student_data: Dict[str, Any]) -> str:
    """Count of homework items dated within the last 7 days (including today)."""
    return str(len(_recent(student_data)[0]))


def get_homework_recent_attributes(student_data: Dict[str, Any]) -> Dict[str, Any]:
    """Attributes for recent homework, newest first."""
    entries, undated = _recent(student_data)
    attributes = _attributes(entries, undated)
    attributes["subjects"] = sorted({info["subject"] for info in attributes["homework"]})
    for info, (day, _) in zip(attributes["homework"], entries):
        info["days_ago"] = calculate_days_ago(day.isoformat())
    return attributes


def group_homework_by_date(student_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """All homework grouped by its date, newest day first, like the web client's list.

    Items without a valid date come last in a group with ``date`` None.
    """
    dated, undated_items = [], []
    for item in _extract_homeworks(student_data.get("homework", {})):
        day = homework_date(item)
        (dated if day else undated_items).append((day, item))
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for day, item in sorted(
        dated, key=lambda e: (e[0], homework_subject(e[1])), reverse=True
    ):
        groups.setdefault(day.isoformat(), []).append(_info(day, item))
    result = [{"date": key, "items": items} for key, items in groups.items()]
    if undated_items:
        result.append({"date": None, "items": [
            {"subject": homework_subject(i) or "Unknown",
             "homework": homework_text(i) or "No homework description", "date": ""}
            for _, i in undated_items
        ]})
    return result


# The overview lists the last weeks and everything ahead, newest day first. The full list
# stays available in the to-do list and the calendar.
OVERVIEW_DAYS_BACK = 28
OVERVIEW_MAX_ITEMS = 100


def get_homework_overview_count(student_data: Dict[str, Any]) -> str:
    """Count of all homework items the last refresh delivered."""
    return str(len(_extract_homeworks(student_data.get("homework", {}))))


def get_homework_overview_attributes(student_data: Dict[str, Any]) -> Dict[str, Any]:
    """All homework grouped by its date, for dashboards; capped to a recent window."""
    oldest = (_today() - timedelta(days=OVERVIEW_DAYS_BACK)).isoformat()
    groups = [g for g in group_homework_by_date(student_data) if g["date"] is None or g["date"] >= oldest]
    shown = 0
    capped: List[Dict[str, Any]] = []
    for group in groups:
        room = OVERVIEW_MAX_ITEMS - shown
        if room <= 0:
            break
        items = group["items"][:room]
        shown += len(items)
        capped.append({"date": group["date"], "items": items})
    total = len(_extract_homeworks(student_data.get("homework", {})))
    return {
        "by_date": capped,
        "count": total,
        "shown_count": shown,
        "truncated": shown < total,
        "window_days_back": OVERVIEW_DAYS_BACK,
        "date_meaning": HOMEWORK_DATE_MEANING,
        "due_date_available": False,
    }


def calculate_days_until_due(date_str: str) -> int:
    """Days from today to the given date (negative when in the past)."""
    try:
        return (datetime.strptime(date_str, "%Y-%m-%d").date() - _today()).days
    except (ValueError, TypeError):
        return 0


def calculate_days_overdue(date_str: str) -> int:
    """Days since the given date (kept for compatibility; no longer used for sensors)."""
    try:
        return (_today() - datetime.strptime(date_str, "%Y-%m-%d").date()).days
    except (ValueError, TypeError):
        return 0


def calculate_days_ago(date_str: str) -> int:
    """Days since the given date."""
    return calculate_days_overdue(date_str)
