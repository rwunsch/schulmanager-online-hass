"""Request economy and diagnostics: bundleVersion discovery, token renewal, diagnostics.

Synthetic data only, against the simulated server of test_http. The simulated server
can enforce a bundleVersion and renew the session token like MichelFR's notes describe
(``x-new-bearer-token``); neither is verified against the live server.
"""
import base64
from datetime import datetime, timedelta
import json
import time
from unittest.mock import patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.schulmanager_online.diagnostics import async_get_config_entry_diagnostics
from test_core import local, tick, with_active_modules
from test_http import BASE, DOMAIN, Server, add, coordinator

DETECT = "custom_components.schulmanager_online.api.detect_bundle_version"


def jwt(uid, exp):
    part = base64.urlsafe_b64encode(json.dumps({"uid": uid, "exp": exp}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{part}.c2lnbmF0dXJl"


def token_user(token):
    if token.startswith("tok"):
        return int(token.removeprefix("tok"))
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["uid"]


@pytest.fixture
def infra(aioclient_mock, enable_custom_integrations):
    """test_http's server, plus a required bundleVersion and optional token renewal."""
    srv = Server()
    srv.version, srv.renew, srv.discoveries, srv.renewed = "3505280ee7", False, 0, 0

    async def detect(*_):
        srv.discoveries += 1
        return srv.version

    async def handle(method, url, data):
        headers = aioclient_mock.mock_calls[-1][3] or {}
        if url.path == "/api/login":
            status, body = srv.login(data)
            return AiohttpClientMockResponse(method, url, status=status, json=body)
        if data.get("bundleVersion") != srv.version:
            return AiohttpClientMockResponse(method, url, status=409, json={"code": "BUNDLE_VERSION_MISMATCH"})
        uid = token_user(headers["Authorization"].removeprefix("Bearer "))
        status, body = srv.call(uid, data)
        extra = {}
        if srv.renew and status == 200:
            srv.renewed += 1
            extra["x-new-bearer-token"] = jwt(uid, int(time.time()) + 3600)
        return AiohttpClientMockResponse(method, url, status=status, json=body, headers=extra)

    aioclient_mock.post(f"{BASE}/api/login", side_effect=handle)
    aioclient_mock.post(f"{BASE}/api/calls", side_effect=handle)
    aioclient_mock.get(BASE, text="<html></html>")
    with patch(DETECT, detect), patch(f"custom_components.{DOMAIN}._register_custom_cards"):
        yield srv


async def run_hours(hass, freezer, entry, hours, start):
    """Refresh every 15 minutes, like the coordinator's interval."""
    for step in range(1, hours * 4 + 1):
        freezer.move_to(start + timedelta(minutes=15 * step))
        await coordinator(hass, entry).async_refresh()
        await hass.async_block_till_done()
    assert coordinator(hass, entry).last_update_success


# --- 1. bundleVersion: discovered once per Home Assistant instance


async def test_bundle_version_is_discovered_once_in_a_day_for_two_schools(hass, infra, freezer):
    start = local(2027, 1, 11, 6, 0)
    await tick(hass, freezer, start)
    entry = await add(hass)
    assert len(hass.data[DOMAIN][entry.entry_id]["api_instances"]) == 2
    await run_hours(hass, freezer, entry, 24, start)
    # Before: once per school and hour, plus at setup.
    assert infra.discoveries == 1
    # A reload of the entry reuses the version of this instance.
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert infra.discoveries == 1


async def test_a_stale_bundle_version_triggers_exactly_one_rediscovery(hass, infra, freezer):
    start = local(2027, 1, 11, 6, 0)
    await tick(hass, freezer, start)
    entry = await add(hass)
    await run_hours(hass, freezer, entry, 2, start)
    assert infra.discoveries == 1
    infra.version = "0123456789"  # the web app was updated
    await run_hours(hass, freezer, entry, 6, start + timedelta(hours=2))
    # Both schools saw the rejection; one discovery serves both.
    assert infra.discoveries == 2
    api = next(iter(hass.data[DOMAIN][entry.entry_id]["api_instances"].values()))
    assert api.bundle_version == "0123456789" and api.bundle_version_source == "detected"
    students = coordinator(hass, entry).data["students"]
    assert all(s["_sources"]["schedule"]["status"] == "ok" for s in students.values())


# --- 8. a token renewed by the server replaces password logins


@pytest.mark.parametrize("renew", [False, True])
async def test_renewed_tokens_avoid_password_logins_for_a_day(hass, infra, freezer, renew):
    start = local(2027, 1, 11, 6, 0)
    await tick(hass, freezer, start)
    infra.renew = renew
    entry = await add(hass)
    infra.logins.clear()
    await run_hours(hass, freezer, entry, 24, start)
    if renew:
        assert infra.renewed > 0
        assert infra.logins == []
        for api in hass.data[DOMAIN][entry.entry_id]["api_instances"].values():
            assert api.token.count(".") == 2 and api.token_renewals > 0
            assert api.token_expires > datetime.now()
    else:
        # Without the header the session runs out every hour, per school.
        assert len(infra.logins) >= 2 * 20


async def test_renewed_token_is_never_logged(hass, infra, freezer, caplog):
    caplog.set_level("DEBUG")
    start = local(2027, 1, 11, 6, 0)
    await tick(hass, freezer, start)
    infra.renew = True
    entry = await add(hass)
    await run_hours(hass, freezer, entry, 1, start)
    for api in hass.data[DOMAIN][entry.entry_id]["api_instances"].values():
        assert api.token not in caplog.text
        assert api.token.split(".")[1] not in caplog.text


# --- 2. diagnostics


async def test_diagnostics_report_modules_release_availability_and_logins(hass, infra, freezer):
    start = local(2027, 1, 11, 6, 0)
    await tick(hass, freezer, start)
    with_active_modules(infra, ["classbook", "schedules"])
    entry = await add(hass)
    exported = await async_get_config_entry_diagnostics(hass, entry)
    schools = exported["schools"]
    assert len(schools) == 2
    for school in schools:
        assert school["active_modules"] == ["classbook", "schedules"]
        assert school["release"]["homework_visible_for_students"] is True
        assert school["release"]["grades_stage"] == "unknown"
        assert school["bundle_version_source"] == "detected"
        assert school["logins_since_start"] >= 1
        assert school["token_renewals_since_start"] == 0
        assert school["availability"]["homework"] == {"available": 1}
    serialized = json.dumps(exported)
    for private in ("Anna", "Ben", "Schule", "a@example.com", "tok901", "901", "101", "202"):
        assert private not in serialized, private
    assert dt_util.now()  # time zone set up
