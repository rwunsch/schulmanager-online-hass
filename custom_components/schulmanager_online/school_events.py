"""Events of the school calendar ("calendar" module): parsing and recurrence.

Pure functions, no Home Assistant state. The answer shape is not verified
against the live server; it follows the documented web-client behaviour (see
documentation/School_Calendar.md). Anything unexpected is skipped, never raised.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, Iterator

# The web client adds this category itself for holidays and public holidays.
HOLIDAY_CATEGORY_ID = -1
# Occurrences of one recurring event within the window; protects against odd patterns.
MAX_OCCURRENCES = 1000
FREQUENCIES = ("Daily", "Weekly", "Monthly", "Yearly")


@dataclass(frozen=True)
class SchoolEvent:
    """One occurrence of a school calendar event.

    All-day events use dates and an exclusive end (as Home Assistant expects);
    timed events use aware datetimes.
    """

    uid: str
    summary: str
    start: date | datetime
    end: date | datetime
    all_day: bool
    category_id: int | None = None
    category: str | None = None
    description: str | None = None
    location: str | None = None

    @property
    def is_holiday(self) -> bool:
        return self.category_id == HOLIDAY_CATEGORY_ID

    def first_day(self, zone: tzinfo) -> date:
        return self.start if self.all_day else self.start.astimezone(zone).date()

    def last_day(self, zone: tzinfo) -> date:
        """Last day the event touches (inclusive)."""
        if self.all_day:
            return self.end - timedelta(days=1)
        end = self.end.astimezone(zone)
        # An event ending exactly at midnight does not touch that day.
        if end.time() == time(0) and end.date() > self.first_day(zone):
            return end.date() - timedelta(days=1)
        return end.date()

    def covers(self, day: date, zone: tzinfo) -> bool:
        return self.first_day(zone) <= day <= self.last_day(zone)

    def overlaps(self, start: datetime, end: datetime, zone: tzinfo) -> bool:
        """True when the event overlaps [start, end) (aware datetimes)."""
        if self.all_day:
            first = datetime.combine(self.start, time(0), zone)
            last = datetime.combine(self.end, time(0), zone)
        else:
            first, last = self.start, self.end
        return first < end and last > start


def _moment(value: Any) -> datetime | None:
    """An ISO timestamp; naive values are taken as UTC like the API's 'Z' values."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.combine(date.fromisoformat(value[:10]), time(0))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _all_day_date(moment: datetime, zone: tzinfo) -> date:
    """The day of an all-day boundary.

    Exactly 00:00 UTC is taken as that UTC date (the documented shape). Any other
    time, e.g. local midnight sent as 23:00Z, is converted to Home Assistant's time
    zone and its local date is the day. The live shape is not verified.
    """
    utc = moment.astimezone(UTC)
    if utc.time() == time(0):
        return utc.date()
    return moment.astimezone(zone).date()


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):  # e.g. an organizer object
        for key in ("name", "label"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key].strip()
    return None


def parse_categories(raw: Any) -> dict[int, str]:
    """Category names by ID. Holidays always have one, also when the list fails."""
    categories: dict[int, str] = {HOLIDAY_CATEGORY_ID: "Ferien/Feiertage"}
    if isinstance(raw, dict):
        raw = raw.get("categories") or raw.get("data")
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict) and type(entry.get("id")) is int:
                name = _text(entry.get("name"))
                if name:
                    categories[entry["id"]] = name
    return categories


def _add_months(day: date, months: int, wanted_day: int | None = None) -> date | None:
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    target = wanted_day or day.day
    if target > monthrange(year, month)[1]:
        return None  # e.g. the 31st in a short month: no occurrence that month
    return date(year, month, target)


def _nth_weekday(year: int, month: int, js_weekday: int, nth: int) -> date | None:
    """The nth weekday of a month; Sunday is 0 as in JavaScript. nth < 0 counts back."""
    weekday = (js_weekday - 1) % 7  # Python: Monday is 0
    if nth > 0:
        first = date(year, month, 1)
        day = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))
    else:
        last = date(year, month, monthrange(year, month)[1])
        day = last - timedelta(days=(last.weekday() - weekday) % 7 + 7 * (-nth - 1))
    return day if day.month == month else None


