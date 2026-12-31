"""Data update coordinator for Schulmanager Online."""
from __future__ import annotations

import asyncio
import copy
import logging
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from aioschulmanager import (
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
    failure_api_status,
    failure_reason,
    is_temporary_connection_error,
)
from aioschulmanager.exceptions import valid_api_status
from aioschulmanager.parsing import (
    add_free_hours_to_schedule,
    detect_changes,
    homework_subject,
    homework_text,
    items_or_empty,
    process_schedule,
    time_derived_fields,
)

from .const import (
    CLASS_HOURS_TTL,
    DEFAULT_LOOKAHEAD_WEEKS,
    DOMAIN,
    NIGHT_END_HOUR,
    NIGHT_START_HOUR,
    NIGHT_UPDATE_INTERVAL,
    UPDATE_INTERVAL,
)
from . import module_status
from .student_utils import get_api_for_student, student_key
from .letters import EVENT_LETTER_NEW, MAX_NEW_LETTERS_PER_REFRESH, letter_event_data, letter_key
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


def refresh_interval(now: datetime) -> timedelta:
    """Time until the next refresh: 15 minutes by day, at most an hour at night.

    At night (NIGHT_START_HOUR to NIGHT_END_HOUR, local time) the integration asks
    hourly; the last night refresh is timed so the first day refresh comes at
    NIGHT_END_HOUR, or at most 15 minutes after it.
    """
    day = timedelta(seconds=UPDATE_INTERVAL)
    if NIGHT_END_HOUR <= now.hour < NIGHT_START_HOUR:
        return day
    morning = now.replace(hour=NIGHT_END_HOUR, minute=0, second=0, microsecond=0)
    if now >= morning:
        morning += timedelta(days=1)
    return max(day, min(timedelta(seconds=NIGHT_UPDATE_INTERVAL), morning - now))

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
        # When each school's lesson times were last fetched; see CLASS_HOURS_TTL.
        self._class_hours_fetched: Dict[Any, datetime] = {}
        self._last_letters: Dict[Any, List[Dict[str, Any]]] = {}
        # Unread letters from the widget endpoint; may carry fields the list lacks.
        self._last_unread_letters: Dict[Any, List[Dict[str, Any]]] = {}
        # Letters already announced, as letter_key(); schools whose letter list was
        # fetched successfully in the current refresh (only those are compared).
        self._seen_letters: set = set()
        self._letters_fetched: set = set()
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
        # A read of a school's module info under way, shared by its students.
        self._module_info_reads: Dict[Any, asyncio.Future[Dict[str, Any]]] = {}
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
        # The next refresh: hourly at night (set first, so a failed refresh keeps it).
        self.update_interval = refresh_interval(_now_local())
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

            ctx: Dict[str, Any] = {
                "today": today, "start_date": start_date, "end_date": end_date,
                "include_homework": include_homework, "include_grades": include_grades,
                "include_exams": include_exams,
                # One lesson-time fetch per school and refresh, shared by its students.
                "class_hours": {},
            }
            include_letters = self.options.get("include_letters", True)
            self._letters_fetched = set()
            # The requests of one refresh start together, so each school's client sends
            # them in as few POSTs as possible (aioschulmanager batched()). Every source
            # still succeeds or fails on its own and keeps its last valid content.
            async with AsyncExitStack() as stack:
                for api in self.api_instances.values():
                    batched = getattr(api, "batched", None)
                    context = batched() if callable(batched) else None
                    if hasattr(type(context), "__aenter__"):
                        await stack.enter_async_context(context)
                *student_results, letters, unread = await asyncio.gather(
                    *(self._async_update_student(student, ctx) for student in self.students),
                    self._async_get_letters(include_letters),
                    self._async_get_unread_counts(include_letters),
                )

            for result in student_results:
                if result is None:
                    continue
                key, cache_key, student_data, class_hours = result
                if class_hours is not None:
                    data["class_hours"] = class_hours
                if key in data["students"] and not self._duplicate_student_id_logged:
                    # The published mapping is keyed by student ID; entities and devices
                    # rely on it. Caches stay separate per school, but one ID shown twice
                    # can only be published once (the later school wins).
                    self._duplicate_student_id_logged = True
                    _LOGGER.warning("The same student ID occurs at more than one school")
                data["students"][key] = student_data
                self._last_successful_student_data[cache_key] = copy.deepcopy(student_data)
            if letters is not None:
                data["letters"] = letters
            data["unread"] = unread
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

    async def _async_update_student(
        self, student: Dict[str, Any], ctx: Dict[str, Any]
    ) -> Optional[tuple]:
        """One student's schedule and modules: (key, cache key, data, lesson times)."""
        student_id = student.get("id")
        if not student_id:
            return None
        today, start_date, end_date = ctx["today"], ctx["start_date"], ctx["end_date"]
        include_homework = ctx["include_homework"]
        include_grades = ctx["include_grades"]
        include_exams = ctx["include_exams"]

        key = student_key(student)
        cache_key = self._student_key(student)
        previous = self._last_successful_student_data.get(cache_key)
        sources = copy.deepcopy((previous or {}).get("_sources", {}))
        student_api = None
        student_data: Optional[Dict[str, Any]] = None
        outage: Optional[str] = None
        class_hours_out: Any = None

        try:
            # Get the correct API instance for this student
            student_api = get_api_for_student(student, self.api_instances)

            schedule_error: Optional[Exception] = None
            schedule_data = None
            try:
                schedule_data = await student_api.get_schedule(student_id, start_date, end_date)
            except Exception as e:
                schedule_error = e

            # Lesson times (free hour detection) belong to the school, not to this
            # student's schedule: one fetch per school and refresh, shared by its
            # students, even when the schedule failed, unless the connection itself is
            # down. They change rarely and are fetched once per CLASS_HOURS_TTL; a failed
            # fetch reuses the last valid grid of the same school.
            institution_id = student.get("_institution_id")
            shared = ctx["class_hours"]
            if institution_id not in shared:
                skip = schedule_error is not None and _is_connection_outage(schedule_error)
                shared[institution_id] = asyncio.ensure_future(
                    self._async_class_hours(institution_id, student_api, schedule_error if skip else None)
                )
            class_hours = copy.deepcopy(await asyncio.shield(shared[institution_id]))
            class_hours_out = class_hours

            if schedule_error is not None:
                raise schedule_error

            processed_schedule = process_schedule(schedule_data, class_hours, self.options)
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
            self._record_source(sources, "schedule", failure_reason(e), failure_api_status(e))
            if _is_connection_outage(e):
                outage = failure_reason(e)
        except Exception as e:
            _LOGGER.error("Unexpected error updating student data (%s)", failure_reason(e))
            student_data = self._get_fallback_student_data(
                student, f"Student update failed ({failure_reason(e)})"
            )
            self._record_source(sources, "schedule", failure_reason(e), failure_api_status(e))
            if _is_connection_outage(e):
                outage = failure_reason(e)

        # Optional modules are independent of the schedule and of each other, and are
        # asked together. A valid empty answer replaces the previous content; only a
        # failure keeps it (already present from the fallback copy or fetched below).
        if outage is not None:
            # Connection outage: do not queue three more timeouts per student;
            # the enabled modules keep their last valid content and are marked stale.
            for module, enabled in (("homework", include_homework),
                                    ("grades", include_grades),
                                    ("exams", include_exams)):
                if enabled:
                    self._record_source(sources, module, outage)
        elif student_api is not None:
            api = student_api
            module_info = None
            if include_homework or include_grades:
                module_info = await self._module_info_for(student.get("_institution_id"), api)
            updates = []
            if include_homework:
                updates.append(self._update_module(
                    student_data, sources, cache_key, "homework", {"homeworks": []},
                    lambda: api.get_homework(student_id),
                    module_info=module_info, school=student.get("_institution_id"),
                ))
            if include_grades:
                updates.append(self._update_module(
                    student_data, sources, cache_key, "grades", {"grades": []},
                    lambda: api.get_grades(student_id, today),
                    module_info=module_info, school=student.get("_institution_id"),
                ))
            if include_exams:
                # Extended range (8 weeks) for better coverage, including last week
                exam_start_date = today - timedelta(weeks=1)
                exam_end_date = start_date + timedelta(weeks=8)
                updates.append(self._update_module(
                    student_data, sources, cache_key, "exams", {"exams": [], "data": []},
                    lambda: api.get_exams(student_id, exam_start_date, exam_end_date),
                ))
            if updates:
                await asyncio.gather(*updates)

        if student_data is None:  # every branch above sets it
            return None
        student_data["_sources"] = sources
        return key, cache_key, student_data, class_hours_out

    async def _async_class_hours(
        self, institution_id: Any, api: Any, outage: Optional[Exception]
    ) -> Any:
        """A school's lesson times: cached for CLASS_HOURS_TTL, else fetched once."""
        cached = copy.deepcopy(self._last_class_hours.get(institution_id, []))
        if outage is not None:
            self._record_account_source("class_hours", institution_id, failure_reason(outage))
            return cached
        fetched = self._class_hours_fetched.get(institution_id)
        if cached and fetched is not None and datetime.now(UTC) - fetched < CLASS_HOURS_TTL:
            return cached
        try:
            hours = await api.get_class_hours()
        except Exception as e:
            _LOGGER.warning("Failed to fetch class hours (%s)", failure_reason(e))
            self._record_account_source(
                "class_hours", institution_id, failure_reason(e), failure_api_status(e)
            )
            return cached
        self._last_class_hours[institution_id] = copy.deepcopy(hours)
        self._class_hours_fetched[institution_id] = datetime.now(UTC)
        self._record_account_source("class_hours", institution_id, None)
        return hours

    async def _async_get_letters(self, include_letters: bool) -> Optional[Dict[str, Any]]:
        """Letters (Elternbriefe) of every school, which are account-wide, not per student.

        Each school succeeds or fails on its own and keeps its last valid letters.
        """
        if not include_letters:
            return None

        async def one_school(institution_id: Any, api: Any) -> List[Dict[str, Any]]:
            if _login_suspended(api):
                # Like a connection outage: no request, the last letters stay.
                self._record_account_source("letters", institution_id, "untrusted_network")
                return copy.deepcopy(self._last_letters.get(institution_id, []))
            try:
                letters_data = await api.get_letters()
                letters_list = letters_data.get("data", [])
                # Add institution info to each letter to avoid duplicates
                for letter in letters_list:
                    letter["_institution_id"] = institution_id
                self._last_letters[institution_id] = copy.deepcopy(letters_list)
                self._letters_fetched.add(institution_id)
                self._record_account_source("letters", institution_id, None)
                return letters_list
            except Exception as e:
                _LOGGER.warning("Failed to get letters from a school (%s)", failure_reason(e))
                self._record_account_source(
                    "letters", institution_id, failure_reason(e), failure_api_status(e)
                )
                return copy.deepcopy(self._last_letters.get(institution_id, []))

        per_school = await asyncio.gather(
            *(one_school(school, api) for school, api in self.api_instances.items())
        )
        all_letters = [letter for letters in per_school for letter in letters]
        _LOGGER.debug("Retrieved %d letters across all schools", len(all_letters))
        return {"data": all_letters}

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
        """Module availability of a school; students asking together share one read."""
        info = self._module_info.get(institution_id)
        if info is not None and _now_local() - info["checked"] < MODULE_STATUS_TTL:
            return info
        pending = self._module_info_reads.get(institution_id)
        if pending is None or pending.done():
            pending = asyncio.ensure_future(self._read_module_info(institution_id, api))
            self._module_info_reads[institution_id] = pending
        return await asyncio.shield(pending)

    async def _read_module_info(self, institution_id: Any, api: Any) -> Dict[str, Any]:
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

        async def one(school_id: Any, api: Any, kind: str) -> None:
            source = f"unread_{kind}"
            if _login_suspended(api):
                self._record_account_source(source, school_id, "untrusted_network")
                return
            try:
                if kind == "letters":
                    unread = await api.get_unread_letters()
                    self._last_unread_letters[school_id] = copy.deepcopy(
                        [letter for letter in unread if isinstance(letter, dict)]
                    )
                    counts[kind][school_id] = len(unread)
                else:
                    counts[kind][school_id] = await api.get_unread_message_count()
                self._record_account_source(source, school_id, None)
            except Exception as e:
                _LOGGER.debug("Failed to get %s (%s)", source, failure_reason(e))
                self._record_account_source(
                    source, school_id, failure_reason(e), failure_api_status(e)
                )

        # Both counts of every school are asked together (one POST per school).
        await asyncio.gather(*(
            one(school_id, api, kind)
            for school_id, api in self.api_instances.items()
            for kind, enabled in (("letters", include_letters), ("messages", include_messages))
            if enabled
        ))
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
            # current/next lesson, today, tomorrow ... from HA's local wall-clock time
            **time_derived_fields(processed_schedule, _now_local()),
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
        student_data.update(time_derived_fields(schedule, _now_local()))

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
        
    def _detect_changes(self, student_id: Any, current_schedule: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Changes against the previous poll; without one, the before-values the API names."""
        previous = self.previous_data.get(student_id)
        previous_schedule = previous["schedule"] if previous and "schedule" in previous else None
        return detect_changes(previous_schedule, current_schedule)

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
        """Detect new homework and grades and fire Home Assistant events.

        Events land in the recorder's events table: no names and no grade values.
        Automations get the student from student_id and the grade from the sensors.
        """
        for student_id, student_data in data.get("students", {}).items():
            for item in self._fresh_items(student_id, student_data, "homework"):
                self.hass.bus.async_fire(
                    "schulmanager_homework_new",
                    {
                        "student_id": student_id,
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
                        "subject": subject_name,
                    },
                )
                _LOGGER.debug("Fired schulmanager_grade_new event")
        for school_id in sorted(self._letters_fetched, key=str):
            fresh = self._fresh_letters(school_id)
            if len(fresh) > MAX_NEW_LETTERS_PER_REFRESH:
                # Schools send a letter or two at a time; this many at once means the
                # earlier list was incomplete. Mark them seen without announcing them.
                _LOGGER.debug("Not announcing %d letters that appeared at once", len(fresh))
                continue
            for letter in fresh:
                self.hass.bus.async_fire(EVENT_LETTER_NEW, letter_event_data(school_id, letter))
                _LOGGER.debug("Fired %s event", EVENT_LETTER_NEW)

    def _fresh_letters(self, school_id: Any) -> List[Dict[str, Any]]:
        """Letters of a school not seen before; marks them seen.

        Called only for a school whose letter list was fetched successfully in this
        refresh. Its first successful fetch only seeds, so existing letters (and
        letters that arrived while Home Assistant was stopped) are not announced.
        """
        seeded = ("letters", school_id) in self._seeded_sources
        self._seeded_sources.add(("letters", school_id))
        fresh = []
        for letter in self._last_letters.get(school_id, []):
            key = letter_key(school_id, letter)
            if key is None or key in self._seen_letters:
                continue
            self._seen_letters.add(key)
            if seeded:
                fresh.append(letter)
        return fresh

    def letter_entries(
        self, letter_id: str, institution_id: Any = None
    ) -> Dict[Any, List[Dict[str, Any]]]:
        """All known entries of one letter, per school, from the list and the widget."""
        found: Dict[Any, List[Dict[str, Any]]] = {}
        for source in (self._last_letters, self._last_unread_letters):
            for school_id, letters in source.items():
                if institution_id is not None and str(school_id) != str(institution_id):
                    continue
                for letter in letters:
                    if isinstance(letter, dict) and str(letter.get("id")) == letter_id:
                        found.setdefault(school_id, []).append(letter)
        return found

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
