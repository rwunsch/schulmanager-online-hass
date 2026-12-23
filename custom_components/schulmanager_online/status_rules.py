"""Rules of the "School status" and "Last fetch" sensors, as pure functions.

No Home Assistant import and no relative import: the offline tests load this file on
its own. Callers pass in what the integration already knows; nothing here sends a
request or reads a clock.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Tuple

# --- School status (traffic light) ---------------------------------------------------

RED, YELLOW, GREEN = "red", "yellow", "green"
SCHOOL_STATUS_OPTIONS = [RED, YELLOW, GREEN]

# Reason keys, in the order they are listed.
REASON_EXAM_TODAY = "exam_today"
REASON_EXAM_TOMORROW = "exam_tomorrow"
REASON_CHANGES_TODAY = "changes_today"
REASON_HOMEWORK_TOMORROW = "homework_tomorrow"
REASON_EXAM_SOON = "exam_soon"
RED_REASONS = (REASON_EXAM_TODAY, REASON_EXAM_TOMORROW, REASON_CHANGES_TODAY)
YELLOW_REASONS = (REASON_HOMEWORK_TOMORROW, REASON_EXAM_SOON)
# An exam this many days ahead (or fewer, but after tomorrow) is "soon".
EXAM_SOON_DAYS = 3


def school_status(
    today: date,
    *,
    changes_today: Optional[int],
    homework_dates: Optional[Iterable[date]],
    exam_dates: Optional[Iterable[date]],
) -> Tuple[str, List[str]]:
    """The traffic light of one student and every reason that applies.

    * red: an exam today or tomorrow, or a changed or cancelled lesson today.
    * yellow: homework dated tomorrow, or an exam in 2 to ``EXAM_SOON_DAYS`` days.
    * green: none of these.

    ``None`` for an input means the source is switched off or has no data; it adds no
    reason. Overdue homework is not part of the rule: Schulmanager has no due date, so
    the integration never knows it (see ``aioschulmanager.parsing.homework``).
    """
    reasons: List[str] = []
    exam_days = {(day - today).days for day in exam_dates or ()}
    if 0 in exam_days:
        reasons.append(REASON_EXAM_TODAY)
    if 1 in exam_days:
        reasons.append(REASON_EXAM_TOMORROW)
    if changes_today:
        reasons.append(REASON_CHANGES_TODAY)
    if any((day - today).days == 1 for day in homework_dates or ()):
        reasons.append(REASON_HOMEWORK_TOMORROW)
    if any(2 <= days <= EXAM_SOON_DAYS for days in exam_days):
        reasons.append(REASON_EXAM_SOON)
    if any(reason in RED_REASONS for reason in reasons):
        return RED, reasons
    if reasons:
        return YELLOW, reasons
    return GREEN, reasons


def parse_day(value: Any) -> Optional[date]:
    """A ``YYYY-MM-DD`` date (a longer ISO time is cut to its date), else None."""
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


# --- Last fetch (per-source status of one config entry) ------------------------------

OK, ERROR, REFUSED, NOT_ACTIVE, SKIPPED = "ok", "error", "refused", "not_active", "skipped"
# Combining several students, schools or parts: the first state found in this order wins,
# so one failing school is never hidden by a working one.
_PRECEDENCE = (ERROR, REFUSED, OK, NOT_ACTIVE, SKIPPED)
FAILING = (ERROR, REFUSED)
REFUSED_API_STATUS = (401, 403)


def coordinator_source_state(entry: Any) -> str:
    """State of one ``_sources`` entry of the coordinator (student or account source).

    ``ok`` with an availability ``not_active``/``not_released`` cannot happen: those are
    recorded as ``unavailable``. A failure is ``refused`` when the server said no.
    """
    if not isinstance(entry, dict):
        return SKIPPED
    status = entry.get("status")
    if status == "ok":
        return OK
    if status == "unavailable":
        return NOT_ACTIVE
    if status in ("stale", "not_loaded"):
        refused = entry.get("last_error") == "access_denied" or (
            entry.get("last_api_status") in REFUSED_API_STATUS
        )
        return REFUSED if refused else ERROR
    return SKIPPED


def meetings_part_state(state: Any) -> str:
    """State of a meetings part (``ok``, ``refused``, ``error``, ``not_active``, ``not_asked``)."""
    return state if state in (OK, REFUSED, ERROR, NOT_ACTIVE) else SKIPPED


def availability_state(availability: Any) -> str:
    """State of an opt-in source from its availability (see ``module_status``)."""
    return {
        "available": OK,
        "empty": OK,
        "not_active": NOT_ACTIVE,
        "not_released": NOT_ACTIVE,
        "access_denied": REFUSED,
        "api_error": ERROR,
    }.get(availability, SKIPPED)


def combine(items: Iterable[Tuple[str, Optional[str]]]) -> Dict[str, Any]:
    """One source from several (state, last success ISO time) pairs.

    The state follows ``_PRECEDENCE``; the last success is the oldest one known, so
    the value never claims that every school or student is newer than it is.
    """
    pairs = list(items)
    states = {state for state, _ in pairs}
    state = next((candidate for candidate in _PRECEDENCE if candidate in states), SKIPPED)
    times = sorted(moment for _, moment in pairs if moment)
    return {"status": state, "last_success": times[0] if times else None}


def failing(sources: Dict[str, Dict[str, Any]]) -> List[str]:
    """Names of the sources whose last attempt failed (error or refused)."""
    return [name for name, value in sources.items() if value.get("status") in FAILING]
