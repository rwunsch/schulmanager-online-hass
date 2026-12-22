"""Parent-teacher meetings, parent talks, conferences and new learning units: parsing.

Pure functions, no Home Assistant state. Only the requests and the top-level
answer type (a list) are verified against the live server, with one account whose
lists were all empty. The fields of the items are partly known from the web client
(see documentation/Meetings.md) and partly guessed, so every field is optional:
an item without a usable date is skipped, an answer of the wrong type is ``None``
(unknown), and nothing here raises on odd data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

KIND_MEETING = "meeting"          # meetings/get-booked-meetings
KIND_PARENT_TALK = "parent_talk"  # parenttalks rounds -> appointments
KIND_CONFERENCE = "conference"    # conferences/get-upcoming-conferences

# Length of an appointment whose end is unknown.
DEFAULT_MINUTES = 15
DEFAULT_CONFERENCE_MINUTES = 60

START_KEYS = ("start", "startTime", "begin", "from", "time")
END_KEYS = ("end", "endTime", "until", "to")
DATE_KEYS = ("date", "day")
# Nested objects that may carry the time of a booked slot (names guessed).
SLOT_KEYS = ("slot", "timeSlot", "meetingHour", "hour")
TITLE_KEYS = ("label", "name", "title", "subject", "summary")
LOCATION_KEYS = ("room", "location", "place")


@dataclass(frozen=True)
class Appointment:
    """One meeting, parent talk or conference.

    ``student_id`` is None for an item that names no student. Only a conference
    without a student is shown for every student of the school; a meeting or a
    parent talk without one belongs to nobody known and is not shown. All-day items
    use dates with an exclusive end.
    """

    uid: str
    kind: str
    summary: str
    start: date | datetime
    end: date | datetime
    all_day: bool
    student_id: Any = None
    teacher: str | None = None
    location: str | None = None

    def bounds(self, zone: tzinfo) -> tuple[datetime, datetime]:
        if self.all_day:
            return (datetime.combine(self.start, time(0), zone),
                    datetime.combine(self.end, time(0), zone))
        return self.start, self.end

    def overlaps(self, start: datetime, end: datetime, zone: tzinfo) -> bool:
        first, last = self.bounds(zone)
        return first < end and last > start

    def for_student(self, student_id: Any) -> bool:
        if self.student_id is None:
            return self.kind == KIND_CONFERENCE
        return str(self.student_id) == str(student_id)


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        for key in ("name", "label", "abbreviation"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key].strip()
    return None


def _first_text(item: dict, keys: tuple) -> str | None:
    for key in keys:
        text = _text(item.get(key))
        if text:
            return text
    return None


def teacher_name(value: Any) -> str | None:
    """``{firstname, lastname}`` (web client), a ``name``, or a plain string."""
    if isinstance(value, dict):
        parts = [value.get(k).strip() for k in ("firstname", "lastname")
                 if isinstance(value.get(k), str) and value.get(k).strip()]
        if parts:
            return " ".join(parts)
    return _text(value)


def _student_ref(item: dict) -> Any:
    value = item.get("studentId")
    if value is None and isinstance(item.get("student"), dict):
        value = item["student"].get("id")
    if isinstance(value, bool) or not isinstance(value, (int, str)) or value == "":
        return None
    return value


def _parse_moment(value: Any, zone: tzinfo = UTC) -> datetime | date | time | None:
    """A full timestamp (aware), a date, or a time of day; anything else is None.

    Timestamps without an offset are local time in ``zone`` (Home Assistant's time
    zone), as the schedule and exam times are read. Unverified for these modules:
    the live answers seen so far carried a ``Z``.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if len(value) <= 8 and ":" in value:
        try:
            return time.fromisoformat(value)
        except ValueError:
            return None
    if len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)


def _day(value: Any, zone: tzinfo) -> date | None:
    """The calendar day of a date field: a date, or a timestamp (00:00 UTC is that UTC date)."""
    moment = _parse_moment(value, zone)
    if isinstance(moment, datetime):
        utc = moment.astimezone(UTC)
        return utc.date() if utc.time() == time(0) else moment.astimezone(zone).date()
    return moment if isinstance(moment, date) else None


def _point(value: Any, day: date | None, zone: tzinfo) -> datetime | None:
    moment = _parse_moment(value, zone)
    if isinstance(moment, datetime):
        return moment
    if isinstance(moment, time) and day is not None:
        return datetime.combine(day, moment.replace(tzinfo=None), zone)
    return None


