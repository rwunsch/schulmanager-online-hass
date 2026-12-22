"""One definition of the list shapes Schulmanager answers use.

The API client validates answers and every consumer (coordinator events,
sensors, calendars) extracts items with the same function, so an answer that
is accepted as valid is also shown. Supported shapes, in this order:
``data: [...]``, ``data: {key: [...]}`` and ``key: [...]`` on the top level.
"""
from __future__ import annotations

from datetime import date
from typing import Any, List, Optional


def extract_items(payload: Any, key: Optional[str] = None) -> Optional[List[Any]]:
    """Return the item list of an answer, or None when it holds no list at all.

    An empty list is a valid answer and is returned as an empty list.
    """
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if isinstance(data, list):
        return data
    if key is not None:
        if isinstance(data, dict) and isinstance(data.get(key), list):
            return data[key]
        if isinstance(payload.get(key), list):
            return payload[key]
    return None


def items_or_empty(payload: Any, key: Optional[str] = None) -> List[Any]:
    """extract_items for consumers that treat anything unusable as no items."""
    items = extract_items(payload, key)
    return items if items is not None else []


def _name_of(value: Any) -> str:
    """Name of a subject given as plain text or as an object with name/abbreviation."""
    if isinstance(value, dict):
        for key in ("name", "abbreviation"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key]
        return ""
    return value if isinstance(value, str) else ""


def homework_subject(item: Any) -> str:
    """Subject of a homework item: documented text, an object, or inside a nested homework."""
    if not isinstance(item, dict):
        return ""
    nested = item.get("homework")
    return _name_of(item.get("subject")) or (
        _name_of(nested.get("subject")) if isinstance(nested, dict) else ""
    )


def homework_text(item: Any) -> str:
    """Task text of a homework item: documented text or a nested object (title/task/text)."""
    if not isinstance(item, dict):
        return ""
    task = item.get("homework")
    if isinstance(task, dict):
        for key in ("title", "task", "text", "description", "homework"):
            if isinstance(task.get(key), str) and task[key].strip():
                return task[key]
        task = None
    if isinstance(task, str) and task:
        return task
    description = item.get("description")
    return description if isinstance(description, str) else ""


# What the ``date`` of a homework item means. The web client shows homework grouped by
# this date as "the homework assigned on that day" and its classbook stores the homework
# with the lesson of that date; it has no due date, no completion state and no
# per-student state for homework. So ``date`` is the date of the lesson the homework was
# entered for, not a due date. See documentation/Homework_API_Documentation.md.
HOMEWORK_DATE_MEANING = "lesson_date"


def homework_date(item: Any) -> Optional[date]:
    """The ``date`` of a homework item as a day, or None when missing or malformed."""
    if not isinstance(item, dict):
        return None
    value = item.get("date")
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None
