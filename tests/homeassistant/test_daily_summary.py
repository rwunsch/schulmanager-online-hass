"""Daily summary features against the simulated server (synthetic data).

The "Last fetch" diagnostic sensor, the "School status" traffic light and the two
automation blueprints (schema, and a run with real Home Assistant automations).
"""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
import re
import shutil
from unittest.mock import patch

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint
from homeassistant.const import EntityCategory
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

from test_http import add, coordinator, server  # noqa: F401  fixture

DOMAIN = "schulmanager_online"
BLUEPRINTS = Path(__file__).resolve().parents[2] / "blueprints" / "automation" / "schulmanager_online"


def entity_id(hass, unique_id):
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)


async def refresh(hass, entry):
    await coordinator(hass, entry).async_refresh()
    await hass.async_block_till_done()


# --- Last fetch -------------------------------------------------------------------------


async def test_last_fetch_sensor_on_the_account_device(hass, server):
    entry = await add(hass)
    eid = entity_id(hass, f"schulmanager_last_fetch_{entry.entry_id}")
    registry_entry = er.async_get(hass).async_get(eid)
    assert registry_entry.entity_category is EntityCategory.DIAGNOSTIC
    device = dr.async_get(hass).async_get(registry_entry.device_id)
    assert (DOMAIN, f"service_{entry.entry_id}") in device.identifiers

    state = hass.states.get(eid)
    fetched = dt_util.parse_datetime(state.state)
    assert fetched is not None and abs(dt_util.utcnow() - fetched) < timedelta(minutes=1)
    attrs = state.attributes
    assert {name: attrs[name]["status"] for name in (
        "schedule", "homework", "exams", "grades", "letters", "meetings", "school_calendar",
    )} == {
        "schedule": "ok", "homework": "ok", "exams": "ok", "grades": "skipped", "letters": "ok",
        # The simulated schools list only the classbook: meetings and calendar were probed.
        "meetings": "not_active", "school_calendar": "not_active",
    }
    assert dt_util.parse_datetime(attrs["schedule"]["last_success"]) is not None
    assert attrs["grades"]["last_success"] is None
    assert attrs["failing"] == []
    # Nothing about the children or the schools.
    text = repr(dict(attrs))
    assert not re.search(r"Anna|Ben|Test|Schule|\b(101|202|901|902)\b", text), text


async def test_last_fetch_reports_failing_and_refused_sources(hass, server):
    entry = await add(hass)
    eid = entity_id(hass, f"schulmanager_last_fetch_{entry.entry_id}")
    before = hass.states.get(eid).attributes["homework"]["last_success"]

    server.failing.add("get-homework")
    server.blocked.add("get-exams")
    await refresh(hass, entry)
    attrs = hass.states.get(eid).attributes
    assert attrs["homework"] == {"status": "error", "last_success": before}
    assert attrs["exams"]["status"] == "refused"
    assert attrs["schedule"]["status"] == "ok"
    assert attrs["failing"] == ["homework", "exams"]

    server.failing.clear()
    server.blocked.clear()
    await refresh(hass, entry)
    assert hass.states.get(eid).attributes["failing"] == []


async def test_last_fetch_keeps_its_time_and_stays_available_when_a_refresh_fails(hass, server):
    entry = await add(hass)
    eid = entity_id(hass, f"schulmanager_last_fetch_{entry.entry_id}")
    before = hass.states.get(eid).state
    coord = coordinator(hass, entry)
    with patch.object(type(coord), "_async_update_data", side_effect=UpdateFailed("down")):
        await refresh(hass, entry)
    assert coord.last_update_success is False
    assert hass.states.get(eid).state == before


async def test_last_fetch_lists_enabled_sensitive_sources(hass, server):
    entry = await add(hass)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "include_sick_notes": True})
    await hass.async_block_till_done()
    attrs = hass.states.get(entity_id(hass, f"schulmanager_last_fetch_{entry.entry_id}")).attributes
    assert attrs["sick_notes"]["status"] in ("ok", "not_active", "refused", "error", "skipped")
    assert "classbook" not in attrs and "absences" not in attrs