def item_times(
    item: dict, zone: tzinfo, minutes: int = DEFAULT_MINUTES
) -> tuple[date | datetime, date | datetime, bool] | None:
    """Start, end and all-day flag of an item, or None without a usable date.

    Tries ``start``/``end`` (timestamps), then a ``date`` with time-of-day fields,
    then the same inside a nested slot object. A date without any time is an
    all-day item. A missing or impossible end becomes start plus ``minutes``.
    """
    sources = [item] + [item[k] for k in SLOT_KEYS if isinstance(item.get(k), dict)]
    day = next((d for src in sources for k in DATE_KEYS if (d := _day(src.get(k), zone))), None)
    start = end = None
    for src in sources:
        start = next((p for k in START_KEYS if (p := _point(src.get(k), day, zone))), None)
        if start is not None:
            end = next((p for k in END_KEYS if (p := _point(src.get(k), day, zone))), None)
            break
    if start is None:
        # A date-only "start" is a day, too.
        day = day or next(
            (d for src in sources for k in START_KEYS
             if isinstance(d := _parse_moment(src.get(k), zone), date) and not isinstance(d, datetime)),
            None,
        )
        if day is None:
            return None
        return day, day + timedelta(days=1), True
    if end is None or end <= start:
        end = start + timedelta(minutes=max(1, minutes))
    return start, end, False


def _cancelled(item: dict) -> bool:
    return item.get("cancelled") is True or item.get("canceled") is True


def _uid(kind: str, item: dict, start: Any, index: int) -> str:
    ident = item.get("id")
    if isinstance(ident, (int, str)) and not isinstance(ident, bool) and ident != "":
        return f"schulmanager_{kind}_{ident}"
    return f"schulmanager_{kind}_{start.isoformat()}_{index}"


def parse_meetings(data: Any, zone: tzinfo) -> list[Appointment] | None:
    """Booked meetings (``meetings/get-booked-meetings``); cancelled ones are left out."""
    if not isinstance(data, list):
        return None
    out = []
    for index, item in enumerate(data):
        if not isinstance(item, dict) or _cancelled(item):
            continue
        times = item_times(item, zone)
        if times is None:
            continue
        teacher = teacher_name(item.get("teacher"))
        out.append(Appointment(
            uid=_uid(KIND_MEETING, item, times[0], index), kind=KIND_MEETING,
            summary=_first_text(item, TITLE_KEYS) or teacher or "Parent-teacher meeting",
            start=times[0], end=times[1], all_day=times[2],
            student_id=_student_ref(item), teacher=teacher,
            location=_first_text(item, LOCATION_KEYS),
        ))
    return out


def parse_conferences(data: Any, zone: tzinfo) -> list[Appointment] | None:
    """Upcoming conferences; one without a student is shown for every student."""
    if not isinstance(data, list):
        return None
    out = []
    for index, item in enumerate(data):
        if not isinstance(item, dict) or _cancelled(item):
            continue
        times = item_times(item, zone, DEFAULT_CONFERENCE_MINUTES)
        if times is None:
            continue
        out.append(Appointment(
            uid=_uid(KIND_CONFERENCE, item, times[0], index), kind=KIND_CONFERENCE,
            summary=_first_text(item, TITLE_KEYS) or "Conference",
            start=times[0], end=times[1], all_day=times[2],
            student_id=_student_ref(item), teacher=teacher_name(item.get("teacher")),
            location=_first_text(item, LOCATION_KEYS),
        ))
    return out


def _instant(value: Any, zone: tzinfo) -> datetime | None:
    moment = _parse_moment(value, zone)
    return moment if isinstance(moment, datetime) else None


