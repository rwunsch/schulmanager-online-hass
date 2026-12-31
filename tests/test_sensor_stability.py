"""Stability tests for Schulmanager Online sensor helpers."""
from __future__ import annotations

import importlib
import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

# The sensor views come from the library; the integration passes them HA's local date.
from aioschulmanager import parsing


REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "custom_components.schulmanager_online"
PACKAGE_PATH = REPO_ROOT / "custom_components" / "schulmanager_online"


def _install_namespace_package() -> None:
    """Load integration modules without executing the HA package __init__."""
    custom_components = sys.modules.setdefault(
        "custom_components", types.ModuleType("custom_components")
    )
    custom_components.__path__ = [str(REPO_ROOT / "custom_components")]

    package = types.ModuleType(PACKAGE_NAME)
    package.__path__ = [str(PACKAGE_PATH)]
    sys.modules[PACKAGE_NAME] = package


def _install_homeassistant_stubs() -> None:
    """Install the small HA surface needed to import the coordinator."""
    homeassistant = sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))

    const = types.ModuleType("homeassistant.const")

    class Platform:
        SENSOR = "sensor"
        CALENDAR = "calendar"
        BUTTON = "button"
        TODO = "todo"

    const.Platform = Platform
    sys.modules["homeassistant.const"] = const
    homeassistant.const = const

    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    sys.modules["homeassistant.core"] = core
    homeassistant.core = core

    util = types.ModuleType("homeassistant.util")
    dt = types.ModuleType("homeassistant.util.dt")
    dt.now = lambda: datetime.now(ZoneInfo("Europe/Berlin"))
    util.dt = dt
    sys.modules["homeassistant.util"] = util
    sys.modules["homeassistant.util.dt"] = dt
    homeassistant.util = util

    helpers = types.ModuleType("homeassistant.helpers")
    sys.modules["homeassistant.helpers"] = helpers
    homeassistant.helpers = helpers

    exceptions = types.ModuleType("homeassistant.exceptions")
    exceptions.ConfigEntryAuthFailed = type("ConfigEntryAuthFailed", (Exception,), {})
    exceptions.ServiceValidationError = type("ServiceValidationError", (Exception,), {})
    sys.modules["homeassistant.exceptions"] = exceptions
    homeassistant.exceptions = exceptions

    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = object
    sys.modules["homeassistant.config_entries"] = config_entries
    homeassistant.config_entries = config_entries

    device_registry = types.ModuleType("homeassistant.helpers.device_registry")
    device_registry.DeviceInfo = dict
    sys.modules["homeassistant.helpers.device_registry"] = device_registry
    helpers.device_registry = device_registry

    update_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")

    class DataUpdateCoordinator:
        def __init__(self, hass, logger, name, update_interval, config_entry=None):
            self.config_entry = config_entry
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None

    class UpdateFailed(Exception):
        pass

    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
    update_coordinator.UpdateFailed = UpdateFailed
    sys.modules["homeassistant.helpers.update_coordinator"] = update_coordinator
    helpers.update_coordinator = update_coordinator


_install_namespace_package()
_install_homeassistant_stubs()


class SensorHelperStabilityTest(unittest.TestCase):
    """Verify public sensor attributes keep stable shapes."""

    def test_schedule_attributes_use_empty_lists_for_missing_data(self):
        for value in ({}, {"next_school_day": None}, {"next_school_day": "unavailable"}):
            attributes = parsing.get_next_school_day_lessons_attributes(value)
            self.assertEqual(attributes["lessons"], [])
            self.assertEqual(attributes["lessons_by_hour"], {})
            self.assertEqual(attributes["subjects"], [])
            self.assertEqual(attributes["teachers"], [])

    def test_week_attributes_ignore_non_list_values(self):
        attributes = parsing.get_this_week_attributes({"this_week": "unknown"})
        self.assertEqual(attributes["lessons"], [])
        self.assertEqual(attributes["lessons_by_day"], {})

        attributes = parsing.get_next_week_attributes({"next_week": None})
        self.assertEqual(attributes["lessons"], [])
        self.assertEqual(attributes["lessons_by_day"], {})

    def test_changes_detected_handles_unknown_and_partial_fields(self):
        attributes = parsing.get_changes_detected_attributes(
            {"changes_detected": "unavailable"}
        )
        self.assertEqual(attributes["changes"], [])
        self.assertEqual(attributes["has_changes"], False)

        attributes = parsing.get_changes_detected_attributes(
            {
                "changes_detected": {
                    "has_changes": True,
                    "change_count": 1,
                    "changes": [None, {"type": "modified", "field_changes": [None]}],
                }
            }
        )
        self.assertEqual(len(attributes["changes"]), 1)
        self.assertEqual(attributes["changes"][0]["type"], "modified")

    def test_exams_upcoming_handles_empty_and_unavailable_data(self):
        for value in ({}, {"exams": None}, {"exams": "unknown"}):
            attributes = parsing.get_exams_upcoming_attributes(value, datetime.now().date())
            self.assertEqual(attributes["exams"], [])
            self.assertEqual(attributes["subjects"], [])
            self.assertEqual(attributes["count"], 0)
            self.assertEqual(attributes["next_exam_date"], "")

    def test_exams_upcoming_normal_data(self):
        upcoming_date = (datetime.now().date() + timedelta(days=1)).isoformat()
        attributes = parsing.get_exams_upcoming_attributes(
            {
                "exams": {
                    "data": [
                        {
                            "date": upcoming_date,
                            "subject": {"name": "Mathematik", "abbreviation": "M"},
                            "type": {"name": "Test"},
                        }
                    ]
                }
            },
            datetime.now().date(),
        )
        self.assertEqual(attributes["count"], 1)
        self.assertEqual(attributes["exams"][0]["subject"], "Mathematik")
        self.assertTrue(attributes["exams"][0]["is_next_exam"])


