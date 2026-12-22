"""Entity naming, the minute clock, module availability changes and blocked networks.

Synthetic data only, against the simulated server of test_http.
"""
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from test_accounts import configure, reauth_flows, start
from test_http import DOMAIN, add, coordinator, server  # noqa: F401


def single_school_entry(hass, **school):
    entry = MockConfigEntry(domain=DOMAIN, data={
        "email": "a@example.com", "password": "old",
        "schools": [{"id": 1, "name": "Schule 1", **school}],
    })
    entry.add_to_hass(hass)
    return entry


def issues(hass):
    return {i.issue_id: i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN}


def local(*args):
    return datetime(*args, tzinfo=dt_util.get_default_time_zone())


async def tick(hass, freezer, when):
    freezer.move_to(when)
    async_fire_time_changed(hass, when)
    await hass.async_block_till_done()


# --- A. entity naming


async def test_fresh_entry_gets_short_entity_ids_and_names(hass, server):
    server.users = (901,)
    entry = await add(hass)
    registry = er.async_get(hass)
    ids = {e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    for entity_id in ("sensor.anna_test_school_start", "sensor.anna_test_lessons_today",
                      "sensor.anna_test_homework_overview", "calendar.anna_test_lessons",
                      "todo.anna_test_homework_list", "sensor.schulmanager_online_unread_letters"):
        assert entity_id in ids, sorted(ids)
    # The student's name appears once, from the device, never doubled.
    assert not [i for i in ids if i.count("anna") > 1 or "schulmanager_anna" in i]
    state = hass.states.get("sensor.anna_test_school_start")
    assert state.attributes["friendly_name"] == "Anna Test School Start"
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "101"), entry.entry_id)
    assert device.name == "Anna Test"


async def test_upgrade_keeps_existing_entity_ids(hass, server):
    server.users = (901,)
    entry = single_school_entry(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "101")}, name="Schulmanager - Anna Test",
    )
    registry = er.async_get(hass)
    old = {
        ("sensor", "schulmanager_school_start_101"): "sensor.kinderzimmer_anna_schulmanager_anna_test_school_start_anna_test",
        ("sensor", "schulmanager_lessons_today_101"): "sensor.lessons_today_anna_test",
        ("calendar", "schulmanager_schedule_101"): "calendar.lessons_anna_test",
        ("todo", "schulmanager_homework_todo_101"): "todo.homework_list_anna_test",
    }
    for (domain, unique_id), entity_id in old.items():
        registry.async_get_or_create(
            domain, DOMAIN, unique_id, config_entry=entry, device_id=device.id,
            suggested_object_id=entity_id.split(".", 1)[1],
        )
        assert registry.async_get_entity_id(domain, DOMAIN, unique_id) == entity_id

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    for (domain, unique_id), entity_id in old.items():
        assert registry.async_get_entity_id(domain, DOMAIN, unique_id) == entity_id
        assert hass.states.get(entity_id) is not None, entity_id
    # Friendly names follow the device name; the device name no longer repeats "Schulmanager".
    assert devices.async_get(device.id).name == "Anna Test"
    assert hass.states.get(old[("sensor", "schulmanager_school_start_101")]).attributes[
        "friendly_name"] == "Anna Test School Start"


# --- B. time-dependent sensors follow the clock between polls


async def test_lessons_follow_the_clock_without_requests(hass, server, freezer, aioclient_mock):
    server.users = (901,)
    # Friday; Anna's first period is 07:30-10:00 every weekday. The server is polled
    # every 15 minutes; each step below stays inside one poll interval.
    await tick(hass, freezer, local(2027, 1, 8, 7, 20))
    await add(hass)
    current = "sensor.anna_test_current_lesson"
    today = "sensor.anna_test_lessons_today"
    assert hass.states.get(current).state == "No current lesson"
    assert hass.states.get(today).state == "1"

    calls = aioclient_mock.call_count
    await tick(hass, freezer, local(2027, 1, 8, 7, 31))
    assert hass.states.get(current).state == "M in 1"
    assert aioclient_mock.call_count == calls  # the clock, not a poll

    await tick(hass, freezer, local(2027, 1, 8, 23, 58))  # a poll runs here
    assert hass.states.get(today).state == "1"
    calls = aioclient_mock.call_count
    # Saturday, right after midnight: no lessons today any more, without a request.
    await tick(hass, freezer, local(2027, 1, 9, 0, 0, 5))
    assert hass.states.get(today).state == "0"
    assert hass.states.get(current).state == "No current lesson"
    assert aioclient_mock.call_count == calls


# --- C. module availability


def with_active_modules(server, names):
    """Let the simulated school answer get-active-modules with these names."""
    original = server.call

    def call(uid, body):
        status, answer = original(uid, body)
        for request, result in zip(body["requests"], answer["results"]):
            if request.get("endpointName") == "get-active-modules" and result.get("status") == 200:
                result["data"] = [{"name": name} for name in names]
        return status, answer

    server.call = call