# --- School status ----------------------------------------------------------------------


def school_status(hass):
    state = hass.states.get(entity_id(hass, "schulmanager_school_status_101"))
    return state.state, state.attributes["reasons"], state.attributes["icon"]


async def test_school_status_traffic_light(hass, server):
    today = dt_util.now().date()
    entry = await add(hass)
    state = hass.states.get(entity_id(hass, "schulmanager_school_status_101"))
    assert state.attributes["device_class"] == "enum"
    assert state.attributes["options"] == ["red", "yellow", "green"]
    # Homework dated today, no exams, no changes.
    assert school_status(hass) == ("green", [], "mdi:check-circle")

    server.answers[("classbook", "get-homework")] = [
        {"date": (today + timedelta(days=1)).isoformat(), "subject": "Mathe", "homework": "S. 2"}
    ]
    await refresh(hass, entry)
    assert school_status(hass) == ("yellow", ["homework_tomorrow"], "mdi:alert")

    exam = {"subject": {"name": "Bio"}, "type": {"name": "Test"}}
    server.answers[("exams", "get-exams")] = [{**exam, "date": (today + timedelta(days=3)).isoformat()}]
    await refresh(hass, entry)
    assert school_status(hass)[:2] == ("yellow", ["homework_tomorrow", "exam_soon"])

    server.answers[("exams", "get-exams")] = [
        {**exam, "date": (today + timedelta(days=4)).isoformat()},  # too far
        {**exam, "date": (today - timedelta(days=1)).isoformat()},  # over
        {**exam, "date": "not a date"},
    ]
    server.answers[("classbook", "get-homework")] = []
    await refresh(hass, entry)
    assert school_status(hass)[:2] == ("green", [])

    server.answers[("exams", "get-exams")] = [{**exam, "date": (today + timedelta(days=1)).isoformat()}]
    await refresh(hass, entry)
    assert school_status(hass) == ("red", ["exam_tomorrow"], "mdi:alert-circle")


async def test_school_status_red_for_a_change_today(hass, server):
    today = dt_util.now().date().isoformat()

    def lessons(uid, request):
        if uid != 901:
            return None
        actual = {"subject": {"name": "Mathe", "abbreviation": "M"}, "room": {"name": "1"}, "teachers": []}
        return [{"date": today, "classHour": {"id": 1, "number": "1"}, "type": "cancelledLesson",
                 "actualLesson": actual}]

    server.handlers["get-actual-lessons"] = lessons
    await add(hass)
    assert school_status(hass)[:2] == ("red", ["changes_today"])
    # Ben's schedule is unchanged.
    assert hass.states.get(entity_id(hass, "schulmanager_school_status_202")).state == "green"


async def test_school_status_ignores_switched_off_modules(hass, server):
    today = dt_util.now().date()
    server.answers[("exams", "get-exams")] = [{"subject": {"name": "Bio"}, "date": today.isoformat()}]
    entry = await add(hass)
    assert school_status(hass)[:2] == ("red", ["exam_today"])
    hass.config_entries.async_update_entry(entry, options={**entry.options, "include_exams": False})
    await hass.async_block_till_done()
    assert school_status(hass)[:2] == ("green", [])


# --- Blueprints -------------------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(BLUEPRINTS.glob("*.yaml")), ids=lambda path: path.name)
def test_blueprint_is_valid(path):
    blueprint = Blueprint(
        load_yaml(path), expected_domain="automation", path=path.name, schema=AUTOMATION_BLUEPRINT_SCHEMA,
    )
    assert blueprint.validate() is None
    assert blueprint.metadata["source_url"].endswith(f"/blueprints/automation/schulmanager_online/{path.name}")


def test_both_new_blueprints_exist():
    names = {path.name for path in BLUEPRINTS.glob("*.yaml")}
    assert {"morning_summary.yaml", "schedule_change_alert.yaml"} <= names


