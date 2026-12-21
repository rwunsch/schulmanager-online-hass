"""Offline maintenance regressions; real client code, synthetic HTTP/HA boundary.

Install aiohttp to run. The strict registry double models entry ownership and
identifier collision invariants; it is not a complete Home Assistant runtime.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import importlib.util
import io
import json
from pathlib import Path
import sys
import traceback
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/schulmanager_online"
FIXTURES = Path(__file__).parent / "fixtures/bundle"
ORIGIN = "https://login.schulmanager-online.de/"
VERSION = "e3cf8c0506"


def load_modules():
    package = "_schulmanager_maintenance_tests"
    modules = {package: ModuleType(package)}
    modules[package].__path__ = [str(COMPONENT)]
    for name in ("homeassistant", "homeassistant.const", "homeassistant.helpers",
                 "homeassistant.helpers.device_registry", "homeassistant.config_entries",
                 "homeassistant.core", "homeassistant.helpers.update_coordinator",
                 "homeassistant.exceptions", "homeassistant.helpers.entity_registry",
                 "homeassistant.helpers.aiohttp_client", "homeassistant.util", "homeassistant.util.json",
                 f"{package}.coordinator"):
        modules[name] = ModuleType(name)
    modules["homeassistant.const"].Platform = SimpleNamespace(
        SENSOR="sensor", CALENDAR="calendar", BUTTON="button", TODO="todo"
    )
    dr = modules["homeassistant.helpers.device_registry"]
    dr.DeviceEntryType = SimpleNamespace(SERVICE="service")
    dr.DeviceRegistry = object
    dr.async_get = Mock()
    modules["homeassistant.exceptions"].ConfigEntryNotReady = type(
        "ConfigEntryNotReady", (Exception,), {}
    )
    modules["homeassistant.exceptions"].ConfigEntryAuthFailed = type(
        "ConfigEntryAuthFailed", (Exception,), {}
    )
    modules["homeassistant.exceptions"].ConfigEntryError = type(
        "ConfigEntryError", (Exception,), {}
    )
    modules["homeassistant.util.json"].load_json = Mock()
    modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = Mock()
    modules[f"{package}.coordinator"].SchulmanagerDataUpdateCoordinator = Mock()
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.helpers.update_coordinator"].UpdateFailed = type(
        "UpdateFailed", (Exception,), {}
    )
    loaded = []
    with patch.dict(sys.modules, modules):
        for name in ("const", "bundle", "api", "devices", "diagnostics", "__init__"):
            spec = importlib.util.spec_from_file_location(f"{package}.{name}", COMPONENT / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            loaded.append(module)
    return loaded[1:]


bundle, api_module, devices, diagnostics, integration = load_modules()


class DiagnosticsPrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def test_exports_only_allowed_fields_in_all_coordinator_states(self):
        email = "synthetic.parent@example.invalid"
        student_name = "Synthetic Student"
        password = "synthetic-password"
        token = "synthetic-token"
        school = "Synthetic School"
        street = "Synthetic Street"
        student_id, school_id, class_id = 91711, 92722, 93733
        entry = SimpleNamespace(
            domain="schulmanager_online", entry_id="synthetic-entry", unique_id=email,
            title=f"Schulmanager ({email})", version=3,
            data={
                "email": email,
                "password": password,
                "institution_id": school_id,
                "schools": [{"id": school_id, "name": school, "address": street}],
            },
            options={
                "include_homework": False,
                "include_exams": {"name": student_name, "token": token},
                "lookahead_weeks": 2,
                "unknown_option": [{"email": email}],
            },
        )
        student = {
            "id": student_id, "name": student_name, "classId": class_id,
            "institutionId": school_id, "_institution_id": school_id,
            "_institution_name": school,
        }
        api = SimpleNamespace(
            token=token, token_expires=datetime.now(), bundle_version=token,
            bundle_version_source=f"{email}: {password}", last_successful_bundle_version=token,
        )
        runtime = {"api_instances": {school_id: api}, "students": [student]}
        hass = SimpleNamespace(data={entry.domain: {entry.entry_id: runtime}})
        for coordinator, success, reason in (
            (None, None, None),
            (SimpleNamespace(last_update_success=True, last_exception=None), True, None),
            (SimpleNamespace(
                last_update_success=False,
                last_exception=diagnostics.UpdateFailed(f"{student_name}: {email} {token}"),
            ), False, "update_failed"),
        ):
            with self.subTest(success=success):
                runtime["coordinator"] = coordinator
                exported = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
                self.assertEqual(exported, {
                    "entry": {
                        "version": 3,
                        "options": {"include_homework": False, "lookahead_weeks": 2},
                    },
                    "multi_school": {
                        "has_institution_id_in_config": True,
                        "configured_school_count": 1,
                        "api_instances_count": 1,
                    },
                    "students": {
                        "count": 1,
                        "with_institution_id_field": 1,
                        "with_assigned_institution": 1,
                    },
                    "service": [{
                        "has_token": True,
                        "has_token_expiry": True,
                        "has_bundle_version": True,
                        "bundle_version_source": "unknown",
                        "has_last_successful_bundle_version": True,
                    }],
                    "coordinator": {
                        "last_update_success": success,
                        "last_error_reason": reason,
                        "source_api_status_counts": {},
                    },
                })
                serialized = json.dumps(exported)
                for private in (email, student_name, password, token, school, street, entry.entry_id,
                                str(student_id), str(school_id), str(class_id)):
                    self.assertNotIn(private, serialized)


    async def test_exports_module_status_counts_without_identifiers_or_content(self):
        school_id, student_a, student_b = 91811, 92822, 93833
        private_text = "synthetic private message"
        school = "Synthetic Diagnostics School"
        entry = SimpleNamespace(
            domain="schulmanager_online", entry_id="synthetic-entry", unique_id="u",
            title="t", version=3, data={}, options={},
        )

        def failed(code, **extra):
            return {"status": "stale", "last_success": "2999-01-01T08:00:00",
                    "last_error": "module_error", "last_api_status": code, **extra}

        coordinator = SimpleNamespace(
            last_update_success=True, last_exception=None,
            data={
                "students": {
                    student_a: {"info": {"name": private_text}, "_last_error": private_text, "_sources": {
                        "schedule": {"status": "ok", "last_success": "x", "last_error": ""},
                        "homework": failed(500, note=private_text),
                        "exams": failed(503),
                        school: failed(500),  # unknown source names are never exported
                    }},
                    student_b: {"_sources": {
                        "homework": failed(500),
                        "grades": failed(404),
                        "exams": failed("500"),      # not an integer
                    }},
                    "broken": "not-a-student",
                },
                "sources": {
                    "class_hours": {school_id: failed(502), 77: {"status": "ok", "last_error": ""}},
                    "letters": {school_id: failed(True), 78: failed(99), 79: failed(600),
                                80: failed(200.0), 81: failed(None)},
                    "pending_schools": [school_id],
                    "rejected_schools": [],
                },
            },
        )
        runtime = {"coordinator": coordinator, "api_instances": {}, "students": []}
        hass = SimpleNamespace(data={entry.domain: {entry.entry_id: runtime}})
        exported = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(exported["coordinator"]["source_api_status_counts"], {
            "homework": {"500": 2},
            "grades": {"404": 1},
            "exams": {"503": 1},
            "class_hours": {"502": 1},
        })
        serialized = json.dumps(exported)
        for private in (private_text, school, str(school_id), str(student_a), str(student_b), "broken"):
            self.assertNotIn(private, serialized)
        # No coordinator data at all (or unusable data) exports an empty block.
        for data in (None, [], {"students": []}, Mock()):
            runtime["coordinator"] = SimpleNamespace(
                last_update_success=True, last_exception=None, data=data)
            exported = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            self.assertEqual(exported["coordinator"]["source_api_status_counts"], {})


class Response:
    def __init__(self, body="", *, status=200, url=ORIGIN, data=None):
        self.body, self.status, self.url, self.data = body, status, url, data
        self.content = SimpleNamespace(read=AsyncMock(side_effect=io.BytesIO(body.encode()).read))

    async def __aenter__(self):
        self.content = SimpleNamespace(read=AsyncMock(side_effect=io.BytesIO(self.body.encode()).read))
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self):
        return self.body

    async def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class Session:
    def __init__(self, resources=None, replies=()):
        self.resources = resources or {}
        self.replies = iter(replies)
        self.gets, self.posts = [], []

    def get(self, url, **kwargs):
        self.gets.append(url)
        value = self.resources.get(url, Response(status=404, url=url))
        if isinstance(value, Exception):
            raise value
        return value

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


class RegistryMigrationTests(unittest.IsolatedAsyncioTestCase):
    short_student = {"id": 101, "firstname": "Lena", "lastname": "Müller"}
    long_student = {"id": 102, "firstname": "Anna Lena", "lastname": "Müller"}

    def login(self, *students):
        return Response(data={
            "jwt": "offline-token",
            "user": {"associatedParents": [{"student": student} for student in students]},
        })

    def row(self, entity_id, unique_id, *, device_id=None):
        return SimpleNamespace(
            id=f"uuid-{entity_id}", entity_id=entity_id, unique_id=unique_id,
            domain=entity_id.split(".")[0], platform=integration.DOMAIN,
            config_entry_id="entry", device_id=device_id,
            name="User label", disabled_by="user", options={"test": {"custom": True}},
        )

    def prepare(self, rows, replies=(), *, version=2, schools=(), devices=None):
        entry = SimpleNamespace(
            entry_id="entry", version=version, options={"include_homework": False},
            data={"email": "demo@example.invalid", "password": "synthetic", "schools": schools},
        )
        expected_version = version
        session = Session(replies=replies)
        registry = Mock()
        online_rows = {row.entity_id: row for row in rows}
        persisted = {}

        def update_entity(entity_id, *, new_unique_id):
            self.assertEqual(entry.version, expected_version)
            online_rows[entity_id].unique_id = new_unique_id

        def update_entry(target, *, version):
            self.assertIs(target, entry)
            self.assertEqual(version, 3)
            target.version = version

        async def save(data):
            self.assertEqual(entry.version, expected_version)
            persisted.update(data)

        async def read(executor, path):
            self.assertEqual(path, "synthetic-registry")
            return {"data": persisted}

        registry.async_get_entity_id.side_effect = lambda domain, platform, uid: next((
            row.entity_id for row in rows
            if (row.domain, row.platform, row.unique_id) == (domain, platform, uid)
        ), None)
        registry.async_update_entity.side_effect = update_entity
        registry._data_to_save.side_effect = lambda: {
            "entities": [{"id": row.id, "unique_id": row.unique_id} for row in rows]
        }
        registry._store = SimpleNamespace(path="synthetic-registry", async_save=AsyncMock(side_effect=save))
        hass = SimpleNamespace(
            config_entries=SimpleNamespace(async_update_entry=Mock(side_effect=update_entry)),
            async_add_executor_job=AsyncMock(side_effect=read),
        )
        if devices is None:
            devices = {}
        self.enterContext(patch.multiple(
            integration, async_get_clientsession=Mock(return_value=session),
            async_get_device_registry=Mock(return_value=SimpleNamespace(async_get=devices.get)),
        ))
        self.enterContext(patch.multiple(
            integration.er, create=True,
            async_get=Mock(return_value=registry),
            async_entries_for_config_entry=Mock(
                side_effect=lambda _, entry_id: [row for row in rows if row.config_entry_id == entry_id]
            ),
        ))
        return hass, entry, registry, session

    async def test_v1_to_v3_uses_exact_name_and_updates_only_unique_id(self):
        sensor = self.row("sensor.user_sensor", "schulmanager_lessons_today_anna_lena_müller", device_id="device-a")
        calendar = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        unrelated = self.row("sensor.grades", "schulmanager_grades_avg_101_lena_müller")
        hass, entry, registry, _ = self.prepare(
            [sensor, calendar, unrelated], [self.login(self.short_student, self.long_student)],
            version=1, devices={"device-a": SimpleNamespace(identifiers={(integration.DOMAIN, "102")})},
        )
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        self.assertEqual(entry.version, 3)
        self.assertEqual(entry.options, {"include_homework": False})
        self.assertEqual(sensor.unique_id, "schulmanager_lessons_today_102")
        self.assertEqual(calendar.unique_id, "schulmanager_schedule_101")
        self.assertEqual(unrelated.unique_id, "schulmanager_grades_avg_101_lena_müller")
        self.assertEqual(sensor.device_id, "device-a")
        self.assertEqual(sensor.name, "User label")
        self.assertEqual(sensor.disabled_by, "user")
        registry._store.async_save.assert_awaited_once()

    async def test_v2_without_legacy_ids_does_not_log_in(self):
        current = self.row("sensor.user_sensor", "schulmanager_lessons_today_101")
        hass, entry, registry, session = self.prepare([current])
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        self.assertEqual(entry.version, 3)
        registry.async_update_entity.assert_not_called()
        self.assertEqual(session.posts, [])

    async def test_school_outage_leaves_all_rows_and_version_for_retry(self):
        rows = [
            self.row("sensor.school_a", "schulmanager_lessons_today_lena_müller"),
            self.row("sensor.school_b", "schulmanager_lessons_today_anna_lena_müller"),
        ]
        school_a, school_b = self.login(self.short_student), self.login(self.long_student)
        hass, entry, registry, _ = self.prepare(
            rows, [school_a, Response(status=503), school_a, school_b],
            schools=[{"id": 21}, {"id": 22}],
        )
        with self.assertRaises(integration.ConfigEntryNotReady):
            await integration.async_migrate_entry(hass, entry)
        self.assertEqual(entry.version, 2)
        registry.async_update_entity.assert_not_called()
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        self.assertEqual([row.unique_id for row in rows], [
            "schulmanager_lessons_today_101", "schulmanager_lessons_today_102",
        ])

    async def test_successful_empty_school_does_not_hide_unmatched_legacy_rows(self):
        row = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        hass, entry, registry, _ = self.prepare([row], [self.login()])
        with self.assertRaisesRegex(integration.ConfigEntryError, "unresolved"):
            await integration.async_migrate_entry(hass, entry)
        self.assertEqual(entry.version, 2)
        registry.async_update_entity.assert_not_called()

    async def test_successful_empty_school_allows_verified_matches_in_another_school(self):
        row = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        hass, entry, _, session = self.prepare(
            [row], [self.login(), self.login(self.short_student)],
            schools=[{"id": 21}, {"id": 22}],
        )
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        self.assertEqual(entry.version, 3)
        self.assertEqual(row.unique_id, "schulmanager_schedule_101")
        self.assertEqual([post[1]["json"]["institutionId"] for post in session.posts], [21, 22])

    async def test_ambiguous_names_leave_registry_untouched(self):
        row = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        other = dict(self.short_student, id=102, firstname="LENA")
        hass, entry, registry, _ = self.prepare(
            [row], [self.login(self.short_student), self.login(other)],
            schools=[{"id": 21}, {"id": 22}],
        )
        with self.assertRaisesRegex(integration.ConfigEntryError, "ambiguous"):
            await integration.async_migrate_entry(hass, entry)
        self.assertEqual(entry.version, 2)
        registry.async_update_entity.assert_not_called()

    async def test_target_owned_by_another_entry_blocks_all_updates(self):
        first = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        second = self.row("sensor.user_sensor", "schulmanager_lessons_today_lena_müller")
        occupied = self.row("sensor.other_entry", "schulmanager_lessons_today_101")
        occupied.config_entry_id = "other"
        hass, entry, registry, _ = self.prepare([first, second, occupied], [self.login(self.short_student)])
        with self.assertRaisesRegex(integration.ConfigEntryError, "occupied"):
            await integration.async_migrate_entry(hass, entry)
        self.assertEqual(entry.version, 2)
        registry.async_update_entity.assert_not_called()

    async def test_retries_partial_write_and_skips_updated_rows(self):
        first = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        second = self.row("sensor.user_sensor", "schulmanager_lessons_today_lena_müller")
        response = self.login(self.short_student)
        hass, entry, registry, _ = self.prepare([first, second], [response, response])
        update = registry.async_update_entity.side_effect

        def fail_second(entity_id, *, new_unique_id):
            if entity_id == second.entity_id:
                raise RuntimeError("synthetic write failure")
            update(entity_id, new_unique_id=new_unique_id)

        registry.async_update_entity.side_effect = fail_second
        with self.assertRaises(integration.ConfigEntryNotReady):
            await integration.async_migrate_entry(hass, entry)
        self.assertEqual(entry.version, 2)
        self.assertEqual(first.unique_id, "schulmanager_schedule_101")
        self.assertEqual(second.unique_id, "schulmanager_lessons_today_lena_müller")
        registry.async_update_entity.reset_mock(side_effect=True)
        registry.async_update_entity.side_effect = update
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        registry.async_update_entity.assert_called_once_with(second.entity_id, new_unique_id="schulmanager_lessons_today_101")

    async def test_silent_store_failure_keeps_version_until_registry_is_durable(self):
        row = self.row("calendar.user_calendar", "schulmanager_schedule_lena_müller")
        hass, entry, registry, session = self.prepare([row], [self.login(self.short_student)])
        save = registry._store.async_save.side_effect
        registry._store.async_save.side_effect = None
        with self.assertRaises(integration.ConfigEntryNotReady):
            await integration.async_migrate_entry(hass, entry)
        self.assertEqual(entry.version, 2)
        self.assertEqual(row.unique_id, "schulmanager_schedule_101")
        registry._store.async_save.side_effect = save
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        self.assertEqual(entry.version, 3)
        self.assertEqual(len(session.posts), 1)
        registry.async_update_entity.assert_called_once()


class SetupRetryTests(unittest.IsolatedAsyncioTestCase):
    private = "synthetic-parent@example.invalid"

    def prepare_setup(self, replies, *, schools=()):
        session = Session(replies=replies)
        entry = SimpleNamespace(
            data={"email": self.private, "password": "synthetic-password", "schools": schools},
            entry_id="test-entry",
            options={},
            async_on_unload=Mock(),
            add_update_listener=Mock(),
        )
        hass = SimpleNamespace(
            data={}, config_entries=SimpleNamespace(
                async_forward_entry_setups=AsyncMock(), async_update_entry=Mock()
            )
        )
        coordinator = Mock(async_config_entry_first_refresh=AsyncMock())
        patches = patch.multiple(
            integration,
            async_get_clientsession=Mock(return_value=session),
            _register_custom_cards=AsyncMock(),
            _async_register_services=AsyncMock(),
            SchulmanagerDataUpdateCoordinator=Mock(return_value=coordinator),
            async_get_device_registry=Mock(),
            async_register_devices=Mock(),
            er=Mock(async_entries_for_config_entry=Mock(return_value=[])),
        )
        return hass, entry, session, patches

    async def test_setup_retries_network_errors_without_exposing_raw_exception(self):
        for error, reason in (
            (aiohttp.ClientConnectionError(self.private), "cannot_connect"),
            (TimeoutError(self.private), "timeout"),
        ):
            with self.subTest(reason=reason):
                hass, entry, session, patches = self.prepare_setup([error])
                with patches, self.assertLogs(level="DEBUG") as logs:
                    with self.assertRaisesRegex(integration.ConfigEntryNotReady, reason) as retry:
                        await integration.async_setup_entry(hass, entry)
                self.assertNotIn(self.private, "".join(
                    logs.output + traceback.format_exception(retry.exception)
                ))
                self.assertEqual(len(session.posts), 1)
                self.assertFalse(hass.data)
                hass.config_entries.async_forward_entry_setups.assert_not_awaited()

    async def test_setup_retries_temporary_login_http_errors(self):
        for status in (408, 429, 500, 502, 503, 504):
            with self.subTest(status=status):
                hass, entry, session, patches = self.prepare_setup([Response(status=status)])
                with patches, self.assertLogs(api_module._LOGGER, "ERROR") as logs:
                    with self.assertRaises(integration.ConfigEntryNotReady):
                        await integration.async_setup_entry(hass, entry)
                self.assertIn(f"HTTP {status}", logs.output[0])
                self.assertEqual(len(session.posts), 1)
                self.assertFalse(hass.data)

    async def test_setup_starts_reauth_for_rejected_credentials_without_retry(self):
        for status in (401, 403):
            with self.subTest(status=status):
                hass, entry, session, patches = self.prepare_setup([Response(status=status)])
                with patches, self.assertLogs(level="ERROR") as logs:
                    with self.assertRaises(integration.ConfigEntryAuthFailed) as failed:
                        await integration.async_setup_entry(hass, entry)
                self.assertNotIsInstance(failed.exception, integration.ConfigEntryNotReady)
                self.assertIn("invalid_auth", "".join(logs.output))
                self.assertNotIn("synthetic-password", "".join(
                    logs.output + traceback.format_exception(failed.exception)
                ))
                self.assertNotIn(self.private, "".join(logs.output))
                self.assertEqual(len(session.posts), 1)
                self.assertFalse(hass.data)

    async def test_setup_does_not_retry_other_permanent_failures(self):
        for reply, reason in (
            (Response(status=404), "cannot_connect"),
            (Response(data={}), "invalid_response"),
            (aiohttp.InvalidURL(self.private), "cannot_connect"),
            (aiohttp.ServerFingerprintMismatch(b"a", b"b", self.private, 443), "cannot_connect"),
            (FileNotFoundError(self.private), "cannot_connect"),
        ):
            with self.subTest(reply_type=type(reply).__name__):
                hass, entry, _, patches = self.prepare_setup([reply])
                with patches, self.assertLogs(level="ERROR") as logs:
                    self.assertFalse(await integration.async_setup_entry(hass, entry))
                self.assertIn(reason, "".join(logs.output))
                self.assertNotIn(self.private, "".join(logs.output))
                self.assertFalse(hass.data)

    async def test_multi_school_setup_loads_reachable_school(self):
        schools = [{"id": 11, "name_short": "School One"}, {"id": 22, "name_short": "School Two"}]
        hass, entry, session, patches = self.prepare_setup([
            TimeoutError(self.private),
            Response(data={"jwt": "offline-token", "user": {"associatedStudent": {"id": 77}}}),
        ], schools=schools)
        with patches, self.assertLogs(level="WARNING") as logs:
            self.assertTrue(await integration.async_setup_entry(hass, entry))
        runtime = hass.data[integration.DOMAIN][entry.entry_id]
        self.assertEqual(list(runtime["api_instances"]), [22])
        self.assertEqual([student["_institution_id"] for student in runtime["students"]], [22])
        self.assertEqual([post[1]["json"]["institutionId"] for post in session.posts], [11, 22])
        self.assertNotIn(self.private, "".join(logs.output))
        hass.config_entries.async_forward_entry_setups.assert_awaited_once()

    async def test_multi_school_setup_retries_when_no_school_loads_and_one_failure_is_temporary(self):
        schools = [{"id": 11, "name_short": "School One"}, {"id": 22, "name_short": "School Two"}]
        for first_reply, retry_expected in ((TimeoutError(self.private), True),
                                            (Response(status=403), False)):
            with self.subTest(retry_expected=retry_expected):
                hass, entry, session, patches = self.prepare_setup(
                    [first_reply, Response(status=401)], schools=schools,
                )
                with patches, self.assertLogs(level="WARNING") as logs:
                    if retry_expected:
                        with self.assertRaisesRegex(integration.ConfigEntryNotReady, "timeout"):
                            await integration.async_setup_entry(hass, entry)
                    else:
                        # Every school rejected the login and none was merely
                        # unreachable: confirmed rejection, reauth instead of retry.
                        with self.assertRaises(integration.ConfigEntryAuthFailed):
                            await integration.async_setup_entry(hass, entry)
                self.assertEqual(len(session.posts), 2)
                self.assertNotIn(self.private, "".join(logs.output))
                self.assertFalse(hass.data)
                hass.config_entries.async_forward_entry_setups.assert_not_awaited()


class ResultValidationTests(unittest.IsolatedAsyncioTestCase):
    """A valid empty answer is content; failed, missing and invalid answers are errors."""

    def client(self, reply):
        client = api_module.SchulmanagerAPI("private-email", "private-password", Session(replies=[reply]))
        client.token, client.token_expires = "private-token", datetime.now() + timedelta(hours=1)
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        client.user_data = {"associatedStudent": {"id": 42}}
        return client

    def calls(self, client):
        today = datetime.now().date()
        return {
            "homework": lambda: client.get_homework(42),
            "grades": lambda: client.get_grades(42),
            "exams": lambda: client.get_exams(42, today, today),
            "classhours": client.get_class_hours,
            "schedule": lambda: client.get_schedule(42, today, today),
        }

    async def test_valid_empty_answers_are_returned(self):
        # Grades are a multi-step retrieval with their own tests (test_grades.py).
        for name in ("homework", "exams", "classhours", "schedule"):
            with self.subTest(name=name):
                client = self.client(Response(data={"results": [{"status": 200, "data": []}]}))
                result = await self.calls(client)[name]()
                payload = result if isinstance(result, list) else result.get("data", result.get("lessons", []))
                self.assertEqual(payload, [])
        client = self.client(Response(data={"results": [{"status": 200}, {"status": 200, "data": []}]}))
        self.assertEqual((await client.get_letters())["data"], [])

    async def test_known_nested_and_top_level_shapes_are_accepted_unchanged(self):
        today = datetime.now().date()
        shapes = (
            ("homework", "homeworks", lambda c: c.get_homework(42)),
            ("exams", "exams", lambda c: c.get_exams(42, today, today)),
        )
        for name, key, call in shapes:
            for envelope in ({"data": {key: [{"id": 1}]}}, {key: [{"id": 1}]}, {"data": [{"id": 1}]},
                             {"data": {key: []}}):
                with self.subTest(name=name, envelope=str(envelope)):
                    item = {"status": 200, **envelope}
                    client = self.client(Response(data={"results": [item]}))
                    self.assertEqual(await call(client), item)
            with self.subTest(name=name, envelope="dict without list"):
                client = self.client(Response(data={"results": [{"status": 200, "data": {"other": []}}]}))
                with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                    await call(client)
                self.assertEqual(caught.exception.reason, "invalid_response")

    async def test_failed_missing_and_invalid_answers_are_distinct_errors(self):
        cases = (
            ({"results": [{"status": 500}]}, "module_error"),
            ({"results": [{"status": 200, "data": "not-a-list"}]}, "invalid_response"),
            ({"results": ["not-an-object"]}, "invalid_response"),
            ({"results": []}, "missing_result"),
            ({}, "missing_result"),
            ({"results": [{"data": []}]}, "module_error"),
        )
        for name in ("homework", "grades", "exams", "classhours", "schedule"):
            for payload, reason in cases:
                with self.subTest(name=name, reason=reason, payload=str(payload)):
                    client = self.client(Response(data=payload))
                    with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                        await self.calls(client)[name]()
                    self.assertEqual(caught.exception.reason, reason)
                    self.assertNotIn("private", str(caught.exception))
        client = self.client(Response(data={"results": [{"status": 200}]}))
        with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
            await client.get_letters()
        self.assertEqual(caught.exception.reason, "missing_result")


    async def test_module_error_carries_the_status_of_the_module_result(self):
        """The module's own status decides, whatever the outer HTTP answer was (200)."""
        for name in ("homework", "grades", "exams", "classhours", "schedule"):
            for code in (400, 404, 500, 503, 599, 100):
                with self.subTest(name=name, code=code):
                    client = self.client(Response(status=200, data={"results": [{"status": code}]}))
                    with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                        await self.calls(client)[name]()
                    self.assertEqual(caught.exception.reason, "module_error")
                    self.assertEqual(caught.exception.api_status, code)
                    self.assertEqual(api_module.failure_api_status(caught.exception), code)
                    self.assertEqual(len(client.session.posts), 1)  # no extra call or retry
        client = self.client(Response(data={"results": [{"status": 200}, {"status": 500}]}))
        with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
            await client.get_letters()
        self.assertEqual((caught.exception.reason, caught.exception.api_status), ("module_error", 500))

    async def test_missing_or_invalid_module_status_keeps_reason_without_status(self):
        invalid = (None, "missing", "500", 500.0, True, False, 0, 99, 600, -1, 10**9, [500], {"code": 500})
        for value in invalid:
            for name in ("homework", "exams", "classhours"):
                with self.subTest(name=name, status=repr(value)):
                    client = self.client(Response(data={"results": [{"status": value}]}))
                    with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                        await self.calls(client)[name]()
                    self.assertEqual(caught.exception.reason, "module_error")
                    self.assertIsNone(caught.exception.api_status)
                    self.assertIsNone(api_module.failure_api_status(caught.exception))
        with self.subTest(status="absent"):
            client = self.client(Response(data={"results": [{"data": []}]}))
            with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                await client.get_homework(42)
            self.assertEqual(caught.exception.reason, "module_error")
            self.assertIsNone(caught.exception.api_status)
        # Failures that are not a module status carry none either.
        for payload, reason in (({"results": []}, "missing_result"),
                                ({"results": [{"status": 200, "data": "x"}]}, "invalid_response"),
                                ({"results": ["x"]}, "invalid_response")):
            client = self.client(Response(data=payload))
            with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                await client.get_homework(42)
            self.assertEqual(caught.exception.reason, reason)
            self.assertIsNone(caught.exception.api_status)

    async def test_status_never_changes_classification_or_message_content(self):
        client = self.client(Response(data={"results": [{"status": 500, "data": [{"private": "x"}]}]}))
        with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
            await client.get_homework(42)
        self.assertEqual(caught.exception.reason, "module_error")  # no access_denied inferred
        self.assertNotEqual(caught.exception.reason, "access_denied")
        self.assertNotIn("private", str(caught.exception))
        self.assertFalse(caught.exception.retryable)

    async def test_permission_and_outer_http_failures_report_their_status(self):
        # A nested 403 gets its one fresh login and call (as before), then reports 403.
        denied = {"results": [{"status": 403}]}
        client = self.client(Response(data=denied))
        client.session.replies = iter([Response(data=denied), Response(data=denied)])
        client.authenticate = AsyncMock()
        with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
            await client.get_homework(42)
        self.assertEqual((caught.exception.reason, caught.exception.api_status), ("access_denied", 403))
        self.assertEqual(len(client.session.posts), 2)
        for status, reason in ((500, "cannot_connect"), (404, "request_error")):
            client = self.client(Response(status=status, data={}))
            with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                await client.get_homework(42)
            self.assertEqual((caught.exception.reason, caught.exception.api_status), (reason, status))
        # A non-JSON body on an outer 200 has no failing status to report.
        client = self.client(Response(status=200, data=ValueError("not json")))
        with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
            await client.get_homework(42)
        self.assertIsNone(caught.exception.api_status)

    async def test_permission_error_under_responses_reports_403(self):
        denied = {"responses": [{"status": 403}]}
        client = self.client(Response(status=200, data=denied))
        client.session.replies = iter([
            Response(status=200, data=denied),
            Response(status=200, data=denied),
        ])
        client.authenticate = AsyncMock()

        with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
            await client.get_homework(42)

        self.assertEqual((caught.exception.reason, caught.exception.api_status), ("access_denied", 403))
        client.authenticate.assert_awaited_once()
        self.assertEqual(len(client.session.posts), 2)