def with_settings(server, settings):
    """Let the simulated school answer get-settings with this map."""
    original = server.call

    def call(uid, body):
        status, answer = original(uid, body)
        for request, result in zip(body["requests"], answer["results"]):
            if request.get("endpointName") == "get-settings" and result.get("status") == 200:
                result["data"] = settings
        return status, answer

    server.call = call


async def test_not_released_grades_stay_available_and_say_why(hass, server):
    server.users = (901,)
    with_active_modules(server, ["classbook", "grades"])
    with_settings(server, {"grades": {
        "gradesAreVisibleForParents": False, "finalGradesAreVisibleForParents": False}})
    entry = single_school_entry(hass)
    hass.config_entries.async_update_entry(entry, options={"include_grades": True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.anna_test_grades_overview")
    assert state.state == "0"
    assert state.attributes["availability"] == "not_released"


async def test_module_missing_from_the_list_keeps_homework(hass, server, freezer):
    """The module list alone never drops homework: it is still requested.

    Only a refusal of a module the list does not name makes it ``not_active``; its
    entities stay, available with the empty value, and nothing is reloaded.
    """
    server.users = (901,)
    await tick(hass, freezer, local(2027, 1, 8, 9, 0))
    entry = await add(hass)
    first = coordinator(hass, entry)
    overview = "sensor.anna_test_homework_overview"
    assert hass.states.get(overview).state == "1"

    with_active_modules(server, [])
    freezer.move_to(local(2027, 1, 8, 10, 30))  # module status is re-read after an hour
    await first.async_refresh(); await hass.async_block_till_done()
    homework = first.data["students"][101]["_sources"]["homework"]
    assert (homework["status"], homework["availability"]) == ("ok", "available")
    assert hass.states.get(overview).state == "1"

    server.blocked = {"get-homework"}
    freezer.move_to(local(2027, 1, 8, 10, 45))
    await first.async_refresh(); await hass.async_block_till_done()
    homework = first.data["students"][101]["_sources"]["homework"]
    assert (homework["status"], homework["availability"]) == ("unavailable", "not_active")
    assert hass.states.get(overview).state == "0"
    assert coordinator(hass, entry) is first and entry.state is ConfigEntryState.LOADED


async def test_refused_availability_reads_never_log_in(hass, server, freezer):
    server.users = (901,)
    server.blocked = {"get-active-modules", "get-settings"}
    await tick(hass, freezer, local(2027, 1, 8, 9, 0))
    entry = await add(hass)
    # A long session: no login is due for the token's age, only for a refusal.
    for api in hass.data[DOMAIN][entry.entry_id]["api_instances"].values():
        api.token_expires = datetime.now() + timedelta(hours=10)
    logins = len(server.logins)
    for hour in (11, 13):
        freezer.move_to(local(2027, 1, 8, hour, 0))
        await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert len(server.logins) == logins
    assert hass.states.get("sensor.anna_test_homework_overview").state == "1"


# --- E. the school blocks logins from this network


def block_network(server, *, device=False):
    login, device_login = server.login, server.device_login
    server.network_blocked = True

    def blocked(original):
        def answer(body):
            if server.network_blocked:
                return 403, {"untrustedNetwork": True}
            return original(body)
        return answer

    server.login = blocked(login)
    if device:
        server.device_login = blocked(device_login)


async def test_config_flow_names_the_blocked_network(hass, server):
    block_network(server)
    result = await start(hass)
    assert result["errors"] == {"base": "untrusted_network"}


async def test_blocked_network_at_startup_retries_with_a_repair_issue(hass, server):
    server.users = (901,)
    server.devices = {"dev1": 901}
    entry = single_school_entry(hass, device={"id": "dev1"})
    block_network(server, device=True)
    await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_flows(hass)
    assert [i.translation_key for i in issues(hass).values()] == ["school_untrusted_network"]
    # The remembered device is kept: it is not the device that was refused.
    assert entry.data["schools"][0]["device"] == {"id": "dev1"}


async def test_blocked_network_while_running(hass, server, freezer):
    server.users = (901,)
    await tick(hass, freezer, local(2027, 1, 8, 9, 0))
    entry = await add(hass)
    block_network(server)
    for api in hass.data[DOMAIN][entry.entry_id]["api_instances"].values():
        api.token = None
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert not reauth_flows(hass)
    assert [i.translation_key for i in issues(hass).values()] == ["school_untrusted_network"]
    assert entry.state is ConfigEntryState.LOADED
    server.network_blocked = False
    # No login is sent for an hour after the refusal; the next one clears the issue.
    freezer.move_to(local(2027, 1, 8, 10, 1))
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert issues(hass) == {}
    assert coordinator(hass, entry).last_update_success


async def test_blocked_network_in_reauth_shows_the_dedicated_error(hass, server):
    server.users = (901,)
    entry = await add(hass)
    block_network(server)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    result = await configure(hass, flow, {"password": "old"})
    assert result["errors"] == {"base": "untrusted_network"}
