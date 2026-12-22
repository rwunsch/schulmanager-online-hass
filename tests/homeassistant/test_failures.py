"""Several things going wrong at once: nothing may be lost and no login may be repeated."""
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir

from test_accounts import add_with_codes, configure, old_entity, old_entry, reauth_flows
from test_http import DOMAIN, add, coordinator, ids, server  # noqa: F401


async def reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()


async def reconfigure(hass, entry, password=None):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    return await configure(hass, flow, {"password": password} if password else {})


def devices(entry):
    return {s["id"]: s.get("device", {}).get("id") for s in entry.data["schools"]}


def issues(hass):
    return [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]


@pytest.mark.parametrize("problem", ["code", "password"])
async def test_rejected_login_is_not_repeated_while_other_school_is_down(hass, server, problem):
    entry = await add(hass)
    if problem == "code":
        server.two_factor = {901: "111111"}
    else:
        server.passwords = {901: "other"}
    server.down_users = {902}; server.logins.clear()
    await reload(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR and len(reauth_flows(hass)) == 1
    assert len([b for b in server.logins if b.get("userId") == 901]) == 1


async def test_code_is_requested_once_across_restarts(hass, server):
    entry = await add(hass); server.two_factor = {901: "111111"}; server.logins.clear()
    for _ in range(3):
        await reload(hass, entry)
    assert len([b for b in server.logins if b.get("userId") == 901]) == 1
    assert set(coordinator(hass, entry).data["students"]) == {202}
    result = await configure(hass, reauth_flows(hass)[0], {})
    result = await configure(hass, result, {"code": "111111"})
    assert result["reason"] == "reauth_successful"
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}
    assert not any("needs_code" in s for s in entry.data["schools"])


async def test_single_school_code_is_requested_once_across_restarts(hass, server):
    server.users, server.two_factor = (901,), {901: "1"}
    entry = await add_with_codes(hass, server, "1")
    server.devices.clear(); server.expired = {901}; server.logins.clear()
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    await reload(hass, entry); await reload(hass, entry)
    assert len(server.logins) == 1 and len(reauth_flows(hass)) == 1


async def test_reconfigure_never_changes_the_id_of_a_stored_school(hass, server):
    server.users = (901,)
    entry = await add(hass); before, stored = ids(hass, entry), entry.data["schools"]
    server.users, server.down_users = (901, 902), {901}
    result = await reconfigure(hass, entry)
    assert result["errors"] == {"base": "cannot_connect"} and entry.data["schools"] == stored
    server.down_users = set()
    result = await configure(hass, result, {})
    assert result["reason"] == "reconfigure_successful"
    assert [s["id"] for s in entry.data["schools"]] == [1, 2] and before <= ids(hass, entry)


@pytest.mark.parametrize("version", [1, 2, 3])
async def test_upgrade_shows_the_working_school_when_the_other_rejects_the_login(hass, server, version):
    server.passwords = {902: "other"}
    entry = old_entry(hass, version, [{"id": 1, "user_id": 901, "name": "S1"}, {"id": 2, "user_id": 902, "name": "S2"}])
    sensor = old_entity(hass, entry, "sensor", "schulmanager_lessons_today_anna_test", 101)
    assert await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert set(coordinator(hass, entry).data["students"]) == {101}
    assert hass.states.get(sensor).state != "unavailable"


@pytest.mark.parametrize("trouble", ["down", "password"])
async def test_new_password_keeps_the_device_of_a_failing_school(hass, server, trouble):
    server.two_factor = {902: "2"}
    entry = await add_with_codes(hass, server, "2"); before = devices(entry)
    server.password = "new"
    if trouble == "down":
        server.down_users = {902}
    else:
        server.passwords = {902: "old"}
    assert (await reconfigure(hass, entry, "new"))["reason"] == "reconfigure_successful"
    assert devices(entry) == before
    server.down_users = set(); await reload(hass, entry)
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}


async def test_closed_dialog_changes_nothing(hass, server):
    server.two_factor = {901: "1", 902: "2"}
    entry = await add_with_codes(hass, server, "1", "2"); before = devices(entry)
    server.password = "new"
    result = await reconfigure(hass, entry, "new")
    result = await configure(hass, result, {"code": "1"})
    hass.config_entries.flow.async_abort(result["flow_id"])
    assert server.deleted == [] and devices(entry) == before and entry.data["password"] == "old"
    await reload(hass, entry)
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}


async def test_renewed_devices_survive_a_dialog(hass, server):
    server.two_factor = {901: "1", 902: "2"}
    entry = await add_with_codes(hass, server, "1", "2"); server.rotate = True
    del server.devices[devices(entry)[2]]
    result = await reconfigure(hass, entry)
    assert result["step_id"] == "two_factor"
    assert devices(entry)[1] in server.devices          # stored although the dialog is open
    next(iter(hass.data[DOMAIN][entry.entry_id]["api_instances"].values())).user_device = {"id": devices(entry)[1]}
    server.expired = {901}
    await coordinator(hass, entry).async_refresh()      # renewed once more meanwhile
    result = await configure(hass, result, {"code": "2"})
    assert result["reason"] == "reconfigure_successful"
    assert set(devices(entry).values()) == set(server.devices)


async def test_code_needed_while_the_other_school_has_no_children(hass, server):
    server.two_factor = {902: "2"}
    entry = await add_with_codes(hass, server, "2")
    server.students[901] = None; server.devices.clear()
    await reload(hass, entry)
    assert len(reauth_flows(hass)) == 1


async def test_reconfigure_finds_new_school_despite_device(hass, server):
    server.users, server.two_factor = (901,), {901: "1"}
    entry = await add_with_codes(hass, server, "1"); server.users = (901, 902)
    result = await configure(hass, await reconfigure(hass, entry), {"code": "1"})
    assert result["reason"] == "reconfigure_successful" and [s["id"] for s in entry.data["schools"]] == [1, 2]
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}


async def test_login_without_institution_id(hass, server):
    server.users, server.no_institution = (901,), True
    entry = await add(hass)
    assert entry.state is ConfigEntryState.LOADED
    await reload(hass, entry)
    assert set(coordinator(hass, entry).data["students"]) == {101}
    assert server.logins[-1]["institutionId"] is None


async def test_unusual_device_rejection_is_no_dead_end(hass, server):
    # A 403 counts as a rejected device only with an explicit answer (see test_review_b3).
    server.users, server.two_factor, server.device_status = (901,), {901: "1"}, 403
    server.device_body = {"error": "Invalid device"}
    entry = await add_with_codes(hass, server, "1"); server.devices.clear()
    await reload(hass, entry)
    result = await configure(hass, reauth_flows(hass)[0], {})
    assert (await configure(hass, result, {"code": "1"}))["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED


async def test_notice_disappears_with_the_school(hass, server):
    server.passwords = {902: "other"}
    entry = await add(hass); assert len(issues(hass)) == 1
    server.users = (901,)
    assert (await reconfigure(hass, entry))["reason"] == "reconfigure_successful"
    assert issues(hass) == []
