"""Regressions for the beta.3 review findings (synthetic data, simulated server).

Each test failed before its fix. The number in each section names the finding.
"""
import asyncio
from datetime import timedelta
import logging
import pathlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse
from yarl import URL

import custom_components.schulmanager_online as integration
from custom_components.schulmanager_online.const import DOMAIN
from test_accounts import add_with_codes, reauth_flows
from test_core import local, single_school_entry, tick
from test_features import CALENDAR, NOW
from test_http import BASE, add, coordinator, server  # noqa: F401  (fixture)
from test_meetings import answers, entity_id
from test_review_fixes import refresh
from test_sensitive import active, enable, sick_notes, unexcused
from test_sso import add_sso


async def reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def refuse_http(server, matches, status=401):
    """Answer every /api/calls request that ``matches`` with an HTTP-level refusal."""
    original = server.call
    state = {"on": True}

    def call(uid, body):
        if state["on"] and any(matches(request) for request in body["requests"]):
            server.calls.extend((uid, request) for request in body["requests"])
            return status, {}
        return original(uid, body)

    server.call = call
    return state


# --- 1. a persistent HTTP 401 on /api/calls does not cause one login per call


async def test_persistent_http_401_costs_at_most_two_logins_per_refresh(hass, server, freezer):
    server.users = (901,)
    start = local(2027, 1, 8, 9, 0)
    await tick(hass, freezer, start)
    entry = await add(hass)
    refuse_http(server, lambda request: True)
    before = len(server.logins)
    freezer.move_to(start + timedelta(minutes=15))  # the token is older than a minute now
    await refresh(hass, entry)
    assert len(server.logins) - before <= 2, server.logins[before:]


# --- 2. only rejected credentials stop the setup for good


@pytest.mark.parametrize("answer", ["maintenance_page", 400, 404, 501])
async def test_login_failure_that_is_no_rejection_retries_the_setup(hass, server, aioclient_mock, answer):
    server.users = (901,)
    entry = single_school_entry(hass)
    if answer == "maintenance_page":
        aioclient_mock._mocks.insert(0, AiohttpClientMockResponse(
            "post", URL(f"{BASE}/api/login"), text="<html>Wartungsarbeiten</html>",
            headers={"Content-Type": "text/html"},
        ))
    else:
        server.login = lambda body: (answer, {})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_flows(hass)


# --- 3. an unclear device refusal keeps the remembered device


