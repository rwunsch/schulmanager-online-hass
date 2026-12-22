"""Single sign-on (experimental): device from the pasted address, never a password login."""
import base64
import json
import logging
from urllib.parse import quote

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.schulmanager_online.api import SchulmanagerAPI, SchulmanagerAuthError
from custom_components.schulmanager_online.sso import InvalidSsoUrl, is_sso_entry, parse_user_device
from test_http import BASE, DOMAIN, coordinator, ids, server  # noqa: F401

DEVICE = {"id": "sso-dev-1", "key": "secret-key"}


def address(device=DEVICE):
    return f"{BASE}/?mobile-app=true#userdevice={quote(json.dumps(device))}"


async def configure(hass, result, data):
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


def reauth_flows(hass):
    return [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == "reauth"]


async def add_sso(hass, server, device=DEVICE, query="schule"):
    server.devices[device["id"]] = 901
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "menu" and result["menu_options"] == ["credentials", "sso"]
    result = await configure(hass, result, {"next_step_id": "sso"})
    assert result["step_id"] == "sso"
    result = await configure(hass, result, {"school": query} if query else {})
    if query:
        assert result["step_id"] == "sso_school", result
        result = await configure(hass, result, {"school_id": "1"})
    assert result["step_id"] == "sso_url", result
    result = await configure(hass, result, {"url": address(device)})
    assert result["step_id"] == "options", result
    return (await configure(hass, result, {}))["result"]


# --- parsing --------------------------------------------------------------

@pytest.mark.parametrize("text", [
    address(),
    "  " + address() + "\n",
    f"{BASE}/#userdevice={quote(quote(json.dumps(DEVICE)))}",       # encoded twice
    f"{BASE}/#userdevice={json.dumps(DEVICE)}",                      # shown decoded
    f"{BASE}/#userdevice={base64.b64encode(json.dumps(DEVICE).encode()).decode()}",
    f"{BASE}/#userdevice={base64.urlsafe_b64encode(json.dumps(DEVICE).encode()).decode().rstrip('=')}",
    f"userdevice={quote(json.dumps(DEVICE))}",                       # fragment only
    json.dumps(DEVICE),                                              # the JSON itself
])
def test_parse_user_device_accepts_variants(text):
    assert parse_user_device(text) == DEVICE


@pytest.mark.parametrize("text", [
    "", "   ", f"{BASE}/", f"{BASE}/#userdevice=", f"{BASE}/#userdevice=%7Bbroken",
    f"{BASE}/#userdevice={quote('[1, 2]')}", f"{BASE}/#userdevice={quote('{}')}", "hello",
])
def test_parse_user_device_rejects_without_echoing_input(text):
    with pytest.raises(InvalidSsoUrl) as err:
        parse_user_device(text)
    assert "secret" not in str(err.value) and (not text.strip() or text.strip() not in str(err.value))


def test_is_sso_entry():
    assert is_sso_entry({"auth_method": "sso", "password": "x"})
    assert is_sso_entry({"password": "", "schools": [{"id": 1, "device": DEVICE}]})
    assert not is_sso_entry({"password": "pw", "schools": [{"id": 1, "device": DEVICE}]})
    assert not is_sso_entry({"password": "", "schools": [{"id": 1}]})


async def test_client_without_password_never_sends_a_password_login(hass, server):
    api = SchulmanagerAPI("", "", async_get_clientsession(hass), user_device={"id": "revoked"})
    with pytest.raises(SchulmanagerAuthError):
        await api.authenticate()
    assert server.logins == [] and len(server.device_logins) == 1
    with pytest.raises(SchulmanagerAuthError):  # no device at all: no request at all
        await SchulmanagerAPI("", "", async_get_clientsession(hass)).authenticate()
    assert server.logins == []


# --- config flow ----------------------------------------------------------

async def test_sso_setup_creates_entry_without_password(hass, server, caplog):
    caplog.set_level(logging.DEBUG)
    server.sso_probes = {1: {"get-sso-provider": "iserv", "get-vidis-idp-hint": "hint1"}}
    entry = await add_sso(hass, server)
    assert entry.title == "Schulmanager (SSO)"
    assert entry.unique_id == "sso_901"
    assert entry.data["password"] == "" and entry.data["auth_method"] == "sso"
    assert entry.data["schools"][0]["id"] == 1 and entry.data["schools"][0]["device"] == DEVICE
    assert entry.state is ConfigEntryState.LOADED and ids(hass, entry)
    assert set(coordinator(hass, entry).data["students"]) == {101}
    assert server.logins == []  # never a password login
    # Neither the pasted address nor the device key is logged.
    assert "secret-key" not in caplog.text and "userdevice" not in caplog.text.lower()


