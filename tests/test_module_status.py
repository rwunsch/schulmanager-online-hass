"""Module availability: which optional modules a school offers and releases.

Synthetic only. The settings maps and module lists below follow the *shapes* the
public web client reads (``get-active-modules``, ``get-settings``); they are not
recorded answers of any account or school. See the evidence classes in
``documentation/Grades_API_Documentation.md``.
"""
from __future__ import annotations

import copy
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aioschulmanager import parsing

sys.path.insert(0, str(Path(__file__).parent))
import test_grades as grades_tests  # noqa: E402  (installs the HA stubs and the synthetic server)
from test_grades import STUDENT_A, STUDENT_B, School  # noqa: E402


def status_module():
    return grades_tests.loaded().module_status


def settings_map(*, grades=None, final=None, delay=None, homework=None, extra=None):
    """A ``get-settings`` answer; None leaves the setting out."""
    grades_part = {k: v for k, v in (
        ("gradesAreVisibleForParents", grades),
        ("finalGradesAreVisibleForParents", final),
        ("parentVisibilityDelay", delay),
    ) if v is not None}
    classbook_part = {"showHomework": True}
    if homework is not None:
        classbook_part["homeworkIsVisibleForStudents"] = homework
    return {"": {}, "grades": grades_part, "classbook": classbook_part, **(extra or {})}


GRADING_INFO = ("grades", "get-grading-information-for-student")


def modules(*names):
    return [{"name": n} for n in names]


# --------------------------------------------------------------------------- pure rules


class ParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = status_module()

    def test_active_modules_shapes(self):
        m = parsing  # the module-list parser moved to the library
        self.assertEqual(m.parse_active_modules(modules("grades", "classbook")),
                         frozenset({"grades", "classbook"}))
        self.assertEqual(m.parse_active_modules(["grades"]), frozenset({"grades"}))
        # An empty list is a usable answer: no module is active.
        self.assertEqual(m.parse_active_modules([]), frozenset())
        for unusable in (None, {}, "grades", 5, [None], [{"label": "x"}], [{"name": 7}], [1]):
            self.assertIsNone(m.parse_active_modules(unusable), repr(unusable))

    def test_setting_lookup_is_module_first_then_global(self):
        m = self.m
        settings = {"": {"a": 1, "b": 2}, "grades": {"a": 10}}
        self.assertEqual(m.setting_value(settings, "grades", "a"), 10)
        self.assertEqual(m.setting_value(settings, "grades", "b"), 2)
        self.assertIsNone(m.setting_value(settings, "grades", "c"))
        self.assertEqual(m.setting_value(settings, "classbook", "a"), 1)   # global fallback
        self.assertIsNone(m.setting_value(settings, "classbook", "zzz"))
        for unusable in (None, [], "x", {"grades": "x"}):
            self.assertIsNone(m.setting_value(unusable, "grades", "a"))


class GradeReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = status_module()

    def stage(self, grades, final):
        return self.m.grade_release(settings_map(grades=grades, final=final))["stage"]

    def test_the_four_release_stages(self):
        m = self.m
        self.assertEqual(self.stage(False, False), m.STAGE_NONE)
        self.assertEqual(self.stage(True, False), m.STAGE_GRADES)
        self.assertEqual(self.stage(False, True), m.STAGE_FINAL)
        self.assertEqual(self.stage(True, True), m.STAGE_ALL)

    def test_unknown_settings_never_become_a_stage(self):
        m = self.m
        self.assertEqual(self.stage(None, None), m.STAGE_UNKNOWN)
        self.assertEqual(self.stage(False, None), m.STAGE_UNKNOWN)   # one half unknown: no conclusion
        self.assertEqual(self.stage(None, True), m.STAGE_UNKNOWN)
        for odd in ("false", 0, 1, "true", [], {}):
            settings = settings_map(grades=odd, final=False)
            self.assertEqual(m.grade_release(settings)["stage"], m.STAGE_UNKNOWN, repr(odd))
        self.assertEqual(m.grade_release(None)["stage"], m.STAGE_UNKNOWN)
        self.assertEqual(m.grade_release({})["stage"], m.STAGE_UNKNOWN)

    def test_delay_is_reported_only_when_it_is_a_whole_number_of_days(self):
        m = self.m
        self.assertEqual(m.grade_release(settings_map(grades=True, final=False, delay=7))["delay_days"], 7)
        self.assertEqual(m.grade_release(settings_map(grades=True, final=False, delay=0))["delay_days"], 0)
        for odd in (-1, 1.5, "7", True, None):
            self.assertIsNone(
                m.grade_release(settings_map(grades=True, final=False, delay=odd))["delay_days"], repr(odd))

    def test_averages_are_released_with_final_grades_only(self):
        m = self.m
        self.assertIs(m.averages_released(m.STAGE_ALL), True)
        for stage in (m.STAGE_NONE, m.STAGE_GRADES, m.STAGE_FINAL):
            self.assertIs(m.averages_released(stage), False, stage)
        self.assertIsNone(m.averages_released(m.STAGE_UNKNOWN))


class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = status_module()

    def test_module_missing_from_a_usable_list_is_not_active(self):
        m = self.m
        active = frozenset({"classbook"})
        self.assertEqual(m.gate("grades", active, None), m.NOT_ACTIVE)
        self.assertIsNone(m.gate("homework", active, None))
        self.assertEqual(m.gate("homework", frozenset(), None), m.NOT_ACTIVE)

    def test_unknown_module_list_never_blocks(self):
        m = self.m
        self.assertIsNone(m.gate("grades", None, None))
        self.assertIsNone(m.gate("homework", None, None))

    def test_release_settings_block_only_when_explicitly_false(self):
        m = self.m
        active = frozenset({"grades", "classbook"})
        # homeworkIsVisibleForStudents is reported only, never a gate (unproven, see module docs).
        self.assertIsNone(m.gate("homework", active, settings_map(homework=False)))
        self.assertIsNone(m.gate("homework", active, settings_map(homework=True)))
        self.assertIsNone(m.gate("homework", active, settings_map()))                    # unknown
        self.assertIsNone(m.gate("homework", active, settings_map(homework="false")))    # not a boolean
        self.assertEqual(m.gate("grades", active, settings_map(grades=False, final=False)), m.NOT_RELEASED)
        for grades, final in ((True, False), (False, True), (True, True), (None, None), (False, None)):
            self.assertIsNone(m.gate("grades", active, settings_map(grades=grades, final=final)),
                              (grades, final))

    def test_show_homework_and_topics_settings_are_not_release_settings(self):
        # showHomework / topicsAreVisibleForStudents do not decide whether homework is requested.
        m = self.m
        settings = settings_map(homework=True, extra={"classbook": {
            "showHomework": False, "topicsAreVisibleForStudents": False,
            "homeworkIsVisibleForStudents": True}})
        self.assertIsNone(m.gate("homework", frozenset({"classbook"}), settings))

    def test_other_sources_are_never_gated(self):
        self.assertIsNone(self.m.gate("exams", frozenset(), settings_map(homework=False)))

    def test_classification_after_the_request(self):
        m = self.m
        self.assertEqual(m.classify(m.NOT_ACTIVE), m.NOT_ACTIVE)
        self.assertEqual(m.classify(m.NOT_RELEASED, error_reason="access_denied"), m.NOT_RELEASED)
        self.assertEqual(m.classify(None, entries=3), m.AVAILABLE)
        self.assertEqual(m.classify(None, entries=0), m.EMPTY)
        self.assertEqual(m.classify(None, error_reason="access_denied"), m.ACCESS_DENIED)
        for reason in ("module_error", "timeout", "invalid_response", "cannot_connect"):
            self.assertEqual(m.classify(None, error_reason=reason), m.API_ERROR, reason)
        self.assertEqual(m.classify(None), m.UNKNOWN)
        self.assertEqual(m.classify(None, attempted=False), m.UNKNOWN)
        self.assertEqual(set(m.AVAILABILITY_STATES), {
            "available", "empty", "not_active", "not_released", "access_denied", "api_error", "unknown"})


