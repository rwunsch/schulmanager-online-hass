"""Opt-in modules with sensitive data about a child: sick notes, class book, absences.

All three are off by default and each has its own option. Rules shared by all of them:

* Reads are optional. They never log in (no ``relogin``, no session renewal) and are
  not sent without a valid session; the refresh's own schedule request keeps the
  session alive.
* A refused read (HTTP 403, or 401/403 inside the answer) marks the source of that
  school skipped for ``REFUSAL_WINDOW``; nothing is asked during that time. An HTTP
  401 means the session ended: the source is asked again at its next interval and
  keeps its data.
* A module the school's module list does not name gets no entities and is asked at
  most once per ``UNLISTED_PROBE_INTERVAL`` (see the coordinator). When that probe
  delivers entries, the entry is reloaded once so the entities are created.
* A source is read at most once per ``FETCH_INTERVAL`` per school. A failure keeps the
  last valid content of every student.
* Odd answers never break the refresh: every parser accepts anything and drops what it
  does not understand; ``SensitiveModules.async_update`` never raises.
* Only the account's own children are asked for and kept. Sick notes are requested
  with a ``studentId $in [own children]`` filter, and every answer is filtered again
  by student ID before anything is stored.

Published as ``coordinator.data["sensitive"]``::

    {"sick_notes": {student_key: {...}}, "classbook": {...}, "absences": {...},
     "status": {source: {school_id: availability}}}

Diagnostics never read this key. The request shapes of the sick-note list, the class
book and the absence statistics follow the MIT-licensed integrations named in NOTICE;
only ``sick/get-unexcused-sick-notes`` was observed against a live account.
"""
from __future__ import annotations

import hashlib
import logging
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from homeassistant.util import dt as dt_util

from . import module_status
from aioschulmanager import (
    SchulmanagerAPIError, failure_api_status, failure_reason, is_temporary_connection_error,
)
from .student_utils import get_api_for_student, student_key

_LOGGER = logging.getLogger(__name__)

OPT_SICK_NOTES = "include_sick_notes"
OPT_CLASSBOOK = "include_classbook"
OPT_ABSENCES = "include_absences"
# Source name -> option that switches it on (all default off).
SOURCE_OPTIONS = {
    "sick_notes": OPT_SICK_NOTES,
    "classbook": OPT_CLASSBOOK,
    "absences": OPT_ABSENCES,
}
# Name of each source's module in the school's active-module list.
SOURCE_MODULES = {"sick_notes": "sick", "classbook": "classbook", "absences": "classbook"}

FETCH_INTERVAL = timedelta(hours=1)
REFUSAL_WINDOW = timedelta(hours=6)
# Minimum remaining token lifetime for an optional read; below it nothing is sent.
MIN_TOKEN_LIFETIME = timedelta(minutes=1)
# Sick notes ending on or after this many days ago are requested.
SICK_WINDOW_DAYS = 30
EVENT_CLASSBOOK_NEW = "schulmanager_online_classbook_new"
# Absence statistic over all lesson types, as the web client's report asks for it.
ABSENCE_STATISTIC_TYPE = "sum-all"


def enabled_sources(options: Any) -> List[str]:
    """The sources switched on in the entry options (default: none)."""
    if not hasattr(options, "get"):
        return []
    return [source for source, key in SOURCE_OPTIONS.items() if options.get(key, False) is True]


# --------------------------------------------------------------------------- parsers


def _day(value: Any) -> Optional[str]:
    """ISO day of a date or timestamp string, None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _own_student(item: Any, own: Dict[str, Any]) -> Any:
    """Student key of an item that names one of the account's own children, else None."""
    if not isinstance(item, dict):
        return None
    sid = item.get("studentId")
    if sid is None and isinstance(item.get("student"), dict):
        sid = item["student"].get("id")
    if sid is None or isinstance(sid, bool):
        return None
    return own.get(str(sid))


