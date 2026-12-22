"""Grade retrieval rules, taken from the public Schulmanager web client.

The web client shows a student's grades with ``grades/get-grading-information-for-student``.
Which school year (term) and which grading period it asks for is not fixed
anywhere: the term is the school's current term, the periods come from
``get-grading-periods-for-term`` and are matched to the student by grade level
and branch. This module holds those selection rules and the grade value format
(``<grading system>~<key>[~<annotation>]``) as pure functions, so they can be
tested without any network access.

Nothing here invents weights or substitute values. Grade weightings are passed
on exactly as the server delivers them.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

ENTIRE_YEAR = "entireYear"
UNDEFINED_PERIOD = "undefinedPeriod"

# Sort position of the period types (the web client's period settings).
PERIOD_ORDER = {
    "firstInterim": 10,
    "firstSemester": 15,
    "halfYear": 20,
    "conversion": 30,
    "secondInterim": 40,
    "thirdInterim": 41,
    "secondSemester": 45,
    "entireYear": 50,
    "undefinedPeriod": 100,
}

# Grading systems of the web client: index 0 is "Noten 1 bis 6", index 1 is
# "Notenpunkte 0 bis 15". Only index 0 is a 1-6 scale.
GRADING_SYSTEM_NOTEN = 0
GRADING_SYSTEM_POINTS = 1

# Annotations without a grade (DE-ST) as the web client abbreviates them.
ANNOTATIONS = {
    "DE-ST-NE": "n. e.",
    "DE-ST-B": "b.",
    "DE-ST-NB": "n. b.",
    "DE-ST-IB": "i. B.",
    "DE-ST-VB": "v. b.",
}


def parse_date(value: Any) -> Optional[date]:
    """A ``YYYY-MM-DD`` date (an ISO timestamp is cut to its date), else None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _shift_years(day: date, years: int) -> date:
    """Move by whole years like the web client's date class (Feb 29 rolls over)."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return (day + timedelta(days=1)).replace(year=day.year + years)


def normalize_periods(periods: Any) -> List[Dict[str, Any]]:
    """Keep only periods with a type and valid start/end dates."""
    result: List[Dict[str, Any]] = []
    for item in periods if isinstance(periods, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            continue
        start, end = parse_date(item.get("start")), parse_date(item.get("end"))
        if start is None or end is None:
            continue
        result.append({
            "id": item.get("id"),
            "type": item["type"],
            "start": start,
            "end": end,
            "gradeLevel": item.get("gradeLevel"),
            "branchId": item.get("branchId"),
        })
    return result


def periods_for_student(
    periods: List[Dict[str, Any]], grade_level: Any, branch_id: Any
) -> List[Dict[str, Any]]:
    """Periods that apply to a student, most specific match first.

    Same order as the web client: grade level and branch, then grade level only,
    then branch only, then periods that name neither.
    """
    def exact(level: Any, branch: Any) -> List[Dict[str, Any]]:
        return [p for p in periods if p["gradeLevel"] == level and p["branchId"] == branch]

    chosen = exact(grade_level, branch_id)
    if not chosen:
        chosen = [p for p in periods if p["gradeLevel"] == grade_level and p["branchId"] is None]
    if not chosen:
        chosen = [p for p in periods if p["gradeLevel"] is None and p["branchId"] == branch_id]
    if not chosen:
        chosen = [p for p in periods if not p["branchId"] and not p["gradeLevel"]]
    return sorted(
        chosen,
        key=lambda p: (p["end"], p["start"], PERIOD_ORDER.get(p["type"], 10_000)),
    )


def choose_period(student_periods: List[Dict[str, Any]], today: date) -> Dict[str, Any]:
    """The period the web client opens by default.

    The whole school year when the school defines it, otherwise the period that
    contains today and ends first (or, with none containing today, the one that
    ends first).
    """
    for period in student_periods:
        if period["type"] == ENTIRE_YEAR:
            return period
    containing = [p for p in student_periods if p["start"] <= today <= p["end"]]
    return min(containing or student_periods, key=lambda p: p["end"])


def request_window(
    student_periods: List[Dict[str, Any]], today: date
) -> Tuple[str, date, date, Tuple[date, date]]:
    """Period type and date range to request, plus the span of the selected period.

    Without any period for the student the web client asks for the type
    ``undefinedPeriod`` and a window of one year before to one year after today.
    """
    if not student_periods:
        window = (_shift_years(today, -1), _shift_years(today, 1))
        return UNDEFINED_PERIOD, window[0], window[1], window
    chosen = choose_period(student_periods, today)
    period_type = chosen["type"]
    of_type = [p for p in student_periods if p["type"] == period_type]
    start = min(p["start"] for p in of_type)
    end = max(p["end"] for p in of_type)
    # The request covers every period of the type, as the web client sends it; grades
    # are kept only for the period that was actually selected.
    return period_type, start, end, (chosen["start"], chosen["end"])


def final_grade_types(student_periods: List[Dict[str, Any]], period_type: str) -> List[str]:
    """Period types whose final grades the web client shows for the chosen period."""
    if period_type == ENTIRE_YEAR:
        return sorted({p["type"] for p in student_periods})
    if period_type == UNDEFINED_PERIOD:
        return []
    return [period_type]


def tendency_from_settings(settings: Any) -> Optional[Decimal]:
    """Tendency value of grading system 0 for the term, as the web client sets it up.

    Without a settings row the web client uses its default of 0. A row without a
    usable value leaves the tendency unknown (None); nothing is guessed.
    """
    for row in settings if isinstance(settings, list) else []:
        if isinstance(row, dict) and row.get("gradingSystem") == GRADING_SYSTEM_NOTEN:
            values = row.get("settings")
            raw = values.get("tendencyValue") if isinstance(values, dict) else None
            if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
                return None
            try:
                value = Decimal(str(raw))
            except InvalidOperation:
                return None
            return value if value.is_finite() else None
    return Decimal(0)


def parse_grade(raw: Any, tendency: Optional[Decimal]) -> Optional[Dict[str, Any]]:
    """Read ``<system>~<key>[~<annotation>]``; None when the value is unusable.

    ``text`` is what the web client shows. ``numeric`` is its value on the grading
    system's own scale (for "Noten 1 bis 6": a plus lowers and a minus raises the
    number by the school's tendency value), or None for annotations and unknown
    systems.
    """
    if not isinstance(raw, str):
        return None
    parts = raw.split("~")
    if len(parts) < 2 or len(parts) > 3:
        return None
    try:
        system = int(parts[0])
    except ValueError:
        return None
    key = parts[1] or None
    annotation = parts[2] if len(parts) == 3 and parts[2] else None
    numeric: Optional[Decimal] = None
    text = ""
    if key is not None:
        if system == GRADING_SYSTEM_NOTEN:
            text = key.replace(".", ",")
            sign = next((c for c in key if c in "+-"), None)
            number = key.replace(sign, "", 1) if sign else key
            try:
                base = Decimal(number.replace(",", "."))
            except InvalidOperation:
                base = None
            if base is not None and base.is_finite():
                if sign is None:
                    numeric = base
                elif tendency is not None:
                    numeric = base - tendency if sign == "+" else base + tendency
        elif system == GRADING_SYSTEM_POINTS:
            try:
                numeric = Decimal(key)
            except InvalidOperation:
                numeric = None
            text = key
        else:
            text = key
    elif annotation:
        text = ANNOTATIONS.get(annotation, "")
    if key is None and annotation is None:
        return None
    return {
        "system": system,
        "key": key,
        "annotation": annotation,
        "text": text,
        "numeric": float(numeric) if numeric is not None and numeric.is_finite() else None,
    }


def _subject_info(subject: Any) -> Dict[str, str]:
    if not isinstance(subject, dict):
        return {}
    info = {}
    for key in ("name", "abbreviation"):
        if isinstance(subject.get(key), str) and subject[key].strip():
            info[key] = subject[key]
    return info


def _key(value: Any) -> Any:
    """A usable lookup key (integer or text id), else None; lists and objects never are."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    return value


