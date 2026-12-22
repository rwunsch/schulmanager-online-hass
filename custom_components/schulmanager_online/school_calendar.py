"""School calendar (events and holidays of the "calendar" module).

The calendar changes rarely, so it is fetched at most every few hours per
school, independently of the 15-minute data refresh. The request reuses the
current session of a school and never signs in: without a valid session, or
when the server refuses the request or answers in an unknown shape, the
school simply has no calendar data (logged at debug level). The previous
data is kept for a while, so a single refusal does not hide the holidays.

A school whose module list does not name the calendar gets no calendar entities and
is asked at most once per UNLISTED_PROBE_INTERVAL (see the coordinator). When that
request delivers events, the entry is reloaded once so the entities are created.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CALLS_URL, DOMAIN
from .entity_utils import SchoolBoundEntityMixin
from .school_events import SchoolEvent, parse_categories, parse_events
from .student_utils import student_key

_LOGGER = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=4)
# Data of a school that keeps refusing is dropped after this time.
MAX_DATA_AGE = timedelta(days=2)
DAYS_BEFORE = 31
DAYS_AFTER = 200
REQUEST_TIMEOUT = 30


class CalendarUnavailable(Exception):
    """The school calendar could not be read (no session, refused, odd shape)."""


class SchoolCalendarData:
    """Calendar events per school, shared by all entities of a config entry."""

    def __init__(
        self, hass: HomeAssistant, api_instances: dict[Any, Any], coordinator: Any = None
    ) -> None:
        self.hass = hass
        self.api_instances = api_instances
        self.coordinator = coordinator
        # school ID -> {"events": [SchoolEvent], "fetched": datetime}
        self.schools: dict[Any, dict[str, Any]] = {}
        # school ID -> result of the last attempt: "ok", "refused", "error" or "not_active".
        # Only read by the "Last fetch" diagnostic sensor.
        self.status: dict[Any, str] = {}
        self._listeners: list[CALLBACK_TYPE] = []
        self._lock = asyncio.Lock()

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> Callable[[], None]:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def async_start(self, entry: Any) -> None:
        """Refresh now (in the background) and every REFRESH_INTERVAL."""
        entry.async_create_task(self.hass, self.async_refresh(), "schulmanager_school_calendar")
        entry.async_on_unload(
            async_track_time_interval(self.hass, self._async_scheduled, REFRESH_INTERVAL)
        )

    async def _async_scheduled(self, _now: datetime) -> None:
        await self.async_refresh()

    def school_for(self, institution_id: Any) -> Any:
        """School key of a student; a single school without a known ID is that school."""
        if institution_id in self.api_instances or len(self.api_instances) != 1:
            return institution_id
        return next(iter(self.api_instances))

    def events(self, institution_id: Any) -> list[SchoolEvent] | None:
        """Events of a school, or None when there is no calendar data."""
        data = self.schools.get(self.school_for(institution_id))
        return None if data is None else data["events"]

    async def async_refresh(self, *, force: bool = False) -> None:
        """Fetch the calendar of every school whose data is older than the interval."""
        async with self._lock:
            now = dt_util.utcnow()
            changed = False
            for school_id, api in list(self.api_instances.items()):
                data = self.schools.get(school_id)
                if data and not force and now - data["fetched"] < REFRESH_INTERVAL - timedelta(minutes=5):
                    continue
                probing = not school_has_calendar(self.coordinator, school_id)
                if probing:
                    due = getattr(self.coordinator, "unlisted_probe_due", None)
                    if due is None or due(school_id, CALENDAR_MODULE) is not True:
                        self.status.setdefault(school_id, "not_active")
                        continue
                try:
                    events = await self._async_fetch(api)
                except Exception as err:  # never break anything else
                    _LOGGER.debug(
                        "School calendar not available (%s)",
                        err if isinstance(err, CalendarUnavailable) else type(err).__name__,
                    )
                    self.status[school_id] = (
                        "not_active" if probing else _failure_state(err)
                    )
                    if data and now - data["fetched"] > MAX_DATA_AGE:
                        self.schools.pop(school_id, None)
                        changed = True
                    continue
                if probing:
                    if not events:
                        self.status[school_id] = "not_active"
                        continue  # unlisted and empty: no entities, nothing to keep
                    confirm = getattr(self.coordinator, "confirm_unlisted_module", None)
                    if confirm is not None:
                        confirm(school_id, CALENDAR_MODULE)
                self.schools[school_id] = {"events": events, "fetched": now}
                self.status[school_id] = "ok"
                changed = True
            if changed:
                for update in list(self._listeners):
                    update()

    async def _async_fetch(self, api: Any) -> list[SchoolEvent]:
        """One call with the current session; never signs in or retries."""
        expires = getattr(api, "token_expires", None)
        if not getattr(api, "token", None) or (
            expires is not None and datetime.now() >= expires - timedelta(minutes=5)
        ):
            raise CalendarUnavailable("no valid session")
        zone = dt_util.get_default_time_zone()
        today = dt_util.now().date()
        start, end = today - timedelta(days=DAYS_BEFORE), today + timedelta(days=DAYS_AFTER)
        requests = [
            {
                "moduleName": "calendar",
                "endpointName": "get-events-for-user",
                "parameters": {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "includeHolidays": True,
                },
            },
            {"moduleName": "calendar", "endpointName": "get-event-categories", "parameters": {}},
        ]
        version = await api._ensure_bundle_version()  # noqa: SLF001  same client, no login
        token = api.token
        async with asyncio.timeout(REQUEST_TIMEOUT):
            async with api.session.post(
                CALLS_URL,
                json={"bundleVersion": version, "requests": requests},
                headers={"Authorization": f"Bearer {token}"},
            ) as response:
                if response.status != 200:
                    raise CalendarUnavailable(f"HTTP {response.status}")
                if (renew := getattr(api, "adopt_renewed_token", None)) is not None:
                    renew(response, token)
                try:
                    body = await response.json()
                except ValueError:
                    raise CalendarUnavailable("not JSON") from None
        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list) or not results:
            raise CalendarUnavailable("no results")
        events_result = results[0] if isinstance(results[0], dict) else {}
        if events_result.get("status") != 200:
            status = events_result.get("status")
            raise CalendarUnavailable(f"status {status if type(status) is int else 'invalid'}")
        categories_raw = None
        if len(results) > 1 and isinstance(results[1], dict) and results[1].get("status") == 200:
            categories_raw = results[1].get("data")
        events = parse_events(
            events_result.get("data"), parse_categories(categories_raw), start, end, zone
        )
        if events is None:
            raise CalendarUnavailable("unknown answer shape")
        return events


def _failure_state(err: Exception) -> str:
    """``refused`` for a 401/403 answer, ``skipped`` without a session, else ``error``."""
    text = str(err) if isinstance(err, CalendarUnavailable) else ""
    if text == "no valid session":
        return "skipped"  # never signs in for the calendar; asked again at the next interval
    return "refused" if text in ("HTTP 401", "HTTP 403", "status 401", "status 403") else "error"


def get_school_calendar(hass: HomeAssistant, entry: Any) -> SchoolCalendarData:
    """The school calendar of an entry; created and started by the first platform."""
    runtime = hass.data[DOMAIN][entry.entry_id]
    if "school_calendar" not in runtime:
        runtime["school_calendar"] = SchoolCalendarData(
            hass, runtime["api_instances"], runtime.get("coordinator")
        )
        runtime["school_calendar"].async_start(entry)
    return runtime["school_calendar"]


# Name of the school calendar in the school's module list (the requests use it).
CALENDAR_MODULE = "calendar"


def school_has_calendar(coordinator: Any, institution_id: Any) -> bool:
    """False only when the school's module list is known and lacks the calendar."""
    if coordinator is None:
        return True
    inactive = getattr(coordinator, "school_module_inactive", None)
    return not (inactive is not None and inactive(institution_id, CALENDAR_MODULE) is True)