class ReauthTests(unittest.IsolatedAsyncioTestCase):
    """Confirmed login rejection pauses logins; module permission errors never do."""
    private = "synthetic-parent@example.invalid"

    def client(self, replies):
        session = Session(replies=replies)
        return api_module.SchulmanagerAPI(self.private, "synthetic-password", session), session

    async def test_rejected_login_pauses_further_logins_until_new_instance(self):
        for status in (401, 403):
            with self.subTest(status=status):
                client, session = self.client([Response(status=status)])
                with self.assertLogs(api_module._LOGGER, "ERROR") as logs:
                    with self.assertRaises(api_module.SchulmanagerAuthError):
                        await client.authenticate()
                self.assertTrue(client.auth_rejected)
                self.assertNotIn("synthetic-password", "".join(logs.output))
                # Further calls (get_students, API calls, direct logins) send no request.
                for call in (client.authenticate, client.get_students, client.get_institution):
                    with self.assertRaises(api_module.SchulmanagerAuthError):
                        await call()
                self.assertEqual(len(session.posts), 1)
                fresh, _ = self.client([])
                self.assertFalse(fresh.auth_rejected)

    async def test_temporary_login_failures_do_not_pause_or_mark_rejection(self):
        for reply in (Response(status=503), Response(status=404), TimeoutError(self.private)):
            client, session = self.client([reply, Response(status=401)])
            with self.assertLogs(api_module._LOGGER, "ERROR"):
                with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                    await client.authenticate()
            self.assertNotIsInstance(caught.exception, api_module.SchulmanagerAuthError)
            self.assertFalse(client.auth_rejected)
            with self.assertLogs(api_module._LOGGER, "ERROR"):
                with self.assertRaises(api_module.SchulmanagerAuthError):
                    await client.authenticate()  # a second attempt is still allowed
            self.assertEqual(len(session.posts), 2)

    async def test_module_permission_error_is_not_an_authentication_failure(self):
        for statuses_reply in (
            Response(status=403, data={}),
            Response(data={"results": [{"status": 403}]}),
        ):
            with self.subTest(reply=statuses_reply.status):
                client, session = self.client([
                    statuses_reply, Response(data={"jwt": "token-two", "user": {}}),
                    Response(data={"results": [{"status": 403}]}),
                ])
                client.token, client.token_expires = "token-one", datetime.now() + timedelta(hours=1)
                client._detect_bundle_version = AsyncMock(return_value=VERSION)
                with self.assertLogs(api_module._LOGGER, "WARNING"):
                    with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                        await client._make_api_call([{"moduleName": "x", "endpointName": "y"}])
                self.assertNotIsInstance(caught.exception, api_module.SchulmanagerAuthError)
                self.assertEqual(caught.exception.reason, "access_denied")
                self.assertFalse(client.auth_rejected)
                self.assertEqual(len(session.posts), 3)  # login after 403, calls: 403 + retry

    async def test_nested_module_403_does_not_relogin_after_fresh_login_or_confirmed_forbidden(self):
        forbidden = lambda: Response(data={"results": [{"status": 403}]})
        login = lambda: Response(data={"jwt": "token-two", "user": {}})
        call = [{"moduleName": "x", "endpointName": "y"}]
        client, session = self.client([forbidden(), login(), forbidden(), forbidden(), forbidden()])
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        # Old token: one re-login and one retry; the 403 survives, which is recorded.
        client.token, client.token_expires = "token-one", datetime.now() + timedelta(minutes=30)
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            with self.assertRaises(api_module.SchulmanagerAPIError):
                await client._make_api_call(call)
        self.assertEqual(len(session.posts), 3)
        # Fresh token and confirmed forbidden module: neither retry nor login, one request each.
        for _ in range(2):
            with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                await client._make_api_call(call)
            self.assertEqual(caught.exception.reason, "access_denied")
        self.assertEqual(len(session.posts), 5)
        self.assertFalse(client.auth_rejected)

    async def test_http_request_errors_are_not_connection_failures(self):
        for status, reason in ((400, "request_error"), (404, "request_error"), (408, "cannot_connect"),
                               (429, "cannot_connect"), (500, "cannot_connect"), (503, "cannot_connect")):
            with self.subTest(status=status):
                client, _ = self.client([Response(status=status, data={})])
                client.token, client.token_expires = "token", datetime.now() + timedelta(hours=1)
                client._detect_bundle_version = AsyncMock(return_value=VERSION)
                with self.assertRaises(api_module.SchulmanagerAPIError) as caught:
                    await client._make_api_call([{"moduleName": "x", "endpointName": "y"}])
                self.assertEqual(caught.exception.reason, reason)
                self.assertFalse(client.auth_rejected)

    async def test_confirmed_403_of_one_source_does_not_suppress_login_check_for_another(self):
        def reply(*statuses):
            return Response(data={"results": [{"status": code} for code in statuses]})
        login = lambda: Response(data={"jwt": "token", "user": {}})
        hw = [{"moduleName": "homework", "endpointName": "get-homework"}]
        sched = [{"moduleName": "schedules", "endpointName": "get-actual-lessons"}]
        client, session = self.client([
            reply(403), login(), reply(403),            # homework: confirmed forbidden after fresh login
            reply(401), Response(status=401),           # schedule: nested 401 -> re-login is rejected
        ])
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        client.token, client.token_expires = "token-one", datetime.now() + timedelta(minutes=30)
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            with self.assertRaises(api_module.SchulmanagerAPIError):
                await client._make_api_call(hw)
        self.assertEqual(len(session.posts), 3)
        self.assertFalse(client.auth_rejected)
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            with self.assertRaises(api_module.SchulmanagerAuthError):
                await client._make_api_call(sched)
        self.assertTrue(client.auth_rejected)             # leads to the reauth flow
        self.assertEqual(len(session.posts), 5)

    async def test_http_401_always_gets_one_relogin_even_right_after_login(self):
        client, session = self.client([
            Response(status=401, data={}), Response(data={"jwt": "token-two", "user": {}}),
            Response(data={"results": [{"status": 200, "data": []}]}),
        ])
        client.token, client.token_expires = "token-one", datetime.now() + timedelta(hours=1)
        client._token_issued = datetime.now()
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            await client._make_api_call([{"moduleName": "x", "endpointName": "y"}])
        self.assertEqual(len(session.posts), 3)

    async def test_runtime_relogin_rejection_is_an_authentication_failure_without_hammering(self):
        client, session = self.client([Response(status=401), Response(status=401)])
        client.token, client.token_expires = "token-one", datetime.now() + timedelta(hours=1)
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        # The API call is answered 401, then the single re-login is rejected.
        session.replies = iter([Response(status=401, data={}), Response(status=401)])
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            with self.assertRaises(api_module.SchulmanagerAuthError):
                await client._make_api_call([{"moduleName": "x", "endpointName": "y"}])
        self.assertTrue(client.auth_rejected)
        self.assertEqual(len(session.posts), 2)
        with self.assertRaises(api_module.SchulmanagerAuthError):
            await client._make_api_call([{"moduleName": "x", "endpointName": "y"}])
        self.assertEqual(len(session.posts), 2)

    async def test_multi_school_setup_with_one_rejected_school_keeps_the_other(self):
        schools = [{"id": 11, "name_short": "One"}, {"id": 22, "name_short": "Two"}]
        helper = SetupRetryTests()
        hass, entry, session, patches = helper.prepare_setup([
            Response(status=403),
            Response(data={"jwt": "offline-token", "user": {"associatedStudent": {"id": 77}}}),
        ], schools=schools)
        with patches, self.assertLogs(level="WARNING"):
            self.assertTrue(await integration.async_setup_entry(hass, entry))
        runtime = hass.data[integration.DOMAIN][entry.entry_id]
        self.assertEqual(list(runtime["api_instances"]), [22])

    async def test_multi_school_setup_prefers_retry_over_reauth_when_a_school_is_unreachable(self):
        schools = [{"id": 11, "name_short": "One"}, {"id": 22, "name_short": "Two"}]
        helper = SetupRetryTests()
        hass, entry, _, patches = helper.prepare_setup(
            [Response(status=403), Response(status=503)], schools=schools,
        )
        with patches, self.assertLogs(level="WARNING"):
            with self.assertRaises(integration.ConfigEntryNotReady):
                await integration.async_setup_entry(hass, entry)

    async def test_multi_school_accepted_login_with_empty_roster_is_not_a_credential_rejection(self):
        schools = [{"id": 11, "name_short": "One"}, {"id": 22, "name_short": "Two"}]
        helper = SetupRetryTests()
        hass, entry, session, patches = helper.prepare_setup([
            Response(status=401),
            Response(data={"jwt": "offline-token", "user": {"institutionId": 22, "associatedParents": []}}),
        ], schools=schools)
        with patches, self.assertLogs(level="WARNING"):
            # No reauth: the account's credentials were accepted by school two.
            self.assertFalse(await integration.async_setup_entry(hass, entry))
        self.assertEqual(len(session.posts), 2)
        self.assertFalse(hass.data)

    def owner_entry(self, recorded=None):
        entry = SimpleNamespace(entry_id="e1", data={"student_schools": recorded} if recorded else {})
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=Mock()))
        return hass, entry

    def student(self, student_id, school):
        return {"id": student_id, "_institution_id": school}

    def test_student_owner_is_recorded_once_and_unique_students_stay(self):
        hass, entry = self.owner_entry()
        students = [self.student(1, 11), self.student(2, 22)]
        self.assertEqual(integration._resolve_student_owners(hass, entry, students), students)
        saved = hass.config_entries.async_update_entry.call_args.kwargs["data"]["student_schools"]
        self.assertEqual(saved, {"1": 11, "2": 22})

    def resolve(self, students, recorded=None, existing=(), incomplete=False):
        hass, entry = self.owner_entry(recorded)
        with patch.object(integration, "er") as registry:
            registry.async_entries_for_config_entry.return_value = [
                SimpleNamespace(unique_id=f"schulmanager_lessons_this_week_{sid}") for sid in existing
            ]
            kept = integration._resolve_student_owners(hass, entry, students, incomplete)
        return kept, hass, entry

    def test_duplicate_id_without_recorded_owner_is_ambiguous_on_new_and_old_entries(self):
        for existing in ((), (7,)):
            with self.subTest(existing=existing), self.assertLogs(integration._LOGGER, "WARNING") as logs:
                kept, hass, _ = self.resolve(
                    [self.student(7, 11), self.student(7, 22), self.student(8, 11)], existing=existing
                )
            self.assertEqual(kept, [self.student(8, 11)])
            saved = hass.config_entries.async_update_entry.call_args.kwargs["data"]["student_schools"]
            self.assertEqual(saved, {"8": 11})            # the ambiguous ID is never recorded
            self.assertNotIn("7", "".join(logs.output))

    def test_recorded_owner_keeps_its_id_and_the_other_school_is_withheld(self):
        with self.assertLogs(integration._LOGGER, "WARNING"):
            kept, hass, _ = self.resolve([self.student(7, 22), self.student(7, 11)], recorded={"7": 11})
        self.assertEqual(kept, [self.student(7, 11)])
        hass.config_entries.async_update_entry.assert_not_called()

    def test_entity_never_switches_to_another_school_after_outage_or_restart(self):
        # School 11 owned ID 7. After an outage only school 22 delivers ID 7: withheld.
        with self.assertLogs(integration._LOGGER, "WARNING"):
            kept, hass, _ = self.resolve([self.student(7, 22)], recorded={"7": 11}, incomplete=True)
        self.assertEqual(kept, [])
        hass.config_entries.async_update_entry.assert_not_called()   # owner never overwritten

    def test_existing_entities_without_owner_wait_for_all_schools_before_an_owner_is_recorded(self):
        # Entities of ID 7 exist from before the owner was recorded; school 11 is unreachable.
        with self.assertLogs(integration._LOGGER, "WARNING"):
            kept, hass, _ = self.resolve([self.student(7, 22)], existing=(7,), incomplete=True)
        self.assertEqual(kept, [])
        hass.config_entries.async_update_entry.assert_not_called()
        # Everything reachable and unique: the owner is recorded, nothing is withheld.
        kept, hass, _ = self.resolve([self.student(7, 22)], existing=(7,), incomplete=False)
        self.assertEqual(kept, [self.student(7, 22)])
        # No entities yet for that ID: an unreachable school does not block it.
        kept, _, _ = self.resolve([self.student(7, 22)], existing=(), incomplete=True)
        self.assertEqual(kept, [self.student(7, 22)])

    async def test_update_listener_reloads_once_for_changed_options_or_credentials_only(self):
        data = {"email": "synthetic@example.invalid", "password": "synthetic-old", "student_schools": {}}
        entry = SimpleNamespace(entry_id="e1", options={"include_homework": True}, data=dict(data))
        hass = SimpleNamespace(
            data={integration.DOMAIN: {"e1": {
                "options": {"include_homework": True},
                "credentials": ("synthetic@example.invalid", "synthetic-old"),
            }}},
            config_entries=SimpleNamespace(async_reload=AsyncMock()),
        )
        # Recorded school owners are data, not credentials: no reload.
        entry.data = {**data, "student_schools": {"7": 11}}
        await integration.async_update_options(hass, entry)
        hass.config_entries.async_reload.assert_not_awaited()
        # A changed password (reauth) reloads exactly once.
        entry.data = {**data, "password": "synthetic-new"}
        await integration.async_update_options(hass, entry)
        hass.config_entries.async_reload.assert_awaited_once_with("e1")
        hass.config_entries.async_reload.reset_mock()
        # Changed options reload as before.
        entry.data = dict(data)
        entry.options = {"include_homework": False}
        await integration.async_update_options(hass, entry)
        hass.config_entries.async_reload.assert_awaited_once_with("e1")


