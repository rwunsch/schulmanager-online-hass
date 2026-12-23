"""The own timetable of a teacher account (UNTESTED against a real teacher account).

When the login answer's ``user`` lists ``associatedTeachers``, the account belongs
to a teacher. Their own timetable (with substitutions) is requested the way the web
client does: ``schedules/get-actual-lessons`` with ``{"teacher": record}`` instead
of ``{"student": record}`` (request shape taken from the MIT-licensed integration
named in NOTICE, not observed live). Parent accounts have no such list: nothing is
requested and nothing changes for them.

Reads follow the rules of the optional modules (see ``sensitive.py``): no login, no
session renewal, a refusal is not asked again for six hours, a failure keeps the
last timetable, and nothing here ever breaks the refresh.

Published as ``coordinator.data["teachers"] = {teacher_key: {"info": ..., "schedule": [...]}}``.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from homeassistant.util import dt as dt_util

from aioschulmanager import failure_reason
from aioschulmanager.parsing import process_lesson
from .const import DEFAULT_LOOKAHEAD_WEEKS
from .sensitive import REFUSAL_WINDOW, optional_call

_LOGGER = logging.getLogger(__name__)


def account_teachers(api_instances: Dict[Any, Any]) -> List[Dict[str, Any]]:
    """Teachers of the login answers, one per school and teacher ID."""
    teachers = []
    for school, api in api_instances.items():
        user = getattr(api, "user_data", None)
        records = user.get("associatedTeachers") if isinstance(user, dict) else None
        if not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, dict):
                continue
            tid = record.get("id")
            if type(tid) is not int and not (isinstance(tid, str) and tid.isdigit()):
                continue
            name = " ".join(
                part for part in (record.get("firstname"), record.get("lastname"))
                if isinstance(part, str) and part.strip()
            ) or "Teacher"
            teachers.append({
                "key": f"teacher_{school}_{tid}",
                "school": school,
                "name": name,
                # Only what the web client sends as the timetable owner.
                "record": {k: record.get(k) for k in ("id", "firstname", "lastname", "abbreviation")},
            })
    return teachers


def school_teachers(school_id: Any, api: Any) -> List[Dict[str, Any]]:
    """Teachers of one logged-in school; an account with some is usable without children."""
    return account_teachers({school_id: api})


class TeacherTimetables:
    """Fetches the teachers' own timetables for the coordinator."""

    def __init__(self, coordinator: Any) -> None:
        self.coordinator = coordinator
        self._last: Dict[str, List[Dict[str, Any]]] = {}
        self._refused: Dict[str, Any] = {}

    async def async_update(self, data: Dict[str, Any]) -> None:
        """Publish ``data["teachers"]`` when the account has teachers; never raises."""
        try:
            teachers = account_teachers(self.coordinator.api_instances)
            if not teachers:
                return
            published = {}
            for teacher in teachers:
                schedule, status = await self._update(teacher)
                published[teacher["key"]] = {
                    "info": {"name": teacher["name"], "school": teacher["school"]},
                    "schedule": schedule,
                    "status": status,
                }
            data["teachers"] = published
        except Exception as err:  # noqa: BLE001 - optional data must never break the refresh
            _LOGGER.debug("Teacher timetables not updated (%s)", failure_reason(err))

    async def _update(self, teacher: Dict[str, Any]) -> Tuple[Optional[List[Dict[str, Any]]], str]:
        key = teacher["key"]
        api = self.coordinator.api_instances.get(teacher["school"])
        now = dt_util.utcnow()
        refused = self._refused.get(key)
        if api is None or getattr(api, "untrusted_blocked", False) is True:
            return self._last.get(key), "skipped"
        if refused is not None and now - refused < REFUSAL_WINDOW:
            return self._last.get(key), "access_denied"
        weeks = self.coordinator.options.get("lookahead_weeks", DEFAULT_LOOKAHEAD_WEEKS)
        today = dt_util.now().date()
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(weeks=weeks if isinstance(weeks, int) and 1 <= weeks <= 4 else 2)
        try:
            response = await optional_call(api, [{
                "moduleName": "schedules",
                "endpointName": "get-actual-lessons",
                "parameters": {
                    "teacher": teacher["record"],
                    "start": start.isoformat(), "end": end.isoformat(),
                    "startDate": start.isoformat(), "endDate": end.isoformat(),
                },
            }])
            lessons = api._result_data(response, 0, "teacher schedule", list)
        except Exception as err:  # noqa: BLE001 - classified, never raised
            reason = failure_reason(err)
            _LOGGER.debug("Teacher timetable not read (%s)", reason)
            if reason == "access_denied":
                self._refused[key] = now
            return self._last.get(key), reason
        self._refused.pop(key, None)
        self._last[key] = self._process(lessons, teacher["school"])
        return self._last[key], "ok"

    def _process(self, lessons: List[Any], school: Any) -> List[Dict[str, Any]]:
        """Lessons in the integration's shape; the excluded-subjects option is a student filter."""
        class_hours = getattr(self.coordinator, "_last_class_hours", {}).get(school) or []
        processed = []
        for lesson in lessons:
            if not isinstance(lesson, dict):
                continue
            item = process_lesson(lesson, class_hours)
            if item and item.get("date"):
                processed.append(item)
        processed.sort(key=lambda x: (x.get("date") or "", x.get("start_time") or ""))
        return processed