class CoordinatorFallbackTest(unittest.IsolatedAsyncioTestCase):
    """Verify coordinator fallback data stays stable after API failures."""

    @classmethod
    def setUpClass(cls):
        _install_homeassistant_stubs()
        cls.coordinator_module = importlib.import_module(f"{PACKAGE_NAME}.coordinator")
        cls.api_module = importlib.import_module("aioschulmanager.client")

    async def test_reuses_last_successful_data_after_timeout(self):
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(),
            api_instances={1: Mock(get_schedule=AsyncMock())},
            options={"include_homework": False, "include_exams": False, "include_letters": False},
        )
        student = {"id": 1, "firstname": "Ada", "lastname": "Lovelace"}
        coordinator.students = [student]
        coordinator._last_successful_student_data[(None, 1)] = {
            "info": student,
            "schedule": [{"date": "2999-01-01", "class_hour_number": 1}],
            "current_lesson": None,
            "next_lesson": None,
            "today_lessons": [],
            "today_changes": [],
            "tomorrow_lessons": [],
            "next_school_day": [],
            "this_week": [],
            "next_week": [],
            "changes_detected": {"has_changes": False, "changes": [], "change_count": 0},
            "homework": {"homeworks": []},
            "grades": {"grades": []},
            "exams": {"exams": [], "data": []},
            "_data_status": "loaded",
            "_last_error": "",
        }

        api = coordinator.api_instances[1]
        private = "synthetic-student@example.invalid"
        api.get_schedule.side_effect = TimeoutError(private)

        with self.assertLogs(self.coordinator_module._LOGGER, "DEBUG") as logs:
            data = await coordinator._async_update_data()
        self.assertNotIn(private, " ".join(logs.output))
        student_data = data["students"][1]

        self.assertEqual(student_data["_data_status"], "stale")
        self.assertIn("timeout", student_data["_last_error"])
        self.assertNotIn(private, student_data["_last_error"])
        self.assertEqual(student_data["schedule"], [{"date": "2999-01-01", "class_hour_number": 1}])
        self.assertEqual(student_data["changes_detected"]["changes"], [])

    async def test_uses_empty_defaults_after_authentication_error_without_previous_data(self):
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(),
            api_instances={1: Mock(get_schedule=AsyncMock())},
            options={"include_homework": False, "include_exams": False, "include_letters": False},
        )
        student = {"id": 2, "firstname": "Grace", "lastname": "Hopper"}
        coordinator.students = [student]

        api = coordinator.api_instances[1]
        api.get_schedule.side_effect = self.api_module.SchulmanagerAPIError("bad auth")

        data = await coordinator._async_update_data()
        student_data = data["students"][2]

        self.assertEqual(student_data["_data_status"], "not_loaded")
        self.assertEqual(student_data["schedule"], [])
        self.assertEqual(student_data["next_school_day"], [])
        self.assertEqual(student_data["changes_detected"]["changes"], [])
        self.assertEqual(student_data["exams"]["data"], [])

    def coordinator_for(self, api_instances, students):
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(),
            api_instances=api_instances,
            options={"include_homework": False, "include_exams": False, "include_letters": False},
        )
        coordinator.students = students
        return coordinator

    @staticmethod
    def fake_api(*, rejected=False):
        return Mock(
            auth_rejected=rejected,
            get_schedule=AsyncMock(return_value={}),
            get_class_hours=AsyncMock(return_value=[]),
        )

    async def test_rejected_login_for_every_school_raises_auth_failed_without_requests(self):
        from homeassistant.exceptions import ConfigEntryAuthFailed
        apis = {1: self.fake_api(rejected=True), 2: self.fake_api(rejected=True)}
        coordinator = self.coordinator_for(apis, [
            {"id": 1, "_institution_id": 1}, {"id": 2, "_institution_id": 2},
        ])
        with self.assertRaises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()
        for api in apis.values():
            api.get_schedule.assert_not_awaited()

    async def test_login_rejected_during_refresh_raises_auth_failed_not_update_failed(self):
        from homeassistant.exceptions import ConfigEntryAuthFailed
        api = self.fake_api()

        async def rejected(*args):
            api.auth_rejected = True
            raise self.api_module.SchulmanagerAuthError("login rejected")

        api.get_schedule.side_effect = rejected
        coordinator = self.coordinator_for({1: api}, [
            {"id": 1, "_institution_id": 1}, {"id": 2, "_institution_id": 1},
        ])
        with self.assertRaises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()

    async def test_one_rejected_school_keeps_the_reachable_school_available(self):
        rejected, healthy = self.fake_api(rejected=True), self.fake_api()
        rejected.get_schedule.side_effect = self.api_module.SchulmanagerAuthError("login rejected")
        coordinator = self.coordinator_for({1: rejected, 2: healthy}, [
            {"id": 1, "_institution_id": 1}, {"id": 2, "_institution_id": 2},
        ])
        data = await coordinator._async_update_data()
        self.assertEqual(data["students"][2]["_data_status"], "loaded")
        self.assertEqual(data["students"][1]["_data_status"], "not_loaded")

    async def test_module_permission_error_is_a_partial_failure_not_reauth(self):
        api = self.fake_api()
        api.get_schedule.side_effect = self.api_module.SchulmanagerAPIError(
            "forbidden", reason="access_denied"
        )
        coordinator = self.coordinator_for({1: api}, [{"id": 1, "_institution_id": 1}])
        data = await coordinator._async_update_data()
        self.assertEqual(data["students"][1]["_data_status"], "not_loaded")
        self.assertIn("access_denied", data["students"][1]["_last_error"])


