"""Parent-teacher meetings and new learning units, fetched apart from the main refresh.

Per school, at most every REFRESH_INTERVAL and with the school's current session
(never a login, like the school calendar), one request reads:

* ``meetings/get-booked-meetings``      booked meetings
* ``parenttalks/poqa`` (round findAll)  parent-talk rounds with their appointments
* ``conferences/get-upcoming-conferences``
* only with the option "Include learning courses", per student:
  ``learning/get-learning-courses`` and ``learning/get-new-learning-units-by-course``.
  Nothing that opens a learning unit is ever requested, so nothing is marked as seen.

A module missing from the school's known module list gets no entities and is asked
at most once per UNLISTED_PROBE_INTERVAL (see the coordinator); when that probe
delivers entries, the entry is reloaded once so the entities are created. A refused
part (HTTP 403, or 401/403 inside the answer) is not asked again for REFUSAL_WINDOW.
An HTTP 401 means the session ended: the parts are asked again at the next interval.
Any other failure or an odd answer keeps the previous data of that part for up to
MAX_DATA_AGE. Nothing here can break the 15-minute refresh. See
documentation/Meetings.md for what is verified and what is not.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .coordinator import SchulmanagerDataUpdateCoordinator

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from aioschulmanager import failure_api_status, failure_reason
from .const import DOMAIN
from aioschulmanager.parsing import (
    Appointment,
    parse_conferences,
    parse_courses,
    parse_meetings,
    parse_new_units,
    parse_rounds,
    result_payload,
)
from .student_utils import student_key

_LOGGER = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=2)
REFUSAL_WINDOW = timedelta(hours=6)
MAX_DATA_AGE = timedelta(days=2)
REQUEST_TIMEOUT = 30
OPT_INCLUDE_LEARNING = "include_learning"

# Part of this feature -> name of the module in the school's active-module list.
MEETING_PARTS = {"meetings": "meetings", "parenttalks": "parenttalks", "conferences": "conferences"}
LEARNING_MODULE = "learning"

# Part states reported in the ``sources`` attribute.
OK, REFUSED, ERROR, NOT_ACTIVE, NOT_ASKED = "ok", "refused", "error", "not_active", "not_asked"

ROUND_ATTRIBUTES = ["id", "start", "end", "inscriptionStart", "inscriptionEnd", "appointmentLength", "label"]
APPOINTMENT_ATTRIBUTES = ["id", "start", "end", "cancelled", "teacherId", "studentId"]


def _meeting_request(part: str, now: datetime) -> dict[str, Any]:
    if part == "meetings":
        return {"moduleName": "meetings", "endpointName": "get-booked-meetings"}
    if part == "conferences":
        return {"moduleName": "conferences", "endpointName": "get-upcoming-conferences"}
    # Exactly the query of the web client's parent-talk view.
    return {
        "moduleName": "parenttalks",
        "endpointName": "poqa",
        "parameters": {"action": {
            "model": "modules/parenttalks/round",
            "action": "findAll",
            "parameters": [{
                "attributes": ROUND_ATTRIBUTES,
                "where": {"end": {"$gte": _iso_utc(now)}},
                "include": [{
                    "association": "appointments", "required": False,
                    "attributes": APPOINTMENT_ATTRIBUTES,
                }],
            }],
        }},
    }


def _iso_utc(moment: Any) -> str:
    """ISO time in UTC with milliseconds and a Z, as the web client sends it."""
    return moment.astimezone(dt_util.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class MeetingsData:
    """Meetings and learning units per school, shared by all entities of an entry."""

    def __init__(
        self, hass: HomeAssistant, coordinator: Any, api_instances: dict[Any, Any],
        include_learning: bool,
    ) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.api_instances = api_instances
        self.include_learning = include_learning
        # school -> part -> {"data": parsed, "fetched": datetime}; learning is keyed per student.
        self.schools: dict[Any, dict[str, dict[str, Any]]] = {}
        # school -> part -> state (see OK, REFUSED, ...)
        self.sources: dict[Any, dict[str, str]] = {}
        self._refused: dict[tuple, datetime] = {}
        # (school, part) of modules the module list lacks, asked in the current request.
        self._probing: set[tuple] = set()
        self._fetched: dict[Any, datetime] = {}
        self._listeners: list[CALLBACK_TYPE] = []
        self._lock = asyncio.Lock()

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> Callable[[], None]:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def async_start(self, entry: Any) -> None:
        entry.async_create_task(self.hass, self.async_refresh(), "schulmanager_meetings")
        entry.async_on_unload(
            async_track_time_interval(self.hass, self._async_scheduled, REFRESH_INTERVAL)
        )

    async def _async_scheduled(self, _now: datetime) -> None:
        await self.async_refresh()

    def school_for(self, institution_id: Any) -> Any:
        if institution_id in self.api_instances or len(self.api_instances) != 1:
            return institution_id
        return next(iter(self.api_instances))

    def _inactive(self, school: Any, module: str) -> bool:
        inactive = getattr(self.coordinator, "school_module_inactive", None)
        return inactive is not None and inactive(school, module) is True

    def _students_of(self, school: Any) -> list[Any]:
        return [
            student.get("id") for student in self.coordinator.get_all_students()
            if student.get("id") is not None
            and self.school_for(student.get("_institution_id")) == school
        ]

    # --- fetching ---------------------------------------------------------

    async def async_refresh(self, *, force: bool = False) -> None:
        if not self.coordinator.get_all_students():
            return  # a teacher-only account: meetings are shown per child, none to show
        async with self._lock:
            now = dt_util.utcnow()
            changed = False
            for school, api in list(self.api_instances.items()):
                last = self._fetched.get(school)
                if last and not force and now - last < REFRESH_INTERVAL - timedelta(minutes=5):
                    continue
                try:
                    changed |= await self._async_refresh_school(school, api, now)
                except Exception as err:  # noqa: BLE001 - never break anything else
                    _LOGGER.debug("Meetings not available (%s)", failure_reason(err))
                changed |= self._drop_old(school, now)
            if changed:
                for update in list(self._listeners):
                    update()

    def _drop_old(self, school: Any, now: datetime) -> bool:
        parts = self.schools.get(school) or {}
        old = [p for p, v in parts.items() if now - v["fetched"] > MAX_DATA_AGE]
        for part in old:
            del parts[part]
        return bool(old)

    def _skip(self, school: Any, part: str, module: str, now: datetime) -> str | None:
        self._probing.discard((school, part))
        if self._inactive(school, module):
            due = getattr(self.coordinator, "unlisted_probe_due", None)
            if due is None or due(school, module) is not True:
                return NOT_ACTIVE
            self._probing.add((school, part))
            return None
        refused = self._refused.get((school, part))
        if refused is not None and now - refused < REFUSAL_WINDOW:
            return REFUSED
        return None

    async def _async_refresh_school(self, school: Any, api: Any, now: datetime) -> bool:
        expires = getattr(api, "token_expires", None)
        if not getattr(api, "token", None) or (
            expires is not None and datetime.now() >= expires - timedelta(minutes=5)
        ):
            return False  # no valid session: never sign in for this; try at the next interval
        sources = self.sources.setdefault(school, {})
        requests: list[dict[str, Any]] = []
        slots: list[tuple[str, Any]] = []  # (part, student) per request
        local_now = dt_util.now()
        for part, module in MEETING_PARTS.items():
            skipped = self._skip(school, part, module, now)
            if skipped:
                sources[part] = skipped
                continue
            requests.append(_meeting_request(part, local_now))
            slots.append((part, None))
        if self.include_learning:
            skipped = self._skip(school, LEARNING_MODULE, LEARNING_MODULE, now)
            if skipped:
                sources[LEARNING_MODULE] = skipped
            else:
                for student_id in self._students_of(school):
                    params = {"student": {"id": student_id}}
                    requests.append(
                        {"moduleName": "learning", "endpointName": "get-learning-courses", "parameters": params}
                    )
                    slots.append(("learning_courses", student_id))
                    requests.append(
                        {
                            "moduleName": "learning",
                            "endpointName": "get-new-learning-units-by-course",
                            "parameters": params,
                        }
                    )
                    slots.append(("learning_units", student_id))
        else:
            sources.pop(LEARNING_MODULE, None)
            (self.schools.get(school) or {}).pop(LEARNING_MODULE, None)
        if not requests:
            return False
        self._fetched[school] = now
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                response = await api._make_api_call(  # noqa: SLF001  same client, never a login
                    requests, relogin=False, ensure_session=False
                )
        except Exception as err:  # noqa: BLE001
            refused = failure_reason(err) == "access_denied" and failure_api_status(err) in (401, 403, None)
            _LOGGER.debug("Meetings request failed (%s)", failure_reason(err))
            for part in {p if not p.startswith("learning") else LEARNING_MODULE for p, _ in slots}:
                if (school, part) in self._probing:
                    sources[part] = NOT_ACTIVE  # unlisted and not answered: stays without entities
                    continue
                sources[part] = REFUSED if refused else ERROR
                if refused:
                    self._refused[(school, part)] = now
                    (self.schools.get(school) or {}).pop(part, None)
            return refused
        return self._store(school, slots, response.get("results"), now, local_now)

    def _store(self, school: Any, slots: list, results: Any, now: datetime, local_now: datetime) -> bool:
        zone = dt_util.get_default_time_zone()
        parts = self.schools.setdefault(school, {})
        sources = self.sources.setdefault(school, {})
        changed = False
        learning: dict[Any, dict[str, Any]] = {}
        learning_state: str | None = None
        for index, (part, student_id) in enumerate(slots):
            status, data = result_payload(results, index)
            if part.startswith("learning"):
                entry = learning.setdefault(student_id, {})
                if status in (401, 403):
                    learning_state = REFUSED
                elif status != 200:
                    learning_state = learning_state or ERROR
                else:
                    entry[part] = data
                continue
            probing = (school, part) in self._probing
            if status in (401, 403):
                if probing:
                    sources[part] = NOT_ACTIVE
                    continue
                sources[part] = REFUSED
                self._refused[(school, part)] = now
                changed |= parts.pop(part, None) is not None
                continue
            parsed = None
            if status == 200:
                if part == "meetings":
                    parsed = parse_meetings(data, zone)
                elif part == "conferences":
                    parsed = parse_conferences(data, zone)
                else:
                    parsed = parse_rounds(data, zone, local_now)
            if probing:
                if not _has_entries(parsed):
                    sources[part] = NOT_ACTIVE  # unlisted, nothing delivered: no entities
                    continue
                confirm = getattr(self.coordinator, "confirm_unlisted_module", None)
                if confirm is not None:
                    confirm(school, MEETING_PARTS[part])
            if parsed is None:
                sources[part] = ERROR  # failed or odd answer: the previous data stays
                continue
            self._refused.pop((school, part), None)
            sources[part] = OK
            parts[part] = {"data": parsed, "fetched": now}
            changed = True
        if learning:
            changed |= self._store_learning(school, learning, learning_state, now)
        return changed

    def _store_learning(self, school: Any, learning: dict, state: str | None, now: datetime) -> bool:
        parts = self.schools.setdefault(school, {})
        sources = self.sources.setdefault(school, {})
        if (school, LEARNING_MODULE) in self._probing:
            found = any(
                parse_new_units(answers.get("learning_units"), parse_courses(answers.get("learning_courses")))
                for answers in learning.values()
            )
            if state == REFUSED or not found:
                sources[LEARNING_MODULE] = NOT_ACTIVE
                return False
            confirm = getattr(self.coordinator, "confirm_unlisted_module", None)
            if confirm is not None:
                confirm(school, LEARNING_MODULE)
        if state == REFUSED:
            sources[LEARNING_MODULE] = REFUSED
            self._refused[(school, LEARNING_MODULE)] = now
            return parts.pop(LEARNING_MODULE, None) is not None
        previous = (parts.get(LEARNING_MODULE) or {}).get("data") or {}
        per_student = dict(previous)
        complete = state is None
        for student_id, answers in learning.items():
            courses = parse_courses(answers.get("learning_courses"))
            units = parse_new_units(answers.get("learning_units"), courses)
            if units is None:
                complete = False
                continue
            per_student[str(student_id)] = units
        if not per_student or (per_student == previous and not complete):
            sources[LEARNING_MODULE] = ERROR
            return False
        self._refused.pop((school, LEARNING_MODULE), None)
        sources[LEARNING_MODULE] = OK if complete else ERROR
        parts[LEARNING_MODULE] = {"data": per_student, "fetched": now}
        return True

    # --- reading ------------------------------------------------------------

    def _part(self, institution_id: Any, part: str) -> Any:
        return ((self.schools.get(self.school_for(institution_id)) or {}).get(part) or {}).get("data")

    def has_meeting_data(self, institution_id: Any) -> bool:
        return any(self._part(institution_id, part) is not None for part in MEETING_PARTS)

    def appointments(self, institution_id: Any, student_id: Any) -> list[Appointment] | None:
        """All appointments of a student, sorted; None while no part has data."""
        if not self.has_meeting_data(institution_id):
            return None
        zone = dt_util.get_default_time_zone()
        items: list[Appointment] = []
        items += self._part(institution_id, "meetings") or []
        items += (self._part(institution_id, "parenttalks") or ([], None))[0]
        items += self._part(institution_id, "conferences") or []
        return sorted(
            (item for item in items if item.for_student(student_id)),
            key=lambda item: item.bounds(zone)[0],
        )

    def booking(self, institution_id: Any) -> dict[str, Any] | None:
        rounds = self._part(institution_id, "parenttalks")
        return rounds[1] if rounds else None

    def source_states(self, institution_id: Any) -> dict[str, str]:
        return dict(self.sources.get(self.school_for(institution_id)) or {})

    def new_units(self, institution_id: Any, student_id: Any) -> list[dict[str, Any]] | None:
        data = self._part(institution_id, LEARNING_MODULE)
        return None if data is None else data.get(str(student_id))


def _has_entries(parsed: Any) -> bool:
    """A parsed part with at least one appointment or an open booking round."""
    if isinstance(parsed, tuple):
        return bool(parsed[0]) or parsed[1] is not None
    return bool(parsed)


def get_meetings(hass: HomeAssistant, entry: Any) -> MeetingsData:
    """The meetings data of an entry; created and started by the first platform."""
    runtime = hass.data[DOMAIN][entry.entry_id]
    if "meetings" not in runtime:
        runtime["meetings"] = MeetingsData(
            hass, runtime["coordinator"], runtime["api_instances"],
            bool(entry.options.get(OPT_INCLUDE_LEARNING, False)),
        )
        runtime["meetings"].async_start(entry)
    return runtime["meetings"]


def _school_offers(coordinator: Any, institution_id: Any, modules: Any) -> bool:
    """False only when the school's module list is known and names none of the modules."""
    inactive = getattr(coordinator, "school_module_inactive", None)
    if inactive is None:
        return True
    return not all(inactive(institution_id, module) is True for module in modules)