@pytest.mark.parametrize("status", [400, 403, 404])
async def test_unclear_device_refusal_keeps_the_device(hass, server, status):
    server.users, server.two_factor = (901,), {901: "1"}
    entry = await add_with_codes(hass, server, "1")
    device = entry.data["schools"][0]["device"]
    server.devices.clear()
    server.device_status = status
    await reload(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.data["schools"][0].get("device") == device
    assert not reauth_flows(hass)


async def test_unclear_device_refusal_keeps_a_single_sign_on_entry(hass, server):
    server.users = (901,)
    entry = await add_sso(hass, server)
    device = entry.data["schools"][0]["device"]
    server.devices.clear()
    server.device_status = 400
    await reload(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.data["schools"][0].get("device") == device
    assert not reauth_flows(hass)


async def test_device_refused_again_and_again_asks_for_a_new_sign_in(hass, server):
    server.users = (901,)
    entry = await add_sso(hass, server)
    device = entry.data["schools"][0]["device"]
    server.devices.clear()
    server.device_status = 403
    for _ in range(integration.DEVICE_REFUSALS_BEFORE_REAUTH - 1):
        await reload(hass, entry)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert not reauth_flows(hass)
    await reload(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert reauth_flows(hass)
    # The device stays: if the refusal was temporary, signing in again is not lost work.
    assert entry.data["schools"][0].get("device") == device
    assert not server.logins  # never a password login for a single sign-on entry


# --- 4. an HTTP 401 on an optional read is an ended session, not a refusal


async def test_http_401_on_teacher_timetable_keeps_it_and_asks_again(hass, server):
    server.users = (901,)
    server.teachers[901] = [{"id": 55, "firstname": "Tina", "lastname": "Lehrer"}]

    def lessons(uid, req):
        if "teacher" not in req["parameters"]:
            return None
        return [{"date": dt_util.now().date().isoformat(), "classHour": {"id": 1, "number": "1"},
                 "type": "regularLesson", "actualLesson": {"subject": {"name": "Physik"}, "teachers": []}}]

    server.handlers["get-actual-lessons"] = lessons
    entry = await add(hass)
    c = coordinator(hass, entry)
    assert c.data["teachers"]["teacher_1_55"]["schedule"]
    refusal = refuse_http(server, lambda request: "teacher" in (request.get("parameters") or {}))
    await refresh(hass, entry)
    teacher = c.data["teachers"]["teacher_1_55"]
    assert teacher["status"] == "no_session" and teacher["schedule"]
    refusal["on"] = False
    asked = len([r for _, r in server.calls if "teacher" in (r.get("parameters") or {})])
    await refresh(hass, entry)
    assert len([r for _, r in server.calls if "teacher" in (r.get("parameters") or {})]) > asked
    assert c.data["teachers"]["teacher_1_55"]["status"] == "ok"


async def test_http_401_on_sick_notes_keeps_them_and_asks_again(hass, server):
    server.users = (901,)
    server.handlers.update({"get-active-modules": active("classbook", "sick"), "poqa": sick_notes,
                            "get-unexcused-sick-notes": unexcused})
    entry = await add(hass)
    await enable(hass, entry, include_sick_notes=True)
    c = coordinator(hass, entry)
    sick = er.async_get(hass).async_get_entity_id("binary_sensor", DOMAIN, "schulmanager_sick_today_101")
    assert hass.states.get(sick).state == "on"
    refusal = refuse_http(server, lambda request: request.get("moduleName") == "sick")

    def age():
        for cached in c.sensitive._cache.values():
            cached["fetched"] -= timedelta(hours=2)

    age()
    await refresh(hass, entry)
    assert c.data["sensitive"]["status"]["sick_notes"][1] != "access_denied"
    assert hass.states.get(sick).state == "on"
    refusal["on"] = False
    asked = len([r for _, r in server.calls if r.get("moduleName") == "sick"])
    age()
    await refresh(hass, entry)
    assert len([r for _, r in server.calls if r.get("moduleName") == "sick"]) > asked
    assert c.data["sensitive"]["status"]["sick_notes"][1] == "available"


# --- 6. a module missing from the module list is probed, and gets entities once it delivers


def count_reloads(hass, monkeypatch):
    reloads = []
    original = hass.config_entries.async_schedule_reload

    def spy(entry_id):
        reloads.append(entry_id)
        original(entry_id)

    monkeypatch.setattr(hass.config_entries, "async_schedule_reload", spy)
    return reloads


async def test_unlisted_sick_module_that_delivers_gets_its_entities(hass, server, monkeypatch):
    server.users = (901,)  # the simulated school lists only "classbook"
    server.handlers.update({"poqa": sick_notes, "get-unexcused-sick-notes": unexcused})
    entry = await add(hass)
    reloads = count_reloads(hass, monkeypatch)
    await enable(hass, entry, include_sick_notes=True)  # reloads for the option, then once more
    await hass.async_block_till_done()
    assert len(reloads) == 1
    sick = er.async_get(hass).async_get_entity_id("binary_sensor", DOMAIN, "schulmanager_sick_today_101")
    assert sick is not None and hass.states.get(sick).state == "on"
    await refresh(hass, entry)
    await hass.async_block_till_done()
    assert len(reloads) == 1


async def test_unlisted_meeting_modules_that_deliver_get_their_entities(hass, server, monkeypatch):
    server.answers.update(answers(dt_util.now()))  # the school lists only "classbook"
    reloads = count_reloads(hass, monkeypatch)
    entry = await add(hass)
    await hass.async_block_till_done()
    assert reloads == [entry.entry_id]  # one reload for all modules of both schools
    assert entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_101") is not None
    assert entity_id(hass, "calendar", "schulmanager_parent_teacher_meetings_202") is not None
    await entry.runtime_data.meetings.async_refresh(force=True)
    await hass.async_block_till_done()
    assert len(reloads) == 1


async def test_unlisted_school_calendar_that_delivers_gets_its_entity(hass, server, freezer, monkeypatch):
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("Europe/Berlin")
    server.users = (901,)
    server.handlers["get-events-for-user"] = lambda uid, req: CALENDAR
    reloads = count_reloads(hass, monkeypatch)
    entry = await add(hass)
    await hass.async_block_till_done()
    assert reloads == [entry.entry_id]
    assert entity_id(hass, "calendar", "schulmanager_school_calendar_101") is not None


# --- 7. new class book entries: the event carries no names and no text


async def test_classbook_event_has_no_names_teacher_or_text(hass, server):
    secret = "PRIVATE-ENTRY-TEXT"
    entries = [{"date": dt_util.now().date().isoformat(), "text": "Alt", "teacher": {"lastname": "Meier"}}]
    server.users = (901,)
    server.handlers.update({
        "get-current-term": lambda uid, req: {"id": 77, "start": "2026-08-01", "end": "2027-07-31"},
        "get-entry-statistics": lambda uid, req: [{"name": "Lob", "entries": list(entries)}],
    })
    entry = await add(hass)
    events = []
    hass.bus.async_listen("schulmanager_online_classbook_new", events.append)
    await enable(hass, entry, include_classbook=True)
    entries.append({"date": dt_util.now().date().isoformat(), "text": secret,
                    "teacher": {"firstname": "Eva", "lastname": "Meier"}})
    c = coordinator(hass, entry)
    for cached in c.sensitive._cache.values():
        cached["fetched"] -= timedelta(hours=2)
    await refresh(hass, entry)
    assert len(events) == 1
    data = events[0].data
    assert set(data) == {"student_id", "entry_id", "date", "type", "subject"}
    assert data["student_id"] == 101 and data["type"] == "Lob"
    assert secret not in str(data) and "Meier" not in str(data) and "Anna" not in str(data)


# --- 9. teacher entities are no legacy student entities


TEACHER = [{"id": 55, "firstname": "Tina", "lastname": "Lehrer"}]


async def test_teacher_entities_cause_no_legacy_warning(hass, server, caplog):
    server.users = (901,)
    server.teachers[901] = TEACHER
    entry = await add(hass)
    assert er.async_get(hass).async_get_entity_id("calendar", DOMAIN, "schulmanager_schedule_teacher_1_55")
    caplog.set_level(logging.WARNING)
    await reload(hass, entry)
    assert "could not be assigned" not in caplog.text


async def test_teacher_entity_does_not_withhold_a_student(hass):
    entry = single_school_entry(hass)
    # A teacher whose ID equals a student's ID at another school.
    er.async_get(hass).async_get_or_create(
        "calendar", DOMAIN, "schulmanager_schedule_teacher_1_202", config_entry=entry,
    )
    students = [{"id": 202, "_institution_id": 2}]
    kept = integration._resolve_student_owners(hass, entry, students, incomplete=True)
    assert [s["id"] for s in kept] == [202]


# --- 10. no blocking file system calls in the event loop


async def test_file_checks_run_outside_the_event_loop(
    hass, tmp_path, monkeypatch, enable_custom_integrations
):
    hass.config.config_dir = str(tmp_path)
    old = tmp_path / "www" / "schulmanager-schedule-card.js"
    old.parent.mkdir(parents=True)
    old.write_text("class SchulmanagerScheduleCard {}")
    seen = []
    for name in ("is_file", "read_text", "unlink"):
        original = getattr(pathlib.Path, name)

        def spy(self, *args, _original=original, _name=name, **kwargs):
            if "schulmanager" in str(self):
                try:
                    asyncio.get_running_loop()
                    seen.append((_name, "loop"))
                except RuntimeError:
                    seen.append((_name, "executor"))
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(pathlib.Path, name, spy)
    hass.config.components.add("frontend")
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with patch("homeassistant.components.frontend.add_extra_js_url"):
        await integration._register_custom_cards(hass)
    observed = list(seen)
    assert {name for name, _ in observed} == {"is_file", "read_text", "unlink"}
    assert {where for _, where in observed} == {"executor"}, observed
    assert not old.exists()


# --- 13. a school that failed at setup is probed with a growing gap


async def test_pending_school_is_probed_with_backoff(hass, server, freezer):
    start = local(2027, 1, 8, 9, 0)
    await tick(hass, freezer, start)
    entry = await add(hass)
    server.down_users = {902}
    await reload(hass, entry)
    assert coordinator(hass, entry).pending_school_ids == {2}
    before = len(server.logins)
    for step in range(1, 13):  # every 15 minutes for three hours
        freezer.move_to(start + timedelta(minutes=15 * step))
        await refresh(hass, entry)
    probes = [b for b in server.logins[before:] if b.get("userId") == 902]
    assert 3 <= len(probes) <= 5, len(probes)  # 15, 30, 60 and 120 minutes after the start
    server.down_users = set()
    freezer.move_to(start + timedelta(hours=5))
    await refresh(hass, entry)
    await hass.async_block_till_done()
    assert coordinator(hass, entry).pending_school_ids == set()