def _by_id(items: Any) -> Dict[Any, Dict[str, Any]]:
    result: Dict[Any, Dict[str, Any]] = {}
    for item in items if isinstance(items, list) else []:
        key = _key(item.get("id")) if isinstance(item, dict) else None
        if key is not None:
            result[key] = item
    return result


def _in_span(day: Optional[date], span: Tuple[date, date]) -> bool:
    return day is not None and span[0] <= day <= span[1]


def _named(entry: Any, *, weighting: Any = None) -> Optional[Dict[str, Any]]:
    """``{id, name, abbreviation}`` of a grading block or grade type (Notenbereich, Notenart)."""
    if not isinstance(entry, dict) or _key(entry.get("id")) is None:
        return None
    info: Dict[str, Any] = {"id": entry["id"]}
    for key in ("name", "abbreviation"):
        value = entry.get(key)
        info[key] = value if isinstance(value, str) and value.strip() else None
    if weighting is not None:
        numeric = isinstance(weighting, (int, float)) and not isinstance(weighting, bool)
        info["weighting"] = weighting if numeric else None
    return info


def _item(kind: str, grade: Dict[str, Any], parsed: Dict[str, Any], subject: Dict[str, str],
          day: Optional[date], weighting: Any, course_id: Any, topic: Any,
          block: Optional[Dict[str, Any]] = None, grade_type: Optional[Dict[str, Any]] = None,
          ) -> Dict[str, Any]:
    return {
        "id": _key(grade.get("id")),
        "kind": kind,
        "course_id": _key(course_id),
        "subject": subject,
        "value": parsed["text"],
        "numeric_value": parsed["numeric"],
        "grading_system": parsed["system"],
        "annotation": parsed["annotation"],
        "date": day.isoformat() if day else None,
        "weighting": weighting if isinstance(weighting, (int, float)) and not isinstance(weighting, bool) else None,
        "topic": topic if isinstance(topic, str) else None,
        # Notenbereich (grading block) and Notenart (grade type), when the answer names them.
        "grading_block": block,
        "grade_type": grade_type,
    }