# --------------------------------------------------------------------------- synthetic server


class ModuleSchool(School):
    """A synthetic school that also answers the module list and the settings."""

    def __init__(self, *args, active=None, module_settings=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.active = active          # list of module names, or None -> 404
        self.module_settings = module_settings  # settings map, or None -> 404

    def handle(self, request):
        key = (request["moduleName"], request["endpointName"])
        if key not in self.overrides:
            if key == ("main", "get-active-modules"):
                if self.active is None:
                    return {"status": 404}
                return {"status": 200, "data": modules(*self.active)}
            if request["endpointName"] == "get-settings":
                if self.module_settings is None:
                    return {"status": 404}
                return {"status": 200, "data": copy.deepcopy(self.module_settings)}
        return super().handle(request)


class ApiTests(grades_tests.ApiTestCase):
    async def test_availability_is_read_in_one_batch_with_independent_results(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[],
                              active=["grades", "classbook"], module_settings=settings_map(grades=True, final=True))
        client = grades_tests.make_client(school)
        result = await client.get_module_availability()
        self.assertEqual(result["active_modules"], frozenset({"grades", "classbook"}))
        self.assertEqual(result["settings"]["grades"]["gradesAreVisibleForParents"], True)
        self.assertEqual(result["errors"], {})
        batches = client.session.batches
        self.assertEqual(batches, [[{"moduleName": "main", "endpointName": "get-active-modules"},
                                    {"moduleName": "main", "endpointName": "get-settings"}]])

    async def test_a_refused_part_never_logs_in_and_is_remembered_for_a_day(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[],
                              active=["grades"], module_settings=settings_map(grades=True, final=True))
        school.overrides[("main", "get-settings")] = 403
        client = grades_tests.make_client(school)
        client._reauthenticate = AsyncMock()
        result = await client.get_module_availability()
        self.assertEqual(result["active_modules"], frozenset({"grades"}))
        self.assertIsNone(result["settings"])
        self.assertEqual(result["errors"], {"settings": "access_denied"})
        client._reauthenticate.assert_not_awaited()
        # No classbook fallback after a refusal.
        self.assertEqual(client.session.sent("classbook", "get-settings"), [])
        # Within 24 hours the refused part is not asked again; the other part is.
        await client.get_module_availability()
        self.assertEqual(len(client.session.sent("main", "get-settings")), 1)
        self.assertEqual(len(client.session.sent("main", "get-active-modules")), 2)
        later = datetime.now() + timedelta(hours=25)
        api_module = grades_tests.loaded().api
        with patch.object(api_module, "datetime", wraps=datetime) as clock:
            clock.now.return_value = later
            client.token_expires = later + timedelta(hours=1)
            await client.get_module_availability()
        self.assertEqual(len(client.session.sent("main", "get-settings")), 2)
        client._reauthenticate.assert_not_awaited()

    async def test_an_http_refusal_never_logs_in(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[], active=["grades"], module_settings={})
        client = grades_tests.make_client(school)
        client._reauthenticate = AsyncMock()

        class Refused(grades_tests.FakeResponse):
            status = 403

        client.session.post = lambda *args, **kwargs: Refused({})
        result = await client.get_module_availability()
        self.assertEqual(result["errors"], {"active_modules": "access_denied", "settings": "access_denied"})
        client._reauthenticate.assert_not_awaited()

    async def test_without_a_valid_session_nothing_is_sent(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[], active=["grades"], module_settings={})
        client = grades_tests.make_client(school)
        client._reauthenticate = AsyncMock()
        client.token = None
        result = await client.get_module_availability()
        self.assertEqual(result["errors"], {"active_modules": "no_session", "settings": "no_session"})
        self.assertEqual(client.session.batches, [])
        client._reauthenticate.assert_not_awaited()

    async def test_settings_are_asked_under_classbook_when_main_does_not_answer(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[],
                              active=["grades"], module_settings=settings_map(grades=True, final=False))
        school.overrides[("main", "get-settings")] = 500
        client = grades_tests.make_client(school)
        result = await client.get_module_availability()
        self.assertEqual(result["settings"]["grades"]["finalGradesAreVisibleForParents"], False)
        self.assertEqual(client.session.sent("classbook", "get-settings"), [None])

    async def test_unusable_answers_leave_unknown_parts_and_never_raise(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[], active=None, module_settings=None)
        client = grades_tests.make_client(school)
        result = await client.get_module_availability()
        self.assertIsNone(result["active_modules"])
        self.assertIsNone(result["settings"])
        self.assertEqual(set(result["errors"]), {"active_modules", "settings"})

        school.active = ["grades"]
        school.overrides[("main", "get-active-modules")] = {"status": 200, "data": "grades"}
        result = await client.get_module_availability()
        self.assertIsNone(result["active_modules"])
        self.assertEqual(result["errors"]["active_modules"], "invalid_response")

    async def test_a_connection_failure_skips_the_second_call(self):
        school = ModuleSchool(student_id=STUDENT_A, term=None, periods=[], active=["grades"], module_settings={})
        client = grades_tests.make_client(school)
        client._make_api_call = AsyncMock(side_effect=TimeoutError())
        result = await client.get_module_availability()
        self.assertEqual(client._make_api_call.await_count, 1)
        self.assertEqual(result["errors"], {"active_modules": "timeout", "settings": "timeout"})


# --------------------------------------------------------------------------- coordinator


class CoordinatorGateTests(grades_tests.CoordinatorTestCase):
    def school(self, *, active=("grades", "classbook"), module_settings=None, **kwargs):
        school_kwargs = dict(
            student_id=STUDENT_A, term=grades_tests.TERM_A, periods=grades_tests.PERIODS_A,
            subjects=grades_tests.SUBJECTS_A, settings=grades_tests.SETTINGS_A, info=grades_tests.info_a(),
            lessons=[self.lesson(1, "Mathematik")],
            homework=[{"date": "2031-03-03", "subject": "Mathematik", "homework": "Aufgabe 1"}],
        )
        school_kwargs.update(kwargs)
        return ModuleSchool(
            active=None if active is None else list(active),
            module_settings=module_settings, **school_kwargs,
        )

    def coordinator(self, schools, **options):
        coordinator = super().coordinator(schools, **options)
        # A refused module request (403) asks for one fresh login; the session is synthetic.
        for client in coordinator.api_instances.values():
            async def login(client=client):
                client.token, client.token_expires = "synthetic-token", datetime.now() + timedelta(hours=1)
            client._reauthenticate = AsyncMock(side_effect=login)
        return coordinator

    def student(self, data, student_id=STUDENT_A):
        return data["students"][student_id]

    async def test_grades_missing_from_the_list_are_requested_until_refused(self):
        # Like homework: the module list alone never skips grades.
        school = self.school(active=("classbook", "schedules"),
                             module_settings=settings_map(grades=True, final=True, homework=True))
        coordinator = self.coordinator({1: school})
        student = self.student(await self.refresh(coordinator, self.T1))
        session = coordinator.api_instances[1].session
        self.assertEqual(len(session.sent("grades", "get-grading-information-for-student")), 1)
        self.assertEqual(student["_sources"]["grades"]["availability"], "available")
        self.assertTrue(student["grades"]["grades"])
        # Only a refusal makes them not_active; then they are skipped for six hours.
        school.overrides[GRADING_INFO] = 403
        await self.refresh(coordinator, self.T2)
        asked = len(session.sent("grades", "get-grading-information-for-student"))
        student = self.student(await self.refresh(coordinator, self.T3))
        self.assertEqual(len(session.sent("grades", "get-grading-information-for-student")), asked)
        grades = student["_sources"]["grades"]
        self.assertEqual((grades["status"], grades["availability"]), ("unavailable", "not_active"))
        self.assertEqual(student["grades"], {"grades": []})
        self.assertEqual(student["_data_status"], "loaded")
        del school.overrides[GRADING_INFO]
        student = self.student(await self.refresh(coordinator, self.T1 + timedelta(hours=7)))
        self.assertEqual(len(session.sent("grades", "get-grading-information-for-student")), asked + 1)
        self.assertEqual(student["_sources"]["grades"]["availability"], "available")

    async def test_grades_released_to_nobody_are_not_requested_even_when_unlisted(self):
        school = self.school(active=("classbook",),
                             module_settings=settings_map(grades=False, final=False, homework=True))
        coordinator = self.coordinator({1: school})
        student = self.student(await self.refresh(coordinator, self.T1))
        session = coordinator.api_instances[1].session
        self.assertEqual(session.sent("grades", "get-grading-information-for-student"), [])
        self.assertEqual(student["_sources"]["grades"]["availability"], "not_released")

    async def test_not_active_module_is_not_requested_and_reports_why(self):
        school = self.school(active=("classbook", "schedules"),
                             module_settings=settings_map(grades=True, final=True, homework=True))
        school.overrides[GRADING_INFO] = 403
        coordinator = self.coordinator({1: school})
        await self.refresh(coordinator, self.T1)
        session = coordinator.api_instances[1].session
        asked = len(session.sent("grades", "get-grading-information-for-student"))
        data = await self.refresh(coordinator, self.T2)
        student = self.student(data)
        self.assertEqual(len(session.sent("grades", "get-grading-information-for-student")), asked)
        grades = student["_sources"]["grades"]
        self.assertEqual((grades["status"], grades["availability"], grades["last_error"]),
                         ("unavailable", "not_active", ""))
        self.assertNotIn("last_api_status", grades)
        self.assertEqual(student["grades"], {"grades": []})
        # Homework is active and released: requested, available.
        self.assertEqual(student["_sources"]["homework"]["availability"], "available")
        self.assertEqual(len(student["homework"]["data"]), 1)
        # A not-active module is no failure: the student's data is not partial.
        self.assertEqual(student["_data_status"], "loaded")

    async def test_homework_visibility_flag_is_reported_but_never_blocks(self):
        # A real account has homeworkIsVisibleForStudents false and still gets homework.
        school = self.school(module_settings=settings_map(grades=True, final=True, homework=False))
        coordinator = self.coordinator({1: school})
        student = self.student(await self.refresh(coordinator, self.T1))
        session = coordinator.api_instances[1].session
        self.assertEqual(len(session.sent("classbook", "get-homework")), 1)
        homework = student["_sources"]["homework"]
        self.assertEqual(homework["availability"], "available")
        self.assertEqual(homework["release"], {"homework_visible_for_students": False})
        self.assertEqual(len(student["homework"]["data"]), 1)
        self.assertEqual(student["_sources"]["grades"]["availability"], "available")

    async def test_a_failed_availability_read_is_retried_after_five_minutes(self):
        school = self.school(active=None, module_settings=None)
        coordinator = self.coordinator({1: school}, include_grades=False)
        await self.refresh(coordinator, self.T1)
        await self.refresh(coordinator, self.T1 + timedelta(minutes=3))
        session = coordinator.api_instances[1].session
        self.assertEqual(len(session.sent("main", "get-active-modules")), 1)
        await self.refresh(coordinator, self.T1 + timedelta(minutes=6))
        self.assertEqual(len(session.sent("main", "get-active-modules")), 2)

    async def test_all_four_grade_release_stages(self):
        cases = (
            ((False, False), "not_released", False),
            ((True, False), "available", True),
            ((False, True), "available", True),
            ((True, True), "available", True),
        )
        for (grades, final), availability, requested in cases:
            with self.subTest(grades=grades, final=final):
                school = self.school(module_settings=settings_map(grades=grades, final=final, delay=3, homework=True))
                coordinator = self.coordinator({1: school}, include_homework=False)
                student = self.student(await self.refresh(coordinator, self.T1))
                source = student["_sources"]["grades"]
                self.assertEqual(source["availability"], availability)
                session = coordinator.api_instances[1].session
                asked = bool(session.sent("grades", "get-grading-information-for-student"))
                self.assertEqual(asked, requested)
                stage = {(False, False): "none", (True, False): "grades",
                         (False, True): "final_grades", (True, True): "all"}[(grades, final)]
                self.assertEqual(source["release"], {"stage": stage, "delay_days": 3})

    async def test_unknown_release_settings_do_not_block_requests(self):
        for school in (
            self.school(active=None, module_settings=None),                      # nothing readable
            self.school(module_settings=settings_map()),                         # settings without the release flags
            self.school(module_settings=settings_map(grades="no", final="no", homework="no")),
        ):
            coordinator = self.coordinator({1: school})
            student = self.student(await self.refresh(coordinator, self.T1))
            session = coordinator.api_instances[1].session
            self.assertTrue(session.sent("grades", "get-grading-information-for-student"))
            self.assertTrue(session.sent("classbook", "get-homework"))
            self.assertEqual(student["_sources"]["grades"]["availability"], "available")
            self.assertEqual(student["_sources"]["homework"]["availability"], "available")

    async def test_successful_empty_answer_is_empty_not_unavailable(self):
        school = self.school(module_settings=settings_map(grades=True, final=True, homework=True),
                             homework=[], info=grades_tests.empty_info())
        coordinator = self.coordinator({1: school})
        student = self.student(await self.refresh(coordinator, self.T1))
        for name in ("homework", "grades"):
            self.assertEqual(student["_sources"][name]["availability"], "empty", name)
            self.assertEqual(student["_sources"][name]["status"], "ok", name)

    async def test_request_failures_are_classified_from_the_error_itself(self):
        school = self.school(module_settings=settings_map(grades=True, final=True, homework=True))
        coordinator = self.coordinator({1: school})
        await self.refresh(coordinator, self.T1)
        client = coordinator.api_instances[1]
        error = self.api.SchulmanagerAPIError
        client.get_homework = AsyncMock(side_effect=error("x", reason="access_denied", api_status=403))
        school.overrides[("grades", "get-grading-information-for-student")] = 500
        student = self.student(await self.refresh(coordinator, self.T2))
        homework, grades = student["_sources"]["homework"], student["_sources"]["grades"]
        self.assertEqual((homework["availability"], homework["last_api_status"]), ("access_denied", 403))
        self.assertEqual((grades["availability"], grades["last_api_status"]), ("api_error", 500))
        # The last valid content stays visible while a request fails.
        self.assertEqual(len(student["homework"]["data"]), 1)
        self.assertTrue(student["grades"]["grades"])

    async def test_a_module_that_becomes_inactive_drops_stale_content_and_resumes_later(self):
        school = self.school(module_settings=settings_map(grades=True, final=True, homework=True))
        coordinator = self.coordinator({1: school})
        first = self.student(await self.refresh(coordinator, self.T1))
        self.assertTrue(first["grades"]["grades"])
        last_success = first["_sources"]["grades"]["last_success"]

        school.active = ["classbook"]
        school.overrides[GRADING_INFO] = 403  # unlisted grades are dropped only once refused
        later = self.T1 + timedelta(hours=2)
        second = self.student(await self.refresh(coordinator, later))
        self.assertEqual(second["grades"], {"grades": []})
        grades = second["_sources"]["grades"]
        self.assertEqual((grades["status"], grades["availability"]), ("unavailable", "not_active"))
        self.assertEqual(grades["last_success"], last_success)

        school.active = ["classbook", "grades"]
        del school.overrides[GRADING_INFO]
        third = self.student(await self.refresh(coordinator, later + timedelta(hours=2)))
        self.assertEqual(third["_sources"]["grades"]["status"], "ok")
        self.assertTrue(third["grades"]["grades"])

    async def test_availability_is_cached_for_an_hour_and_read_again_afterwards(self):
        school = self.school(module_settings=settings_map(grades=True, final=True, homework=True))
        coordinator = self.coordinator({1: school}, include_grades=False)
        await self.refresh(coordinator, self.T1)
        await self.refresh(coordinator, self.T1 + timedelta(minutes=15))
        await self.refresh(coordinator, self.T1 + timedelta(minutes=45))
        session = coordinator.api_instances[1].session
        self.assertEqual(len(session.sent("main", "get-active-modules")), 1)
        self.assertEqual(len(session.sent("main", "get-settings")), 1)
        # Homework itself is still requested on every refresh.
        self.assertEqual(len(session.sent("classbook", "get-homework")), 3)
        await self.refresh(coordinator, self.T1 + timedelta(minutes=61))
        self.assertEqual(len(session.sent("main", "get-active-modules")), 2)

    async def test_a_released_setting_is_picked_up_without_a_restart(self):
        school = self.school(module_settings=settings_map(grades=False, final=False, homework=True))
        coordinator = self.coordinator({1: school}, include_homework=False)
        first = self.student(await self.refresh(coordinator, self.T1))
        self.assertEqual(first["_sources"]["grades"]["availability"], "not_released")
        school.module_settings = settings_map(grades=True, final=True, homework=True)
        second = self.student(await self.refresh(coordinator, self.T1 + timedelta(hours=2)))
        self.assertEqual(second["_sources"]["grades"]["availability"], "available")
        self.assertTrue(second["grades"]["grades"])

    async def test_a_failed_reread_keeps_the_last_valid_settings(self):
        school = self.school(module_settings=settings_map(grades=False, final=False, homework=True))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        school.active = None
        school.module_settings = None
        second = self.student(await self.refresh(coordinator, self.T1 + timedelta(hours=2)))
        # Not turned into "unknown": the last valid answer still says not released.
        self.assertEqual(second["_sources"]["grades"]["availability"], "not_released")
        session = coordinator.api_instances[1].session
        self.assertEqual(session.sent("grades", "get-grading-information-for-student"), [])

    async def test_schools_are_gated_independently(self):
        school_a = self.school(active=("classbook",), module_settings=settings_map(homework=True))
        school_a.overrides[GRADING_INFO] = 403
        school_b = ModuleSchool(
            student_id=STUDENT_B, term=grades_tests.TERM_B, periods=grades_tests.PERIODS_B, grade_level=8,
            subjects=grades_tests.SUBJECTS_B, info=grades_tests.info_b(),
            active=["grades", "classbook"],
            module_settings=settings_map(grades=False, final=False, homework=False),
        )
        coordinator = self.coordinator({1: school_a, 2: school_b})
        data = await self.refresh(coordinator, self.T1)
        a, b = self.student(data, STUDENT_A), self.student(data, STUDENT_B)
        self.assertEqual(a["_sources"]["grades"]["availability"], "not_active")
        self.assertEqual(a["_sources"]["homework"]["availability"], "available")
        self.assertEqual(b["_sources"]["grades"]["availability"], "not_released")
        # Requested although the flag is false; school B lists no homework.
        self.assertEqual(b["_sources"]["homework"]["availability"], "empty")

    async def test_sensors_keep_working_when_modules_are_unavailable(self):
        school = self.school(active=("classbook",), module_settings=settings_map(homework=False))
        school.overrides[GRADING_INFO] = 403
        coordinator = self.coordinator({1: school})
        await self.refresh(coordinator, self.T1)
        overall, per_subject = self.sensors(coordinator, STUDENT_A, 1)
        self.assertIsNone(overall.native_value)
        self.assertEqual(per_subject, {})


if __name__ == "__main__":
    unittest.main()