class PartialUpdateTest(unittest.IsolatedAsyncioTestCase):
    """Each school, student and API module succeeds or fails on its own."""

    T1, T2, T3 = (datetime(2999, 1, 1, 8, 0), datetime(2999, 1, 1, 8, 15), datetime(2999, 1, 1, 8, 30))

    @classmethod
    def setUpClass(cls):
        _install_homeassistant_stubs()
        cls.coordinator_module = importlib.import_module(f"{PACKAGE_NAME}.coordinator")
        cls.api_module = importlib.import_module("aioschulmanager.client")

    def error(self, reason="module_error"):
        return self.api_module.SchulmanagerAPIError("synthetic failure", reason=reason)

    def fake_api(self):
        return Mock(
            auth_rejected=False,
            get_schedule=AsyncMock(return_value={"lessons": []}),
            get_class_hours=AsyncMock(return_value=[{"number": 1}]),
            get_homework=AsyncMock(return_value={"status": 200, "data": [{"id": "hw-1"}]}),
            get_exams=AsyncMock(return_value={"status": 200, "data": [{"id": "ex-1"}]}),
            get_grades=AsyncMock(return_value={"status": 200, "data": []}),
            get_letters=AsyncMock(return_value={"status": 200, "data": [{"id": "l-1"}]}),
        )

    def coordinator_for(self, api_instances, students, **options):
        options = {"include_homework": True, "include_exams": True, "include_letters": True, **options}
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(), api_instances=api_instances, options=options,
        )
        coordinator.students = students
        return coordinator

    async def refresh(self, coordinator, when):
        with patch.object(self.coordinator_module, "_now_local", return_value=when):
            return await coordinator._async_update_data()

    async def test_failed_module_keeps_last_valid_data_and_success_time(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        first = await self.refresh(coordinator, self.T1)
        self.assertEqual(first["students"][5]["_data_status"], "loaded")
        api.get_homework.side_effect = self.error()
        api.get_exams.return_value = {"status": 200, "data": [{"id": "ex-2"}]}
        second = await self.refresh(coordinator, self.T2)
        student = second["students"][5]
        self.assertEqual(student["_data_status"], "partial")
        self.assertEqual(student["homework"]["data"], [{"id": "hw-1"}])      # last valid
        self.assertEqual(student["exams"]["data"], [{"id": "ex-2"}])          # other module fresh
        sources = student["_sources"]
        self.assertEqual(sources["homework"]["status"], "stale")
        self.assertEqual(sources["homework"]["last_success"], self.T1.isoformat())
        self.assertEqual(sources["homework"]["last_error"], "module_error")
        self.assertEqual(sources["exams"]["last_success"], self.T2.isoformat())
        self.assertEqual(sources["schedule"]["last_success"], self.T2.isoformat())
        # Recovery: the module becomes ok again and advances its own timestamp.
        api.get_homework.side_effect = None
        third = await self.refresh(coordinator, self.T3)
        self.assertEqual(third["students"][5]["_data_status"], "loaded")
        self.assertEqual(third["students"][5]["_sources"]["homework"]["last_success"], self.T3.isoformat())

    def module_failure(self, status):
        """The error a module result with this status raises inside an outer HTTP 200 answer."""
        try:
            self.api_module.SchulmanagerAPI._unwrap_result(
                {"results": [{"status": status, "data": [{"private": "synthetic body"}]}]},
                0, "homework", "homeworks",
            )
        except self.api_module.SchulmanagerAPIError as err:
            return err
        self.fail("status was expected to fail")

    async def test_failed_module_shows_numeric_status_and_recovers(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        first = await self.refresh(coordinator, self.T1)
        self.assertNotIn("last_api_status", first["students"][5]["_sources"]["homework"])

        api.get_homework.side_effect = self.module_failure(503)
        second = await self.refresh(coordinator, self.T2)
        sources = second["students"][5]["_sources"]
        self.assertEqual(sources["homework"], {
            "status": "stale", "last_success": self.T1.isoformat(),
            "last_error": "module_error", "last_api_status": 503,
            "availability": "api_error",
        })
        # Other modules and the error summary are unchanged by the additive field.
        self.assertNotIn("last_api_status", sources["exams"])
        self.assertNotIn("last_api_status", sources["schedule"])
        self.assertEqual(second["students"][5]["_data_status"], "partial")
        self.assertEqual(
            second["students"][5]["_last_error"], "homework: API request failed (module_error)"
        )

        # A different failing status replaces the old one.
        api.get_homework.side_effect = self.module_failure(500)
        third = await self.refresh(coordinator, self.T3)
        self.assertEqual(third["students"][5]["_sources"]["homework"]["last_api_status"], 500)

        # The next successful fetch leaves no old code behind.
        api.get_homework.side_effect = None
        recovered = (await self.refresh(coordinator, self.T3))["students"][5]["_sources"]["homework"]
        self.assertEqual(recovered["status"], "ok")
        self.assertEqual(recovered["last_error"], "")
        self.assertNotIn("last_api_status", recovered)
        # ... and it stays gone for the following refresh and a copy of the sources.
        again = (await self.refresh(coordinator, self.T3))["students"][5]["_sources"]["homework"]
        self.assertNotIn("last_api_status", again)

    async def test_failure_without_valid_status_drops_the_field(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        invalid = []
        for value in (None, "500", 500.0, True, 0, 99, 600, [500]):
            err = self.error()
            err.api_status = value           # bypass the constructor's own validation
            invalid.append(err)
        for status in (None, "500", True, 0, 600):
            invalid.append(self.module_failure(status))
        invalid.append(TimeoutError())
        invalid.append(self.error("missing_result"))
        for failure in invalid:
            with self.subTest(failure=repr(getattr(failure, "api_status", None))):
                api.get_homework.side_effect = self.module_failure(500)
                with_status = await self.refresh(coordinator, self.T2)
                self.assertEqual(
                    with_status["students"][5]["_sources"]["homework"]["last_api_status"], 500)
                api.get_homework.side_effect = failure
                data = await self.refresh(coordinator, self.T3)
                entry = data["students"][5]["_sources"]["homework"]
                self.assertNotIn("last_api_status", entry)    # no stale code from before
                self.assertEqual(entry["status"], "stale")
                self.assertEqual(entry["last_success"], self.T1.isoformat())  # only T1 succeeded
                self.assertEqual(entry["last_error"], self.api_module.failure_reason(failure))

    async def test_status_is_recorded_for_every_failing_source(self):
        api = self.fake_api()
        coordinator = self.coordinator_for(
            {1: api}, [{"id": 5, "_institution_id": 1}], include_grades=True)
        api.get_schedule.side_effect = self.module_failure(502)
        api.get_homework.side_effect = self.module_failure(500)
        api.get_grades.side_effect = self.module_failure(404)
        api.get_exams.side_effect = self.module_failure(503)
        api.get_class_hours.side_effect = self.module_failure(504)
        api.get_letters.side_effect = self.module_failure(429)
        data = await self.refresh(coordinator, self.T1)
        sources = data["students"][5]["_sources"]
        self.assertEqual(
            {name: sources[name]["last_api_status"] for name in ("schedule", "homework", "grades", "exams")},
            {"schedule": 502, "homework": 500, "grades": 404, "exams": 503},
        )
        for name in ("schedule", "homework", "grades", "exams"):
            self.assertEqual(sources[name]["last_error"], "module_error")
            self.assertEqual(sources[name]["status"], "not_loaded")
        self.assertEqual(data["sources"]["class_hours"][1]["last_api_status"], 504)
        self.assertEqual(data["sources"]["letters"][1]["last_api_status"], 429)
        # Success on the next refresh clears all of them.
        for name in ("get_schedule", "get_homework", "get_grades", "get_exams",
                     "get_class_hours", "get_letters"):
            getattr(api, name).side_effect = None
        data = await self.refresh(coordinator, self.T2)
        for name in ("schedule", "homework", "grades", "exams"):
            self.assertNotIn("last_api_status", data["students"][5]["_sources"][name])
        self.assertNotIn("last_api_status", data["sources"]["class_hours"][1])
        self.assertNotIn("last_api_status", data["sources"]["letters"][1])

    async def test_outage_marks_modules_stale_without_borrowing_the_schedule_status(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_schedule.side_effect = self.api_module.SchulmanagerAPIError(
            "synthetic outage", reason="cannot_connect", retryable=True, api_status=503)
        sources = (await self.refresh(coordinator, self.T2))["students"][5]["_sources"]
        self.assertEqual(sources["schedule"]["last_api_status"], 503)
        for name in ("homework", "exams"):          # not queried, so no status of their own
            self.assertEqual(sources[name]["status"], "stale")
            self.assertNotIn("last_api_status", sources[name])

    async def test_valid_empty_answer_replaces_content_but_failures_do_not(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_homework.return_value = {"status": 200, "data": []}
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["students"][5]["homework"]["data"], [])
        self.assertEqual(data["students"][5]["_sources"]["homework"]["last_success"], self.T2.isoformat())
        for failure in (self.error("missing_result"), self.error("invalid_response"),
                        self.error("access_denied"), TimeoutError()):
            with self.subTest(failure=type(failure).__name__ + getattr(failure, "reason", "")):
                api.get_homework.return_value = {"status": 200, "data": [{"id": "hw-9"}]}
                await self.refresh(coordinator, self.T2)
                api.get_homework.side_effect = failure
                data = await self.refresh(coordinator, self.T3)
                api.get_homework.side_effect = None
                self.assertEqual(data["students"][5]["homework"]["data"], [{"id": "hw-9"}])
                self.assertEqual(data["students"][5]["_sources"]["homework"]["last_success"], self.T2.isoformat())

    async def test_schedule_failure_does_not_hide_valid_modules(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_schedule.side_effect = self.error()
        api.get_homework.return_value = {"status": 200, "data": [{"id": "hw-2"}]}
        student = (await self.refresh(coordinator, self.T2))["students"][5]
        self.assertEqual(student["_data_status"], "stale")
        self.assertEqual(student["homework"]["data"], [{"id": "hw-2"}])
        self.assertEqual(student["_sources"]["schedule"]["last_success"], self.T1.isoformat())
        self.assertEqual(student["_sources"]["homework"]["last_success"], self.T2.isoformat())

    async def test_connection_outage_keeps_everything_stale_and_recovers(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_schedule.side_effect = TimeoutError()
        api.get_homework.reset_mock(); api.get_exams.reset_mock()
        data = await self.refresh(coordinator, self.T2)
        student = data["students"][5]
        api.get_homework.assert_not_awaited()           # no timeout storm per module
        api.get_exams.assert_not_awaited()
        self.assertEqual(student["_data_status"], "stale")
        self.assertEqual(student["homework"]["data"], [{"id": "hw-1"}])
        for name in ("schedule", "homework", "exams"):
            self.assertEqual(student["_sources"][name]["status"], "stale")
            self.assertEqual(student["_sources"][name]["last_success"], self.T1.isoformat())
        api.get_schedule.side_effect = None
        student = (await self.refresh(coordinator, self.T3))["students"][5]
        self.assertEqual(student["_data_status"], "loaded")
        self.assertEqual(student["_sources"]["homework"]["last_success"], self.T3.isoformat())

    async def test_one_school_failing_keeps_the_other_and_its_own_last_data(self):
        a, b = self.fake_api(), self.fake_api()
        students = [{"id": 1, "_institution_id": 11}, {"id": 2, "_institution_id": 22}]
        coordinator = self.coordinator_for({11: a, 22: b}, students)
        await self.refresh(coordinator, self.T1)
        a.get_schedule.side_effect = self.error()
        a.get_homework.side_effect = self.error()
        a.get_letters.side_effect = self.error()
        b.get_homework.return_value = {"status": 200, "data": [{"id": "hw-b2"}]}
        b.get_letters.return_value = {"status": 200, "data": [{"id": "l-b2"}]}
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["students"][2]["_data_status"], "loaded")
        self.assertEqual(data["students"][2]["homework"]["data"], [{"id": "hw-b2"}])
        self.assertEqual(data["students"][1]["_data_status"], "stale")
        self.assertEqual(data["students"][1]["homework"]["data"], [{"id": "hw-1"}])
        letters = sorted(letter["id"] for letter in data["letters"]["data"])
        self.assertEqual(letters, ["l-1", "l-b2"])       # school A keeps its last letters
        self.assertEqual(data["sources"]["letters"][11]["status"], "stale")
        self.assertEqual(data["sources"]["letters"][11]["last_success"], self.T1.isoformat())
        self.assertEqual(data["sources"]["letters"][22]["last_success"], self.T2.isoformat())

    async def test_valid_empty_letters_replace_and_failed_class_hours_reuse_last_grid(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_letters.return_value = {"status": 200, "data": []}
        api.get_class_hours.side_effect = self.error()
        coordinator._class_hours_fetched.clear()  # lesson times are kept a day: make them due
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["letters"]["data"], [])
        self.assertEqual(data["class_hours"], [{"number": 1}])
        self.assertEqual(data["sources"]["class_hours"][1]["status"], "stale")
        self.assertEqual(data["sources"]["class_hours"][1]["last_success"], self.T1.isoformat())

    async def test_total_outage_never_raises_and_publishes_stale_data(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        for name in ("get_schedule", "get_class_hours", "get_homework", "get_exams", "get_letters"):
            getattr(api, name).side_effect = TimeoutError()
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["students"][5]["_data_status"], "stale")
        self.assertEqual(data["letters"]["data"], [{"id": "l-1", "_institution_id": 1}])
        self.assertEqual(data["students"][5]["_sources"]["schedule"]["last_success"], self.T1.isoformat())

    async def test_no_previous_data_gives_not_loaded_not_stale(self):
        api = self.fake_api()
        api.get_homework.side_effect = self.error()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        student = (await self.refresh(coordinator, self.T1))["students"][5]
        self.assertEqual(student["homework"], {"homeworks": []})
        self.assertEqual(student["_sources"]["homework"]["status"], "not_loaded")
        self.assertIsNone(student["_sources"]["homework"]["last_success"])

    async def test_same_student_id_at_two_schools_never_shares_last_good_data(self):
        a, b = self.fake_api(), self.fake_api()
        a.get_homework.return_value = {"status": 200, "data": [{"id": "school-a"}]}
        b.get_homework.return_value = {"status": 200, "data": [{"id": "school-b"}]}
        students = [{"id": 7, "_institution_id": 11}, {"id": 7, "_institution_id": 22}]
        coordinator = self.coordinator_for({11: a, 22: b}, students)
        await self.refresh(coordinator, self.T1)
        self.assertEqual(coordinator._last_successful_student_data[(11, 7)]["homework"]["data"], [{"id": "school-a"}])
        self.assertEqual(coordinator._last_successful_student_data[(22, 7)]["homework"]["data"], [{"id": "school-b"}])
        a.get_homework.return_value = {"status": 200, "data": [{"id": "school-a-new"}]}
        b.get_homework.side_effect = self.error()
        with self.assertLogs(self.coordinator_module._LOGGER, "WARNING"):
            data = await self.refresh(coordinator, self.T2)
        shown = data["students"][7]
        self.assertEqual(shown["info"]["_institution_id"], 22)
        self.assertEqual(shown["homework"]["data"], [{"id": "school-b"}])      # own school's last good data
        self.assertEqual(coordinator._last_successful_student_data[(11, 7)]["homework"]["data"],
                         [{"id": "school-a-new"}])

    async def test_pending_school_with_confirmed_login_rejection_is_not_probed_again(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        coordinator.hass = SimpleNamespace(config_entries=SimpleNamespace(async_schedule_reload=Mock()))
        coordinator.config_entry = SimpleNamespace(entry_id="e1")
        coordinator.pending_school_ids = {22, 33}
        async def probe(school_id):
            if school_id == 22:
                raise self.api_module.SchulmanagerAuthError("rejected")
            raise TimeoutError()
        coordinator.resume_school = AsyncMock(side_effect=probe)
        await self.refresh(coordinator, self.T1)                 # setup refresh: no probe
        with self.assertLogs(self.coordinator_module._LOGGER, "WARNING"):
            data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["sources"]["pending_schools"], [33])   # temporary failure stays pending
        self.assertEqual(data["sources"]["rejected_schools"], [22])
        await self.refresh(coordinator, self.T3)
        self.assertEqual([c.args[0] for c in coordinator.resume_school.await_args_list], [22, 33, 33])
        coordinator.hass.config_entries.async_schedule_reload.assert_not_called()

    async def test_class_hours_update_when_schedule_module_errors_and_keep_last_grid_on_own_failure(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_schedule.side_effect = self.error()
        api.get_class_hours.return_value = [{"number": 1, "from": "08:10"}]
        coordinator._class_hours_fetched.clear()  # lesson times are kept a day: make them due
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["class_hours"], [{"number": 1, "from": "08:10"}])
        self.assertEqual(data["sources"]["class_hours"][1]["last_success"], self.T2.isoformat())
        api.get_class_hours.side_effect = self.error()
        coordinator._class_hours_fetched.clear()  # lesson times are kept a day: make them due
        data = await self.refresh(coordinator, self.T3)
        self.assertEqual(data["class_hours"], [{"number": 1, "from": "08:10"}])      # last valid grid
        self.assertEqual(data["sources"]["class_hours"][1]["last_success"], self.T2.isoformat())

    async def test_lesson_times_are_fetched_once_a_day(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        await self.refresh(coordinator, self.T2)
        self.assertEqual(api.get_class_hours.await_count, 1)
        coordinator._class_hours_fetched[1] -= self.coordinator_module.CLASS_HOURS_TTL
        await self.refresh(coordinator, self.T3)
        self.assertEqual(api.get_class_hours.await_count, 2)

    async def test_two_students_of_one_school_share_one_module_read(self):
        api = self.fake_api()
        api.get_module_availability = AsyncMock(return_value={"active_modules": None, "settings": None})
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}, {"id": 6, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        self.assertEqual(api.get_module_availability.await_count, 1)
        self.assertEqual(api.get_class_hours.await_count, 1)

    async def test_schedule_request_error_does_not_block_modules_but_connection_error_does(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)
        api.get_schedule.side_effect = self.error("request_error")       # e.g. HTTP 400
        api.get_homework.return_value = {"status": 200, "data": [{"id": "hw-new"}]}
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["students"][5]["homework"]["data"], [{"id": "hw-new"}])
        self.assertEqual(data["students"][5]["_sources"]["homework"]["last_success"], self.T2.isoformat())
        api.get_homework.reset_mock(); api.get_class_hours.reset_mock()
        api.get_schedule.side_effect = self.error("cannot_connect")      # transport / server outage
        await self.refresh(coordinator, self.T3)
        api.get_homework.assert_not_awaited()
        api.get_class_hours.assert_not_awaited()

    def test_list_extraction_covers_all_supported_shapes_and_valid_empty_lists(self):
        utils = parsing  # the answer helpers moved to the library
        item = {"id": 1}
        for payload in ({"data": [item]}, {"data": {"homeworks": [item]}}, {"homeworks": [item]}, [item]):
            self.assertEqual(utils.extract_items(payload, "homeworks"), [item], payload)
        for payload in ({"data": []}, {"data": {"homeworks": []}}, {"homeworks": []}):
            self.assertEqual(utils.extract_items(payload, "homeworks"), [], payload)
        for payload in (None, "x", {}, {"data": "x"}, {"data": {"other": []}}, {"homeworks": "x"}):
            self.assertIsNone(utils.extract_items(payload, "homeworks"), payload)
            self.assertEqual(utils.items_or_empty(payload, "homeworks"), [])

    async def test_school_bound_lookup_never_returns_or_confirms_data_of_another_school(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({22: api}, [{"id": 7, "_institution_id": 22}])
        coordinator.data = await self.refresh(coordinator, self.T1)
        self.assertIsNotNone(coordinator.get_student_data(7, 22))
        self.assertIsNone(coordinator.get_student_data(7, 11))
        self.assertTrue(coordinator.student_school_matches(7, 22))
        self.assertFalse(coordinator.student_school_matches(7, 11))     # entity of school 11 -> unavailable
        self.assertTrue(coordinator.student_school_matches(7, None))    # school unknown: legacy behaviour
        self.assertTrue(coordinator.student_school_matches(8, 11))      # nothing published for it yet

    async def test_coordinator_serves_only_the_students_setup_resolved(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({22: api}, [])
        coordinator.set_students([])
        api.get_students.reset_mock()
        data = await self.refresh(coordinator, self.T1)
        api.get_students.assert_not_called()                             # withheld students are not re-added
        self.assertEqual(data["students"], {})

    def test_homework_item_text_and_subject_accept_documented_and_nested_shapes(self):
        utils = parsing  # the answer helpers moved to the library
        cases = (
            ({"subject": "Fach", "homework": "Aufgabe"}, "Fach", "Aufgabe"),
            ({"subject": {"name": "Fach", "abbreviation": "F"}, "homework": "Aufgabe"}, "Fach", "Aufgabe"),
            ({"subject": {"abbreviation": "F"}, "homework": "Aufgabe"}, "F", "Aufgabe"),
            ({"homework": {"subject": {"name": "Fach"}, "title": "Aufgabe"}}, "Fach", "Aufgabe"),
            ({"homework": {"subject": "Fach", "task": "Aufgabe"}}, "Fach", "Aufgabe"),
            ({"subject": "Fach", "description": "Aufgabe"}, "Fach", "Aufgabe"),
            ({}, "", ""), ({"subject": 7, "homework": 7}, "", ""), (None, "", ""),
        )
        for item, subject, text in cases:
            with self.subTest(item=item):
                self.assertEqual(utils.homework_subject(item), subject)
                self.assertEqual(utils.homework_text(item), text)

    async def test_pending_school_resume_schedules_one_reload_when_it_answers(self):
        api = self.fake_api()
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        coordinator.hass = SimpleNamespace(config_entries=SimpleNamespace(async_schedule_reload=Mock()))
        coordinator.config_entry = SimpleNamespace(entry_id="e1")
        coordinator.pending_school_ids = {22}
        probe = AsyncMock(side_effect=[TimeoutError(), False, True])
        coordinator.resume_school = probe
        data = await self.refresh(coordinator, self.T1)      # first refresh: no probe yet
        probe.assert_not_awaited()
        self.assertEqual(data["sources"]["pending_schools"], [22])
        await self.refresh(coordinator, self.T2)             # still unreachable
        await self.refresh(coordinator, self.T2)             # backoff: not probed again yet
        self.assertEqual(probe.await_count, 1)
        await self.refresh(coordinator, self.T3)             # reachable, but no students
        coordinator.hass.config_entries.async_schedule_reload.assert_not_called()
        data = await self.refresh(coordinator, self.T3 + timedelta(minutes=30))
        coordinator.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")
        self.assertEqual(data["students"][5]["_data_status"], "loaded")


class LessonTimesTest(unittest.IsolatedAsyncioTestCase):
    """Lesson times and free hours come from the class hours of the student's own school."""

    T1, T2, T3 = (datetime(2999, 1, 1, 8, 0), datetime(2999, 1, 1, 8, 15), datetime(2999, 1, 1, 8, 30))
    DAY = "2999-01-01"

    @classmethod
    def setUpClass(cls):
        _install_homeassistant_stubs()
        cls.coordinator_module = importlib.import_module(f"{PACKAGE_NAME}.coordinator")
        cls.api_module = importlib.import_module("aioschulmanager.client")

    @staticmethod
    def grid(*hours):
        return [{"number": str(n), "from": start, "until": end} for n, start, end in hours]

    def lesson(self, number, **class_hour):
        """A documented lesson: the API gives the hour number, usually without times."""
        return {
            "date": self.DAY, "type": "regularLesson",
            "classHour": {"id": number, "number": str(number), **class_hour},
            "actualLesson": {"lessonId": number, "subject": {"name": f"Fach {number}"}},
        }

    def api(self, grid, *lessons):
        return Mock(
            auth_rejected=False,
            get_schedule=AsyncMock(return_value={"lessons": list(lessons)}),
            get_class_hours=AsyncMock(return_value=grid),
        )

    def coordinator_for(self, api_instances, students):
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(), api_instances=api_instances,
            options={"include_homework": False, "include_exams": False, "include_letters": False},
        )
        coordinator.students = students
        return coordinator

    async def refresh(self, coordinator, when):
        """One refresh; like Home Assistant, publish the result as the next refresh's self.data."""
        with patch.object(self.coordinator_module, "_now_local", return_value=when):
            coordinator.data = await coordinator._async_update_data()
        return coordinator.data

    def times(self, data, student_id, lesson_type="regularLesson"):
        """Times by hour number on DAY, for either lessons or interior gaps."""
        return {
            lesson["class_hour_number"]: (lesson["start_time"], lesson["end_time"])
            for lesson in data["students"][student_id]["schedule"]
            if lesson["type"] == lesson_type and lesson["date"] == self.DAY
        }

    async def test_first_refresh_uses_the_class_hours_fetched_in_that_refresh(self):
        api = self.api(self.grid((1, "08:00:00", "08:45:00"), (2, "09:10:00", "09:55:00")), self.lesson(2))
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        self.assertIsNone(coordinator.data)                      # nothing published yet
        data = await self.refresh(coordinator, self.T1)
        self.assertEqual(self.times(data, 5), {2: ("09:10:00", "09:55:00")})
        self.assertEqual(self.times(data, 5, "freeHour"), {})

    async def test_two_schools_keep_their_own_times_on_first_and_follow_up_refresh(self):
        school_a = self.grid((1, "08:00:00", "08:45:00"), (2, "09:10:00", "09:55:00"))
        school_b = self.grid((1, "07:30:00", "08:15:00"), (2, "10:00:00", "10:45:00"), (3, "10:55:00", "11:40:00"))
        a_later = self.grid((1, "08:05:00", "08:50:00"), (2, "09:15:00", "10:00:00"))
        b_later = self.grid((1, "07:35:00", "08:20:00"), (2, "10:05:00", "10:50:00"), (3, "11:00:00", "11:45:00"))
        for failing in (1, 2):
            with self.subTest(failing_grid_of_school=failing):
                lessons = (self.lesson(1), self.lesson(3))
                apis = {1: self.api(school_a, *lessons), 2: self.api(school_b, *lessons)}
                students = [{"id": 5, "_institution_id": 1}, {"id": 6, "_institution_id": 2}]
                coordinator = self.coordinator_for(apis, students)
                data = await self.refresh(coordinator, self.T1)
                self.assertEqual(self.times(data, 5)[1], ("08:00:00", "08:45:00"))
                self.assertEqual(self.times(data, 6)[1], ("07:30:00", "08:15:00"))
                self.assertEqual(self.times(data, 5, "freeHour"), {2: ("09:10:00", "09:55:00")})
                self.assertEqual(self.times(data, 6, "freeHour"), {2: ("10:00:00", "10:45:00")})

                # Follow-up: one school's grid fetch fails, the other school's grid changes.
                failed, other = (apis[failing], apis[3 - failing])
                failed.get_class_hours.side_effect = self.api_module.SchulmanagerAPIError(
                    "synthetic failure", reason="module_error")
                other.get_class_hours.return_value = a_later if failing == 2 else b_later
                coordinator._class_hours_fetched.clear()  # lesson times are kept a day: make them due
                with self.assertLogs(self.coordinator_module._LOGGER, "WARNING"):
                    data = await self.refresh(coordinator, self.T2)
                old = {1: ("09:10:00", "09:55:00"), 2: ("10:00:00", "10:45:00")}
                new = {1: ("09:15:00", "10:00:00"), 2: ("10:05:00", "10:50:00")}
                student_of = {1: 5, 2: 6}
                for school in (1, 2):
                    want = old[school] if school == failing else new[school]
                    self.assertEqual(self.times(data, student_of[school], "freeHour"), {2: want}, school)
                self.assertEqual(data["sources"]["class_hours"][failing]["status"], "stale")
                self.assertEqual(data["sources"]["class_hours"][3 - failing]["status"], "ok")

    async def test_explicit_api_times_are_kept_and_only_missing_values_are_filled(self):
        grid = self.grid((1, "08:00:00", "08:45:00"), (2, "09:10:00", "09:55:00"))
        api = self.api(
            grid,
            self.lesson(1, **{"from": "08:02:00", "until": "08:40:00"}),   # both given: untouched
            self.lesson(2, **{"from": "09:20:00"}),                         # end missing
        )
        extra = self.lesson(2, until="09:50:00")                            # start missing
        extra["date"] = "2999-01-02"
        api.get_schedule.return_value["lessons"].append(extra)
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        data = await self.refresh(coordinator, self.T1)
        by_key = {(l["date"], l["class_hour_number"]): (l["start_time"], l["end_time"])
                  for l in data["students"][5]["schedule"] if l["type"] == "regularLesson"}
        self.assertEqual(by_key[(self.DAY, 1)], ("08:02:00", "08:40:00"))
        self.assertEqual(by_key[(self.DAY, 2)], ("09:20:00", "09:55:00"))
        self.assertEqual(by_key[("2999-01-02", 2)], ("09:10:00", "09:50:00"))

    async def test_built_in_table_fills_hours_the_school_grid_does_not_provide(self):
        grid = [{"number": "1", "from": "08:00:00", "until": "08:45:00"},
                {"number": "2", "until": "09:55:00"}]                       # no start for hour 2
        api = self.api(grid, self.lesson(2), self.lesson(3))                # hour 3 not in the grid
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        data = await self.refresh(coordinator, self.T1)
        self.assertEqual(self.times(data, 5), {2: ("08:48:00", "09:55:00"), 3: ("09:53:00", "10:38:00")})

    async def test_built_in_table_is_the_fallback_without_any_grid(self):
        api = self.api([], self.lesson(2))
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        data = await self.refresh(coordinator, self.T1)
        self.assertEqual(self.times(data, 5), {2: ("08:48:00", "09:33:00")})
        self.assertEqual(self.times(data, 5, "freeHour"), {})           # no grid, no free hours

    async def test_interior_gap_is_visible_but_does_not_count_or_become_a_lesson(self):
        grid = self.grid(*[(n, f"{n + 6:02}:00:00", f"{n + 6:02}:45:00") for n in range(1, 6)])
        api = self.api(grid, self.lesson(2), self.lesson(4))
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        before = (await self.refresh(coordinator, datetime(2998, 12, 31, 16)))["students"][5]
        self.assertEqual(parsing.get_tomorrow_lessons_count(before), "2")
        self.assertEqual(parsing.get_tomorrow_lessons_attributes(before)["free_hours"], 1)

        during = (await self.refresh(coordinator, datetime(2999, 1, 1, 9, 15)))["students"][5]
        attributes = parsing.get_today_lessons_attributes(during)
        self.assertEqual(parsing.get_today_lessons_count(during), "2")
        self.assertEqual(attributes["total_lessons"], 2)
        self.assertEqual(attributes["free_hours"], 1)
        self.assertEqual([row["class_hour"] for row in attributes["lessons"]], [2, 3, 4])
        self.assertEqual(attributes["lessons"][1]["type"], "freeHour")
        self.assertEqual(parsing.get_current_lesson_state(during), "No current lesson")
        self.assertEqual(parsing.get_next_lesson_state(during), "Fach 4 at 10:00")

        after = (await self.refresh(coordinator, datetime(2999, 1, 1, 10, 50)))["students"][5]
        self.assertEqual(parsing.get_next_lesson_state(after), "No upcoming lessons")
        self.assertEqual(parsing.get_tomorrow_lessons_count(after), "0")
        self.assertEqual(parsing.get_next_school_day_lessons_count(after), "No upcoming school day")

    async def test_next_school_day_skips_empty_and_cancelled_days_but_keeps_weekend_event(self):
        grid = self.grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"),
                         (3, "10:00:00", "10:45:00"))
        cancelled_day = "2026-10-23"  # Friday
        weekend = "2026-10-24"
        event = {
            "date": weekend, "type": "event", "event": {"text": "School open day"},
            "classHour": {"from": "11:15:00", "until": "12:45:00"},
        }
        api = self.api(
            grid,
            dict(self.lesson(1), date="2026-10-21"),
            dict(self.lesson(1), date=cancelled_day, type="cancelledLesson"),
            dict(self.lesson(3), date=cancelled_day, type="cancelledLesson"),
            event,
        )
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        data = (await self.refresh(coordinator, datetime(2026, 10, 21, 12)))["students"][5]
        self.assertEqual(parsing.get_tomorrow_lessons_count(data), "0")
        self.assertEqual([row["date"] for row in data["next_school_day"]], [weekend])
        self.assertEqual(parsing.get_next_lesson_state(data), "School open day at 11:15")

        data = (await self.refresh(coordinator, datetime(2026, 10, 23, 8, 15)))["students"][5]
        self.assertEqual(parsing.get_current_lesson_state(data), "No current lesson")
        self.assertEqual([row["type"] for row in data["today_lessons"]], ["cancelledLesson"] * 2)
        self.assertEqual(len(data["today_changes"]), 2)

    async def test_cancellation_inside_day_occupies_its_period_without_creating_a_gap(self):
        grid = self.grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"),
                         (3, "10:00:00", "10:45:00"), (4, "11:00:00", "11:45:00"))
        api = self.api(grid, self.lesson(1), dict(self.lesson(2), type="cancelledLesson"),
                       self.lesson(3), dict(self.lesson(4), type="cancelledLesson"))
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        data = (await self.refresh(coordinator, datetime(2999, 1, 1, 9, 15)))["students"][5]
        self.assertEqual([row["type"] for row in data["today_lessons"]],
                         ["regularLesson", "cancelledLesson", "regularLesson", "cancelledLesson"])
        self.assertEqual(parsing.get_current_lesson_state(data), "No current lesson")
        self.assertEqual(parsing.get_next_lesson_state(data), "Fach 3 at 10:00")

    async def test_extending_a_school_day_does_not_report_the_new_gap_as_an_added_lesson(self):
        grid = self.grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"),
                         (3, "10:00:00", "10:45:00"))
        api = self.api(grid, self.lesson(1))
        coordinator = self.coordinator_for({1: api}, [{"id": 5, "_institution_id": 1}])
        await self.refresh(coordinator, self.T1)

        api.get_schedule.return_value = {"lessons": [self.lesson(1), self.lesson(3)]}
        data = (await self.refresh(coordinator, self.T2))["students"][5]
        self.assertEqual(len(data["today_lessons"]), 3)
        self.assertEqual([(row["type"], row["class_hour"]) for row in data["changes_detected"]["changes"]],
                         [("added", 3)])


if __name__ == "__main__":
    unittest.main()
