"""Subjects a student does not take, left out of every schedule output.

Kept free of Home Assistant imports: the coordinator applies it centrally while
processing the schedule.
"""
from __future__ import annotations

from typing import Any

OPT_EXCLUDED_SUBJECTS = "excluded_subjects"


def excluded_subjects(options: Any) -> set[str]:
    """Abbreviations (or names) from the comma-separated option, case-insensitive."""
    value = (options or {}).get(OPT_EXCLUDED_SUBJECTS) or ""
    if not isinstance(value, str):
        return set()
    return {part.strip().casefold() for part in value.split(",") if part.strip()}


def is_excluded(lesson: dict[str, Any], excluded: set[str]) -> bool:
    """A lesson whose current or (when it has none) original subject is excluded."""
    if not excluded:
        return False
    current = [lesson.get("subject_abbreviation"), lesson.get("subject_name")]
    if not any(isinstance(value, str) and value.strip() for value in current):
        current = [lesson.get("original_subject_abbreviation"), lesson.get("original_subject")]
    return any(
        isinstance(value, str) and value.strip().casefold() in excluded for value in current
    )


def filter_excluded(lessons: list[dict[str, Any]], options: Any) -> list[dict[str, Any]]:
    excluded = excluded_subjects(options)
    if not excluded:
        return lessons
    return [lesson for lesson in lessons if not is_excluded(lesson, excluded)]