async def test_sso_links_carry_mobile_app_and_school(hass, server):
    server.devices[DEVICE["id"]] = 901
    server.sso_probes = {1: {"get-sso-provider": "iserv", "get-id-broker-kc-idp-hint": "stadtkoeln"}}
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await configure(hass, result, {"next_step_id": "sso"})
    result = await configure(hass, result, {"school": "Schule"})
    result = await configure(hass, result, {"school_id": "1"})
    links = result["description_placeholders"]["links"]
    assert f"({BASE}/oidc/1?mobile-app=true)" in links and "IServ" in links
    assert f"({BASE}/id-broker?kc_idp_hint=stadtkoeln&mobile-app=true)" in links
    assert "vidis" not in links  # probes without an answer are not offered


async def test_sso_without_school_search_shows_general_page(hass, server):
    entry = await add_sso(hass, server, query=None)
    assert entry.state is ConfigEntryState.LOADED and server.logins == []


async def test_sso_errors(hass, server):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await configure(hass, result, {"next_step_id": "sso"})
    found = await configure(hass, result, {"school": "nowhere"})
    assert found["errors"] == {"base": "no_schools_found"}
    result = await configure(hass, found, {})
    assert result["step_id"] == "sso_url"
    result = await configure(hass, result, {"url": f"{BASE}/dashboard"})
    assert result["errors"] == {"base": "invalid_sso_url"}
    result = await configure(hass, result, {"url": address({"id": "unknown"})})  # rejected device
    assert result["errors"] == {"base": "invalid_auth"}
    assert server.logins == []
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_same_sso_account_twice_is_rejected(hass, server):
    await add_sso(hass, server)
    other = {"id": "sso-dev-2", "key": "k2"}
    server.devices[other["id"]] = 901
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await configure(hass, result, {"next_step_id": "sso"})
    result = await configure(hass, result, {})
    result = await configure(hass, result, {"url": address(other)})
    assert result["type"] == "abort" and result["reason"] == "already_configured"


async def test_renewed_device_is_stored(hass, server):
    entry = await add_sso(hass, server)
    server.rotate = True
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["schools"][0]["device"] == {"id": "sso-dev-1x"}
    assert server.logins == []


# --- revoked device: reauth, never a password login -------------------------

async def test_revoked_device_at_startup_leads_to_sso_reauth(hass, server):
    server.sso_probes = {1: {"get-sso-provider": "office365"}}
    entry = await add_sso(hass, server); before = ids(hass, entry)
    server.devices.clear()
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert server.logins == []
    [flow] = reauth_flows(hass)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"])
    assert result["step_id"] == "sso_url" and "password" not in result["data_schema"].schema
    assert f"{BASE}/oidc/1?mobile-app=true" in result["description_placeholders"]["links"]
    new = {"id": "sso-dev-new", "key": "k"}
    server.devices[new["id"]] = 901
    done = await configure(hass, result, {"url": address(new)})
    assert done["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED and ids(hass, entry) == before
    assert entry.data["schools"][0]["device"] == new and entry.data["password"] == ""
    assert server.logins == []


async def test_revoked_device_while_running_leads_to_reauth(hass, server):
    entry = await add_sso(hass, server)
    server.devices.clear(); server.expired = {901}
    for api in hass.data[DOMAIN][entry.entry_id]["api_instances"].values():
        api.token = None
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    await coordinator(hass, entry).async_refresh(); await hass.async_block_till_done()
    assert reauth_flows(hass)
    assert server.logins == []
    assert "device" not in entry.data["schools"][0]  # revoked device was dropped


async def test_reauth_with_another_account_is_refused(hass, server):
    entry = await add_sso(hass, server)
    server.devices.clear()
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    [flow] = reauth_flows(hass)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"])
    server.devices["other"] = 902
    done = await configure(hass, result, {"url": address({"id": "other"})})
    assert done["reason"] == "sso_account_mismatch"
    assert entry.unique_id == "sso_901" and server.logins == []


async def test_reconfigure_sso_entry_asks_for_address(hass, server):
    entry = await add_sso(hass, server); before = ids(hass, entry)
    new = {"id": "sso-dev-3", "key": "k3"}
    server.devices[new["id"]] = 901
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    assert flow["step_id"] == "sso_url"
    done = await configure(hass, flow, {"url": address(new)})
    assert done["reason"] == "reconfigure_successful"
    assert entry.data["schools"][0]["device"] == new and ids(hass, entry) == before
    assert DEVICE["id"] in server.deleted  # the replaced device is removed from the account
    assert server.logins == []
