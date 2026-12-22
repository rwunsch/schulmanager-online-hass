"""Home Assistant tests for the beta.2 features (synthetic data, simulated server).

School calendar and holiday, binary sensors, Refresh button, device removal,
homework deletion and completion time, get_schedule and excluded subjects.
"""
from datetime import timedelta
import hashlib

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

import custom_components.schulmanager_online as integration
from test_http import DOMAIN, add, coordinator, server  # noqa: F401  (fixture)

NOW = "2026-12-22 09:30:00+01:00"  # a Tuesday
CALENDAR = {
    "nonRecurringEvents": [
        {"id": 1, "summary": "Weihnachtsferien", "start": "2026-12-21T00:00:00.000Z",
         "end": "2027-01-05T00:00:00.000Z", "allDay": True, "categoryId": -1},
        {"id": 2, "summary": "Elternabend", "start": "2026-12-22T17:00:00.000Z",
         "end": "2026-12-22T19:00:00.000Z", "allDay": False, "categoryId": 3, "location": "Aula"},
        {"id": 3, "summary": "Winterferien", "start": "2027-02-15T00:00:00.000Z",
         "end": "2027-02-19T00:00:00.000Z", "allDay": True, "categoryId": -1},
    ],
    "recurringEvents": [
        {"id": 4, "summary": "AG", "start": "2026-12-01T14:00:00.000Z", "end": "2026-12-01T15:00:00.000Z",
         "allDay": False, "categoryId": 3,
         "recurrencePattern": {"frequency": "Weekly", "interval": 1, "start": "2026-12-01T14:00:00.000Z",
                               "end": "2027-01-31T00:00:00.000Z"}},
    ],
}


@pytest.fixture
async def world(hass, server, freezer):  # noqa: F811
    """Berlin time, a fixed Tuesday, and a server that knows the calendar module."""
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("Europe/Berlin")
    server.calendar, server.calendar_status, server.calendar_calls = CALENDAR, 200, []
    server.lessons = None
    original = server.call

    def call(uid, body):
        status, answer = original(uid, body)
        for request, result in zip(body["requests"], answer.get("results", [])):
            name = request.get("endpointName")
            if name == "get-events-for-user":
                server.calendar_calls.append((uid, request["parameters"]))
                result.clear()
                result.update({"status": server.calendar_status, "data": server.calendar})
            elif name == "get-event-categories":
                result["data"] = [{"id": 3, "name": "Schule"}]
            elif name == "get-active-modules" and result.get("status") == 200:
                result["data"] = result["data"] + [{"name": "calendar"}]
            elif name == "get-actual-lessons" and server.lessons is not None:
                result["data"] = server.lessons
            elif name == "get-homework":  # fixed date: tests move the clock
                result["data"] = [{"date": "2026-12-22", "subject": "Mathe", "homework": "S. 1"}]
        return status, answer

    server.call = call
    return server


def entity_id(hass, domain, unique_id):
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


async def test_school_calendar_and_holiday(hass, world):
    entry = await add(hass)
    # Fetched once per school at setup, not with every data refresh.
    assert sorted(uid for uid, _ in world.calendar_calls) == [901, 902]
    assert world.calendar_calls[0][1]["includeHolidays"] is True
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert len(world.calendar_calls) == 2

    calendar = entity_id(hass, "calendar", "schulmanager_school_calendar_101")
    assert calendar and hass.states.get(calendar).state != "unavailable"
    response = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": calendar, "start_date_time": "2026-12-21T00:00:00+01:00",
         "end_date_time": "2026-12-30T00:00:00+01:00"},
        blocking=True, return_response=True,
    )
    events = response[calendar]["events"]
    holiday = next(e for e in events if e["summary"] == "Weihnachtsferien")
    # The inclusive API end (5 Jan) becomes the exclusive end 6 Jan.
    assert (holiday["start"], holiday["end"]) == ("2026-12-21", "2027-01-06")
    evening = next(e for e in events if e["summary"] == "Elternabend")
    assert evening["start"] == "2026-12-22T18:00:00+01:00" and evening["location"] == "Aula"
    # The weekly AG falls on Tuesday 22 and 29 December within the range.
    assert [e["start"] for e in events if e["summary"] == "AG"] == [
        "2026-12-22T15:00:00+01:00", "2026-12-29T15:00:00+01:00"]

    state = hass.states.get(entity_id(hass, "binary_sensor", "schulmanager_holiday_101"))
    assert state.state == "on"
    assert state.attributes["holiday"] == "Weihnachtsferien"
    assert state.attributes["holiday_end"] == "2027-01-05"
    assert state.attributes["next_holiday"] == "Winterferien"