@pytest.fixture
async def use_blueprint(hass, tmp_path):
    """Set up one automation from a blueprint of this repository; notify.test records calls."""

    async def setup(name, inputs):
        hass.config.config_dir = str(tmp_path)
        target = tmp_path / "blueprints" / "automation" / "schulmanager_online"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(BLUEPRINTS / name, target / name)
        calls = async_mock_service(hass, "notify", "test")
        config = {"automation": [{
            "alias": "under test",
            "use_blueprint": {
                "path": f"schulmanager_online/{name}", "input": {"notify_action": "notify.test", **inputs},
            },
        }]}
        assert await async_setup_component(hass, "automation", config)
        await hass.async_block_till_done()
        assert hass.states.get("automation.under_test").state == "on"
        return calls

    yield setup
    if hass.states.get("automation.under_test") is not None:
        # Detaches the time triggers, which would otherwise outlive the test.
        await hass.services.async_call("automation", "turn_off", {"entity_id": "automation.under_test"}, blocking=True)
        await hass.async_block_till_done()


MORNING = {
    "school_today": "binary_sensor.anna_school_today",
    "lessons_today": "sensor.anna_lessons_today",
    "changes_today": "sensor.anna_changes_today",
}
MORNING_ALL = {
    **MORNING,
    "school_start": "sensor.anna_school_start",
    "school_end": "sensor.anna_school_end",
    "exams_today": "sensor.anna_exams_today",
    "homework_due_today": "sensor.anna_homework_due_today",
    "homework_list": "todo.anna_homework",
}


def morning_states(hass, *, school="on", busy=True):
    hass.states.async_set("binary_sensor.anna_school_today", school)
    hass.states.async_set("sensor.anna_lessons_today", "6")
    hass.states.async_set("sensor.anna_school_start", "07:30")
    hass.states.async_set("sensor.anna_school_end", "13:05")
    changes = [
        {"subject": "Mathe", "class_hour": "3", "type": "cancelledLesson", "room": "", "is_substitution": False},
        {"subject": "Deutsch", "class_hour": "4", "type": "changedLesson", "room": "R12", "original_room": "R3",
         "is_substitution": False},
        {"subject": "Englisch", "class_hour": "5", "type": "changedLesson", "room": "R1", "is_substitution": True},
    ] if busy else []
    hass.states.async_set("sensor.anna_changes_today", str(len(changes)), {"changes": changes})
    hass.states.async_set("sensor.anna_exams_today", "1" if busy else "0",
                          {"exams": [{"subject": "Bio"}] if busy else []})
    hass.states.async_set("sensor.anna_homework_due_today", "1" if busy else "0",
                          {"homework": [{"subject": "Mathe"}] if busy else []})
    hass.states.async_set("todo.anna_homework", "5")


async def run(hass, automation="automation.under_test"):
    await hass.services.async_call(
        "automation", "trigger", {"entity_id": automation, "skip_condition": False}, blocking=True
    )
    await hass.async_block_till_done()


async def test_morning_summary_message(hass, use_blueprint):
    calls = await use_blueprint("morning_summary.yaml", MORNING_ALL)
    morning_states(hass)
    await run(hass)
    assert len(calls) == 1
    assert calls[0].data["title"] == "Schulmanager"
    assert calls[0].data["message"] == (
        "🏫 07:30–13:05 (6)\n"
        "🔄 ❌ Mathe (3) · 🚪 Deutsch (4) → R12 · 🔁 Englisch (5)\n"
        "📝 Bio\n"
        "📚 Mathe\n"
        "☑️ 5"
    )


async def test_morning_summary_conditions(hass, use_blueprint):
    calls = await use_blueprint("morning_summary.yaml", {**MORNING_ALL, "only_when_due": True})
    morning_states(hass, busy=False)
    await run(hass)
    assert calls == []  # nothing due
    morning_states(hass, school="off")
    await run(hass)
    assert calls == []  # no school today
    morning_states(hass)
    await run(hass)
    assert len(calls) == 1


