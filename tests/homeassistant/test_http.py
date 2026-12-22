"""Home Assistant tests against a simulated Schulmanager server (synthetic data)."""
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

import custom_components.schulmanager_online  # noqa: F401  make the module patchable

DOMAIN = "schulmanager_online"
BASE = "https://login.schulmanager-online.de"
# user id -> (institution id, student, first period)
ACCOUNTS = {
    901: (1, {"id": 101, "firstname": "Anna", "lastname": "Test", "classId": 1}, "07:30:00"),
    902: (2, {"id": 202, "firstname": "Ben", "lastname": "Test", "classId": 2}, "09:00:00"),
}


class Server:
    def __init__(self, users=(901, 902)):
        self.users, self.password, self.logins = users, "old", []
        self.expired, self.down, self.odd_lesson = set(), False, False
        self.down_users, self.two_factor, self.passwords = set(), {}, {}
        self.no_institution, self.rotate, self.device_status = False, False, 401
        self.device_body = {}  # answer body of a refused device login
        self.devices, self.device_logins, self.deleted, self.blocked = {}, [], [], set()
        self.students = {uid: dict(ACCOUNTS[uid][1]) for uid in ACCOUNTS}
        self.failing = set()  # endpoint names answered with a nested 500
        self.modules = [{"name": "classbook"}]  # answer of get-active-modules
        self.answers = {}  # (moduleName, endpointName) -> data, overrides the defaults
        self.seen = []  # (moduleName, endpointName, parameters) of every request
        # Additive hooks: endpoint name -> handler(uid, request) giving the data; every
        # request as (uid, request); teacher records per user for the login answer.
        self.handlers, self.calls, self.teachers = {}, [], {}
        # Public calls (no session): school directory and SSO probes.
        self.schools = [{"id": 1, "name": "Schule 1", "zipcode": "10115", "city": "Berlin"}]
        self.sso_probes = {}  # institution id -> {probe endpoint: answer}
        self.public_calls = []

    def login(self, body):
        self.logins.append(body)
        if self.down:
            return 503, {}
        uid = body.get("userId")
        if uid in self.down_users:
            return 503, {}
        if body["password"] != self.passwords.get(uid, self.password):
            return 401, {}
        uid, inst = body.get("userId"), body.get("institutionId")
        if uid is None and inst is None and len(self.users) > 1:
            return 200, {"multipleAccounts": [{"id": u, "label": f"S{u}"} for u in self.users]}
        if uid is None:
            uid = next((u for u in self.users if inst in (None, ACCOUNTS[u][0])), None)
        if uid not in self.users:
            return 401, {}
        if uid in self.two_factor:
            code = body.get("twoFactorCode")
            if code != self.two_factor[uid]:
                return 200, {"requireTwoFactorEmailCode": True}
            assert body["mobileApp"] is True
            device = {"id": f"device{uid}-{len(self.devices)}"}
            self.devices[device["id"]] = uid
            return 200, {**self.session(uid), "userDevice": device}
        assert body["mobileApp"] is False
        return 200, self.session(uid)

    def device_login(self, body):
        self.device_logins.append(body)
        uid = self.devices.get(body["device"]["id"])
        if self.down or uid in self.down_users:
            return 503, {}
        if uid is None:
            return self.device_status, self.device_body
        if self.rotate:
            del self.devices[body["device"]["id"]]
            device = {"id": body["device"]["id"] + "x"}; self.devices[device["id"]] = uid
            return 200, {**self.session(uid), "userDevice": device}
        return 200, self.session(uid)

    def session(self, uid):
        self.expired.discard(uid)
        return {"jwt": f"tok{uid}", "user": {"id": uid, "institutionId": None if self.no_institution else ACCOUNTS[uid][0],
                     "associatedParents": [{"student": dict(self.students[uid])}] if self.students[uid] else [], "associatedStudent": None,
                     **({"associatedTeachers": self.teachers[uid]} if uid in self.teachers else {})}}

    def public_call(self, body):
        self.public_calls.append(body)
        out = []
        for req in body["requests"]:
            name, params = req.get("endpointName"), req.get("parameters") or {}
            if name == "find-schools":
                data = [s for s in self.schools if params["query"].lower() in s["name"].lower()]
            else:
                data = self.sso_probes.get(params.get("institutionId"), {}).get(name)
            out.append({"status": 200, "data": data})
        return 200, {"results": out}

    def call(self, uid, body):
        inst, _, start = ACCOUNTS[uid]
        today = dt_util.now().date(); monday = today - timedelta(days=today.weekday())
        out = []
        for req in body["requests"]:
            if req.get("endpointName") == "get-actual-lessons":
                self.schedule_end = req["parameters"]["end"]
            name = req.get("endpointName")
            self.seen.append((req.get("moduleName"), name, req.get("parameters")))
            self.calls.append((uid, req))
            if uid in self.expired:
                out.append({"status": 401}); continue
            if name in self.blocked:
                out.append({"status": 403}); continue
            if name in self.failing:
                out.append({"status": 500}); continue
            data = []
            if name == "get-homework":
                data = [{"date": today.isoformat(), "subject": "Mathe", "homework": "S. 1"}]
            elif name == "get-active-modules":
                data = self.modules
            elif name == "get-settings":
                data = {"classbook": {"homeworkIsVisibleForStudents": True}}
            elif name == "count-new-messages":
                data = uid - 900
            elif name == "get-unread-letters-for-widget":
                data = [{"id": 1}] * (uid - 900)
            elif name == "get-class-hours":
                data = [{"id": 1, "number": "1", "from": start, "until": "10:00:00"}]
            elif name == "get-institution":
                data = {"id": inst, "name": f"Schule {inst}", "city": ""}
            elif name == "get-actual-lessons":
                actual = {"subject": {"name": "Mathe", "abbreviation": "M"}, "room": {"name": "1"}, "teachers": []}
                data = [{"date": (monday + timedelta(days=d)).isoformat(), "classHour": {"id": 1, "number": "1"},
                         "type": "regularLesson", "actualLesson": actual} for d in range(28) if d % 7 < 5]
                if self.odd_lesson:
                    data += [{"date": today.isoformat(), "classHour": None, "type": "regularLesson", "actualLesson": actual},
                             {"date": today.isoformat(), "classHour": {"id": 9, "number": None}, "type": "regularLesson", "actualLesson": actual}]
            data = self.answers.get((req.get("moduleName"), name), data)
            if name in self.handlers and (custom := self.handlers[name](uid, req)) is not None:
                data = custom  # a handler answering None keeps the default above
            out.append({"status": 200, "data": data})
        return 200, {"results": out}