def _students(coordinator: Any) -> list[dict]:
    return [s for s in coordinator.get_all_students() if student_key(s) is not None]


def meeting_calendar_entities(hass: HomeAssistant, entry: Any, coordinator: Any) -> list:
    meetings = get_meetings(hass, entry)
    return [
        MeetingsCalendar(coordinator, meetings, student) for student in _students(coordinator)
        if _school_offers(coordinator, student.get("_institution_id"), MEETING_PARTS.values())
    ]


def meeting_sensor_entities(hass: HomeAssistant, entry: Any, coordinator: Any) -> list:
    meetings = get_meetings(hass, entry)
    entities: list = []
    for student in _students(coordinator):
        school = student.get("_institution_id")
        if _school_offers(coordinator, school, MEETING_PARTS.values()):
            entities.append(NextMeetingSensor(coordinator, meetings, student))
        if meetings.include_learning and _school_offers(coordinator, school, (LEARNING_MODULE,)):
            entities.append(NewLearningUnitsSensor(coordinator, meetings, student))
    return entities


def to_calendar_event(item: Appointment) -> CalendarEvent:
    description = f"Teacher: {item.teacher}" if item.teacher and item.teacher != item.summary else None
    return CalendarEvent(
        start=item.start, end=item.end, summary=item.summary,
        description=description, location=item.location, uid=item.uid,
    )