def parse_sick_notes(
    notes: Any, unexcused: Any, own: Dict[str, Any]
) -> Dict[Any, Dict[str, Any]]:
    """Sick notes per own child, newest first, plus the number of unexcused notes.

    ``notes`` is the filtered note list (or None when it could not be read),
    ``unexcused`` the list of ``get-unexcused-sick-notes`` (or None). ``own`` maps the
    API student ID (as text) to the student key. Notes of any other child are dropped.
    The parents' comment is never taken over.
    """
    result: Dict[Any, Dict[str, Any]] = {
        key: {"notes": [], "unexcused_count": None} for key in own.values()
    }
    unexcused_ids: Optional[set] = None
    if isinstance(unexcused, list):
        unexcused_ids = set()
        counts: Counter = Counter()
        for item in unexcused:
            key = _own_student(item, own)
            if key is None:
                continue
            counts[key] += 1
            if item.get("id") is not None:
                unexcused_ids.add(str(item["id"]))
        for key in result:
            result[key]["unexcused_count"] = counts.get(key, 0)

    # Without the note list, the unexcused notes are the notes that are known.
    source = notes if isinstance(notes, list) else unexcused if isinstance(unexcused, list) else []
    from_unexcused = not isinstance(notes, list)
    seen: set = set()
    for item in source:
        key = _own_student(item, own)
        start = _day(item.get("startDate")) if key is not None else None
        if start is None:
            continue
        end = _day(item.get("endDate")) or start
        if from_unexcused:
            excused: Optional[bool] = False
        elif unexcused_ids is not None and item.get("id") is not None:
            excused = str(item["id"]) not in unexcused_ids
        elif "handedInCertificate" in item:
            excused = item.get("handedInCertificate") is not None
        else:
            excused = None
        start_time = item.get("startTime")
        note = {
            "start_date": start,
            "end_date": max(start, end),
            "start_time": start_time[:5] if isinstance(start_time, str) and start_time else None,
            "excused": excused,
            "source": item.get("source") if isinstance(item.get("source"), str) else None,
        }
        identity = (key, item.get("id"), note["start_date"], note["end_date"])
        if identity in seen:
            continue
        seen.add(identity)
        result[key]["notes"].append(note)

    for payload in result.values():
        payload["notes"].sort(key=lambda n: (n["start_date"], n["end_date"]), reverse=True)
        if payload["unexcused_count"] is None and isinstance(notes, list):
            known = [n["excused"] for n in payload["notes"]]
            if known and all(value is not None for value in known):
                payload["unexcused_count"] = sum(1 for value in known if value is False)
            elif not known:
                payload["unexcused_count"] = 0
    return result


def note_covering(notes: Iterable[Dict[str, Any]], day: date) -> Optional[Dict[str, Any]]:
    """The sick note that covers a day, if any (a note from a time covers the whole day)."""
    iso = day.isoformat()
    return next(
        (n for n in notes if isinstance(n, dict) and n.get("start_date", "") <= iso <= n.get("end_date", "")),
        None,
    )


