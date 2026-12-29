"""Regressions for the beta.2 review findings (synthetic data, simulated server).

Each test failed before its fix.
"""
from datetime import timedelta
import logging

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from custom_components.schulmanager_online import calendar as calendar_platform
from aioschulmanager import parsing
from test_accounts import LOGIN, configure, reauth_flows
from test_core import block_network, local, single_school_entry, tick, with_active_modules
from test_features import entity_id, world  # noqa: F401  (fixture)
from test_http import DOMAIN, add, coordinator, server  # noqa: F401  (fixture)


def count_logins(server):
    """Every password and device login, also those the blocked network answers."""
    calls = []
    for name in ("login", "device_login"):
        inner = getattr(server, name)

        def counted(body, inner=inner, name=name):
            calls.append(name)
            return inner(body)

        setattr(server, name, counted)
    return calls


async def refresh(hass, entry):
    await coordinator(hass, entry).async_refresh()
    await hass.async_block_till_done()


# --- 1. a blocked network: at most one login per hour


async def test_blocked_network_while_running_logs_in_once_per_hour(hass, server, freezer):
    server.users = (901,)
    start = local(2027, 1, 8, 9, 0)
    await tick(hass, freezer, start)
    entry = await add(hass)
    block_network(server)
    logins = count_logins(server)
    for api in entry.runtime_data.api_instances.values():
        api.token = None
    for step in range(9):  # every 15 minutes for two hours
        freezer.move_to(start + timedelta(minutes=15 * step))
        await refresh(hass, entry)
    assert 2 <= len(logins) <= 3, logins  # at 9:00, 10:00 and 11:00
    sources = coordinator(hass, entry).data["sources"]
    assert sources["letters"][1]["last_error"] == "untrusted_network"
    assert sources["unread_messages"][1]["last_error"] == "untrusted_network"


async def test_blocked_network_at_startup_retries_once_per_hour(hass, server, freezer):
    server.users = (901,)
    start = local(2027, 1, 8, 9, 0)
    await tick(hass, freezer, start)
    entry = single_school_entry(hass)
    block_network(server)
    logins = count_logins(server)
    await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    for minute in range(1, 121):  # Home Assistant retries the setup every few seconds/minutes
        await tick(hass, freezer, start + timedelta(minutes=minute))
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert 2 <= len(logins) <= 3, logins


# --- 2. the minute clock does not rebuild the calendar


async def test_minute_clock_does_not_rebuild_calendar_events(hass, server, freezer, monkeypatch):
    server.users = (901,)
    built = []
    original = calendar_platform.SchulmanagerOnlineCalendar._create_lesson_event

    def counted(self, *args, **kwargs):
        built.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(calendar_platform.SchulmanagerOnlineCalendar, "_create_lesson_event", counted)
    await tick(hass, freezer, local(2027, 1, 8, 7, 20))
    entry = await add(hass)
    after_setup = len(built)
    assert after_setup
    for minute in range(21, 34):  # minute ticks only; the next poll is due at 7:35
        await tick(hass, freezer, local(2027, 1, 8, 7, minute))
    assert len(built) == after_setup
    # Still correct: the lesson 7:30-10:00 is current, in the calendar and in the sensor.
    assert hass.states.get("calendar.anna_test_lessons").state == "on"
    assert hass.states.get("sensor.anna_test_current_lesson").state == "M in 1"

    await refresh(hass, entry)  # new data: built once more
    after_update = len(built)
    assert after_update > after_setup
    for minute in range(34, 40):
        await tick(hass, freezer, local(2027, 1, 8, 7, minute))
    assert len(built) == after_update


# --- 3. an unbooked optional module does not cause logins


@pytest.mark.parametrize("endpoint", ["count-new-messages", "get-unread-letters-for-widget", "get-letters"])
async def test_refused_optional_module_costs_no_logins(hass, server, freezer, endpoint):
    async def six_hours(blocked):
        server.blocked = set()
        start = local(2027, 1, 11, 7, 0)
        freezer.move_to(start)
        entry = await add(hass)
        server.blocked = blocked
        before = len(server.logins)
        for step in range(1, 25):  # every 15 minutes for six hours
            freezer.move_to(start + timedelta(minutes=15 * step))
            await refresh(hass, entry)
        logins = len(server.logins) - before
        await hass.config_entries.async_remove(entry.entry_id); await hass.async_block_till_done()
        return logins

    server.users = (901,)
    normal = await six_hours(set())
    assert await six_hours({endpoint}) == normal


# --- 4. (offline: tests/test_school_events.py)  5. Home Assistant's time zone


async def test_today_is_home_assistant_local_today(hass):
    await hass.config.async_set_time_zone("Europe/Berlin")
    with_freezer = pytest.importorskip("freezegun")
    # 00:30 on Tuesday 12 January in Berlin; a process clock in UTC still says the 11th.
    with with_freezer.freeze_time("2027-01-11 23:30:00+00:00"):
        assert dt_util.now().date().isoformat() == "2027-01-12"
        data = {
            "exams": {"data": [{"date": "2027-01-12", "subject": {"name": "Mathe"}}]},
            "homework": {"data": [{"date": "2027-01-12", "subject": "Mathe", "homework": "S. 1"}]},
        }
        # The sensors pass Home Assistant's local date to the library views (sensor.py).
        today = dt_util.now().date()
        assert parsing.get_exams_today_count(data, today) == "1"
        assert parsing.calculate_days_until("2027-01-12", today) == 0
        assert parsing.get_homework_due_today_count(data, today) == "1"