def appointment_attributes(item: Appointment) -> dict[str, Any]:
    return {
        "kind": item.kind,
        "summary": item.summary,
        "start": item.start.isoformat(),
        "end": item.end.isoformat(),
        "all_day": item.all_day,
        "teacher": item.teacher,
        "location": item.location,
    }


class _MeetingsEntity(CoordinatorEntity):
    coordinator: SchulmanagerDataUpdateCoordinator

    """Bound to one student; its data comes from MeetingsData, not the coordinator."""

    def __init__(self, coordinator: Any, meetings: MeetingsData, student: dict, key: str) -> None:
        super().__init__(coordinator)
        self.student_id = student_key(student)
        self.api_student_id = student.get("id")
        self.institution_id = student.get("_institution_id")
        self._meetings = meetings
        self._attr_translation_key = key
        self._attr_unique_id = f"schulmanager_{key}_{self.student_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._meetings.async_add_listener(self.async_write_ha_state))

    def _has_data(self) -> bool:
        return self._meetings.has_meeting_data(self.institution_id)

    @property
    def available(self) -> bool:
        # Own data, fetched apart from the coordinator: a failed main refresh does not hide it.
        return self._has_data() and self.coordinator.student_school_matches(
            self.student_id, self.institution_id
        )

    def _appointments(self) -> list[Appointment]:
        return self._meetings.appointments(self.institution_id, self.api_student_id) or []


