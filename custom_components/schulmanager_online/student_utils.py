"""Shared helpers for students and the school they belong to."""
from __future__ import annotations

from typing import Any, Dict

from aioschulmanager import SchulmanagerAPI


def student_key(student: Dict[str, Any]) -> Any:
    """Key of a student in coordinator data, entities and devices.

    This is the student ID. Only when two schools use the same ID, setup gives
    the student a key that also contains the school.
    """
    return student.get("_key") or student.get("id")


def get_api_for_student(
    student: Dict[str, Any], api_instances: Dict[int, SchulmanagerAPI]
) -> SchulmanagerAPI:
    """Get the correct API instance for a student based on their institution."""
    institution_id = student.get("_institution_id")

    if institution_id is not None and institution_id in api_instances:
        return api_instances[institution_id]

    # A single school without a known ID. Never guess between several schools.
    if len(api_instances) == 1:
        return next(iter(api_instances.values()))

    raise ValueError("No API instance found for the student")
