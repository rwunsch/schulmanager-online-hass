"""Module availability and release rules of Schulmanager, as pure functions.

Why this exists: a failing request (``403``, ``404``, ``500``) does not say
whether a school has not booked a module, has not released it for parents, or
whether something broke. The web client decides this from two answers it loads
anyway:

* ``main/get-active-modules``: the modules of the school (a list of objects with
  a ``name``; the menu only shows these). Static web-client analysis, plus one
  authenticated observation (see ``documentation/Grades_API_Documentation.md``).
* ``get-settings``: a map ``{module: {setting: value}}`` with global values under
  the key ``""``. The web client looks a setting up in its module first and then
  in the global map. Static web-client analysis.

Nothing here makes a network call or guesses a value. A setting that is missing
or not a real boolean stays *unknown*, and unknown never blocks a request.
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, Optional

# Availability of one optional module for one student, as exposed in ``source_status``.
AVAILABLE = "available"          # module active, data delivered
EMPTY = "empty"                  # module active, successful answer without entries
NOT_ACTIVE = "not_active"        # the school's active modules do not list it
NOT_RELEASED = "not_released"    # active, but the school's setting hides it from parents/students
ACCESS_DENIED = "access_denied"  # the request was refused (401/403) although nothing above says why
API_ERROR = "api_error"          # technical failure (timeout, 5xx, invalid answer)
UNKNOWN = "unknown"              # nothing established (no answer yet, or source not asked)

AVAILABILITY_STATES = (
    AVAILABLE, EMPTY, NOT_ACTIVE, NOT_RELEASED, ACCESS_DENIED, API_ERROR, UNKNOWN,
)
# States in which the module is known not to deliver anything: no request is sent.
SKIPPED_STATES = frozenset({NOT_ACTIVE, NOT_RELEASED})

# Grade release stages, the four options of "Sichtbarkeit von Noten für Eltern und Schüler".
STAGE_NONE = "none"                  # Keine Noten
STAGE_GRADES = "grades"              # Einzelnoten
STAGE_FINAL = "final_grades"         # Endnoten
STAGE_ALL = "all"                    # Einzelnoten und Endnoten (incl. averages)
STAGE_UNKNOWN = "unknown"

# Name of the module in the school's active-module list, per integration source.
MODULE_NAMES = {"homework": "classbook", "grades": "grades"}


def parse_active_modules(data: Any) -> Optional[FrozenSet[str]]:
    """Names of the school's active modules, or None when the answer is unusable.

    An empty list is a usable answer (no module active). Entries are objects with
    a ``name``; plain strings are accepted as well. Anything else means unknown.
    """
    if not isinstance(data, list):
        return None
    names = set()
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.add(item["name"])
        elif isinstance(item, str):
            names.add(item)
        else:
            return None
    return frozenset(names)


def setting_value(settings: Any, module: str, key: str) -> Any:
    """Look a setting up like the web client: own module first, then the global map.

    Returns None when the map is unusable or holds no such setting.
    """
    if not isinstance(settings, dict):
        return None
    for scope in (module, ""):
        values = settings.get(scope)
        if isinstance(values, dict) and key in values:
            return values[key]
    return None


def _flag(value: Any) -> Optional[bool]:
    """A real boolean, else None; strings, numbers and nulls are never interpreted."""
    return value if isinstance(value, bool) else None


def grade_release(settings: Any) -> Dict[str, Any]:
    """Release stage of grades for parents and students and the delay for single grades.

    Mapping as the web client's settings page saves it: ``gradesAreVisibleForParents``
    is the "Einzelnoten" part, ``finalGradesAreVisibleForParents`` the "Endnoten" part;
    both false is "Keine Noten". ``parentVisibilityDelay`` is the number of days after
    which a single grade becomes visible. The server applies the delay; the integration
    only reports it and never reconstructs a withheld grade.
    """
    single = _flag(setting_value(settings, "grades", "gradesAreVisibleForParents"))
    final = _flag(setting_value(settings, "grades", "finalGradesAreVisibleForParents"))
    if single is None or final is None:
        # One half unknown: nothing is concluded, not even "no grades".
        stage = STAGE_UNKNOWN
    elif single and final:
        stage = STAGE_ALL
    elif single:
        stage = STAGE_GRADES
    elif final:
        stage = STAGE_FINAL
    else:
        stage = STAGE_NONE
    delay = setting_value(settings, "grades", "parentVisibilityDelay")
    if isinstance(delay, bool) or not isinstance(delay, int) or delay < 0:
        delay = None
    return {
        "stage": stage,
        "single_grades_released": single,
        "final_grades_released": final,
        "delay_days": delay,
    }


def averages_released(stage: str) -> Optional[bool]:
    """Whether the school shows averages to parents (web client: final grades released).

    None when the stage is unknown: then nothing is withheld, as before.
    """
    if stage == STAGE_UNKNOWN:
        return None
    return stage == STAGE_ALL


def homework_released(settings: Any) -> Optional[bool]:
    """``homeworkIsVisibleForStudents`` of the classbook, or None when unknown.

    Reported only. It is not proven that this flag decides what parents see (an
    account with the flag false and ``showHomework`` true still receives homework),
    so it never blocks the homework request; see ``gate``.
    """
    return _flag(setting_value(settings, "classbook", "homeworkIsVisibleForStudents"))


def gate(source: str, active: Optional[FrozenSet[str]], settings: Any) -> Optional[str]:
    """The reason a request is pointless, or None when it should be sent.

    Only two firm facts block a request: the module is missing from a usable list of
    active modules, or the school releases no grades at all ("Keine Noten"). Homework
    is never gated on a setting: ``homeworkIsVisibleForStudents`` is not proven to
    hide homework from parents, so only a refused request says it is not available.
    A request error never leads here; it is classified after the request, from the
    error itself.
    """
    module = MODULE_NAMES.get(source)
    if module is None:
        return None
    if active is not None and module not in active:
        return NOT_ACTIVE
    if source == "grades" and grade_release(settings)["stage"] == STAGE_NONE:
        return NOT_RELEASED
    return None


def classify(
    gated: Optional[str], *, error_reason: Optional[str] = None, entries: Optional[int] = None,
    attempted: bool = True,
) -> str:
    """Availability after one refresh of a source.

    ``gated`` is the result of :func:`gate`. ``error_reason`` is the failure category
    (see ``failure_reason``) of the request, ``entries`` the number of items of a
    successful answer.
    """
    if gated is not None:
        return gated
    if not attempted:
        return UNKNOWN
    if error_reason is not None:
        return ACCESS_DENIED if error_reason == "access_denied" else API_ERROR
    if entries is None:
        return UNKNOWN
    return AVAILABLE if entries > 0 else EMPTY