class MeetingsCalendar(_MeetingsEntity, CalendarEntity):
    """Booked meetings, parent-talk appointments and conferences of a student."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:account-tie-voice"

    def __init__(self, coordinator: Any, meetings: MeetingsData, student: dict) -> None:
        super().__init__(coordinator, meetings, student, "parent_teacher_meetings")

    @property
    def event(self) -> CalendarEvent | None:
        zone = dt_util.get_default_time_zone()
        now = dt_util.now()
        for item in self._appointments():
            if item.bounds(zone)[1] > now:
                return to_calendar_event(item)
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        zone = dt_util.get_default_time_zone()
        return [
            to_calendar_event(item) for item in self._appointments()
            if item.overlaps(start_date, end_date, zone)
        ]


class NextMeetingSensor(_MeetingsEntity, SensorEntity):
    """Start of the next appointment; attributes say whether booking is open."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:account-tie-voice"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"meetings", "sources"})

    def __init__(self, coordinator: Any, meetings: MeetingsData, student: dict) -> None:
        super().__init__(coordinator, meetings, student, "next_parent_teacher_meeting")

    def _upcoming(self) -> list[Appointment]:
        zone = dt_util.get_default_time_zone()
        now = dt_util.now()
        return [item for item in self._appointments() if item.bounds(zone)[1] > now]

    @property
    def native_value(self) -> datetime | None:
        upcoming = self._upcoming()
        return upcoming[0].bounds(dt_util.get_default_time_zone())[0] if upcoming else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        upcoming = self._upcoming()
        booking = self._meetings.booking(self.institution_id)
        following = upcoming[0] if upcoming else None
        return {
            "count": len(upcoming),
            "next_summary": following.summary if following else None,
            "next_teacher": following.teacher if following else None,
            "next_kind": following.kind if following else None,
            "booking_open": booking is not None,
            "booking_label": booking.get("label") if booking else None,
            "booking_until": booking.get("until") if booking else None,
            "meetings": [appointment_attributes(item) for item in upcoming],
            "sources": self._meetings.source_states(self.institution_id),
        }


class NewLearningUnitsSensor(_MeetingsEntity, SensorEntity):
    """Number of new learning units; units are never opened, so none is marked as seen."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:book-education-outline"
    _unrecorded_attributes = frozenset({"courses"})

    def __init__(self, coordinator: Any, meetings: MeetingsData, student: dict) -> None:
        super().__init__(coordinator, meetings, student, "new_learning_units")

    def _units(self) -> list[dict[str, Any]] | None:
        return self._meetings.new_units(self.institution_id, self.api_student_id)

    def _has_data(self) -> bool:
        return self._units() is not None

    @property
    def native_value(self) -> int | None:
        units = self._units()
        return None if units is None else sum(entry["count"] for entry in units)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        units = self._units() or []
        return {"course_count": len(units), "courses": units}