def parse_rounds(
    data: Any, zone: tzinfo, now: datetime
) -> tuple[list[Appointment], dict[str, Any] | None] | None:
    """Appointments of parent-talk rounds and the round whose booking is open.

    Like the web client, a round whose ``inscriptionStart`` lies in the future is
    not shown yet. Cancelled appointments are left out. Booking is open for a round
    with ``inscriptionStart <= now <= inscriptionEnd`` (both must be readable).
    """
    if not isinstance(data, list):
        return None
    appointments: list[Appointment] = []
    booking: dict[str, Any] | None = None
    for round_index, rnd in enumerate(data):
        if not isinstance(rnd, dict):
            continue
        opens, closes = _instant(rnd.get("inscriptionStart"), zone), _instant(rnd.get("inscriptionEnd"), zone)
        if opens is not None and opens > now:
            continue
        label = _text(rnd.get("label"))
        if opens is not None and closes is not None and opens <= now <= closes:
            if booking is None or closes < booking["_closes"]:
                booking = {"label": label, "until": closes.isoformat(), "_closes": closes}
        length = rnd.get("appointmentLength")
        usable = isinstance(length, int) and not isinstance(length, bool) and 0 < length <= 600
        minutes = length if usable else DEFAULT_MINUTES
        items = rnd.get("appointments")
        for index, item in enumerate(items if isinstance(items, list) else []):
            if not isinstance(item, dict) or _cancelled(item):
                continue
            times = item_times(item, zone, minutes)
            if times is None:
                continue
            ident = item.get("id")
            uid = (f"schulmanager_{KIND_PARENT_TALK}_{ident}" if isinstance(ident, (int, str))
                   and not isinstance(ident, bool) and ident != ""
                   else f"schulmanager_{KIND_PARENT_TALK}_{round_index}_{index}_{times[0].isoformat()}")
            appointments.append(Appointment(
                uid=uid, kind=KIND_PARENT_TALK, summary=label or "Parent-teacher day",
                start=times[0], end=times[1], all_day=times[2],
                student_id=_student_ref(item), teacher=teacher_name(item.get("teacher")),
                location=_first_text(item, LOCATION_KEYS),
            ))
    if booking is not None:
        booking.pop("_closes")
    return appointments, booking


# --- Learning ---------------------------------------------------------------

UNIT_LIST_KEYS = ("units", "learningUnits", "newLearningUnits", "newUnits")
COUNT_KEYS = ("count", "newUnitsCount", "numberOfNewUnits", "newLearningUnitsCount")


def _ident(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)) or value == "":
        return None
    return str(value)


def parse_courses(data: Any) -> dict[str, str] | None:
    """Course ID -> name from ``learning/get-learning-courses``; None for an odd answer."""
    if not isinstance(data, list):
        return None
    courses = {}
    for item in data:
        if isinstance(item, dict) and (ident := _ident(item.get("id"))) is not None:
            courses[ident] = _first_text(item, ("name", "label", "title")) or f"Course {ident}"
    return courses


def _course_of(item: dict) -> tuple[str | None, str | None]:
    course = item.get("course") if isinstance(item.get("course"), dict) else {}
    ident = _ident(item.get("courseId")) or _ident(course.get("id"))
    return ident, _first_text(course, ("name", "label", "title"))


def parse_new_units(data: Any, courses: dict[str, str] | None) -> list[dict[str, Any]] | None:
    """Number of new units per course, as ``[{"course": name, "count": n}]``.

    Accepted shapes (the real one is unknown): a map course ID -> list of units or
    a number; a list of course entries carrying a unit list or a count; or a flat
    list of units that name their course. Anything else is None.
    """
    courses = courses or {}
    counts: dict[str, int] = {}
    names: dict[str, str] = {}

    def add(ident: str | None, name: str | None, number: int) -> None:
        key = ident or name or "?"
        counts[key] = counts.get(key, 0) + number
        names.setdefault(key, courses.get(ident or "", None) or name or f"Course {key}")

    def amount(entry: Any) -> int | None:
        if isinstance(entry, list):
            return len(entry)
        if isinstance(entry, int) and not isinstance(entry, bool) and entry >= 0:
            return entry
        if isinstance(entry, dict):
            for key in UNIT_LIST_KEYS + COUNT_KEYS:
                if (found := amount(entry.get(key))) is not None:
                    return found
        return None

    if isinstance(data, dict):
        for key, entry in data.items():
            number = amount(entry)
            if number is None:
                return None
            add(_ident(key), None, number)
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                return None
            ident, name = _course_of(item)
            number = next(
                (n for key in UNIT_LIST_KEYS + COUNT_KEYS if (n := amount(item.get(key))) is not None),
                None,
            )
            if number is None:
                # A unit itself: it counts once for its course.
                if ident is None and name is None:
                    return None
                number = 1
            elif ident is None and name is None:
                ident = _ident(item.get("id"))
                name = _first_text(item, ("name", "label", "title"))
            add(ident, name, number)
    else:
        return None
    return [
        {"course": names[key], "count": counts[key]}
        for key in sorted(counts, key=lambda k: names[k].lower())
        if counts[key] > 0
    ]


def result_payload(results: Any, index: int) -> tuple[int | None, Any]:
    """Status and data of one result; a model query's inner envelope is unwrapped."""
    if not isinstance(results, list) or len(results) <= index or not isinstance(results[index], dict):
        return None, None
    item = results[index]
    status = item.get("status")
    status = status if type(status) is int else None
    data = item.get("data")
    if status == 200 and isinstance(data, dict) and type(data.get("status")) is int and "data" in data:
        status, data = data["status"], data["data"]
    return status, data
