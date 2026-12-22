"""Data update coordinator for Schulmanager Online."""
from __future__ import annotations

import copy
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
    failure_api_status,
    failure_reason,
    is_temporary_connection_error,
    valid_api_status,
)
from .const import DEFAULT_LOOKAHEAD_WEEKS, DOMAIN, UPDATE_INTERVAL
from . import module_status
from .response_utils import homework_subject, homework_text, items_or_empty
from .free_hours_utils import (
    add_free_hours_to_schedule,
    class_hour_for_date,
    find_class_hour,
    find_period_times,
    is_active_lesson,
    is_free_hour,
)
from .student_utils import get_api_for_student, student_key
from .schedule_filter import filter_excluded
from .sensitive import SensitiveModules
from .teacher import TeacherTimetables, account_teachers

# How long a school's active modules and release settings are trusted before they are read again.
MODULE_STATUS_TTL = timedelta(hours=1)
# When nothing of them could be read, try again after this long instead of a full period.
MODULE_STATUS_RETRY = timedelta(minutes=5)
# Modules requested even when the school's module list does not name them: the name
# mapping (homework -> "classbook", grades -> "grades") rests on one observed account.
# Only a refusal of a module missing from the list makes it "not_active"; it is then
# asked again after this.
LIST_UNCONFIRMED_MODULES = frozenset({"homework", "grades"})
UNLISTED_REFUSAL_WINDOW = timedelta(hours=6)
# Optional modules (sick notes, meetings, school calendar, ...) the module list does not
# name: no entities, but one request at most this often. When it delivers entries, the
# entry is reloaded once per module and Home Assistant run so the entities appear.
UNLISTED_PROBE_INTERVAL = timedelta(hours=24)
# hass.data key: {"probes": {(entry, school, module): last probe}, "confirmed": {(entry, school, module)}}
_UNLISTED_MODULES = "schulmanager_online_unlisted_modules"
# A school that failed at setup is probed with a full login; the gap doubles up to the maximum.
PENDING_PROBE_FIRST_GAP = timedelta(minutes=15)
PENDING_PROBE_MAX_GAP = timedelta(hours=6)
# Fields of a student's data that depend on the current time, not only on the server's answer.
TIME_DERIVED_FIELDS = (
    "current_lesson", "next_lesson", "today_lessons", "today_changes",
    "tomorrow_lessons", "next_school_day", "this_week", "next_week",
)

_LOGGER = logging.getLogger(__name__)


def _now_local() -> datetime:
    """Current wall-clock time in Home Assistant's configured time zone.

    Uses ``dt_util.now()`` instead of ``datetime.now()`` so "today"/"current
    lesson" calculations follow HA's configured time zone rather than the
    host system's (which can differ, e.g. a container running in UTC). The
    tzinfo is stripped so it stays comparable with the naive datetimes parsed
    from the school's local date/time strings.
    """
    return dt_util.now().replace(tzinfo=None)


def _login_suspended(api: Any) -> bool:
    """True while the school refuses logins from this network (no request is sent)."""
    return getattr(api, "untrusted_blocked", False) is True


def _is_connection_outage(error: Exception) -> bool:
    """Timeouts and transport failures, also when the client wrapped them."""
    return is_temporary_connection_error(error) or failure_reason(error) in (
        "timeout", "cannot_connect",
    )


class SchulmanagerDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the API."""

    def __init__(
        self, 
        hass: HomeAssistant, 
        api_instances: Dict[int, Any],  # Changed from single api to api_instances dict
        options: Dict[str, Any],
        config_entry: Optional[ConfigEntry] = None,
    ) -> None:
        """Initialize the coordinator."""
        self.api_instances = api_instances  # Dict of {institution_id: SchulmanagerAPI}
        self.options = options
        self.students: List[Dict[str, Any]] = []
        self._students_fixed = False
        self.previous_data: Dict[str, Any] = {}  # For change detection
        # Keyed by (school, student): the same numeric student ID at two schools
        # must never share last-good data.
        self._last_successful_student_data: Dict[Any, Dict[str, Any]] = {}
        self._duplicate_student_id_logged = False
        self._initial_refresh_done = False
        # Schools that failed temporarily at setup, and the probe that can resume one.
        self.pending_school_ids: set = set()
        self.rejected_school_ids: set = set()
        # Schools whose login was rejected: {school ID: "password" or "two_factor"}.
        self.login_problems: Dict[Any, str] = {}
        self.report_login_problems: Optional[Callable[[Dict[Any, str]], None]] = None
        self.resume_school: Optional[Callable[[Any], Awaitable[bool]]] = None
        # Per pending school: (earliest next probe, current gap); see PENDING_PROBE_*.
        self._pending_backoff: Dict[Any, tuple] = {}
        self._last_class_hours: Dict[Any, Any] = {}
        self._last_letters: Dict[Any, List[Dict[str, Any]]] = {}
        self._account_sources: Dict[str, Dict[Any, Dict[str, Any]]] = {}
        self._seen_homework: set = set()
        self._seen_grades: set = set()
        # (student, module) whose seen set was filled from a successful fetch; only those
        # are compared, so a failed first fetch never makes every later item "new".
        self._seeded_sources: set = set()
        # (school, module): when a module missing from the module list was refused.
        self._unlisted_refusals: Dict[tuple, datetime] = {}
        self._logged_modules: Dict[Any, Any] = {}
        # Per school: active modules and release settings, re-read at most once per
        # MODULE_STATUS_TTL. A failed read keeps the last valid parts.
        self._module_info: Dict[Any, Dict[str, Any]] = {}
        # Which modules the platforms found blocked when they created their entities;
        # a later change reloads the entry once so entities match the school again.
        self._blocked_seen: Dict[tuple, bool] = {}
        self._reload_scheduled = False
        # End of the last refresh that published data (aware UTC); the "Last fetch" sensor.
        self.last_success_time: Optional[datetime] = None
        # Opt-in sensitive modules and teacher timetables; they never fail a refresh.
        self.sensitive = SensitiveModules(self)
        self.teachers = TeacherTimetables(self)

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL),
            config_entry=config_entry,
        )

    def _auth_rejected_everywhere(self) -> bool:
        """True when the server rejected the login of every school.

        Only a confirmed login rejection counts. A permission error of one API
        module or one school is a partial failure and never lands here.
        """
        return bool(self.api_instances) and all(
            getattr(api, "auth_rejected", False) is True
            for api in self.api_instances.values()
        )

    def _raise_if_auth_rejected(self) -> None:
        if self._auth_rejected_everywhere():
            self._report_login_problems()
            # HA starts one reauth flow for this entry and stops polling until
            # the reload after reauth; no login is sent in the meantime.
            raise ConfigEntryAuthFailed("Schulmanager rejected the stored credentials")
    
    async def _async_update_data(self) -> Dict[str, Any]:
        """Update data via library."""
        self._raise_if_auth_rejected()
        await self._async_resume_pending_schools()
        try:
            # Get students if not already cached
            if not self.students and not self._students_fixed:
                # Collect students from all API instances
                all_students = []
                for institution_id, api in self.api_instances.items():
                    try:
                        students = await api.get_students()
                        # Ensure institution info is set
                        for student in students:
                            if "_institution_id" not in student:
                                student["_institution_id"] = institution_id
                        all_students.extend(students)
                    except Exception as e:
                        _LOGGER.error("Failed to get students from a school (%s)", failure_reason(e))
                        continue
                self.students = all_students

            # A teacher account has no children: only its own timetable is read.
            if not self.students and not account_teachers(self.api_instances):
                stale_data = self._get_stale_data("No students loaded")
                if stale_data:
                    return stale_data
            
            # Get options
            weeks_ahead = self.options.get("lookahead_weeks", DEFAULT_LOOKAHEAD_WEEKS)
            include_homework = self.options.get("include_homework", True)
            include_grades = self.options.get("include_grades", False)
            include_exams = self.options.get("include_exams", True)
            
            # Calculate date range
            today = _now_local().date()
            start_date = today - timedelta(days=today.weekday())  # Monday of this week
            end_date = start_date + timedelta(weeks=weeks_ahead)
            
            data: Dict[str, Any] = {"students": {}, "last_update": _now_local().isoformat()}

            # Class hours (period-to-time grid) are institution-wide, not
            # per-student, so fetch each institution's grid at most once per
            # refresh cycle instead of once per student.
            class_hours_by_institution: Dict[Any, Any] = {}

            # Every source (schedule, homework, grades, exams per student; class
            # hours and letters per school) succeeds or fails on its own. A failed
            # source keeps its last valid content and last success time.
            for student in self.students:
                student_id = student.get("id")

                if not student_id:
                    continue

                key = student_key(student)
                cache_key = self._student_key(student)
                previous = self._last_successful_student_data.get(cache_key)
                sources = copy.deepcopy((previous or {}).get("_sources", {}))
                student_api = None
                student_data: Optional[Dict[str, Any]] = None
                outage: Optional[str] = None

                try:
                    # Get the correct API instance for this student
                    student_api = get_api_for_student(student, self.api_instances)

                    schedule_error: Optional[Exception] = None
                    schedule_data = None
                    try:
                        schedule_data = await student_api.get_schedule(
                            student_id, start_date, end_date
                        )
                    except Exception as e:
                        schedule_error = e

                    # Class hours (free hour detection) belong to the school, not to this
                    # student's schedule: fetch them once per school and refresh, even when
                    # the schedule failed, unless the connection itself is down. A failed
                    # fetch reuses the last valid grid of the same school.
                    institution_id = student.get("_institution_id")
                    skip_class_hours = schedule_error is not None and _is_connection_outage(schedule_error)
                    if institution_id not in class_hours_by_institution:
                        hours = copy.deepcopy(self._last_class_hours.get(institution_id, []))
                        if skip_class_hours:
                            self._record_account_source(
                                "class_hours", institution_id, failure_reason(schedule_error)
                            )
                        else:
                            try:
                                hours = await student_api.get_class_hours()
                                self._last_class_hours[institution_id] = copy.deepcopy(hours)
                                self._record_account_source("class_hours", institution_id, None)
                            except Exception as e:
                                _LOGGER.warning("Failed to fetch class hours (%s)", failure_reason(e))
                                self._record_account_source(
                                    "class_hours", institution_id, failure_reason(e),
                                    failure_api_status(e),
                                )
                            class_hours_by_institution[institution_id] = hours
                    # The grid of this student's own school, from this refresh (or its last
                    # valid one). Lesson times and free hours below both use exactly this
                    # grid; neither reads the previous refresh's data or another school's.
                    if institution_id in class_hours_by_institution:
                        class_hours = class_hours_by_institution[institution_id]
                        data["class_hours"] = class_hours
                    elif institution_id in self._last_class_hours:
                        class_hours = copy.deepcopy(self._last_class_hours[institution_id])
                        data["class_hours"] = class_hours
                    else:
                        class_hours = []

                    if schedule_error is not None:
                        raise schedule_error

                    # Process regular schedule data
                    processed_schedule = self._process_schedule_data(schedule_data, class_hours)

                    # Add free hours using centralized utility
                    processed_schedule = add_free_hours_to_schedule(
                        processed_schedule, class_hours, start_date, end_date
                    )

                    student_data = self._build_student_data(student, processed_schedule, "loaded", "")
                    self._record_source(sources, "schedule", None)
                except SchulmanagerAPIError as e:
                    _LOGGER.error("Failed to update a student schedule (%s)", failure_reason(e))
                    student_data = self._get_fallback_student_data(
                        student, f"schedule: API request failed ({failure_reason(e)})"
                    )
                    self._record_source(
                        sources, "schedule", failure_reason(e), failure_api_status(e)
                    )
                    if _is_connection_outage(e):
                        outage = failure_reason(e)
                except Exception as e:
                    _LOGGER.error("Unexpected error updating student data (%s)", failure_reason(e))
                    student_data = self._get_fallback_student_data(
                        student, f"Student update failed ({failure_reason(e)})"
                    )
                    self._record_source(
                        sources, "schedule", failure_reason(e), failure_api_status(e)
                    )
                    if _is_connection_outage(e):
                        outage = failure_reason(e)

                # Optional modules are independent of the schedule and of each other.
                # A valid empty answer replaces the previous content; only a failure
                # keeps it (already present from the fallback copy or fetched below).
                if outage is not None:
                    # Connection outage: do not queue three more timeouts per student;
                    # the enabled modules keep their last valid content and are marked stale.
                    for module, enabled in (("homework", include_homework),
                                            ("grades", include_grades),
                                            ("exams", include_exams)):
                        if enabled:
                            self._record_source(sources, module, outage)
                elif student_api is not None:
                    module_info = None
                    if include_homework or include_grades:
                        module_info = await self._module_info_for(
                            student.get("_institution_id"), student_api
                        )
                    if include_homework:
                        await self._update_module(
                            student_data, sources, cache_key, "homework", {"homeworks": []},
                            lambda: student_api.get_homework(student_id),
                            module_info=module_info, school=student.get("_institution_id"),
                        )
                    if include_grades:
                        await self._update_module(
                            student_data, sources, cache_key, "grades", {"grades": []},
                            lambda: student_api.get_grades(student_id, today),
                            module_info=module_info, school=student.get("_institution_id"),
                        )
                    if include_exams:
                        # Extended range (8 weeks) for better coverage, including last week
                        exam_start_date = today - timedelta(weeks=1)
                        exam_end_date = start_date + timedelta(weeks=8)
                        await self._update_module(
                            student_data, sources, cache_key, "exams", {"exams": [], "data": []},
                            lambda: student_api.get_exams(student_id, exam_start_date, exam_end_date),
                        )

                student_data["_sources"] = sources
                if key in data["students"] and not self._duplicate_student_id_logged:
                    # The published mapping is keyed by student ID; entities and devices
                    # rely on it. Caches stay separate per school, but one ID shown twice
                    # can only be published once (the later school wins).
                    self._duplicate_student_id_logged = True
                    _LOGGER.warning("The same student ID occurs at more than one school")
                data["students"][key] = student_data
                self._last_successful_student_data[cache_key] = copy.deepcopy(student_data)

            # Get letters (Elternbriefe) - these are account-wide, not per student.
            # Each school succeeds or fails on its own and keeps its last valid letters.
            include_letters = self.options.get("include_letters", True)
            if include_letters:
                all_letters = []
                for institution_id, api in self.api_instances.items():
                    if _login_suspended(api):
                        # Like a connection outage: no request, the last letters stay.
                        all_letters.extend(copy.deepcopy(self._last_letters.get(institution_id, [])))
                        self._record_account_source("letters", institution_id, "untrusted_network")
                        continue
                    try:
                        letters_data = await api.get_letters()
                        letters_list = letters_data.get("data", [])
                        # Add institution info to each letter to avoid duplicates
                        for letter in letters_list:
                            letter["_institution_id"] = institution_id
                        self._last_letters[institution_id] = copy.deepcopy(letters_list)
                        self._record_account_source("letters", institution_id, None)
                    except Exception as e:
                        _LOGGER.warning("Failed to get letters from a school (%s)", failure_reason(e))
                        letters_list = copy.deepcopy(self._last_letters.get(institution_id, []))
                        self._record_account_source(
                            "letters", institution_id, failure_reason(e), failure_api_status(e)
                        )
                    all_letters.extend(letters_list)

                data["letters"] = {"data": all_letters}
                _LOGGER.debug("Retrieved %d letters across all schools", len(all_letters))

            data["unread"] = await self._async_get_unread_counts(include_letters)
            await self.sensitive.async_update(data)
            await self.teachers.async_update(data)

            data["sources"] = {
                **copy.deepcopy(self._account_sources),
                "pending_schools": sorted(self.pending_school_ids),
                "rejected_schools": sorted(self.rejected_school_ids),
            }

            # A rejected login for every school is no partial failure: do not publish
            # stale fallback data as a successful update, ask for new credentials.
            self._raise_if_auth_rejected()
            self._report_login_problems()

            # New homework/grades: a source is compared only after a successful fetch
            # filled its seen set; its first successful fetch only seeds.
            try:
                await self._detect_and_fire_events(data)
            except Exception as err:
                _LOGGER.debug("Event detection failed (%s)", failure_reason(err))
            self._initial_refresh_done = True

            self.previous_data = {
                student_id: {"schedule": student_data.get("schedule", [])}
                for student_id, student_data in data.get("students", {}).items()
            }
            self._reload_if_blocking_changed(data)

            self.last_success_time = datetime.now(UTC)
            return data

        except ConfigEntryAuthFailed:
            raise
        except Exception as e:
            raise UpdateFailed(f"Schulmanager update failed ({failure_reason(e)})") from None

    def _record_source(
        self,
        sources: Dict[str, Dict[str, Any]],
        name: str,
        error: Optional[str],
        api_status: Optional[int] = None,
        *,
        availability: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record one source result; a failure keeps the last success time.

        The entry is rebuilt on every call, so a numeric API status of an earlier
        failure never survives a success or a failure without a valid status.
        ``availability`` (see ``module_status``) is only set for homework and grades:
        a module known to be inactive or not released is ``unavailable`` here, which
        is neither a success nor a failure and keeps the last success time.
        """
        previous = sources.get(name, {}).get("last_success")
        if availability in module_status.SKIPPED_STATES:
            sources[name] = {
                "status": "unavailable", "last_success": previous, "last_error": "",
            }
        elif error is None:
            sources[name] = {
                "status": "ok", "last_success": _now_local().isoformat(), "last_error": "",
            }
        else:
            sources[name] = {
                "status": "stale" if previous else "not_loaded",
                "last_success": previous,
                "last_error": error,
            }
            if valid_api_status(api_status) is not None:
                sources[name]["last_api_status"] = api_status
        if availability is not None:
            sources[name]["availability"] = availability
        if extra:
            sources[name].update(extra)

    def _record_account_source(
        self, kind: str, institution_id: Any, error: Optional[str],
        api_status: Optional[int] = None,
    ) -> None:
        self._record_source(
            self._account_sources.setdefault(kind, {}), institution_id, error, api_status
        )

    async def _module_info_for(self, institution_id: Any, api: Any) -> Dict[str, Any]:
        """Active modules and release settings of one school, cached for MODULE_STATUS_TTL.

        One read per school and period, shared by all its students. Parts that cannot
        be read stay unknown (None) and never block a request; a failed read keeps
        the last valid parts. A read that delivered nothing is retried after
        MODULE_STATUS_RETRY, one that delivered a part after the full period.
        """
        now = _now_local()
        info = self._module_info.get(institution_id)
        if info is not None and now - info["checked"] < MODULE_STATUS_TTL:
            return info
        info = info or {"active_modules": None, "settings": None}
        reader = getattr(api, "get_module_availability", None)
        try:
            result = await reader() if reader is not None else {}
        except Exception as err:  # noqa: BLE001 - unknown availability must not stop the refresh
            _LOGGER.debug("Could not read module availability (%s)", failure_reason(err))
            result = {}
        read = False
        for part in ("active_modules", "settings"):
            if result.get(part) is not None:
                info[part] = result[part]
                read = True
        modules = info.get("active_modules")
        if modules is not None and self._logged_modules.get(institution_id) != modules:
            self._logged_modules[institution_id] = modules
            _LOGGER.debug("Active modules of a school: %s", ", ".join(sorted(modules)) or "none")
        # Trusted for a full period only when something was read; otherwise retry soon.
        info["checked"] = now if read else now - MODULE_STATUS_TTL + MODULE_STATUS_RETRY
        self._module_info[institution_id] = info
        return info

    async def _update_module(
        self,
        student_data: Dict[str, Any],
        sources: Dict[str, Dict[str, Any]],
        cache_key: Any,
        module: str,
        default: Any,
        fetch: Callable[[], Awaitable[Any]],
        module_info: Optional[Dict[str, Any]] = None,
        school: Any = None,
    ) -> None:
        """Fetch one optional module; on failure keep its last valid content.

        With ``module_info`` (homework and grades) a module that is not active at the
        school, or that the school does not release for parents and students, is not
        requested at all. That is a known state, not a failure: its content is the
        valid empty default, and ``availability`` in the source entry says why.

        The module list alone never skips homework or grades (``LIST_UNCONFIRMED_MODULES``):
        they are still requested when the list does not name them, and only a refusal
        makes them ``not_active``. After such a refusal they are skipped for a while.
        Grades the school releases to nobody ("Keine Noten") are still not requested.
        """
        info = module_info or {}
        gated = module_status.gate(module, info.get("active_modules"), info.get("settings"))
        extra = self._release_info(module, info.get("settings")) if module_info is not None else None
        unlisted = False
        if gated == module_status.NOT_ACTIVE and module in LIST_UNCONFIRMED_MODULES:
            refused = self._unlisted_refusals.get((school, module))
            if refused is None or _now_local() - refused >= UNLISTED_REFUSAL_WINDOW:
                # Only the release setting can still gate it (grades: "Keine Noten").
                gated = module_status.gate(module, None, info.get("settings"))
                unlisted = gated is None
        elif module_info is not None and gated is None:
            self._unlisted_refusals.pop((school, module), None)
        if gated is not None:
            student_data[module] = copy.deepcopy(default)
            self._record_source(sources, module, None, availability=gated, extra=extra)
            return
        try:
            student_data[module] = await fetch()
            availability = None
            if module_info is not None:
                availability = module_status.classify(
                    None, entries=self._entry_count(module, student_data[module])
                )
            self._record_source(sources, module, None, availability=availability, extra=extra)
        except Exception as e:
            reason = failure_reason(e)
            if unlisted and reason == "access_denied":
                # Not in the module list and refused: the school does not offer it.
                self._unlisted_refusals[(school, module)] = _now_local()
                student_data[module] = copy.deepcopy(default)
                self._record_source(
                    sources, module, None, availability=module_status.NOT_ACTIVE, extra=extra
                )
                return
            _LOGGER.warning("Failed to get %s (%s)", module, reason)
            student_data[module] = self._get_previous_field(cache_key, module, default)
            availability = None
            if module_info is not None:
                availability = module_status.classify(None, error_reason=reason)
            self._record_source(
                sources, module, reason, failure_api_status(e),
                availability=availability, extra=extra,
            )
            self._mark_student_data_partial(student_data, f"{module}: API request failed ({reason})")

    def _report_login_problems(self) -> None:
        """Pass on which schools rejected the login while others still work.

        ``untrusted_network`` (the school blocks logins from this network) is no
        credential problem: it only gets a repair issue and clears with the next login.
        """
        for school_id, api in self.api_instances.items():
            if getattr(api, "auth_rejected", False) is True:
                self.login_problems[school_id] = (
                    "two_factor" if getattr(api, "two_factor_required", False) is True
                    else "password"
                )
            elif getattr(api, "untrusted_network", False) is True:
                self.login_problems[school_id] = "untrusted_network"
            elif self.login_problems.get(school_id) == "untrusted_network":
                del self.login_problems[school_id]
        if self.report_login_problems is not None:
            self.report_login_problems(self.login_problems)

    async def _async_get_unread_counts(self, include_letters: bool) -> Dict[str, Dict[Any, int]]:
        """Unread letters and messages per school; a failed count is left out."""
        counts: Dict[str, Dict[Any, int]] = {"letters": {}, "messages": {}}
        include_messages = self.options.get("include_messages", True)
        for school_id, api in self.api_instances.items():
            for kind, enabled in (("letters", include_letters), ("messages", include_messages)):
                if not enabled:
                    continue
                source = f"unread_{kind}"
                if _login_suspended(api):
                    self._record_account_source(source, school_id, "untrusted_network")
                    continue
                try:
                    if kind == "letters":
                        counts[kind][school_id] = len(await api.get_unread_letters())
                    else:
                        counts[kind][school_id] = await api.get_unread_message_count()
                    self._record_account_source(source, school_id, None)
                except Exception as e:
                    _LOGGER.debug("Failed to get %s (%s)", source, failure_reason(e))
                    self._record_account_source(
                        source, school_id, failure_reason(e), failure_api_status(e)
                    )
                    if _is_connection_outage(e):
                        break  # do not wait for a second timeout
        return counts

    @staticmethod
    def _is_blocked(source: Any) -> bool:
        return (
            isinstance(source, dict)
            and source.get("status") == "not_loaded"
            and source.get("last_api_status") == 403
        )

    def account_source_blocked(self, name: str, school_id: Any) -> bool:
        """True when the school did not enable an account-wide module.

        Platforms ask this when they create entities; the answer is remembered so a
        later change can reload the entry (see ``_reload_if_blocking_changed``).
        """
        blocked = self._is_blocked(self._account_sources.get(name, {}).get(school_id))
        self._blocked_seen[("account", name, school_id)] = blocked
        return blocked

    def module_blocked(self, key: Any, module: str) -> bool:
        """True when the school did not enable a module for this student.

        Remembered like ``account_source_blocked``.
        """
        blocked = self._module_blocked_in(self.data, key, module)
        self._blocked_seen[("module", key, module)] = blocked
        return blocked

    def _module_blocked_in(self, data: Any, key: Any, module: str) -> bool:
        """A refused request (403) without any data; ``not_active`` only sets availability."""
        return self._is_blocked(self._module_source(key, module, data))

    def school_module_inactive(self, institution_id: Any, module: str) -> bool:
        """True only when the school's module list is known and does not name the module.

        A module that delivered entries although the list lacks it counts as active.
        """
        modules = (self._module_info.get(institution_id) or {}).get("active_modules")
        if modules is None or module in modules:
            return False
        return self._unlisted_key(institution_id, module) not in self._unlisted_store()["confirmed"]

    def _unlisted_store(self) -> Dict[str, Any]:
        """Kept in hass.data, so a reload neither repeats a probe nor a reload."""
        data = getattr(self.hass, "data", None)
        if not isinstance(data, dict):  # no Home Assistant data: this coordinator only
            data = self.__dict__.setdefault("_unlisted_local", {})
        return data.setdefault(_UNLISTED_MODULES, {"probes": {}, "confirmed": set()})

    def _unlisted_key(self, school: Any, module: str) -> tuple:
        return (self.config_entry.entry_id if self.config_entry else None, school, module)

    def unlisted_probe_due(self, school: Any, module: str) -> bool:
        """For a module the list lacks: True at most once per UNLISTED_PROBE_INTERVAL.

        A True answer counts as the probe; the caller sends the request.
        """
        probes = self._unlisted_store()["probes"]
        key = self._unlisted_key(school, module)
        now = _now_local()
        last = probes.get(key)
        if last is not None and now - last < UNLISTED_PROBE_INTERVAL:
            return False
        probes[key] = now
        return True

    def confirm_unlisted_module(self, school: Any, module: str) -> None:
        """A probe of an unlisted module delivered entries: reload once so entities exist."""
        confirmed = self._unlisted_store()["confirmed"]
        key = self._unlisted_key(school, module)
        if key in confirmed or self.config_entry is None:
            return
        confirmed.add(key)
        if self._reload_scheduled:
            return  # one reload covers every module confirmed meanwhile
        self._reload_scheduled = True
        _LOGGER.info("A school module missing from the module list delivered data; reloading once")
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    def _reload_if_blocking_changed(self, data: Dict[str, Any]) -> None:
        """Reload the entry once when a module the entities were built for changed.

        Entities of a module the school does not offer are not created at setup. When
        that changes later (a module is booked or dropped), one reload creates or
        drops them; until then they stay available with their ``availability``.
        """
        if self._reload_scheduled or not self._blocked_seen or self.config_entry is None:
            return
        for (kind, first, second), was in self._blocked_seen.items():
            source = (
                self._module_source(first, second, data) if kind == "module"
                else self._account_sources.get(first, {}).get(second)
            )
            now = (
                self._module_blocked_in(data, first, second) if kind == "module"
                else self._is_blocked(source)
            )
            # "No longer blocked" needs data that actually arrived: a timeout or another
            # failure of a blocked source says nothing new and must not reload.
            if was and not now and not (isinstance(source, dict) and source.get("status") == "ok"):
                continue
            if now != was:
                self._reload_scheduled = True
                _LOGGER.info("A school module was %s; reloading once", "dropped" if now else "added")
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
                return

    def module_loaded(self, key: Any, module: str) -> bool:
        """False when a module was requested but never delivered data.

        A module the school is known not to offer or release ("unavailable") counts as
        loaded: its entities show the empty value and say why in ``availability``.
        """
        source = self._module_source(key, module)
        return not isinstance(source, dict) or source.get("status") != "not_loaded"

    def module_availability(self, key: Any, module: str) -> Optional[str]:
        """``availability`` of a homework or grades source (see ``module_status``)."""
        source = self._module_source(key, module)
        return source.get("availability") if isinstance(source, dict) else None

    def _module_source(self, key: Any, module: str, data: Any = None) -> Any:
        data = self.data if data is None else data
        student_data = (data or {}).get("students", {}).get(key) or {}
        return student_data.get("_sources", {}).get(module)

    @staticmethod
    def _entry_count(module: str, payload: Any) -> int:
        """Number of entries of a successful homework or grades answer."""
        if module == "homework":
            return len(items_or_empty(payload, "homeworks"))
        if isinstance(payload, dict):
            return sum(len(payload.get(key) or []) for key in ("grades", "final_grades"))
        return 0

    @staticmethod
    def _release_info(module: str, settings: Any) -> Optional[Dict[str, Any]]:
        """What the school's settings say about releasing grades or homework.

        For homework the classbook flag is reported only; it never gates the request.
        """
        if settings is None:
            return None
        if module == "homework":
            return {"release": {
                "homework_visible_for_students": module_status.homework_released(settings),
            }}
        if module != "grades":
            return None
        release = module_status.grade_release(settings)
        return {"release": {
            "stage": release["stage"],
            "delay_days": release["delay_days"],
        }}

    async def _async_resume_pending_schools(self) -> None:
        """Probe schools that failed temporarily at setup; reload once one is back."""
        if (
            not self._initial_refresh_done
            or not self.pending_school_ids
            or self.resume_school is None
            or self.config_entry is None
        ):
            return
        now = _now_local()
        for school_id in sorted(self.pending_school_ids):
            due, gap = self._pending_backoff.get(school_id, (None, None))
            if due is not None and now < due:
                continue
            gap = PENDING_PROBE_FIRST_GAP if gap is None else min(gap * 2, PENDING_PROBE_MAX_GAP)
            self._pending_backoff[school_id] = (now + gap, gap)
            try:
                if await self.resume_school(school_id):
                    self._pending_backoff.pop(school_id, None)
                    _LOGGER.info("A school that was unavailable at setup is reachable again; reloading")
                    self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
                    return
            except SchulmanagerAuthError as err:
                # Confirmed rejection: stop probing this school. Reauth is not needed
                # while other schools work; a reload re-evaluates the school.
                _LOGGER.warning("A school that was unavailable at setup rejected the login")
                self.pending_school_ids.discard(school_id)
                self.rejected_school_ids.add(school_id)
                self.login_problems[school_id] = (
                    "two_factor" if isinstance(err, SchulmanagerTwoFactorError) else "password"
                )
            except Exception as e:
                _LOGGER.debug("School still unavailable (%s)", failure_reason(e))
                if failure_reason(e) == "untrusted_network":
                    self.login_problems[school_id] = "untrusted_network"

    def _build_student_data(
        self,
        student: Dict[str, Any],
        processed_schedule: List[Dict[str, Any]],
        status: str,
        last_error: str,
    ) -> Dict[str, Any]:
        """Build a complete student data payload with stable keys."""
        student_id = student_key(student)
        return {
            "info": student,
            "schedule": processed_schedule,
            # NOTE: schedule_config removed - timing now comes from API class_hours
            "current_lesson": self._get_current_lesson(processed_schedule),
            "next_lesson": self._get_next_lesson(processed_schedule),
            "today_lessons": self._get_today_lessons(processed_schedule),
            "today_changes": self._get_today_changes(processed_schedule),
            "tomorrow_lessons": self._get_tomorrow_lessons(processed_schedule),
            "next_school_day": self._get_next_school_day_lessons(processed_schedule),
            "this_week": self._get_this_week_lessons(processed_schedule),
            "next_week": self._get_next_week_lessons(processed_schedule),
            "changes_detected": self._detect_changes(student_id, processed_schedule),
            "homework": {"homeworks": []},
            "grades": {"grades": []},
            "exams": {"exams": [], "data": []},
            "_data_status": status,
            "_last_error": last_error,
        }

    def _apply_time_derived(self, student_data: Dict[str, Any]) -> None:
        """Recompute the time-dependent fields from the cached schedule, without requests."""
        schedule = student_data.get("schedule")
        if not isinstance(schedule, list):
            return
        student_data["current_lesson"] = self._get_current_lesson(schedule)
        student_data["next_lesson"] = self._get_next_lesson(schedule)
        student_data["today_lessons"] = self._get_today_lessons(schedule)
        student_data["today_changes"] = self._get_today_changes(schedule)
        student_data["tomorrow_lessons"] = self._get_tomorrow_lessons(schedule)
        student_data["next_school_day"] = self._get_next_school_day_lessons(schedule)
        student_data["this_week"] = self._get_this_week_lessons(schedule)
        student_data["next_week"] = self._get_next_week_lessons(schedule)

    def async_refresh_time_dependent(self) -> None:
        """Bring current/next lesson, today/tomorrow etc. up to the current time.

        Runs every minute (and so right after midnight) from cached data: no server
        request. The server is still polled only at the normal interval.
        """
        if not self.data:
            return
        for student_data in (self.data.get("students") or {}).values():
            if isinstance(student_data, dict):
                self._apply_time_derived(student_data)
        self.async_update_listeners()

    def async_start_clock(self) -> Callable[[], None]:
        """Start the minute clock; returns the function that stops it."""
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_time_change

        @callback
        def _tick(_now: Any) -> None:
            self.async_refresh_time_dependent()

        return async_track_time_change(self.hass, _tick, second=0)

    def _get_empty_student_data(
        self,
        student: Dict[str, Any],
        status: str = "not_loaded",
        last_error: str = "",
    ) -> Dict[str, Any]:
        """Return stable empty data for a student."""
        return self._build_student_data(student, [], status, last_error)

    def _get_fallback_student_data(
        self, student: Dict[str, Any], last_error: str
    ) -> Dict[str, Any]:
        """Return last successful student data, or stable empty defaults."""
        previous = self._last_successful_student_data.get(self._student_key(student))
        if previous:
            fallback = copy.deepcopy(previous)
            fallback["_data_status"] = "stale"
            fallback["_last_error"] = last_error
            # The schedule is stale, the clock is not: today/next lesson follow the time.
            self._apply_time_derived(fallback)
            return fallback

        return self._get_empty_student_data(student, "not_loaded", last_error)

    @staticmethod
    def _student_key(student: Dict[str, Any]) -> Any:
        """Data identity of a student: school plus student ID."""
        return (student.get("_institution_id"), student.get("id"))

    def _get_previous_field(self, cache_key: Any, field: str, default: Any) -> Any:
        """Return a previous field value or a defensive default."""
        previous = self._last_successful_student_data.get(cache_key, {})
        if field in previous:
            return copy.deepcopy(previous[field])
        return copy.deepcopy(default)

    def _mark_student_data_partial(self, student_data: Dict[str, Any], error: str) -> None:
        """Mark loaded student data as partially stale; stale/not_loaded stay as they are."""
        if student_data.get("_data_status", "loaded") == "loaded":
            student_data["_data_status"] = "partial"
        existing_error = student_data.get("_last_error", "")
        student_data["_last_error"] = "; ".join(filter(None, [existing_error, error]))

    def _get_stale_data(self, last_error: str) -> Optional[Dict[str, Any]]:
        """Return the current coordinator data as stale when startup lookups fail."""
        if not self.data or "students" not in self.data:
            return None

        data = copy.deepcopy(self.data)
        data["last_update"] = _now_local().isoformat()
        for student_data in data.get("students", {}).values():
            if isinstance(student_data, dict):
                student_data["_data_status"] = "stale"
                student_data["_last_error"] = last_error
        return data

    def _process_schedule_data(
        self, schedule_data: Dict[str, Any], class_hours: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Process and normalize schedule data.

        class_hours is the grid of the school this schedule belongs to; lessons
        without times get theirs from it.
        """
        if not isinstance(schedule_data, dict):
            return []

        lessons = schedule_data.get("lessons", [])
        if not isinstance(lessons, list):
            return []

        processed_lessons = []
        
        for lesson in lessons:
            if not isinstance(lesson, dict):
                continue
            processed_lesson = self._process_lesson(lesson, class_hours)
            if processed_lesson:
                processed_lessons.append(processed_lesson)

        # Subjects the student does not take (option), for every schedule output
        processed_lessons = filter_excluded(processed_lessons, self.options)
        
        # Sort by date and time
        processed_lessons.sort(key=lambda x: (x.get("date") or "", x.get("start_time") or ""))
        
        # Post-process to assign correct hour numbers by date
        processed_lessons = self._assign_correct_hour_numbers(processed_lessons, class_hours)
        
        return processed_lessons

    def _process_lesson(
        self, lesson: Dict[str, Any], class_hours: Optional[List[Dict[str, Any]]] = None
    ) -> Optional[Dict[str, Any]]:
        """Process a single lesson."""
        try:
            if not isinstance(lesson, dict):
                return None

            # Extract actual lesson data (API structure: lesson.actualLesson contains the details)
            actual_lesson = lesson.get("actualLesson", {}) or {}
            event_data = lesson.get("event", {}) or {}
            class_hour = lesson.get("classHour", {}) or {}
            lesson_type = lesson.get("type", "regularLesson")
            if not isinstance(actual_lesson, dict):
                actual_lesson = {}
            if not isinstance(event_data, dict):
                event_data = {}
            if not isinstance(class_hour, dict):
                class_hour = {}
            
            # Extract basic information
            class_hour_num = class_hour.get("number")
            if class_hour_num:
                try:
                    class_hour_num = int(class_hour_num)
                except (ValueError, TypeError):
                    class_hour_num = None

            
            # Safely extract subject and room (handle None values)
            subject_data = actual_lesson.get("subject", {}) or {}
            room_data = actual_lesson.get("room", {}) or {}
            event_title = event_data.get("text", "") if lesson.get("type") == "event" else ""
            event_rooms = event_data.get("rooms", [])
            event_room = ""
            if isinstance(event_rooms, list) and event_rooms and isinstance(event_rooms[0], dict):
                event_room = event_rooms[0].get("name", "")
            lesson_teachers = (
                event_data.get("teachers", []) if lesson.get("type") == "event"
                else actual_lesson.get("teachers", [])
            )
            original_lesson = self._get_original_lesson_data(lesson, actual_lesson)
            original_subject_data = (
                original_lesson.get("subject") or lesson.get("originalSubject") or {}
            )
            original_room_data = (
                original_lesson.get("room") or lesson.get("originalRoom") or {}
            )
            original_subject = self._get_named_value(original_subject_data)
            original_room = self._get_named_value(original_room_data)
            is_cancelled = lesson_type == "cancelledLesson"
            # A lesson names its period with the normal times. The school's grid may
            # have other times for this weekday.
            grid_hour = find_class_hour(class_hours, class_hour_num) if class_hour_num else None
            weekday_times = class_hour_for_date(grid_hour, lesson.get("date")) if grid_hour else {}
            if grid_hour:
                class_hour = {**class_hour, **{
                    field: weekday_times[field] for field in ("from", "until")
                    if weekday_times.get(field) != grid_hour.get(field)
                    and class_hour.get(field) in (None, "", grid_hour.get(field))
                }}
            display_subject = event_title or subject_data.get("name", "")
            
            processed = {
                "id": actual_lesson.get("lessonId", lesson.get("id")),
                "date": lesson.get("date"),
                "class_hour_number": class_hour_num,
                "start_time": class_hour.get("from"),
                "end_time": class_hour.get("until"),
                "subject": display_subject,
                "subject_name": display_subject,
                "subject_abbreviation": subject_data.get("abbreviation", ""),
                "room": event_room or room_data.get("name", ""),
                "teachers": lesson_teachers or [],
                "is_substitution": (
                    not is_cancelled
                    and (lesson_type == "substitution" or lesson.get("isSubstitution", False))
                ),
                "type": lesson_type,
                "comment": lesson.get("comment", ""),
                # Course of the lesson (get_schedule; parallel courses of one subject)
                "course_id": actual_lesson.get("courseId") or original_lesson.get("courseId"),
            }

            if original_subject:
                processed["original_subject"] = original_subject
                processed["original_subject_abbreviation"] = self._get_abbreviation_value(
                    original_subject_data
                )

            if original_room:
                processed["original_room"] = original_room

            original_teachers = original_lesson.get("teachers") or lesson.get("originalTeachers")
            if not original_teachers and lesson.get("originalTeacher"):
                original_teachers = [lesson["originalTeacher"]]
            if original_teachers:
                processed["original_teachers"] = original_teachers

            original_comment = original_lesson.get("comment") or lesson.get("originalComment")
            if original_comment:
                processed["original_comment"] = original_comment
            
            # If class_hour_number or times are missing, calculate them
            processed = self._enhance_lesson_with_calculated_times(processed, class_hours)
            
            # Handle teacher information
            teachers = processed["teachers"]
            if teachers and isinstance(teachers, list):
                # Extract teacher names and abbreviations
                teacher_info = self._format_teacher_info(teachers)
                processed["teachers"] = teacher_info
                
                # Add primary teacher info for easy access
                self._set_primary_teacher_fields(processed)
            
            # Handle original teacher for substitutions
            if processed["is_substitution"] and lesson.get("originalTeacher"):
                processed["original_teacher"] = lesson["originalTeacher"]
            
            return processed
            
        except Exception as e:
            _LOGGER.warning("Failed to process lesson (%s)", type(e).__name__)
            return None

    def _format_teacher_info(self, teachers: Any) -> List[Dict[str, Any]]:
        """Normalize teacher lists to the integration's attribute shape."""
        teacher_info = []
        if not isinstance(teachers, list):
            return teacher_info

        for teacher in teachers:
            if isinstance(teacher, dict):
                firstname = teacher.get("firstname", "")
                lastname = teacher.get("lastname", "")
                full_name = teacher.get("name") or f"{firstname} {lastname}".strip()
                abbrev = teacher.get("abbreviation", "")
                teacher_info.append({
                    "name": full_name,
                    "firstname": firstname,
                    "lastname": lastname,
                    "abbreviation": abbrev
                })

        return teacher_info

    def _set_primary_teacher_fields(self, lesson: Dict[str, Any]) -> None:
        """Set convenience fields from the first teacher."""
        teachers = lesson.get("teachers", [])
        if not teachers:
            return

        primary_teacher = teachers[0]
        lesson["teacher"] = primary_teacher.get("abbreviation", "")
        lesson["teacher_firstname"] = primary_teacher.get("firstname", "")
        lesson["teacher_lastname"] = primary_teacher.get("lastname", "")
        lesson["teacher_abbreviation"] = primary_teacher.get("abbreviation", "")

    def _get_named_value(self, value: Any) -> str:
        """Return the display name from API objects or plain strings."""
        if isinstance(value, dict):
            return value.get("name", "")
        if isinstance(value, str):
            return value
        return ""

    def _get_abbreviation_value(self, value: Any) -> str:
        """Return the abbreviation from API objects."""
        if isinstance(value, dict):
            return value.get("abbreviation", "")
        return ""

    def _get_original_lesson_data(
        self, lesson: Dict[str, Any], actual_lesson: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Extract original lesson details from known Schulmanager API shapes."""
        original_lessons = lesson.get("originalLessons")
        if isinstance(original_lessons, list) and original_lessons:
            first_lesson = original_lessons[0]
            if isinstance(first_lesson, dict):
                return first_lesson

        for key in ("originalLesson", "lesson"):
            candidate = lesson.get(key)
            if isinstance(candidate, dict) and candidate is not actual_lesson:
                return candidate

        return lesson

    def _get_next_lesson(self, lessons: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Get the next upcoming lesson."""
        now = _now_local()
        
        for lesson in lessons:
            if not is_active_lesson(lesson):
                continue
            lesson_datetime = self._parse_lesson_datetime(lesson)
            if lesson_datetime and lesson_datetime > now:
                return lesson
        
        return None

    def _get_today_lessons(self, lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Get today's lessons."""
        today = _now_local().date().isoformat()
        
        return [lesson for lesson in lessons if lesson.get("date") == today]

    def _get_tomorrow_lessons(self, lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Get tomorrow's lessons (literal next calendar day)."""
        tomorrow = (_now_local().date() + timedelta(days=1)).isoformat()
        return [lesson for lesson in lessons if lesson.get("date") == tomorrow]

    def _parse_lesson_datetime(self, lesson: Dict[str, Any]) -> Optional[datetime]:
        """Parse lesson date and time into datetime object."""
        try:
            date_str = lesson["date"]
            time_str = lesson["start_time"]
            
            if not date_str or not time_str:
                return None
                
            datetime_str = f"{date_str} {time_str}"
            return datetime.strptime(datetime_str, "%Y-%m-%d %H:%M:%S")
            
        except (ValueError, KeyError) as e:
            _LOGGER.debug("Failed to parse lesson datetime (%s)", type(e).__name__)
            return None

    def set_students(self, students: List[Dict[str, Any]]) -> None:
        """Fix the students that setup resolved; withheld students are not re-added."""
        self.students = list(students)
        self._students_fixed = True

    def student_school_matches(self, student_id: Any, institution_id: Any) -> bool:
        """False when the published data of this ID belongs to another school."""
        student_data = (self.data or {}).get("students", {}).get(student_id)
        if student_data is None or institution_id is None:
            return True
        owner = (student_data.get("info") or {}).get("_institution_id")
        return owner is None or owner == institution_id

    def get_student_data(
        self, student_id: int, institution_id: Any = None
    ) -> Optional[Dict[str, Any]]:
        """Get data for a specific student, only if it belongs to the given school."""
        if not self.data or "students" not in self.data:
            return None

        student_data = self.data["students"].get(student_id)
        if student_data is not None and institution_id is not None:
            owner = (student_data.get("info") or {}).get("_institution_id")
            if owner is not None and owner != institution_id:
                return None
        return student_data

    def get_all_students(self) -> List[Dict[str, Any]]:
        """Get all students."""
        return self.students

    def _enhance_lesson_with_calculated_times(
        self, lesson: Dict[str, Any], class_hours: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """Fill in missing start/end times from the school's class hours.

        Times the API gave explicitly are kept; only missing values are added.
        Lessons without an hour number (AGs, special events) keep what the API gave.
        """
        hour_number = lesson.get("class_hour_number")
        if hour_number and (not lesson.get("start_time") or not lesson.get("end_time")):
            start_time, end_time = self._calculate_times_for_hour(
                hour_number, class_hours, lesson.get("date")
            )
            lesson["start_time"] = lesson.get("start_time") or start_time
            lesson["end_time"] = lesson.get("end_time") or end_time

        return lesson
    
    def _get_lessons_for_date(self, date: str) -> List[Dict[str, Any]]:
        """Get all lessons for a specific date from current data."""
        if not self.data or "students" not in self.data:
            return []
            
        all_lessons = []
        for student_data in self.data["students"].values():
            schedule = student_data.get("schedule", [])
            date_lessons = [lesson for lesson in schedule if lesson.get("date") == date]
            all_lessons.extend(date_lessons)
            
        return all_lessons
        
    def _calculate_times_for_hour(
        self, hour_number, class_hours: Optional[List[Dict[str, Any]]] = None,
        lesson_date: Any = None,
    ) -> tuple[str, str]:
        """Start and end time of an hour from the given school's class hours.

        class_hours must be the grid of the school the lesson belongs to. It is
        never taken from self.data, which still holds the previous refresh (empty
        at startup) and, with several schools, the grid of whichever school came
        last. Without a matching value the built-in table applies.
        """
        try:
            # Convert hour_number to int if it's a string
            if isinstance(hour_number, str):
                hour_number = int(hour_number)
            elif hour_number is None:
                hour_number = 1
        except (ValueError, TypeError):
            hour_number = 1

        return find_period_times(class_hours, hour_number, lesson_date)

    def _assign_correct_hour_numbers(
        self, lessons: List[Dict[str, Any]], class_hours: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Ensure lessons have times based on their API-provided period numbers."""
        # The API already provides correct class_hour_number in classHour.number
        # We should NOT reassign these numbers as they indicate the actual periods
        # We just need to ensure missing times are set from the school's class hours

        for lesson in lessons:
            self._enhance_lesson_with_calculated_times(lesson, class_hours)

        return lessons

    def _get_current_lesson(self, lessons: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Get the currently active lesson."""
        now = _now_local()
        
        for lesson in lessons:
            if not is_active_lesson(lesson):
                continue
            lesson_start = self._parse_lesson_datetime(lesson)
            lesson_end = self._parse_lesson_end_datetime(lesson)
            
            if lesson_start and lesson_end and lesson_start <= now <= lesson_end:
                return lesson
        
        return None

    def _get_today_changes(self, lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Get today's lessons that have changes (substitutions, cancellations)."""
        today = _now_local().date().isoformat()
        changes = []
        
        for lesson in lessons:
            if (lesson.get("date") == today and
                (lesson.get("is_substitution") or 
                 lesson.get("type") in ["changedLesson", "cancelledLesson"])):
                changes.append(lesson)
        
        return changes

    def _get_this_week_lessons(self, lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Get all lessons for this week (Monday to Friday)."""
        now = _now_local()
        # Get Monday of this week
        monday = now - timedelta(days=now.weekday())
        friday = monday + timedelta(days=4)
        
        monday_str = monday.date().isoformat()
        friday_str = friday.date().isoformat()
        
        week_lessons = []
        for lesson in lessons:
            lesson_date = lesson.get("date", "")
            if monday_str <= lesson_date <= friday_str:
                week_lessons.append(lesson)
        
        return week_lessons

    def _get_next_week_lessons(self, lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Get all lessons for next week (Monday to Friday)."""
        now = _now_local()
        # Get Monday of next week
        next_monday = now + timedelta(days=(7 - now.weekday()))
        next_friday = next_monday + timedelta(days=4)
        
        monday_str = next_monday.date().isoformat()
        friday_str = next_friday.date().isoformat()
        
        week_lessons = []
        for lesson in lessons:
            lesson_date = lesson.get("date", "")
            if monday_str <= lesson_date <= friday_str:
                week_lessons.append(lesson)
        
        return week_lessons

    def _get_next_school_day_lessons(self, lessons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Find the next day with an active lesson or event within seven days."""
        today = _now_local().date()
        for days_ahead in range(1, 8):
            date_str = (today + timedelta(days=days_ahead)).isoformat()
            day_lessons = [lesson for lesson in lessons if lesson.get("date") == date_str]
            if any(is_active_lesson(lesson) for lesson in day_lessons):
                return day_lessons
        return []

    def _detect_changes(self, student_id: int, current_schedule: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Detect changes between previous and current schedule."""
        if student_id not in self.previous_data or "schedule" not in self.previous_data[student_id]:
            changes = self._detect_original_lesson_changes(current_schedule)
            return {
                "has_changes": len(changes) > 0,
                "changes": changes,
                "change_count": len(changes)
            }
        
        previous_schedule = self.previous_data[student_id]["schedule"]
        changes = []
        
        # Create lookup dictionaries for easier comparison
        previous_lookup = {}
        for lesson in previous_schedule:
            if is_free_hour(lesson):
                continue
            key = f"{lesson.get('date', '')}_{lesson.get('class_hour_number', '')}"
            previous_lookup[key] = lesson
        
        current_lookup = {}
        for lesson in current_schedule:
            if is_free_hour(lesson):
                continue
            key = f"{lesson.get('date', '')}_{lesson.get('class_hour_number', '')}"
            current_lookup[key] = lesson
        
        # Check for changes in existing lessons
        for key, current_lesson in current_lookup.items():
            # Cancellations and school events are explicit schedule entries, not
            # field edits to the original lesson. Their original values remain
            # available on the schedule item and are rendered as such.
            if current_lesson.get("type") in ("cancelledLesson", "event"):
                continue

            original_change = self._build_original_lesson_change(current_lesson)
            if original_change:
                changes.append(original_change)
                continue

            if key in previous_lookup:
                previous_lesson = previous_lookup[key]
                change = self._compare_lessons(previous_lesson, current_lesson)
                if change:
                    changes.append(change)
            else:
                # New lesson added
                changes.append({
                    "type": "added",
                    "date": current_lesson.get("date", ""),
                    "class_hour": current_lesson.get("class_hour_number", ""),
                    "current": current_lesson,
                    "previous": None,
                    "description": f"New lesson added: {current_lesson.get('subject', 'Unknown')}"
                })
        
        # Check for removed lessons
        for key, previous_lesson in previous_lookup.items():
            if key not in current_lookup:
                changes.append({
                    "type": "removed",
                    "date": previous_lesson.get("date", ""),
                    "class_hour": previous_lesson.get("class_hour_number", ""),
                    "current": None,
                    "previous": previous_lesson,
                    "description": f"Lesson removed: {previous_lesson.get('subject', 'Unknown')}"
                })
        
        return {
            "has_changes": len(changes) > 0,
            "changes": changes,
            "change_count": len(changes)
        }

    def _detect_original_lesson_changes(
        self, current_schedule: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Detect API-provided changes when no previous poll is available."""
        changes = []

        for current_lesson in current_schedule:
            change = self._build_original_lesson_change(current_lesson)
            if change:
                changes.append(change)

        return changes

    def _build_original_lesson_change(
        self, current: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Build a synthetic previous lesson from API original_* values."""
        if current.get("type") in ("cancelledLesson", "event"):
            return None

        if not self._has_original_lesson_values(current):
            return None

        previous = dict(current)

        if "original_subject" in current:
            previous["subject"] = current["original_subject"]
            previous["subject_name"] = current["original_subject"]
            previous["subject_abbreviation"] = current.get("original_subject_abbreviation", "")

        if "original_room" in current:
            previous["room"] = current["original_room"]

        if "original_teachers" in current:
            previous["teachers"] = self._format_teacher_info(current["original_teachers"])
            self._set_primary_teacher_fields(previous)

        if "original_comment" in current:
            previous["comment"] = current["original_comment"]

        change = self._compare_lessons(previous, current)
        if change:
            change["previous"] = previous
            change["description"] = (
                f"Changes in {current.get('subject', 'Unknown')}: "
                f"{', '.join([c['display_name'] for c in change['field_changes']])}"
            )

        return change

    def _has_original_lesson_values(self, lesson: Dict[str, Any]) -> bool:
        """Return true when the API exposed any before-value for the lesson."""
        return any(
            lesson.get(key) is not None
            for key in (
                "original_subject",
                "original_room",
                "original_teachers",
                "original_comment",
            )
        )

    def _compare_lessons(self, previous: Dict[str, Any], current: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Compare two lessons and return change information if different."""
        changes_found = []
        
        # Check key fields for changes
        fields_to_check = [
            ("subject", "Subject"),
            ("room", "Room"),
            ("start_time", "Start time"),
            ("end_time", "End time"),
            ("teachers", "Teachers"),
            ("is_substitution", "Substitution status"),
            ("type", "Lesson type"),
            ("comment", "Comment")
        ]
        
        for field, display_name in fields_to_check:
            prev_value = previous.get(field)
            curr_value = current.get(field)
            
            # Special handling for teachers (list comparison)
            if field == "teachers":
                prev_teachers = [t.get("abbreviation", "") for t in (prev_value or [])]
                curr_teachers = [t.get("abbreviation", "") for t in (curr_value or [])]
                if prev_teachers != curr_teachers:
                    changes_found.append({
                        "field": field,
                        "display_name": display_name,
                        "previous": ", ".join(prev_teachers),
                        "current": ", ".join(curr_teachers)
                    })
            else:
                if prev_value != curr_value:
                    changes_found.append({
                        "field": field,
                        "display_name": display_name,
                        "previous": prev_value,
                        "current": curr_value
                    })
        
        if changes_found:
            return {
                "type": "modified",
                "date": current.get("date", ""),
                "class_hour": current.get("class_hour_number", ""),
                "current": current,
                "previous": previous,
                "field_changes": changes_found,
                "description": (
                    f"Changes in {current.get('subject', 'Unknown')}: "
                    f"{', '.join([c['display_name'] for c in changes_found])}"
                )
            }
        
        return None

    def _parse_lesson_end_datetime(self, lesson: Dict[str, Any]) -> Optional[datetime]:
        """Parse lesson end date and time into datetime object."""
        try:
            date_str = lesson["date"]
            time_str = lesson["end_time"]
            
            if not date_str or not time_str:
                return None
                
            datetime_str = f"{date_str} {time_str}"
            return datetime.strptime(datetime_str, "%Y-%m-%d %H:%M:%S")
            
        except (ValueError, KeyError) as e:
            _LOGGER.debug("Failed to parse lesson end datetime (%s)", type(e).__name__)
            return None

    @staticmethod
    def _grade_items(student_data: Dict[str, Any]) -> List[Any]:
        grades_data = student_data.get("grades", {}) or {}
        if isinstance(grades_data, dict):
            return grades_data.get("grades", []) or []
        return grades_data if isinstance(grades_data, list) else []

    def _seed_seen_sets(self, data: Dict[str, Any]) -> None:
        """Mark every successfully fetched homework/grade item as seen, firing nothing."""
        for student_id, student_data in data.get("students", {}).items():
            for module in ("homework", "grades"):
                self._fresh_items(student_id, student_data, module, fire=False)

    def _fresh_items(
        self, student_id: Any, student_data: Dict[str, Any], module: str, *, fire: bool = True
    ) -> List[Any]:
        """Items of a successfully fetched source not seen before; marks them seen.

        A source that was not fetched successfully this refresh is skipped. The first
        successful fetch of a source only seeds (returns nothing), so a failed fetch
        after a reload never turns every existing item into a "new" one later.
        """
        source = (student_data.get("_sources") or {}).get(module)
        if not isinstance(source, dict) or source.get("status") != "ok":
            return []
        if module == "homework":
            items, seen, key_of = (
                items_or_empty(student_data.get("homework"), "homeworks"),
                self._seen_homework, self._homework_key,
            )
        else:
            items, seen, key_of = self._grade_items(student_data), self._seen_grades, self._grade_key
        seeded = (student_id, module) in self._seeded_sources
        self._seeded_sources.add((student_id, module))
        fresh = []
        for item in items:
            if not isinstance(item, dict):
                continue
            key = key_of(student_id, item)
            if not key or key in seen:
                continue
            seen.add(key)
            if seeded and fire:
                fresh.append(item)
        return fresh

    async def _detect_and_fire_events(self, data: Dict[str, Any]) -> None:
        """Detect new homework and grades and fire Home Assistant events."""
        for student_id, student_data in data.get("students", {}).items():
            info = student_data.get("info", {})
            name = f"{info.get('firstname', '')} {info.get('lastname', '')}".strip()
            for item in self._fresh_items(student_id, student_data, "homework"):
                self.hass.bus.async_fire(
                    "schulmanager_homework_new",
                    {
                        "student_id": student_id,
                        "student_name": name,
                        "subject": homework_subject(item),
                        "homework": homework_text(item),
                        "date": item.get("date", ""),
                    },
                )
                _LOGGER.debug("Fired schulmanager_homework_new event")
            for g in self._fresh_items(student_id, student_data, "grades"):
                subj = g.get("subject") or {}
                if isinstance(subj, dict):
                    subject_name = subj.get("name") or subj.get("longName") or "Subject"
                else:
                    subject_name = str(subj)
                self.hass.bus.async_fire(
                    "schulmanager_grade_new",
                    {
                        "student_id": student_id,
                        "student_name": name,
                        "subject": subject_name,
                        "grade": g.get("value", ""),
                    },
                )
                _LOGGER.debug("Fired schulmanager_grade_new event")

    def _homework_key(self, student_id: int, item: Dict[str, Any]) -> Optional[str]:
        """Generate unique key for homework item."""
        date = str(item.get("date") or "").strip()
        subject = homework_subject(item).strip()
        homework = homework_text(item).strip()
        if not date or not (subject or homework):
            return None
        return f"{student_id}_{date}_{subject}_{homework}"

    def _grade_key(self, student_id: int, grade: Dict[str, Any]) -> Optional[str]:
        """Generate unique key for grade item."""
        subj = grade.get("subject") or {}
        if isinstance(subj, dict):
            subject_id = subj.get("id") or subj.get("abbreviation") or subj.get("name")
        else:
            subject_id = str(subj)
        value = str(grade.get("value") or "").strip()
        date = str(grade.get("date") or grade.get("enteredAt") or "").strip()
        if not subject_id or not value:
            return None
        return f"{student_id}_{subject_id}_{value}_{date}"