async def test_morning_summary_with_unknown_states_and_no_optional_entities(hass, use_blueprint):
    calls = await use_blueprint("morning_summary.yaml", {**MORNING, "only_school_days": False})
    hass.states.async_set("sensor.anna_lessons_today", "unavailable")
    hass.states.async_set("sensor.anna_changes_today", "unknown")
    await run(hass)
    assert [call.data["message"] for call in calls] == ["🏫 –"]


async def test_morning_summary_fires_at_the_time_on_weekdays(hass, use_blueprint, freezer):
    freezer.move_to(datetime(2030, 1, 7, 6, 0, tzinfo=dt_util.get_default_time_zone()))  # a Monday
    calls = await use_blueprint("morning_summary.yaml", MORNING)
    morning_states(hass)
    freezer.move_to(datetime(2030, 1, 7, 6, 45, 1, tzinfo=dt_util.get_default_time_zone()))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(calls) == 1
    freezer.move_to(datetime(2030, 1, 12, 6, 45, 1, tzinfo=dt_util.get_default_time_zone()))  # Saturday
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(calls) == 1


CHANGE = {"date": "2030-01-07", "hour": 3, "subject": "Mathe", "change": "cancelled", "room": ""}
ROOM = {"date": "2030-01-08", "hour": 2, "subject": "Deutsch", "change": "changed", "room": "R12",
        "original_subject": "Deutsch", "original_room": "R3"}
SUBST = {"date": "2030-01-08", "hour": None, "subject": "Kunst", "change": "changed", "room": "R1",
         "original_subject": "Musik", "original_room": "R1"}


def changed(hass, state, changes):
    hass.states.async_set("binary_sensor.anna_schedule_changed", state, {"count": len(changes), "changes": changes})


async def test_schedule_change_alert(hass, use_blueprint, freezer):
    freezer.move_to(datetime(2030, 1, 7, 12, 0, tzinfo=dt_util.get_default_time_zone()))
    changed(hass, "unavailable", [])
    calls = await use_blueprint("schedule_change_alert.yaml", {"schedule_changed": "binary_sensor.anna_schedule_changed"})
    changed(hass, "on", [CHANGE])  # from unavailable, e.g. after a restart: nothing
    await hass.async_block_till_done()
    assert calls == []
    changed(hass, "off", [])
    changed(hass, "on", [CHANGE])
    await hass.async_block_till_done()
    assert [call.data["message"] for call in calls] == ["❌ 07.01. (3) Mathe"]
    changed(hass, "on", [CHANGE, ROOM, SUBST])
    await hass.async_block_till_done()
    assert calls[-1].data["message"] == (
        "❌ 07.01. (3) Mathe\n🚪 08.01. (2) Deutsch → R12\n🔁 08.01. Musik → Kunst"
    )
    changed(hass, "on", [CHANGE])  # fewer changes: nothing
    await hass.async_block_till_done()
    assert len(calls) == 2


async def test_schedule_change_alert_waits_for_the_end_of_quiet_hours(hass, use_blueprint, freezer):
    zone = dt_util.get_default_time_zone()
    freezer.move_to(datetime(2030, 1, 7, 22, 0, tzinfo=zone))
    changed(hass, "off", [])
    calls = await use_blueprint("schedule_change_alert.yaml", {"schedule_changed": "binary_sensor.anna_schedule_changed"})

    async def settle():
        # Not async_block_till_done: it would wait for the run that waits for the morning.
        for _ in range(20):
            await asyncio.sleep(0)

    changed(hass, "on", [CHANGE])
    await settle()
    assert calls == []
    changed(hass, "on", [CHANGE, ROOM])  # restarts the waiting run
    await settle()
    assert calls == []
    freezer.move_to(datetime(2030, 1, 8, 6, 30, 1, tzinfo=zone))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [call.data["message"] for call in calls] == ["❌ 07.01. (3) Mathe\n🚪 08.01. (2) Deutsch → R12"]