async def test_lesson_calendar_uses_home_assistant_time_zone(hass, server, freezer):
    await hass.config.async_set_time_zone("Europe/Lisbon")
    server.users = (901,)
    await tick(hass, freezer, local(2027, 1, 8, 9, 0))
    await add(hass)
    response = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": "calendar.anna_test_lessons", "start_date_time": "2027-01-08T00:00:00+00:00",
         "end_date_time": "2027-01-09T00:00:00+00:00"},
        blocking=True, return_response=True,
    )
    [lesson] = response["calendar.anna_test_lessons"]["events"]
    assert lesson["start"] == "2027-01-08T07:30:00+00:00"


# --- 6. a module list without "classbook" keeps the homework entities


@pytest.mark.parametrize("refused", [False, True])
async def test_homework_entities_without_classbook_in_the_module_list(hass, server, caplog, freezer, refused):
    server.users = (901,)
    await tick(hass, freezer, local(2027, 1, 8, 9, 0))
    with_active_modules(server, ["schedules"])
    if refused:
        server.blocked = {"get-homework"}
    caplog.set_level(logging.DEBUG, logger="custom_components.schulmanager_online.coordinator")
    entry = await add(hass)
    overview = hass.states.get("sensor.anna_test_homework_overview")
    assert overview is not None and overview.state == ("0" if refused else "1")
    assert hass.states.get("todo.anna_test_homework_list").state == ("0" if refused else "1")
    source = coordinator(hass, entry).data["students"][101]["_sources"]["homework"]
    assert source["availability"] == ("not_active" if refused else "available")
    freezer.move_to(local(2027, 1, 8, 11, 0))  # the module list is read again
    await refresh(hass, entry)
    assert caplog.text.count("Active modules of a school") == 1


# --- 7. legacy entries (no school list) can store a missing code


async def test_legacy_entry_with_code_does_not_log_in_again(hass, server):
    server.users, server.two_factor = (901,), {901: "1"}
    entry = MockConfigEntry(domain=DOMAIN, version=1, data=dict(LOGIN))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [s.get("needs_code") for s in entry.data["schools"]] == [True]
    for _ in range(2):
        await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert len(server.logins) == 1
    result = await configure(hass, reauth_flows(hass)[0], {})
    result = await configure(hass, result, {"code": "1"})
    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert set(coordinator(hass, entry).data["students"]) == {101}
    assert [(s["id"], "needs_code" in s, "device" in s) for s in entry.data["schools"]] == [(1, False, True)]


async def test_legacy_entry_gets_a_school_list(hass, server):
    server.users = (901,)
    entry = MockConfigEntry(domain=DOMAIN, version=1, data=dict(LOGIN))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert [(s["id"], s["name"]) for s in entry.data["schools"]] == [(1, "Schule 1")]
    assert not any(key.startswith("_") for s in entry.data["schools"] for key in s)


# --- 8. school calendar and holiday sensor


async def test_no_school_calendar_when_the_module_list_lacks_it(hass, server):
    server.users = (901,)  # the simulated school lists only "classbook"
    await add(hass)
    assert entity_id(hass, "calendar", "schulmanager_school_calendar_101") is None
    assert entity_id(hass, "binary_sensor", "schulmanager_holiday_101") is None


async def test_school_calendar_stays_available_when_a_data_refresh_fails(hass, world):  # noqa: F811
    """The calendar data is fetched apart from the coordinator and stays usable."""
    entry = await add(hass)

    async def failing():
        raise UpdateFailed("synthetic")

    coordinator(hass, entry)._async_update_data = failing
    await refresh(hass, entry)
    assert not coordinator(hass, entry).last_update_success
    calendar = entity_id(hass, "calendar", "schulmanager_school_calendar_101")
    assert hass.states.get(calendar).state != "unavailable"
    assert hass.states.get(entity_id(hass, "binary_sensor", "schulmanager_holiday_101")).state == "on"


# --- the *_new events after a failed first fetch


async def test_new_homework_event_only_after_a_successful_first_fetch(hass, server, freezer):
    server.users = (901,)
    await tick(hass, freezer, local(2027, 1, 8, 9, 0))
    server.failing = {"get-homework"}
    entry = await add(hass)
    events = async_capture_events(hass, "schulmanager_homework_new")
    server.failing = set()
    await refresh(hass, entry)  # first successful fetch: the existing item is not new
    assert events == []
    freezer.move_to(local(2027, 1, 11, 9, 0))  # the server now lists Monday's homework
    await refresh(hass, entry)
    assert [e.data["date"] for e in events] == ["2027-01-11"]
    # No name and no other personal fields in the recorded event.
    assert set(events[0].data) == {"student_id", "subject", "homework", "date"}