def calendar_entities(coordinator: Any, school_calendar: SchoolCalendarData | None) -> list:
    """One school calendar per student whose school may have the calendar module."""
    if school_calendar is None:
        return []
    return [
        SchoolCalendarEntity(coordinator, school_calendar, student)
        for student in coordinator.get_all_students()
        if student_key(student) is not None
        and school_has_calendar(coordinator, student.get("_institution_id"))
    ]


def to_calendar_event(event: SchoolEvent) -> CalendarEvent:
    return CalendarEvent(
        start=event.start,
        end=event.end,
        summary=event.summary,
        description=event.description,
        location=event.location,
        uid=event.uid,
    )


class SchoolCalendarEntity(SchoolBoundEntityMixin, CoordinatorEntity, CalendarEntity):
    """Events and holidays of the student's school."""

    _attr_has_entity_name = True
    _attr_translation_key = "school_calendar"
    _attr_icon = "mdi:calendar-star"

    def __init__(self, coordinator: Any, school_calendar: SchoolCalendarData, student: dict) -> None:
        super().__init__(coordinator)
        self.student_id = student_key(student)
        self.institution_id = student.get("_institution_id")
        self._school_calendar = school_calendar
        self._attr_unique_id = f"schulmanager_school_calendar_{self.student_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._school_calendar.async_add_listener(self.async_write_ha_state))

    def _events(self) -> list[SchoolEvent] | None:
        return self._school_calendar.events(self.institution_id)

    @property
    def available(self) -> bool:
        # Its own data, fetched apart from the coordinator: a failed data refresh
        # does not make the cached calendar unavailable.
        return self._events() is not None and self.coordinator.student_school_matches(
            self.student_id, self.institution_id
        )

    @property
    def event(self) -> CalendarEvent | None:
        """The current or next event."""
        zone = dt_util.get_default_time_zone()
        now = dt_util.now()
        for event in self._events() or []:
            if event.overlaps(now, now + timedelta(days=3650), zone):
                return to_calendar_event(event)
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        zone = dt_util.get_default_time_zone()
        return [
            to_calendar_event(event)
            for event in self._events() or []
            if event.overlaps(start_date, end_date, zone)
        ]


def holidays_today(school_calendar: SchoolCalendarData | None, school_id: Any, day: date) -> list[SchoolEvent] | None:
    """Holiday events covering the day, or None without calendar data."""
    if school_calendar is None:
        return None
    events = school_calendar.events(school_id)
    if events is None:
        return None
    zone = dt_util.get_default_time_zone()
    return [event for event in events if event.is_holiday and event.covers(day, zone)]


def next_holiday(school_calendar: SchoolCalendarData | None, school_id: Any, day: date) -> SchoolEvent | None:
    if school_calendar is None:
        return None
    zone = dt_util.get_default_time_zone()
    return next(
        (event for event in school_calendar.events(school_id) or []
         if event.is_holiday and event.first_day(zone) > day),
        None,
    )