async def test_refused_calendar_is_unavailable_and_never_signs_in(hass, world):
    world.calendar_status = 403
    entry = await add(hass)
    logins = len(world.logins)
    holiday = entity_id(hass, "binary_sensor", "schulmanager_holiday_101")
    assert hass.states.get(holiday).state == "unavailable"
    assert hass.states.get(entity_id(hass, "calendar", "schulmanager_school_calendar_101")).state == "unavailable"
    # An odd answer shape is treated the same; neither triggers a new login.
    world.calendar_status, world.calendar = 200, ["unexpected"]
    await hass.data[DOMAIN][entry.entry_id]["school_calendar"].async_refresh(force=True)
    await hass.async_block_till_done()
    assert hass.states.get(holiday).state == "unavailable"
    assert len(world.logins) == logins
    assert coordinator(hass, entry).last_update_success


async def test_school_today_and_schedule_changed(hass, world):
    today, tomorrow = "2026-12-22", "2026-12-23"
    actual = {"subject": {"name": "Mathe", "abbreviation": "M"}, "room": {"name": "1"}, "teachers": []}
    world.lessons = [
        {"date": today, "classHour": {"id": 1, "number": "1"}, "type": "regularLesson", "actualLesson": actual},
        {"date": tomorrow, "classHour": {"id": 1, "number": "1"}, "type": "cancelledLesson", "actualLesson": actual},
    ]
    await add(hass)
    school = hass.states.get(entity_id(hass, "binary_sensor", "schulmanager_school_today_101"))
    assert school.state == "on" and school.attributes["lessons"] == 1
    changed = hass.states.get(entity_id(hass, "binary_sensor", "schulmanager_schedule_changed_101"))
    assert changed.state == "on"
    assert [(c["date"], c["change"]) for c in changed.attributes["changes"]] == [(tomorrow, "cancelled")]
    from custom_components.schulmanager_online.binary_sensor import ScheduleChangedSensor
    assert "changes" in ScheduleChangedSensor._unrecorded_attributes


async def test_no_school_on_a_day_without_lessons(hass, world):
    world.lessons = []
    await add(hass)
    assert hass.states.get(entity_id(hass, "binary_sensor", "schulmanager_school_today_101")).state == "off"
    assert hass.states.get(entity_id(hass, "binary_sensor", "schulmanager_schedule_changed_101")).state == "off"


async def test_refresh_button_shares_the_cooldown(hass, world, freezer):
    entry = await add(hass)
    button = entity_id(hass, "button", f"schulmanager_refresh_{entry.entry_id}")
    device = dr.async_get(hass).async_get(er.async_get(hass).async_get(button).device_id)
    assert (DOMAIN, f"service_{entry.entry_id}") in device.identifiers
    coord = coordinator(hass, entry)
    calls = []
    coord.async_request_refresh = lambda: calls.append(1) or _done()
    for _ in range(2):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.services.async_call(DOMAIN, "refresh", {}, blocking=True)
    assert len(calls) == 1
    freezer.tick(timedelta(minutes=6))
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert len(calls) == 2


async def _done():
    return None


async def test_only_devices_of_former_students_can_be_removed(hass, world):
    entry = await add(hass)
    registry = dr.async_get(hass)
    current = registry.async_get_device_by_identifier((DOMAIN, "101"), entry.entry_id)
    service = registry.async_get_device_by_identifier((DOMAIN, f"service_{entry.entry_id}"), entry.entry_id)
    former = registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "999")})
    assert not await integration.async_remove_config_entry_device(hass, entry, current)
    assert not await integration.async_remove_config_entry_device(hass, entry, service)
    assert await integration.async_remove_config_entry_device(hass, entry, former)


async def test_homework_delete_and_completion_time(hass, world, hass_storage):
    entry = await add(hass)
    todo = entity_id(hass, "todo", "schulmanager_homework_todo_101")
    items = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
    uid = items[todo]["items"][0]["uid"]
    await hass.services.async_call("todo", "update_item", {"entity_id": todo, "item": uid, "status": "completed"}, blocking=True)
    items = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
    assert dt_util.parse_datetime(items[todo]["items"][0]["completed"]) == dt_util.now()

    await hass.services.async_call("todo", "remove_item", {"entity_id": todo, "item": uid}, blocking=True)
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    items = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
    assert items[todo]["items"] == []  # the school still lists it, it stays hidden
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    items = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
    assert items[todo]["items"] == []


