"""Two-factor login, partly working accounts, upgrades and per-school data."""
from datetime import timedelta

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from test_http import DOMAIN, add, coordinator, ids, server  # noqa: F401

LOGIN = {"email": "a@example.com", "password": "old"}


async def configure(hass, result, data):
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def start(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await configure(hass, result, {"next_step_id": "credentials"})
    return await configure(hass, result, dict(LOGIN))


async def add_with_codes(hass, server, *codes):
    result = await start(hass)
    for code in codes:
        assert result["step_id"] == "two_factor", result
        result = await configure(hass, result, {"code": code})
    assert result["step_id"] == "options", result
    return (await configure(hass, result, {}))["result"]


def reauth_flows(hass):
    return [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == "reauth"]


# --- two-factor login

async def test_single_school_with_code_then_device(hass, server):
    server.users, server.two_factor = (901,), {901: "123456"}
    result = await start(hass)
    assert result["step_id"] == "two_factor"
    result = await configure(hass, result, {"code": "000000"})
    assert result["errors"] == {"base": "invalid_code"}
    result = await configure(hass, result, {"code": " 123456 "})
    entry = (await configure(hass, result, {}))["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["schools"][0]["device"]["id"] in server.devices

    # Restart and expired session use the device: no password login, no new e-mail.
    server.logins.clear()
    await hass.config_entries.async_reload(entry.entry_id)
    server.expired = {901}
    await coordinator(hass, entry).async_refresh()
    assert coordinator(hass, entry).last_update_success
    assert server.logins == [] and len(server.device_logins) >= 2
    assert not reauth_flows(hass)


async def test_two_schools_ask_one_after_the_other(hass, server):
    server.two_factor = {901: "111111", 902: "222222"}
    result = await start(hass)
    assert result["description_placeholders"]["account"] == "S901"
    assert {b.get("userId") for b in server.logins} == {None, 901}  # no code sent for 902 yet
    result = await configure(hass, result, {"code": "111111"})
    assert result["description_placeholders"]["account"] == "S902"
    result = await configure(hass, result, {"code": "222222"})
    entry = (await configure(hass, result, {}))["result"]
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}
    assert len({s["device"]["id"] for s in entry.data["schools"]}) == 2


@pytest.mark.parametrize("users", [(901,), (901, 902)])
async def test_revoked_device_asks_for_a_new_code_and_keeps_entities(hass, server, users):
    server.users, server.two_factor = users, {901: "123456"}
    entry = await add_with_codes(hass, server, "123456"); before = ids(hass, entry)
    server.devices.clear(); server.expired = set(users); server.logins.clear()
    for _ in range(3):
        await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert len([b for b in server.logins if b.get("userId") in (None, 901)]) == 1  # one e-mail at most
    flows = reauth_flows(hass); assert len(flows) == 1
    result = await configure(hass, flows[0], {})  # password stays
    assert result["step_id"] == "two_factor"
    result = await configure(hass, result, {"code": "123456"})
    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED and entry.data["password"] == "old"
    assert ids(hass, entry) == before and not reauth_flows(hass)


async def test_two_factor_enabled_later(hass, server):
    server.users = (901,)
    entry = await add(hass); server.two_factor = {901: "123456"}
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    result = await configure(hass, reauth_flows(hass)[0], {})
    result = await configure(hass, result, {"code": "123456"})
    assert result["reason"] == "reauth_successful" and entry.state is ConfigEntryState.LOADED


async def test_removing_the_entry_removes_the_device(hass, server):
    server.users, server.two_factor = (901,), {901: "123456"}
    entry = await add_with_codes(hass, server, "123456"); server.logins.clear()
    device = entry.data["schools"][0]["device"]["id"]
    await hass.config_entries.async_remove(entry.entry_id)
    assert server.deleted == [device] and server.logins == []


async def test_new_password_is_really_checked_despite_device(hass, server):
    server.users, server.two_factor = (901,), {901: "123456"}
    entry = await add_with_codes(hass, server, "123456"); old = entry.data["schools"][0]["device"]["id"]
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    result = await configure(hass, flow, {"password": "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    server.password = "new"
    result = await configure(hass, result, {"password": "new"})
    result = await configure(hass, result, {"code": "123456"})
    assert result["reason"] == "reconfigure_successful" and entry.data["password"] == "new"
    assert server.deleted == [old]


# --- one school fails, the other works

async def test_school_with_other_password_is_named(hass, server):
    server.passwords = {902: "other"}
    entry = await add(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert set(coordinator(hass, entry).data["students"]) == {101}
    issues = [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]
    assert [i.translation_placeholders for i in issues] == [{"school": "S902"}]
    assert not reauth_flows(hass)
    server.passwords = {}
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}
    assert not [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]


async def test_school_down_during_setup_is_added_later(hass, server):
    server.down_users = {902}
    entry = await add(hass)
    assert set(coordinator(hass, entry).data["students"]) == {101}
    server.down_users = set()
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}


async def test_reconfigure_finds_a_new_school(hass, server):
    server.users = (901,)
    entry = await add(hass); before = ids(hass, entry); server.users = (901, 902)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    result = await configure(hass, flow, {})
    assert result["reason"] == "reconfigure_successful"
    assert set(coordinator(hass, entry).data["students"]) == {101, 202} and before <= ids(hass, entry)


async def test_same_student_id_at_two_schools(hass, server):
    server.students[902]["id"] = 101
    entry = await add(hass)
    data = coordinator(hass, entry).data["students"]
    assert {k: v["info"]["firstname"] for k, v in data.items()} == {"1-101": "Anna", "2-101": "Ben"}
    first = ids(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert ids(hass, entry) == first
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 3  # portal and two children


# --- upgrade from older versions

def old_entry(hass, version=1, schools=({"id": 1, "name": "Schule 1"},)):
    entry = MockConfigEntry(domain=DOMAIN, version=version, data={**LOGIN, "schools": list(schools)})
    entry.add_to_hass(hass)
    return entry


def old_entity(hass, entry, domain, unique_id, student=None):
    device = student and dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, str(student))})
    return er.async_get(hass).async_get_or_create(
        domain, DOMAIN, unique_id, config_entry=entry, device_id=device and device.id).entity_id