def real_fixture():
    return Session({
        ORIGIN: Response((FIXTURES / "index.html").read_text()),
        ORIGIN + "static/main-3NS7PKZO.js": Response((FIXTURES / "main.js").read_text(), url=ORIGIN + "static/main-3NS7PKZO.js"),
        ORIGIN + "static/chunk-VHWXMUR6.js": Response((FIXTURES / "api-chunk.js").read_text(), url=ORIGIN + "static/chunk-VHWXMUR6.js"),
    })


class BundleDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_public_fixture_and_imported_binding(self):
        session = real_fixture()
        self.assertEqual(await bundle.detect_bundle_version(session, ORIGIN), VERSION)
        self.assertIn(ORIGIN + "static/chunk-VHWXMUR6.js", session.gets)

    async def test_url_forms_redirect_document_base_and_duplicate_fetches(self):
        for reference, expected in (
            ("a.js", "https://cdn.example/app/a.js"),
            ("/a.js", "https://cdn.example/a.js"),
            ("https://static.example/a.js", "https://static.example/a.js"),
            ("//static.example/a.js", "https://static.example/a.js"),
        ):
            with self.subTest(reference=reference):
                session = Session({
                    ORIGIN: Response(f'<base href="/app/"><script src="{reference}"></script>', url="https://cdn.example/redirect/index"),
                    expected: Response('const p={bundleVersion:"123456789a"};', url=expected),
                })
                self.assertEqual(await bundle.detect_bundle_version(session, ORIGIN), "123456789a")
                self.assertEqual(session.gets, [ORIGIN, expected])

    async def test_js_redirect_controls_relative_imports_and_cycles_are_deduplicated(self):
        session = Session({
            ORIGIN: Response('<script src="main.js"></script><script src="main.js"></script>'),
            ORIGIN + "main.js": Response('import "./chunk.js";import("./chunk.js");', url="https://cdn.example/sub/main.js"),
            "https://cdn.example/sub/chunk.js": Response('import "./main.js"; const p={bundleVersion:"123456789a"};'),
        })
        self.assertEqual(await bundle.detect_bundle_version(session, ORIGIN), "123456789a")
        self.assertEqual(session.gets.count(ORIGIN + "main.js"), 1)
        self.assertEqual(session.gets.count("https://cdn.example/sub/chunk.js"), 1)

    def test_semantic_version_wins_over_unrelated_hashes(self):
        source = 'fetch("/api/calls");var hash="aaaaaaaaaa";var x="123456789a";var p={bundleVersion:x,requests:e};'
        self.assertEqual(bundle.version_in_source(source), "123456789a")
        self.assertIsNone(bundle.version_in_source('post("/api/calls", "3505280ee7");'))
        self.assertIsNone(bundle.version_in_source('var x="123456789a";x=other;var p={bundleVersion:x};'))
        self.assertIsNone(bundle.version_in_source('var p={bundleVersion:x};'))
        self.assertIsNone(bundle.version_in_source('var p={bundleVersion:"123456789a"};var q={bundleVersion:"aaaaaaaaaa"};'))
        self.assertEqual(bundle.version_in_source('var p={"bundleVersion":"123456789a"};'), "123456789a")

    async def test_empty_missing_http_error_timeout_and_bad_base_are_distinct(self):
        for response, expected in (
            (Response(""), "value detection"),
            (Response('<script src="main.js"></script>'), "JS fetch: HTTP 404"),
            (Response(status=503), "HTML fetch: HTTP 503"),
            (TimeoutError("private response"), "HTML fetch: TimeoutError"),
            (Response('<base href="javascript:bad">'), "resource resolution"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(bundle.BundleDetectionError, expected):
                    await bundle.detect_bundle_version(Session({ORIGIN: response}), ORIGIN)

    async def test_resource_depth_count_size_and_total_time_limits(self):
        session = Session({ORIGIN: Response('<script src="main.js"></script>')})
        session.resources[ORIGIN + "main.js"] = Response('import "./next.js";', url=ORIGIN + "main.js")
        session.resources[ORIGIN + "next.js"] = Response('import "./third.js";', url=ORIGIN + "next.js")
        session.resources[ORIGIN + "third.js"] = Response('import "./too-deep.js";', url=ORIGIN + "third.js")
        with self.assertRaises(bundle.BundleDetectionError):
            await bundle.detect_bundle_version(session, ORIGIN)
        self.assertNotIn(ORIGIN + "too-deep.js", session.gets)
        with patch.object(bundle, "MAX_RESOURCES", 1):
            session.gets.clear()
            with self.assertRaises(bundle.BundleDetectionError):
                await bundle.detect_bundle_version(session, ORIGIN)
            self.assertEqual(len(session.gets), 2)  # HTML plus one JS resource
        with patch.object(bundle, "MAX_BYTES", 2):
            with self.assertRaisesRegex(bundle.BundleDetectionError, "size limit"):
                await bundle.detect_bundle_version(Session({ORIGIN: Response("long")}), ORIGIN)
        async def slow(*args):
            await asyncio.sleep(1)
        with patch.object(bundle, "fetch_source", side_effect=slow), patch.object(bundle, "DISCOVERY_TIMEOUT", 0.001):
            with self.assertRaisesRegex(bundle.BundleDetectionError, "discovery timeout"):
                await bundle.detect_bundle_version(session, ORIGIN)


class APIMaintenanceTests(unittest.IsolatedAsyncioTestCase):
    def client(self, replies=()):
        client = api_module.SchulmanagerAPI("private-email", "private-password", Session(replies=replies))
        client.token, client.token_expires = "private-token", datetime.now() + timedelta(hours=1)
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        client.authenticate = AsyncMock()
        return client

    async def test_discovery_cache_expiry_and_concurrent_cache_miss(self):
        client = self.client()
        self.assertEqual(await asyncio.gather(*(client._ensure_bundle_version() for _ in range(4))), [VERSION] * 4)
        client._detect_bundle_version.assert_awaited_once()
        self.assertEqual(client.bundle_version_source, "detected")
        client.bundle_version_expires = datetime.now() - timedelta(seconds=1)
        client._detect_bundle_version.return_value = "123456789a"
        self.assertEqual(await client._ensure_bundle_version(), "123456789a")
        self.assertEqual(client._detect_bundle_version.await_count, 2)

    async def test_failed_detection_keeps_last_success_and_short_failure_cache(self):
        client = self.client()
        client.last_successful_bundle_version = "123456789a"
        client._detect_bundle_version.side_effect = bundle.BundleDetectionError("HTML fetch: HTTP 503")
        with self.assertLogs(api_module._LOGGER, "WARNING") as logs:
            self.assertEqual(await client._ensure_bundle_version(), "123456789a")
        self.assertEqual(client.bundle_version_source, "last_api_success")
        self.assertEqual(await client._ensure_bundle_version(), "123456789a")
        client._detect_bundle_version.assert_awaited_once()
        self.assertLess(client.bundle_version_expires - datetime.now(), timedelta(minutes=6))
        self.assertIn("HTML fetch", logs.output[0])

    async def test_emergency_and_previous_detection_are_distinguished(self):
        for previous, expected, source in ((None, "3505280ee7", "emergency_fallback"),
                                           (VERSION, VERSION, "previous_detection")):
            client = self.client()
            client.bundle_version = previous
            client._detect_bundle_version.side_effect = bundle.BundleDetectionError("value detection")
            with self.assertLogs(api_module._LOGGER, "WARNING"):
                self.assertEqual(await client._ensure_bundle_version(), expected)
            self.assertEqual(client.bundle_version_source, source)
            self.assertIsNone(client.last_successful_bundle_version)

    async def test_http_nested_and_explicit_version_rejections_retry_once(self):
        success = {"results": [{"status": 200, "data": []}]}
        for first, expected_auth in (
            (Response(status=401, data=ValueError("private body")), 1),
            (Response(status=403, data={}), 1),
            (Response(data={"results": [{"status": 403}]}), 1),
            (Response(data={"responses": [{"status": 401}]}), 1),
            (Response(status=409, data={"code": "BUNDLE_VERSION_MISMATCH"}), 0),
        ):
            with self.subTest(status=first.status, data=first.data):
                client = self.client([first, Response(data=success)])
                client._detect_bundle_version.side_effect = ["123456789a", VERSION]
                with self.assertLogs(api_module._LOGGER, "WARNING"):
                    self.assertEqual(await client._make_api_call([{"private-student": "secret"}]), success)
                self.assertEqual(len(client.session.posts), 2)
                self.assertEqual(client.authenticate.await_count, expected_auth)
                self.assertEqual(client.last_successful_bundle_version, VERSION)
                self.assertEqual([p[1]["json"]["bundleVersion"] for p in client.session.posts], ["123456789a", VERSION])

    async def test_mixed_rejections_share_budget_and_do_not_confirm_failed_version(self):
        client = self.client([Response(status=401, data={}), Response(data={"results": [{"status": 403}]})])
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            with self.assertRaises(api_module.SchulmanagerAPIError):
                await client._make_api_call([])
        self.assertEqual(len(client.session.posts), 2)
        self.assertIsNone(client.last_successful_bundle_version)

    async def test_normal_http_failure_json_error_and_server_timeout_do_not_retry(self):
        for reply in (Response(status=500, data={"error": "private-response"}),
                      Response(data=ValueError("private-json")), Response(data=[])):
            client = self.client([reply])
            with self.assertRaises(api_module.SchulmanagerAPIError) as err:
                await client._make_api_call([])
            self.assertNotIn("private", str(err.exception))
            self.assertEqual(len(client.session.posts), 1)
        client = self.client()
        client.session.post = Mock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError):
            await client._make_api_call([])
        self.assertEqual(client.session.post.call_count, 1)

    async def test_authentication_refresh_keeps_school_selection(self):
        client = self.client()
        client.token = None
        client.institution_id = 42
        await client._ensure_authenticated()
        client.authenticate.assert_awaited_once_with(institution_id=42)

    async def test_real_authentication_and_multi_school_login_paths(self):
        client = api_module.SchulmanagerAPI("synthetic-user", "synthetic-password", Session(replies=[
            Response(data={"jwt": "synthetic-token", "user": {"institutionId": 42}}),
        ]))
        await client.authenticate(institution_id=42)
        self.assertEqual(client.token, "synthetic-token")
        self.assertEqual(client.institution_id, 42)
        self.assertGreater(client.token_expires, datetime.now())
        self.assertEqual(client.session.posts, [(api_module.LOGIN_URL, {"json": {
            "emailOrUsername": "synthetic-user", "password": "synthetic-password",
            "mobileApp": False, "institutionId": 42,
        }})])
        client.session = Session(replies=[Response(data={"multipleAccounts": [{"id": 42}, {"id": 43}]})])
        await client.authenticate()
        self.assertIsNone(client.token)
        self.assertEqual(len(client.get_multiple_accounts()), 2)
        self.assertEqual(len(client.session.posts), 1)
        self.assertIsNone(client.session.posts[0][1]["json"]["institutionId"])

    async def test_single_school_login_and_expired_token_use_direct_login(self):
        session = Session(replies=[
            Response(data={"jwt": "first-token", "user": {"institutionId": 42}}),
            Response(data={"token": "renewed-token", "user": {"institutionId": 42}}),
        ])
        client = api_module.SchulmanagerAPI("synthetic-user", "synthetic-password", session)
        await client.authenticate()
        self.assertEqual(client.institution_id, 42)
        client.token_expires = datetime.now() - timedelta(seconds=1)
        await client._ensure_authenticated()
        self.assertEqual(client.token, "renewed-token")
        self.assertEqual([url for url, _ in session.posts], [api_module.LOGIN_URL] * 2)
        self.assertEqual([p[1]["json"]["institutionId"] for p in session.posts], [None, 42])
        self.assertTrue(all("hash" not in p[1]["json"] for p in session.posts))

    async def test_login_failures_are_bounded_and_do_not_log_credentials(self):
        for reply in (Response(status=401), Response(status=403), Response(status=429),
                      Response(status=500), Response(data={})):
            with self.subTest(status=reply.status):
                session = Session(replies=[reply])
                client = api_module.SchulmanagerAPI("private-email", "private-password", session)
                with self.assertLogs(api_module._LOGGER, "ERROR") as logs:
                    with self.assertRaises(api_module.SchulmanagerAPIError) as err:
                        await client.authenticate(institution_id=42)
                self.assertEqual(len(session.posts), 1)
                self.assertIsNone(client.token)
                self.assertNotIn("private", str(err.exception) + " ".join(logs.output))

    async def test_api_auth_rejection_reauthenticates_with_new_login_protocol(self):
        success = {"results": [{"status": 200, "data": []}]}
        session = Session(replies=[
            Response(data={"jwt": "initial-token", "user": {"institutionId": 42}}),
            Response(status=401, data={}),
            Response(data={"jwt": "refreshed-token", "user": {"institutionId": 42}}),
            Response(data=success),
        ])
        client = api_module.SchulmanagerAPI("synthetic-user", "synthetic-password", session)
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        await client.authenticate(institution_id=42)
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            self.assertEqual(await client._make_api_call([]), success)
        self.assertEqual([url for url, _ in session.posts], [
            api_module.LOGIN_URL, api_module.CALLS_URL,
            api_module.LOGIN_URL, api_module.CALLS_URL,
        ])
        self.assertEqual(session.posts[2][1]["json"]["institutionId"], 42)
        self.assertEqual(session.posts[3][1]["headers"]["Authorization"], "Bearer refreshed-token")

    async def test_schedule_cannot_add_a_second_nested_retry_budget(self):
        client = self.client([Response(status=401, data={}), Response(data={"results": [{"status": 403}]})])
        client.get_students = AsyncMock(return_value=[{"id": 42}])
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            with self.assertRaises(api_module.SchulmanagerAPIError):
                await client.get_schedule(42, datetime.now().date(), datetime.now().date())
        self.assertEqual(len(client.session.posts), 2)

    async def test_logs_never_expose_request_headers_or_response_bodies(self):
        client = self.client([Response(data={"results": [{"status": 200, "data": "private-response"}]})])
        with self.assertLogs(api_module._LOGGER, "DEBUG") as logs:
            await client._make_api_call([{"student": "private-student"}])
        self.assertNotIn("private", " ".join(logs.output))


    async def test_api_logs_and_exceptions_hide_untrusted_statuses_and_error_text(self):
        private = "synthetic-student@example.invalid"
        client = self.client([Response(status=500, data={"results": [
            {"status": 503}, {"status": private}, {"status": {"token": private}},
        ]})])
        with self.assertLogs(api_module._LOGGER, "DEBUG") as logs:
            with self.assertRaisesRegex(api_module.SchulmanagerAPIError, "HTTP 500") as rejected:
                await client._make_api_call([])
        self.assertIn("503", " ".join(logs.output))
        self.assertNotIn(private, " ".join(logs.output) + str(rejected.exception))

        client = api_module.SchulmanagerAPI("synthetic-login", "synthetic-password", Session())
        client.session.post = Mock(side_effect=TimeoutError(private))
        with self.assertLogs(api_module._LOGGER, "ERROR") as logs:
            with self.assertRaisesRegex(api_module.SchulmanagerAPIError, "timeout") as timed_out:
                await client.authenticate()
        self.assertEqual(timed_out.exception.reason, "timeout")
        self.assertNotIn(private, " ".join(logs.output) + "".join(
            traceback.format_exception(timed_out.exception)
        ))


class Registry:
    """Entry-scoped strict public API; collisions fail instead of silently merging."""
    def __init__(self):
        self.entries = []

    def async_get_device_by_identifier(self, identifier, config_entry_id):
        return next((d for d in self.entries if d.config_entry_id == config_entry_id and identifier in d.identifiers), None)

    def async_get_or_create(self, *, config_entry_id, identifiers, name, manufacturer, model,
                            via_device_id=None, entry_type=None):
        matches = [d for d in self.entries if d.config_entry_id == config_entry_id and d.identifiers & identifiers]
        assert len(matches) <= 1, "Unsafe collision reconciliation"
        if not matches:
            device = SimpleNamespace(id=f"device-{len(self.entries)}", config_entry_id=config_entry_id,
                                     identifiers=set(), area_id=None, name_by_user=None,
                                     disabled_by=None, labels=set(), config_subentry_id=None)
            self.entries.append(device)
        else:
            device = matches[0]
        device.identifiers |= identifiers
        device.name, device.via_device_id = name, via_device_id
        return device


class DeviceMaintenanceTests(unittest.TestCase):
    student = {"id": 42, "firstname": "Synthetic", "lastname": "Student"}

    def test_fresh_setup_links_service_and_reload_is_idempotent(self):
        registry = Registry()
        for _ in range(3):
            devices.async_register_devices(registry, "entry-a", [self.student])
        self.assertEqual(len(registry.entries), 2)
        service, student = registry.entries
        self.assertEqual(student.via_device_id, service.id)
        self.assertEqual(student.identifiers, {("schulmanager_online", "42"), ("schulmanager_online", "student_42")})

    def test_old_new_and_both_identifiers_keep_ids_and_user_assignments(self):
        for identifiers in ({"42"}, {"student_42"}, {"42", "student_42"}):
            with self.subTest(identifiers=identifiers):
                registry = Registry()
                old = registry.async_get_or_create(config_entry_id="entry-a", identifiers={("schulmanager_online", x) for x in identifiers},
                                                  name="Original", manufacturer="", model="")
                old.area_id, old.name_by_user, old.labels = "room", "Chosen name", {"family"}
                old.disabled_by = "user"
                for _ in range(2):
                    devices.async_register_devices(registry, "entry-a", [self.student])
                self.assertIs(registry.async_get_device_by_identifier(("schulmanager_online", "42"), "entry-a"), old)
                self.assertEqual((old.area_id, old.name_by_user, old.labels, old.disabled_by), ("room", "Chosen name", {"family"}, "user"))
                self.assertEqual(len(registry.entries), 2)

    def test_same_student_id_in_two_entries_is_not_shared(self):
        registry = Registry()
        for entry in ("entry-a", "entry-b", "entry-a", "entry-b"):
            devices.async_register_devices(registry, entry, [self.student])
        self.assertEqual(len(registry.entries), 4)
        a = registry.async_get_device_by_identifier(("schulmanager_online", "42"), "entry-a")
        b = registry.async_get_device_by_identifier(("schulmanager_online", "42"), "entry-b")
        self.assertNotEqual(a.id, b.id)
        self.assertNotEqual(a.via_device_id, b.via_device_id)

    def test_separate_legacy_device_is_preserved_with_all_links(self):
        registry = Registry()
        current = registry.async_get_or_create(config_entry_id="entry-a", identifiers={("schulmanager_online", "42")}, name="Current", manufacturer="", model="")
        legacy = registry.async_get_or_create(config_entry_id="entry-a", identifiers={("schulmanager_online", "student_42")}, name="Legacy", manufacturer="", model="")
        legacy.area_id, legacy.name_by_user, legacy.config_subentry_id = "room", "Keep", "subentry"
        legacy.entities = [{"disabled_by": "user"}]
        legacy.children = ["dependent-device"]
        before = vars(legacy).copy()
        with self.assertLogs(devices._LOGGER, "WARNING"):
            for _ in range(2):
                devices.async_register_devices(registry, "entry-a", [self.student])
        self.assertEqual(len(registry.entries), 3)
        self.assertEqual(vars(legacy), before)
        self.assertEqual(current.identifiers, {("schulmanager_online", "42")})