def _person(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    name = " ".join(part for part in (_text(value.get("firstname")), _text(value.get("lastname"))) if part)
    return name or _text(value.get("abbreviation"))


def parse_classbook(entry_types: Any) -> Optional[List[Dict[str, Any]]]:
    """Class book entries of the ``get-entry-statistics`` answer, newest first.

    The answer is a list of entry types, each with its ``entries``. None when the
    answer is not a list at all (unknown shape); unknown items are skipped.
    """
    if not isinstance(entry_types, list):
        return None
    entries = []
    for entry_type in entry_types:
        if not isinstance(entry_type, dict) or not isinstance(entry_type.get("entries"), list):
            continue
        type_name = _text(entry_type.get("name"))
        for entry in entry_type["entries"]:
            if not isinstance(entry, dict):
                continue
            lesson = entry.get("taughtLesson") if isinstance(entry.get("taughtLesson"), dict) else {}
            subject = lesson.get("subject") if isinstance(lesson.get("subject"), dict) else {}
            entries.append({
                "date": _day(entry.get("date")),
                "type": type_name,
                "subject": _text(subject.get("name")),
                "subject_abbreviation": _text(subject.get("abbreviation")),
                "teacher": _person(entry.get("teacher")),
                "text": _text(entry.get("text")),
            })
    entries.sort(key=lambda e: e["date"] or "", reverse=True)
    return entries


def classbook_keys(student: Any, entries: Iterable[Dict[str, Any]]) -> List[str]:
    """A stable key per entry; the API has no entry IDs. Identical entries are numbered.

    Hashed, so the seen set does not keep a second copy of the texts.
    """
    occurrences: Counter = Counter()
    keys = []
    for entry in entries:
        raw = "|".join(str(entry.get(f) or "") for f in ("date", "type", "subject", "teacher", "text"))
        occurrences[raw] += 1
        digest = hashlib.sha256(f"{student}|{raw}|{occurrences[raw]}".encode()).hexdigest()[:20]
        keys.append(digest)
    return keys


def _subject_rows(raw: Any) -> Optional[List[Dict[str, Any]]]:
    if not isinstance(raw, list):
        return None
    rows = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        subject = item.get("subject")
        name = _text(subject.get("name")) if isinstance(subject, dict) else _text(subject)
        rows.append({
            "subject": name,
            "absent_lessons": _number(item.get("absentLessons")) or 0.0,
            "total_lessons": _number(item.get("totalLessons")) or 0.0,
        })
    return rows


def parse_absences(days: Any, by_subject: Any, unexcused_by_subject: Any) -> Optional[Dict[str, Any]]:
    """Absence totals of the current school year; None when no part was usable.

    Lessons are the sums of the per-subject rows (the web client does the same),
    days come from ``get-student-absence-statistic``. A part that could not be read
    stays None; excused = absent - unexcused only when both are known.
    """
    rows = _subject_rows(by_subject)
    unexcused_rows = _subject_rows(unexcused_by_subject)
    day_values = days if isinstance(days, dict) else None
    if rows is None and unexcused_rows is None and day_values is None:
        return None

    def total(values: Optional[List[Dict[str, Any]]], field: str) -> Optional[float]:
        return round(sum(row[field] for row in values), 2) if values is not None else None

    absent_days = _number(day_values.get("absentDays")) if day_values is not None else None
    unexcused_days = _number(day_values.get("unexcusedDays")) if day_values is not None else None
    absent_lessons = total(rows, "absent_lessons")
    unexcused_lessons = total(unexcused_rows, "absent_lessons")

    def difference(a: Optional[float], b: Optional[float]) -> Optional[float]:
        return round(max(a - b, 0.0), 2) if a is not None and b is not None else None

    return {
        "absent_days": absent_days,
        "unexcused_days": unexcused_days,
        "excused_days": difference(absent_days, unexcused_days),
        "absent_lessons": absent_lessons,
        "unexcused_lessons": unexcused_lessons,
        "excused_lessons": difference(absent_lessons, unexcused_lessons),
        "total_lessons": total(rows, "total_lessons"),
        "by_subject": sorted(
            (row for row in rows or [] if row["absent_lessons"]),
            key=lambda row: (-row["absent_lessons"], row["subject"]),
        ),
    }


# --------------------------------------------------------------------------- requests


def session_usable(api: Any) -> bool:
    """A token that lives long enough for one optional call; no login is ever started."""
    token, expires = getattr(api, "token", None), getattr(api, "token_expires", None)
    return bool(token) and isinstance(expires, datetime) and expires - datetime.now() > MIN_TOKEN_LIFETIME


async def optional_call(api: Any, requests: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One batched optional call: no login, no session renewal, refusals per result."""
    if not session_usable(api):
        raise SchulmanagerAPIError("no valid session for an optional read", reason="no_session")
    return await api._make_api_call(requests, relogin=False)


def result_or_error(api: Any, response: Any, index: int, label: str, kind: type) -> Tuple[Any, Optional[Exception]]:
    """(data, None) for a usable result, (None, error) otherwise."""
    try:
        return api._result_data(response, index, label, kind), None
    except Exception as err:  # noqa: BLE001 - classified by the caller
        return None, err


def _combined_error(errors: List[Exception]) -> Exception:
    """The error of a source of which no part was usable: a refusal only if all refused."""
    if errors and all(failure_reason(err) == "access_denied" for err in errors):
        return errors[0]
    for err in errors:
        if failure_reason(err) != "access_denied":
            return err
    return SchulmanagerAPIError("no usable answer", reason="invalid_response")


class SensitiveModules:
    """Fetches the opt-in sources for the coordinator; see the module docstring."""

    def __init__(self, coordinator: Any) -> None:
        self.coordinator = coordinator
        # (source, school) -> {"fetched": datetime, "data": {student_key: payload}}
        self._cache: Dict[Tuple[str, Any], Dict[str, Any]] = {}
        self._status: Dict[Tuple[str, Any], str] = {}
        self._refused: Dict[Tuple[str, Any], datetime] = {}
        # school -> (fetched, term dict)
        self._terms: Dict[Any, Tuple[datetime, Dict[str, Any]]] = {}
        self._seen_classbook: set = set()
        self._seeded_classbook: set = set()
        # Sources read successfully in the current refresh (only those can have new entries).
        self._fresh: set = set()
        # Set when the last read failed because the connection is down.
        self._last_outage = False

    def last_success(self, source: str, school: Any) -> Optional[datetime]:
        """When the source of a school last delivered an answer (aware UTC), else None.

        A cache filled because the module is not active is no answer and has no time.
        """
        key = (source, school)
        cached = self._cache.get(key)
        if cached is None or self._status.get(key) == module_status.NOT_ACTIVE:
            return None
        return cached.get("fetched")

    # -- grouping -----------------------------------------------------------------

    def _schools(self) -> Dict[Any, Tuple[Any, List[Dict[str, Any]]]]:
        """school -> (api, own students of that school with an ID)."""
        schools: Dict[Any, Tuple[Any, List[Dict[str, Any]]]] = {}
        for student in self.coordinator.students:
            if student.get("id") is None or student_key(student) is None:
                continue
            try:
                api = get_api_for_student(student, self.coordinator.api_instances)
            except ValueError:
                continue
            school = student.get("_institution_id")
            schools.setdefault(school, (api, []))[1].append(student)
        return schools

    # -- update -------------------------------------------------------------------

    async def async_update(self, data: Dict[str, Any]) -> None:
        """Publish ``data["sensitive"]``; never raises."""
        try:
            sources = enabled_sources(self.coordinator.options)
            self._fresh = set()
            if not sources:
                return
            published: Dict[str, Any] = {"status": {}}
            for source in sources:
                published[source] = {}
                published["status"][source] = {}
            for school, (api, students) in self._schools().items():
                for source in sources:
                    status = await self._update_source(source, school, api, students)
                    published["status"][source][school] = status
                    cached = self._cache.get((source, school))
                    if cached is not None:
                        published[source].update(cached["data"])
                    if status == module_status.API_ERROR and self._last_outage:
                        break  # the connection is down: no more timeouts for this school
            data["sensitive"] = published
            self._fire_classbook_events(data)
        except Exception as err:  # noqa: BLE001 - optional data must never break the refresh
            _LOGGER.debug("Optional modules not updated (%s)", failure_reason(err))

    async def _update_source(self, source: str, school: Any, api: Any, students: List[Dict[str, Any]]) -> str:
        key = (source, school)
        now = dt_util.utcnow()
        self._last_outage = False
        if getattr(api, "untrusted_blocked", False) is True:
            return self._status.get(key, module_status.UNKNOWN)
        refused = self._refused.get(key)
        if refused is not None and now - refused < REFUSAL_WINDOW:
            return module_status.ACCESS_DENIED
        cached = self._cache.get(key)
        if cached is not None and now - cached["fetched"] < FETCH_INTERVAL:
            return self._status.get(key, module_status.UNKNOWN)

        info = await self._module_info(school, api)
        module = SOURCE_MODULES[source]
        probing = self._unlisted(school, module, info)
        if probing and not self._probe_due(school, module):
            return self._not_active(key, now, students, source)

        try:
            fetched = await getattr(self, f"_fetch_{source}")(school, api, students)
        except Exception as err:  # noqa: BLE001 - classified below
            reason = failure_reason(err)
            _LOGGER.debug("Optional source %s not read (%s)", source, reason)
            self._last_outage = is_temporary_connection_error(err) or reason in ("timeout", "cannot_connect")
            if probing and reason != "no_session":
                return self._not_active(key, now, students, source)
            if reason == "access_denied":
                self._refused[key] = now
                status = module_status.ACCESS_DENIED
            elif reason == "no_session":
                status = self._status.get(key, module_status.UNKNOWN)
            else:
                status = module_status.API_ERROR
            self._status[key] = status
            return status

        entries = sum(self._count(source, payload) for payload in fetched.values())
        if probing:
            if not entries:
                return self._not_active(key, now, students, source)
            confirm = getattr(self.coordinator, "confirm_unlisted_module", None)
            if confirm is not None:
                confirm(school, module)
        self._refused.pop(key, None)
        previous = (cached or {}).get("data", {})
        merged = {**previous, **fetched}
        self._cache[key] = {"fetched": now, "data": merged}
        self._fresh.add(key)
        status = module_status.AVAILABLE if entries else module_status.EMPTY
        self._status[key] = status
        return status

    def _not_active(self, key: Tuple[str, Any], now: datetime, students: List[Dict[str, Any]], source: str) -> str:
        self._cache[key] = {"fetched": now, "data": {student_key(s): self._empty(source) for s in students}}
        self._status[key] = module_status.NOT_ACTIVE
        return module_status.NOT_ACTIVE

    def _unlisted(self, school: Any, module: str, info: Any) -> bool:
        """True when the school's module list is known and does not name the module."""
        inactive = getattr(self.coordinator, "school_module_inactive", None)
        if inactive is not None:
            return inactive(school, module) is True
        active = info.get("active_modules") if isinstance(info, dict) else None
        return active is not None and module not in active

    def _probe_due(self, school: Any, module: str) -> bool:
        due = getattr(self.coordinator, "unlisted_probe_due", None)
        return due is not None and due(school, module) is True

    async def _module_info(self, school: Any, api: Any) -> Dict[str, Any]:
        reader = getattr(self.coordinator, "_module_info_for", None)
        if reader is None:
            return {}
        try:
            return await reader(school, api)
        except Exception:  # noqa: BLE001 - unknown availability never blocks
            return {}

    @staticmethod
    def _empty(source: str) -> Dict[str, Any]:
        if source == "sick_notes":
            return {"notes": [], "unexcused_count": 0}
        if source == "classbook":
            return {"entries": [], "count": 0}
        return parse_absences({}, [], [])

    @staticmethod
    def _count(source: str, payload: Any) -> int:
        if not isinstance(payload, dict):
            return 0
        if source == "sick_notes":
            return len(payload.get("notes") or []) + (payload.get("unexcused_count") or 0)
        if source == "classbook":
            return len(payload.get("entries") or [])
        return 1 if any(payload.get(k) for k in ("absent_days", "absent_lessons", "total_lessons")) else 0

    async def _term(self, school: Any, api: Any) -> Dict[str, Any]:
        cached = self._terms.get(school)
        now = dt_util.utcnow()
        if cached is not None and now - cached[0] < FETCH_INTERVAL:
            return cached[1]
        response = await optional_call(api, [{"moduleName": "main", "endpointName": "get-current-term"}])
        term = api._result_data(response, 0, "term", dict)
        if type(term.get("id")) is not int:
            raise SchulmanagerAPIError("term without id", reason="invalid_response")
        self._terms[school] = (now, term)
        return term

    # -- sources ------------------------------------------------------------------

    async def _fetch_sick_notes(self, school: Any, api: Any, students: List[Dict[str, Any]]) -> Dict[Any, Any]:
        own = {str(s["id"]): student_key(s) for s in students}
        ids = []
        for s in students:
            try:
                ids.append(int(s["id"]))
            except (TypeError, ValueError):
                continue
        if not ids:
            return {}
        since = dt_util.now().date() - timedelta(days=SICK_WINDOW_DAYS)
        requests = [{
            "moduleName": "sick",
            "endpointName": "poqa",
            "parameters": {"action": {
                "model": "modules/sick/sick-note",
                "action": "findAll",
                "parameters": [{"where": {
                    "studentId": {"$in": ids},
                    "endDate": {"$gte": since.isoformat()},
                }}],
            }},
        }]
        # The unexcused list takes no student filter. An account that is also a
        # teacher could receive other children's notes there, so it is not asked.
        teacher_account = bool((getattr(api, "user_data", None) or {}).get("associatedTeachers"))
        if not teacher_account:
            requests.append({"moduleName": "sick", "endpointName": "get-unexcused-sick-notes"})
        response = await optional_call(api, requests)
        notes, notes_error = result_or_error(api, response, 0, "sick notes", list)
        unexcused, unexcused_error = (None, None)
        if not teacher_account:
            unexcused, unexcused_error = result_or_error(api, response, 1, "unexcused sick notes", list)
        if notes is None and unexcused is None:
            raise _combined_error([e for e in (notes_error, unexcused_error) if e is not None])
        return parse_sick_notes(notes, unexcused, own)

    async def _fetch_classbook(self, school: Any, api: Any, students: List[Dict[str, Any]]) -> Dict[Any, Any]:
        term = await self._term(school, api)
        requests = [{
            "moduleName": "classbook",
            "endpointName": "get-entry-statistics",
            "parameters": {"student": {"id": s["id"]}, "termId": term["id"]},
        } for s in students]
        response = await optional_call(api, requests)
        result, errors = {}, []
        for index, student in enumerate(students):
            raw, err = result_or_error(api, response, index, "class book", list)
            entries = parse_classbook(raw) if err is None else None
            if entries is None:
                errors.append(err or SchulmanagerAPIError("class book: invalid payload", reason="invalid_response"))
                continue
            result[student_key(student)] = {"entries": entries, "count": len(entries)}
        if not result:
            raise _combined_error(errors)
        return result

    async def _fetch_absences(self, school: Any, api: Any, students: List[Dict[str, Any]]) -> Dict[Any, Any]:
        term = await self._term(school, api)
        start = _day(term.get("start")) or _day(term.get("startDate"))
        if start is None:
            raise SchulmanagerAPIError("term without start", reason="invalid_response")
        until = dt_util.now().date().isoformat()
        requests = []
        for s in students:
            requests.append({
                "moduleName": "classbook", "endpointName": "get-student-absence-statistic",
                "parameters": {"studentId": s["id"], "start": start, "end": until},
            })
            for unexcused_only in (False, True):
                requests.append({
                    "moduleName": "classbook", "endpointName": "get-statistics",
                    "parameters": {
                        "student": {"id": s["id"]}, "from": start, "until": until,
                        "type": ABSENCE_STATISTIC_TYPE, "by": "subject",
                        "unexcusedOnly": unexcused_only, "includeInternalExemptions": False,
                    },
                })
        response = await optional_call(api, requests)
        result, errors = {}, []
        for index, student in enumerate(students):
            base = index * 3
            days, e1 = result_or_error(api, response, base, "absence days", dict)
            rows, e2 = result_or_error(api, response, base + 1, "absences", list)
            unexcused, e3 = result_or_error(api, response, base + 2, "unexcused absences", list)
            if e1 is not None:
                # Lessons can still be read; say why the day totals are missing.
                _LOGGER.debug(
                    "Absence days not available (%s, status %s)",
                    failure_reason(e1), failure_api_status(e1),
                )
            payload = parse_absences(days, rows, unexcused)
            if payload is None:
                errors.extend(e for e in (e1, e2, e3) if e is not None)
                continue
            result[student_key(student)] = payload
        if not result:
            raise _combined_error(errors)
        return result

    # -- events -------------------------------------------------------------------

    def _fire_classbook_events(self, data: Dict[str, Any]) -> None:
        """Fire one event per new entry; the first successful fetch of a child only seeds."""
        fresh = self._fresh
        payloads = (data.get("sensitive") or {}).get("classbook") or {}
        for student in self.coordinator.students:
            key = student_key(student)
            if ("classbook", student.get("_institution_id")) not in fresh or key not in payloads:
                continue
            entries = payloads[key].get("entries") or []
            seeded = key in self._seeded_classbook
            self._seeded_classbook.add(key)
            for entry, entry_key in zip(entries, classbook_keys(key, entries)):
                if entry_key in self._seen_classbook:
                    continue
                self._seen_classbook.add(entry_key)
                if seeded:
                    # Events land in the recorder's events table: no names, no entry text.
                    # The text and the teacher are on the Class Book calendar.
                    self.coordinator.hass.bus.async_fire(EVENT_CLASSBOOK_NEW, {
                        "student_id": key,
                        "entry_id": entry_key,
                        **{f: entry.get(f) for f in ("date", "type", "subject")},
                    })