@pytest.mark.parametrize("version", [1, 2, 3])
@pytest.mark.parametrize("device", [True, False])
async def test_upgrade_keeps_entities_of_a_name_with_apostrophe(hass, server, version, device):
    server.users = (901,); server.students[901].update(firstname="Zoë", lastname="O'Neil-Test")
    entry = old_entry(hass, version); sid = 101 if device else None
    sensor = old_entity(hass, entry, "sensor", "schulmanager_lessons_today_zoë_o'neil_test", sid)
    calendar = old_entity(hass, entry, "calendar", "schulmanager_schedule_zoë_oneil_test", sid)
    assert await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get(sensor).unique_id == "schulmanager_lessons_today_101"
    assert registry.async_get(calendar).unique_id == "schulmanager_schedule_101"
    assert entry.version == 3 and hass.states.get(sensor).state not in ("unavailable", "unknown")


async def test_upgrade_is_never_blocked(hass, server):
    """Same name at two schools, a child that left, and an ID that is already taken."""
    for uid in (901, 902):
        server.students[uid].update(firstname="Kim", lastname="Test")
    entry = old_entry(hass, 1, [{"id": 1, "name": "Schule 1"}, {"id": 2, "name": "Schule 2"}])
    unclear = old_entity(hass, entry, "sensor", "schulmanager_lessons_today_kim_test")
    known = old_entity(hass, entry, "calendar", "schulmanager_schedule_kim_test", 202)
    left = old_entity(hass, entry, "sensor", "schulmanager_lessons_today_old_child", 999)
    old_entity(hass, entry, "sensor", "schulmanager_lesson_next_101", 101)
    taken = old_entity(hass, entry, "sensor", "schulmanager_lesson_next_kim_test", 101)
    assert await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert registry.async_get(known).unique_id == "schulmanager_schedule_202"
    assert registry.async_get(left).unique_id == "schulmanager_lessons_today_999"
    assert registry.async_get(unclear).unique_id == "schulmanager_lessons_today_kim_test"
    assert registry.async_get(taken).unique_id == "schulmanager_lesson_next_kim_test"
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}


async def test_entry_without_school_list(hass, server):
    server.users = (901,)
    entry = MockConfigEntry(domain=DOMAIN, version=1, data=dict(LOGIN)); entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert set(coordinator(hass, entry).data["students"]) == {101}


# --- data

async def test_unread_counts_per_school(hass, server):
    entry = await add(hass)
    states = {s.entity_id: s.state for s in hass.states.async_all("sensor") if "unread" in s.entity_id}
    assert sorted(states.values()) == ["1", "1", "2", "2"], states


async def test_homework_list_remembers_ticked_items(hass, server):
    server.users = (901,)
    entry = await add(hass)
    entity = hass.states.async_all("todo")[0]
    assert entity.state == "1"
    items = await hass.services.async_call("todo", "get_items", {"entity_id": entity.entity_id}, blocking=True, return_response=True)
    uid = items[entity.entity_id]["items"][0]["uid"]
    await hass.services.async_call("todo", "update_item", {"entity_id": entity.entity_id, "item": uid, "status": "completed"}, blocking=True)
    assert hass.states.get(entity.entity_id).state == "0"
    await coordinator(hass, entry).async_refresh()
    assert hass.states.get(entity.entity_id).state == "0"
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5)); await hass.async_block_till_done()
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert hass.states.get(entity.entity_id).state == "0"


async def test_failed_module_is_unavailable_not_empty(hass, server):
    server.users, server.blocked = (901,), {"get-homework", "count-new-messages"}
    entry = await add(hass)
    entities = ids(hass, entry)
    assert not any("homework" in e or "unread_messages" in e for e in entities)
    assert any("unread_letters" in e for e in entities)