async def test_completed_homework_of_the_old_store_gets_a_time(hass, world, hass_storage):
    # Entry IDs are random, so the old store is written for the entry once it exists.
    entry = await add(hass)
    uid = hashlib.sha256(repr((101, "2026-12-22", "Mathe", "S. 1")).encode()).hexdigest()[:32]
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[f"{DOMAIN}.homework.{entry.entry_id}"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}.homework.{entry.entry_id}", "data": {"101": [uid]}}
    await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    todo = entity_id(hass, "todo", "schulmanager_homework_todo_101")
    items = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
    item = items[todo]["items"][0]
    assert item["uid"] == uid and item["status"] == "completed" and "completed" in item


async def test_get_schedule_response(hass, world):
    entry = await add(hass)
    response = await hass.services.async_call(
        DOMAIN, "get_schedule", {"student_id": "101"}, blocking=True, return_response=True)
    assert response["schema_version"] == 1 and response["source"] == DOMAIN
    [student] = response["students"]
    assert (student["config_entry_id"], student["student_id"], student["status"]) == (entry.entry_id, "101", "ok")
    assert student["range"] == {"start": "2026-12-21", "end": "2027-01-03"}  # two weeks from Monday
    assert len(student["days"]) == 14 and all(day["loaded"] for day in student["days"])
    assert student["periods"] == [{"period": "1", "start": "07:30", "end": "10:00"}]
    tuesday = next(day for day in student["days"] if day["date"] == "2026-12-22")
    [lesson] = tuesday["lessons"]
    assert lesson["subject"] == "M" and lesson["subject_full"] == "Mathe"
    assert (lesson["kind"], lesson["status"], lesson["rooms"]) == ("lesson", "scheduled", ["1"])
    assert lesson["start"] == "2026-12-22T07:30:00+01:00" and lesson["end"] == "2026-12-22T10:00:00+01:00"
    everyone = await hass.services.async_call(DOMAIN, "get_schedule", {}, blocking=True, return_response=True)
    assert {s["student_id"] for s in everyone["students"]} == {"101", "202"}


async def test_excluded_subjects_option(hass, world):
    entry = await add(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(flow["flow_id"], {"excluded_subjects": " m , Ku"})
    await hass.async_block_till_done()
    schedule = coordinator(hass, entry).data["students"][101]["schedule"]
    assert not [lesson for lesson in schedule if lesson.get("subject") == "Mathe"]
    response = await hass.services.async_call(
        DOMAIN, "get_schedule", {"student_id": "101"}, blocking=True, return_response=True)
    assert all(not day["lessons"] for day in response["students"][0]["days"])


@pytest.mark.parametrize("expected_lingering_timers", [True])  # the automation's time trigger
async def test_cleanup_blueprint_deletes_old_completed_homework(hass, world, freezer, expected_lingering_timers):
    import shutil
    from pathlib import Path

    from homeassistant.setup import async_setup_component
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    source = Path(__file__).parents[2] / "blueprints/automation/schulmanager_online/cleanup_homework.yaml"
    target = Path(hass.config.path("blueprints/automation/schulmanager_online"))
    await hass.async_add_executor_job(lambda: target.mkdir(parents=True, exist_ok=True))
    await hass.async_add_executor_job(shutil.copy, source, target / "cleanup_homework.yaml")
    await add(hass)
    todo = entity_id(hass, "todo", "schulmanager_homework_todo_101")
    items = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
    uid = items[todo]["items"][0]["uid"]
    await hass.services.async_call("todo", "update_item", {"entity_id": todo, "item": uid, "status": "completed"}, blocking=True)
    assert await async_setup_component(hass, "automation", {"automation": {"use_blueprint": {
        "path": "schulmanager_online/cleanup_homework.yaml",
        "input": {"todo_lists": [todo], "days": 2, "time": "03:00:00"}}}})
    await hass.async_block_till_done()

    async def run_at(moment):
        freezer.move_to(moment)
        async_fire_time_changed(hass, dt_util.parse_datetime(moment))
        await hass.async_block_till_done()
        result = await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True)
        return [item["uid"] for item in result[todo]["items"]]

    assert await run_at("2026-12-23 03:00:00+01:00") == [uid]   # completed one day ago: kept
    assert await run_at("2026-12-25 03:00:00+01:00") == []      # more than two days: deleted