@pytest.fixture
def server(aioclient_mock, enable_custom_integrations):
    srv = Server()

    async def handle(method, url, data):
        headers = aioclient_mock.mock_calls[-1][3] or {}
        if url.path == "/api/login":
            status, body = srv.login(data)
        elif url.path == "/api/login-with-user-device":
            status, body = srv.device_login(data)
        elif url.path == "/api/delete-user-device":
            srv.deleted.append(data["device"]["id"]); srv.devices.pop(data["device"]["id"], None)
            status, body = 200, {}
        elif "Authorization" not in headers:
            status, body = srv.public_call(data)
        else:
            status, body = srv.call(int(headers["Authorization"].removeprefix("Bearer tok")), data)
        return AiohttpClientMockResponse(method, url, status=status, json=body)

    aioclient_mock.post(f"{BASE}/api/login", side_effect=handle)
    aioclient_mock.post(f"{BASE}/api/calls", side_effect=handle)
    aioclient_mock.post(f"{BASE}/api/login-with-user-device", side_effect=handle)
    aioclient_mock.post(f"{BASE}/api/delete-user-device", side_effect=handle)
    aioclient_mock.get(BASE, text="<html></html>")
    with patch(f"custom_components.{DOMAIN}._register_custom_cards"):
        yield srv


async def add(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "credentials"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"email": "a@example.com", "password": "old"})
    assert result["step_id"] == "options", result
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    return result["result"]


def coordinator(hass, entry):
    return hass.data[DOMAIN][entry.entry_id]["coordinator"]


def ids(hass, entry):
    return {e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


async def test_two_schools_from_setup_to_entities(hass, server):
    entry = await add(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert [(s["id"], s["user_id"], s["name"]) for s in entry.data["schools"]] == [(1, 901, "Schule 1"), (2, 902, "Schule 2")]
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}
    assert {b.get("userId") for b in server.logins} == {None, 901, 902}
    assert all(b["institutionId"] is None for b in server.logins)


async def test_renewal_and_dropped_session_stay_in_school(hass, server):
    entry = await add(hass); server.logins.clear(); server.expired = {901, 902}
    await coordinator(hass, entry).async_refresh()
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}
    assert sorted(b["userId"] for b in server.logins) == [901, 902]


async def test_existing_single_school_entry_still_works(hass, server):
    server.users = (901,)
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@example.com", "password": "old", "schools": [{"id": 1, "name": "Schule 1"}]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert server.logins[0]["institutionId"] == 1 and "userId" not in server.logins[0]


@pytest.mark.parametrize("when", ["running", "startup"])
@pytest.mark.parametrize("users", [(901,), (901, 902)])
async def test_changed_password_keeps_entities(hass, server, when, users):
    server.users = users
    entry = await add(hass); before = ids(hass, entry); assert before
    server.password = "new"
    if when == "running":
        for api in hass.data[DOMAIN][entry.entry_id]["api_instances"].values():
            api.token = None
        server.logins.clear()
        await coordinator(hass, entry).async_refresh()
        assert len(server.logins) <= len(users)  # no repeated wrong logins
    else:
        await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    bad = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {"password": "wrong"})
    assert bad["errors"] == {"base": "invalid_auth"}
    done = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {"password": "new"})
    await hass.async_block_till_done()
    assert done["reason"] == "reauth_successful"
    assert entry.data["password"] == "new" and entry.state is ConfigEntryState.LOADED
    assert ids(hass, entry) == before
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure(hass, server):
    entry = await add(hass); before = ids(hass, entry); server.password = "new"
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"password": "new"})
    await hass.async_block_till_done()
    assert done["reason"] == "reconfigure_successful" and ids(hass, entry) == before


async def test_server_down_at_start_retries_without_reauth(hass, server):
    entry = await add(hass); server.down = True
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress()


async def test_lessons_without_number_or_time(hass, server):
    server.odd_lesson = True
    entry = await add(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert set(coordinator(hass, entry).data["students"]) == {101, 202}


async def test_lookahead_option_is_used(hass, server):
    entry = await add(hass)
    hass.config_entries.async_update_entry(entry, options={"lookahead_weeks": 4}); await hass.async_block_till_done()
    today = dt_util.now().date()
    assert server.schedule_end == (today - timedelta(days=today.weekday()) + timedelta(weeks=4)).isoformat()