def occurrences(
    pattern: dict[str, Any],
    first: date,
    until: date,
    not_before: date | None = None,
    zone: tzinfo = UTC,
) -> Iterator[date]:
    """Start dates of a recurring event from its first day up to ``until``.

    Supported: Daily, Weekly, Monthly (by day of month, or by "nth weekday"
    with ``weekday`` 0 = Sunday and ``weekdayInMonth``) and Yearly, each with
    ``interval``. An unknown frequency yields nothing.

    Only dates from ``not_before`` on are yielded and counted against
    ``MAX_OCCURRENCES``; daily and weekly series jump there directly, so a long
    series that started years ago still shows its occurrences in the window.
    """
    frequency = pattern.get("frequency")
    if frequency not in FREQUENCIES:
        return
    try:
        interval = max(1, int(pattern.get("interval") or 1))
    except (TypeError, ValueError):
        interval = 1
    end = _moment(pattern.get("end"))
    if end is not None:
        until = min(until, _all_day_date(end, zone))
    weekday, nth = pattern.get("weekday"), pattern.get("weekdayInMonth")
    by_weekday = (
        frequency == "Monthly" and pattern.get("monthday") is None
        and type(weekday) is int and 0 <= weekday <= 6
        and type(nth) is int and nth != 0 and -5 <= nth <= 5
    )
    monthday = pattern.get("monthday")
    if type(monthday) is not int or not 1 <= monthday <= 31:
        monthday = first.day
    count = 0
    first_step = 0
    period = {"Daily": interval, "Weekly": 7 * interval}.get(frequency)
    if period is not None and not_before is not None and not_before > first:
        first_step = -(-(not_before - first).days // period)  # ceiling division
    for step in range(first_step, first_step + MAX_OCCURRENCES * 31):
        if frequency == "Daily":
            day: date | None = first + timedelta(days=step * interval)
        elif frequency == "Weekly":
            day = first + timedelta(weeks=step * interval)
        elif frequency == "Yearly":
            day = _add_months(first, 12 * step * interval)
        elif by_weekday:
            month = _add_months(first.replace(day=1), step * interval)
            day = _nth_weekday(month.year, month.month, weekday, nth) if month else None
            if day is not None and day < first:
                continue
        else:
            day = _add_months(first.replace(day=1), step * interval, monthday)
            if day is not None and day < first:
                continue
        if day is None:
            continue
        if day > until or count >= MAX_OCCURRENCES:
            return
        if not_before is not None and day < not_before:
            continue
        count += 1
        yield day


def _build(
    raw: dict[str, Any],
    categories: dict[int, str],
    start: datetime,
    end: datetime,
    uid: str,
    zone: tzinfo,
) -> SchoolEvent:
    all_day = bool(raw.get("allDay"))
    if all_day:
        first = _all_day_date(start, zone)
        # The API's all-day end is inclusive; Home Assistant's is exclusive.
        last = max(_all_day_date(end, zone), first) + timedelta(days=1)
        event_start: date | datetime = first
        event_end: date | datetime = last
    else:
        event_start, event_end = start.astimezone(zone), max(end, start).astimezone(zone)
        if event_end == event_start:
            event_end = event_start + timedelta(minutes=1)
    category_id = raw.get("categoryId")
    category_id = category_id if type(category_id) is int else None
    return SchoolEvent(
        uid=uid,
        summary=_text(raw.get("summary")) or _text(raw.get("title")) or "Termin",
        start=event_start,
        end=event_end,
        all_day=all_day,
        category_id=category_id,
        category=categories.get(category_id) if category_id is not None else None,
        description=_text(raw.get("description")),
        location=_text(raw.get("location")),
    )


def parse_events(
    raw: Any,
    categories: dict[int, str],
    window_start: date,
    window_end: date,
    zone: tzinfo,
) -> list[SchoolEvent] | None:
    """Flatten ``get-events-for-user`` into events within the window.

    Returns None when the answer does not have the documented shape
    (``{"nonRecurringEvents": [...], "recurringEvents": [...]}``); single odd
    entries are skipped.
    """
    if not isinstance(raw, dict) or not any(
        isinstance(raw.get(key), list) for key in ("nonRecurringEvents", "recurringEvents")
    ):
        return None
    events: list[SchoolEvent] = []
    for index, entry in enumerate(raw.get("nonRecurringEvents") or []):
        if not isinstance(entry, dict):
            continue
        start = _moment(entry.get("start"))
        end = _moment(entry.get("end")) or start
        if start is None or end is None:
            continue
        uid = f"{entry.get('id', f'n{index}')}"
        events.append(_build(entry, categories, start, end, uid, zone))

    for index, entry in enumerate(raw.get("recurringEvents") or []):
        pattern = entry.get("recurrencePattern") if isinstance(entry, dict) else None
        if not isinstance(pattern, dict):
            continue
        start = _moment(entry.get("start"))
        end = _moment(entry.get("end")) or start
        if start is None or end is None:
            continue
        all_day = bool(entry.get("allDay"))
        first_start = _moment(pattern.get("start")) or start
        if all_day:
            span = _all_day_date(end, zone) - _all_day_date(start, zone)
            first = _all_day_date(first_start, zone)
        else:
            # Timed series keep their local wall-clock time across DST changes.
            local_start, local_end = start.astimezone(zone), end.astimezone(zone)
            span = local_end - local_start
            first = first_start.astimezone(zone).date()
        # An occurrence that starts before the window can still reach into it.
        reach = max(span.days, 0) + 1
        for day in occurrences(pattern, first, window_end, window_start - timedelta(days=reach), zone):
            if all_day:
                moved_start = datetime.combine(day, time(0), UTC)
                moved_end = moved_start + span
            else:
                moved_start = datetime.combine(day, local_start.timetz().replace(tzinfo=None), zone)
                moved_end = moved_start + span
            event = _build(
                entry, categories, moved_start, moved_end,
                f"{entry.get('id', f'r{index}')}-{day.isoformat()}", zone,
            )
            if event.last_day(zone) >= window_start:
                events.append(event)

    events = [
        event for event in events
        if event.last_day(zone) >= window_start and event.first_day(zone) <= window_end
    ]
    events.sort(key=lambda event: (event.first_day(zone), not event.all_day, event.summary))
    return events