def build_grades_payload(
    info: Dict[str, Any],
    *,
    student_id: Any,
    subjects: Any,
    period_type: str,
    span: Tuple[date, date],
    final_types: Iterable[str],
    tendency: Optional[Decimal],
) -> Dict[str, Any]:
    """Turn one grading-information answer into the list the sensors read.

    ``grades`` holds individual grades and grades from grading events (tests,
    exams) dated within ``span``, the selected period; these are what the web client averages.
    ``final_grades`` holds the final grades of the relevant period types and is
    not part of any average. Malformed entries are skipped one by one.
    """
    subject_by_id = _by_id(subjects)
    subject_by_key = {
        s["officialKey"]: s for s in subject_by_id.values() if _key(s.get("officialKey")) is not None
    }
    courses = _by_id(info.get("courses"))
    special_subjects = _by_id([
        c.get("specialSubject") for c in courses.values()
    ])

    def course_subject(course_id: Any) -> Dict[str, str]:
        course = courses.get(_key(course_id)) or {}
        subject = _subject_info(subject_by_id.get(_key(course.get("subjectId"))))
        if not subject:
            subject = _subject_info(course.get("subject"))
        if not subject and isinstance(course.get("specialSubject"), dict):
            name = course["specialSubject"].get("name")
            if isinstance(name, str) and name.strip():
                subject = {"name": name, "abbreviation": name[:4]}
        return subject

    # Grading blocks ("Notenbereiche") and grade types ("Notenarten") of each course, as the
    # web client combines them. Only names and the block's own weighting are taken over.
    blocks: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
    for preset in info.get("blockPresets") if isinstance(info.get("blockPresets"), list) else []:
        if not isinstance(preset, dict) or not isinstance(preset.get("gradingBlock"), dict):
            continue
        named = _named(preset["gradingBlock"], weighting=preset.get("weighting"))
        course_key = _key(preset.get("courseId"))
        if named is not None and course_key is not None:
            blocks[(course_key, _key(named["id"]))] = named
    grade_types: Dict[Tuple[Any, Any, Any], Dict[str, Any]] = {}
    for preset in info.get("typePresets") if isinstance(info.get("typePresets"), list) else []:
        if not isinstance(preset, dict) or not isinstance(preset.get("gradeType"), dict):
            continue
        named = _named(preset["gradeType"])
        course_key = _key(preset.get("courseId"))
        if named is not None and course_key is not None:
            grade_types[(course_key, _key(preset.get("gradingBlockId")), _key(named["id"]))] = named

    def block_of(course_id: Any, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return blocks.get((_key(course_id), _key(row.get("gradingBlockId"))))

    def type_of(course_id: Any, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return grade_types.get(
            (_key(course_id), _key(row.get("gradingBlockId")), _key(row.get("gradeTypeId")))
        )

    def mine(entry: Dict[str, Any]) -> bool:
        return entry.get("studentId") in (None, student_id)

    grades: List[Dict[str, Any]] = []

    def individual(grade: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(grade, dict) or not mine(grade):
            return None
        parsed = parse_grade(grade.get("value"), tendency)
        day = parse_date(grade.get("date"))
        if parsed is None or not _in_span(day, span):
            return None
        return _item(
            "individual", grade, parsed, course_subject(grade.get("courseId")), day,
            grade.get("weighting"), grade.get("courseId"), grade.get("topic"),
            block_of(grade.get("courseId"), grade), type_of(grade.get("courseId"), grade),
        )

    def from_event(event: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(event, dict):
            return None
        event_day = parse_date(event.get("date"))
        if not _in_span(event_day, span):
            return None
        for grade in event.get("grades") if isinstance(event.get("grades"), list) else []:
            if not isinstance(grade, dict) or not mine(grade):
                continue
            parsed = parse_grade(grade.get("value"), tendency)
            if parsed is None:
                continue
            # One grade per student and event, as the web client reads it.
            return _item(
                "grading_event", grade, parsed, course_subject(event.get("courseId")),
                parse_date(grade.get("date")) or event_day,
                grade.get("weighting") or event.get("weighting"),
                event.get("courseId"), event.get("topic"),
                block_of(event.get("courseId"), event), type_of(event.get("courseId"), event),
            )
        return None

    # A malformed row is skipped on its own; it never costs the valid grades around it.
    for rows, build in ((info.get("indiviualGrades"), individual), (info.get("gradingEvents"), from_event)):
        for row in rows or []:
            try:
                entry = build(row)
            except Exception:  # noqa: BLE001 - untrusted server rows
                continue
            if entry is not None:
                grades.append(entry)

    grades.sort(key=lambda g: (g["date"] or "", g["id"] if isinstance(g["id"], int) else 0))

    wanted_types = set(final_types)
    finals: List[Dict[str, Any]] = []

    def final_entry(final: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(final, dict) or not mine(final):
            return None
        period = final.get("gradingPeriodType")
        if not isinstance(period, str) or period not in wanted_types:
            return None
        parsed = parse_grade(final.get("value"), tendency)
        if parsed is None:
            return None
        if final.get("specialSubjectId") is not None:
            subject = _subject_info(special_subjects.get(_key(final["specialSubjectId"])))
        elif final.get("subjectId") is not None:
            subject = _subject_info(subject_by_id.get(_key(final["subjectId"])))
        else:
            subject = _subject_info(subject_by_key.get(_key(final.get("officialSubjectKey"))))
        entry = _item("final", final, parsed, subject, None, None, final.get("courseId"), None)
        entry["grading_period_type"] = period
        entry["is_authorized"] = final.get("isAuthorized") if isinstance(final.get("isAuthorized"), bool) else None
        return entry

    for final in info.get("finalGrades") or []:
        try:
            entry = final_entry(final)
        except Exception:  # noqa: BLE001 - untrusted server rows
            continue
        if entry is not None:
            finals.append(entry)

    return {
        "grades": grades,
        "final_grades": finals,
        "grading_period_type": period_type,
    }
