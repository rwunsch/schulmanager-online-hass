"""Grade and homework retrieval: request path, selection rules and sensor output.

Everything here is synthetic. The fake server answers each request of the real
API client with the nested ``results`` format of ``/api/calls``; the real
coordinator and the real sensor classes read what the client returned. Nothing
in the fixtures comes from a real account, school or response.
"""
from __future__ import annotations

import copy
import importlib
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).parent))
import test_sensor_stability as stability  # noqa: E402  (installs the HA stubs)

# Imported outside the private sys.modules snapshot below, so the integration and the
# tests share one copy of the library (one set of exception classes).
import aioschulmanager.client  # noqa: E402
import aioschulmanager.grades  # noqa: E402
import aioschulmanager.parsing  # noqa: E402

PRIVATE_PACKAGE = "_schulmanager_grades_tests"
VERSION = "0123456789"
_LOADED = None


def install_sensor_stubs():
    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    class SensorEntity:
        pass

    class SensorEntityDescription:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    module("homeassistant.components")
    module("homeassistant.components.sensor", SensorEntity=SensorEntity,
           SensorEntityDescription=SensorEntityDescription)
    module("homeassistant.helpers.entity", DeviceInfo=dict)
    module("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    sys.modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity


def loaded():
    """The integration modules under a private package name with private Home Assistant stubs.

    Other test modules replace the shared stubs; keeping these apart means no
    test depends on the order in which the modules run.
    """
    global _LOADED
    if _LOADED is None:
        with patch.dict(sys.modules):
            stability._install_homeassistant_stubs()
            install_sensor_stubs()
            package = types.ModuleType(PRIVATE_PACKAGE)
            package.__path__ = [str(stability.PACKAGE_PATH)]
            sys.modules[PRIVATE_PACKAGE] = package
            _LOADED = types.SimpleNamespace(
                **{
                    name: importlib.import_module(f"{PRIVATE_PACKAGE}.{name}")
                    for name in ("module_status", "coordinator", "sensor")
                },
                # The client and the pure parsers come from the library.
                api=aioschulmanager.client,
                grades_utils=aioschulmanager.grades,
                response_utils=aioschulmanager.parsing,
            )
    return _LOADED


def grades_utils():
    return loaded().grades_utils


# --------------------------------------------------------------------------- fake server


class FakeResponse:
    status = 200

    def __init__(self, data):
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self):
        return self.data


class FakeSession:
    """Answers every request of a batch through ``school.handle``; records what was sent."""

    def __init__(self, school):
        self.school = school
        self.batches = []

    def post(self, url, json=None, headers=None, **kwargs):
        self.batches.append(json["requests"])
        return FakeResponse({"results": [self.school.handle(r) for r in json["requests"]]})

    @property
    def requests(self):
        return [request for batch in self.batches for request in batch]

    def sent(self, module, endpoint):
        return [
            r.get("parameters") for r in self.requests
            if (r["moduleName"], r["endpointName"]) == (module, endpoint)
        ]


class School:
    """One synthetic school: a term, grading periods, one student and its answers."""

    def __init__(self, *, student_id, term, periods, grade_level=None, branch_id=None,
                 subjects=(), settings=(), info=None, lessons=(), exams=(), homework=()):
        self.student_id = student_id
        self.term = term
        self.periods = periods
        self.student = {"id": student_id, "gradeLevel": grade_level, "branchId": branch_id}
        self.subjects = list(subjects)
        self.settings = list(settings)
        self.info = info if info is not None else empty_info()
        self.lessons = list(lessons)
        self.exams = list(exams)
        self.homework = list(homework)
        self.homework_envelope = "data"
        # (module, endpoint) -> nested status or a ready result
        self.overrides = {}

    def handle(self, request):
        key = (request["moduleName"], request["endpointName"])
        if key in self.overrides:
            override = self.overrides[key]
            return {"status": override} if isinstance(override, int) else override
        params = request.get("parameters") or {}
        if key == ("main", "get-current-term"):
            return {"status": 200, "data": self.term}
        if key == ("grades", "get-grading-periods-for-term"):
            return {"status": 200, "data": self.periods if params.get("termId") == (self.term or {}).get("id") else []}
        if key == ("main", "get-grading-system-settings-of-term"):
            return {"status": 200, "data": self.settings}
        if key == ("grades", "poqa"):
            action = params["action"]
            if (action["model"], action["action"]) == ("main/student", "findByPk"):
                found = action["parameters"][0] == self.student_id
                return {"status": 200, "data": self.student if found else None}
            if (action["model"], action["action"]) == ("main/subject", "findAll"):
                return {"status": 200, "data": self.subjects}
        if key == ("grades", "get-grading-information-for-student"):
            return {"status": 200, "data": self.info}
        if key == ("classbook", "get-homework"):
            if self.homework_envelope == "data":
                return {"status": 200, "data": self.homework}
            if self.homework_envelope == "nested":
                return {"status": 200, "data": {"homeworks": self.homework}}
            return {"status": 200, "homeworks": self.homework}
        if key == ("exams", "get-exams"):
            return {"status": 200, "data": self.exams}
        if key == ("schedules", "get-actual-lessons"):
            return {"status": 200, "data": self.lessons}
        if key == ("schedules", "get-class-hours"):
            return {"status": 200, "data": []}
        return {"status": 404}


def empty_info():
    return {"courses": [], "indiviualGrades": [], "gradingEvents": [], "finalGrades": []}


def term(term_id, start, end):
    return {"id": term_id, "start": start, "end": end}


def period(period_id, kind, start, end, grade_level=None, branch_id=None):
    return {"id": period_id, "type": kind, "start": start, "end": end,
            "gradeLevel": grade_level, "branchId": branch_id, "gradeDeadline": None}


# School A: whole school year defined, grades in two subjects, tendency 0.3.
STUDENT_A = 4101
TERM_A = term(5001, "2030-08-01", "2031-07-31")
PERIODS_A = [
    period(1, "firstSemester", "2030-08-01", "2031-01-31"),
    period(2, "secondSemester", "2031-02-01", "2031-07-31"),
    period(3, "entireYear", "2030-08-01", "2031-07-31"),
]
SUBJECTS_A = [
    {"id": 21, "name": "Mathematik", "abbreviation": "Ma", "orderIndex": 1, "officialKey": "M"},
    {"id": 22, "name": "Deutsch", "abbreviation": "De", "orderIndex": 2, "officialKey": "D"},
]
SETTINGS_A = [{"gradingSystem": 0, "settings": {"tendencyValue": 0.3, "allowTendencies": True}}]


def info_a():
    return {
        "courses": [
            {"id": 11, "subjectId": 21},
            {"id": 12, "subjectId": 22},
            {"id": 13, "subjectId": None, "specialSubject": {"id": 31, "name": "Projektkurs Beispiel"}},
        ],
        "students": [{"id": STUDENT_A}],
        "indiviualGrades": [
            {"id": 1, "value": "0~2", "date": "2030-10-05", "weighting": 1, "courseId": 11,
             "studentId": STUDENT_A, "topic": "Test A"},
            {"id": 2, "value": "0~3+", "date": "2030-11-05", "weighting": 2, "courseId": 11,
             "studentId": STUDENT_A},
            {"id": 3, "value": "0~4", "date": "2030-12-05", "courseId": 12, "studentId": STUDENT_A},
            {"id": 4, "value": "1~11", "date": "2030-12-06", "courseId": 12, "studentId": STUDENT_A},
            {"id": 5, "value": "0~~DE-ST-NB", "date": "2030-12-07", "courseId": 12, "studentId": STUDENT_A},
            {"id": 6, "value": "0~1", "date": "2029-01-01", "courseId": 12, "studentId": STUDENT_A},
            {"id": 7, "value": "0~5", "date": "2030-12-08", "courseId": 12, "studentId": 999999},
            {"id": 8, "value": None, "date": "2030-12-09", "courseId": 12, "studentId": STUDENT_A},
            {"id": 9, "value": "garbage", "date": "2030-12-09", "courseId": 12, "studentId": STUDENT_A},
            {"id": 10, "value": "0~2", "date": None, "courseId": 12, "studentId": STUDENT_A},
            "not an object",
        ],
        "gradingEvents": [
            {"id": 51, "courseId": 12, "date": "2031-01-10", "weighting": 2, "topic": "Klassenarbeit",
             "grades": [{"id": 501, "value": "0~2-", "studentId": STUDENT_A, "weighting": None}]},
            {"id": 52, "courseId": 12, "date": "2029-01-10", "weighting": 1,
             "grades": [{"id": 502, "value": "0~1", "studentId": STUDENT_A}]},
            {"id": 53, "courseId": 11, "date": "2031-02-10", "weighting": 1, "grades": []},
        ],
        "finalGrades": [
            {"id": 601, "studentId": STUDENT_A, "subjectId": 21, "gradingPeriodType": "firstSemester",
             "value": "0~2", "isAuthorized": True},
            {"id": 602, "studentId": STUDENT_A, "subjectId": None, "officialSubjectKey": "D",
             "gradingPeriodType": "entireYear", "value": "0~3"},
            {"id": 603, "studentId": STUDENT_A, "subjectId": 21, "gradingPeriodType": "halfYear",
             "value": "0~1"},
            {"id": 604, "studentId": STUDENT_A, "subjectId": 22, "gradingPeriodType": "entireYear",
             "value": None},
        ],
    }


# School B: different term, grade-level specific periods, no entire year, other subject set.
STUDENT_B = 4202
TERM_B = term(5002, "2030-09-01", "2031-08-31")
PERIODS_B = [
    period(11, "halfYear", "2030-09-01", "2031-01-31", grade_level=7),
    period(12, "entireYear", "2030-09-01", "2031-08-31", grade_level=7),
    period(13, "halfYear", "2030-09-01", "2031-02-15", grade_level=8),
    period(14, "secondInterim", "2031-02-16", "2031-08-31", grade_level=8),
]
SUBJECTS_B = [{"id": 41, "name": "Physik", "abbreviation": "Ph", "orderIndex": 1, "officialKey": "PH"}]


def info_b():
    return {
        "courses": [{"id": 71, "subjectId": 41}],
        "students": [{"id": STUDENT_B}],
        "indiviualGrades": [
            {"id": 81, "value": "0~1", "date": "2030-10-01", "courseId": 71, "studentId": STUDENT_B},
            {"id": 82, "value": "0~3", "date": "2031-02-20", "courseId": 71, "studentId": STUDENT_B},
        ],
        "gradingEvents": [],
        "finalGrades": [],
    }


# --------------------------------------------------------------------------- helpers


def make_client(school):
    client = loaded().api.SchulmanagerAPI("synthetic@example.invalid", "synthetic", FakeSession(school))
    client.token, client.token_expires = "synthetic-token", datetime.now() + timedelta(hours=1)
    client._ensure_bundle_version = AsyncMock(return_value=VERSION)
    # The student list comes from the login answer.
    client.user_data = {"associatedParents": [{"student": {
        "id": school.student_id, "firstname": "Test", "lastname": "Kind", "classId": 1}}]}
    return client


class ApiTestCase(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = loaded().api


# --------------------------------------------------------------------------- pure rules


class SelectionRuleTests(unittest.TestCase):
    """The grading period is chosen from the school's own data, never from fixed values."""

    @classmethod
    def setUpClass(cls):
        cls.u = grades_utils()

    def periods(self, *specs):
        return self.u.normalize_periods([period(i, *spec) for i, spec in enumerate(specs, 1)])

    def test_periods_without_dates_or_type_are_ignored(self):
        raw = [period(1, "halfYear", "2030-09-01", "2031-01-31"),
               {"id": 2, "type": "halfYear", "start": "bad", "end": "2031-01-31"},
               {"id": 3, "start": "2030-09-01", "end": "2031-01-31"}, "x", None]
        self.assertEqual([p["id"] for p in self.u.normalize_periods(raw)], [1])
        self.assertEqual(self.u.normalize_periods(None), [])

    def test_periods_match_grade_level_and_branch_in_the_web_clients_order(self):
        periods = self.u.normalize_periods([
            period(1, "halfYear", "2030-09-01", "2031-01-31", grade_level=7, branch_id=3),
            period(2, "halfYear", "2030-09-01", "2031-02-01", grade_level=7),
            period(3, "halfYear", "2030-09-01", "2031-02-02", branch_id=3),
            period(4, "halfYear", "2030-09-01", "2031-02-03"),
        ])
        ids = lambda level, branch: [p["id"] for p in self.u.periods_for_student(periods, level, branch)]
        self.assertEqual(ids(7, 3), [1])        # both match
        self.assertEqual(ids(7, 9), [2])        # grade level, period without branch
        self.assertEqual(ids(8, 3), [3])        # branch, period without grade level
        self.assertEqual(ids(8, 9), [4])        # periods naming neither
        self.assertEqual(ids(None, None), [4])

    def test_entire_year_is_preferred_when_the_school_defines_it(self):
        periods = self.u.periods_for_student(
            self.periods(("halfYear", "2030-09-01", "2031-01-31"),
                         ("entireYear", "2030-09-01", "2031-07-31")), None, None)
        kind, start, end, span = self.u.request_window(periods, date(2031, 3, 1))
        self.assertEqual((kind, start, end), ("entireYear", date(2030, 9, 1), date(2031, 7, 31)))
        self.assertEqual(span, (start, end))

    def test_otherwise_the_period_containing_today_is_used(self):
        periods = self.u.periods_for_student(
            self.periods(("firstSemester", "2030-08-01", "2031-01-31"),
                         ("secondSemester", "2031-02-01", "2031-07-31")), None, None)
        self.assertEqual(self.u.request_window(periods, date(2030, 10, 1))[0], "firstSemester")
        self.assertEqual(self.u.request_window(periods, date(2031, 2, 1))[0], "secondSemester")
        self.assertEqual(self.u.request_window(periods, date(2031, 1, 31))[0], "firstSemester")

    def test_with_no_period_containing_today_the_one_ending_first_is_used(self):
        periods = self.u.periods_for_student(
            self.periods(("firstSemester", "2030-08-01", "2031-01-31"),
                         ("secondSemester", "2031-02-01", "2031-07-31")), None, None)
        self.assertEqual(self.u.request_window(periods, date(2031, 9, 1))[0], "firstSemester")

    def test_two_periods_of_one_type_filter_by_the_selected_one_but_request_the_whole_type(self):
        periods = self.u.periods_for_student(
            self.periods(("halfYear", "2030-09-01", "2031-01-31"),
                         ("halfYear", "2031-02-01", "2031-07-31")), None, None)
        for today, selected in ((date(2031, 3, 1), (date(2031, 2, 1), date(2031, 7, 31))),
                                (date(2030, 10, 1), (date(2030, 9, 1), date(2031, 1, 31)))):
            with self.subTest(today=today):
                kind, start, end, span = self.u.request_window(periods, today)
                self.assertEqual((kind, start, end), ("halfYear", date(2030, 9, 1), date(2031, 7, 31)))
                self.assertEqual(span, selected)

    def test_a_student_without_periods_gets_the_undefined_period_around_today(self):
        kind, start, end, span = self.u.request_window([], date(2031, 3, 1))
        self.assertEqual((kind, start, end), ("undefinedPeriod", date(2030, 3, 1), date(2032, 3, 1)))
        self.assertEqual(span, (start, end))
        self.assertEqual(self.u.request_window([], date(2032, 2, 29))[1:3], (date(2031, 3, 1), date(2033, 3, 1)))

    def test_final_grade_types_follow_the_chosen_period(self):
        periods = self.u.periods_for_student(
            self.periods(("firstSemester", "2030-08-01", "2031-01-31"),
                         ("entireYear", "2030-08-01", "2031-07-31")), None, None)
        self.assertEqual(self.u.final_grade_types(periods, "entireYear"), ["entireYear", "firstSemester"])
        self.assertEqual(self.u.final_grade_types(periods, "firstSemester"), ["firstSemester"])
        self.assertEqual(self.u.final_grade_types([], "undefinedPeriod"), [])


class GradeValueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.u = grades_utils()

    def number(self, raw, tendency=Decimal("0.3")):
        parsed = self.u.parse_grade(raw, tendency)
        return None if parsed is None else parsed["numeric"]

    def test_notenskala_with_and_without_tendency(self):
        self.assertEqual(self.number("0~2"), 2.0)
        self.assertEqual(self.number("0~2+"), 1.7)        # plus is better: lower number
        self.assertEqual(self.number("0~+2"), 1.7)
        self.assertEqual(self.number("0~2-"), 2.3)
        self.assertEqual(self.number("0~2.5"), 2.5)
        self.assertEqual(self.number("0~2,5"), 2.5)
        self.assertEqual(self.number("0~2+", Decimal(0)), 2.0)
        self.assertIsNone(self.number("0~2+", None))      # tendency unknown: nothing is guessed
        self.assertEqual(self.number("0~2", None), 2.0)
        self.assertEqual(self.u.parse_grade("0~2.5", None)["text"], "2,5")
        self.assertEqual(self.u.parse_grade("0~3-", None)["text"], "3-")

    def test_points_and_unknown_scales_keep_their_own_system(self):
        points = self.u.parse_grade("1~11", None)
        self.assertEqual((points["system"], points["numeric"], points["text"]), (1, 11.0, "11"))
        unknown = self.u.parse_grade("7~x", None)
        self.assertEqual((unknown["system"], unknown["numeric"], unknown["text"]), (7, None, "x"))

    def test_annotation_without_a_grade(self):
        parsed = self.u.parse_grade("0~~DE-ST-NB", None)
        self.assertEqual((parsed["text"], parsed["numeric"], parsed["annotation"]), ("n. b.", None, "DE-ST-NB"))
        parsed = self.u.parse_grade("0~2~DE-ST-IB", None)
        self.assertEqual((parsed["numeric"], parsed["annotation"]), (2.0, "DE-ST-IB"))

    def test_unusable_values_are_none(self):
        for raw in (None, 2, "", "2", "0~", "x~2", "0~2~a~b", "~", b"0~2"):
            with self.subTest(raw=raw):
                self.assertIsNone(self.u.parse_grade(raw, None))
        self.assertIsNone(self.number("0~abc"))

    def test_tendency_setting(self):
        self.assertEqual(self.u.tendency_from_settings(SETTINGS_A), Decimal("0.3"))
        self.assertEqual(self.u.tendency_from_settings([]), Decimal(0))     # web client default
        self.assertEqual(self.u.tendency_from_settings(
            [{"gradingSystem": 1, "settings": {"threshold": 5}}]), Decimal(0))
        for settings in ({"tendencyValue": None}, {"tendencyValue": "x"}, {}, "x", None):
            with self.subTest(settings=settings):
                self.assertIsNone(self.u.tendency_from_settings(
                    [{"gradingSystem": 0, "settings": settings}]))


# --------------------------------------------------------------------------- request path


class GradesRequestTests(ApiTestCase):
    async def test_requests_are_the_web_clients_and_the_parameters_come_from_the_school(self):
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A,
                        settings=SETTINGS_A, info=info_a())
        client = make_client(school)
        await client.get_grades(STUDENT_A, date(2031, 3, 1))
        session = client.session
        endpoints = [(r["moduleName"], r["endpointName"]) for r in session.requests]
        self.assertNotIn(("grades", "get-grades"), endpoints)
        self.assertEqual(endpoints, [
            ("main", "get-current-term"),
            ("grades", "get-grading-periods-for-term"),
            ("grades", "poqa"),
            ("grades", "poqa"),
            ("main", "get-grading-system-settings-of-term"),
            ("grades", "get-grading-information-for-student"),
        ])
        self.assertEqual(session.sent("main", "get-current-term"), [None])
        self.assertEqual(session.sent("grades", "get-grading-periods-for-term"), [{"termId": 5001}])
        self.assertEqual(session.sent("main", "get-grading-system-settings-of-term"), [{"termId": 5001}])
        self.assertEqual(session.sent("grades", "get-grading-information-for-student"), [{
            "studentId": STUDENT_A, "termId": 5001,
            "start": "2030-08-01", "end": "2031-07-31", "gradingPeriodType": "entireYear",
        }])
        models = [p["action"] for p in session.sent("grades", "poqa")]
        self.assertEqual(models[0], {"model": "main/student", "action": "findByPk",
                                     "parameters": [STUDENT_A, {"attributes": ["gradeLevel", "branchId"]}]})
        self.assertEqual((models[1]["model"], models[1]["action"]), ("main/subject", "findAll"))
        self.assertEqual({p["uiState"] for p in session.sent("grades", "poqa")},
                         {"main.modules.grades.student"})
        # Old request shape is gone.
        self.assertNotIn({"student": {"id": STUDENT_A}}, [r.get("parameters") for r in session.requests])
        # Independent steps of one stage travel in one HTTP request.
        self.assertEqual([len(batch) for batch in session.batches], [1, 4, 1])

    async def test_two_schools_with_different_assignments_send_their_own_parameters(self):
        a = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A, info=info_a())
        b = School(student_id=STUDENT_B, term=TERM_B, periods=PERIODS_B, grade_level=8,
                   subjects=SUBJECTS_B, info=info_b())
        client_a, client_b = make_client(a), make_client(b)
        today = date(2031, 3, 1)
        await client_a.get_grades(STUDENT_A, today)
        result_b = await client_b.get_grades(STUDENT_B, today)
        info = lambda c: c.session.sent("grades", "get-grading-information-for-student")
        self.assertEqual(info(client_a), [{"studentId": STUDENT_A, "termId": 5001, "start": "2030-08-01",
                                           "end": "2031-07-31", "gradingPeriodType": "entireYear"}])
        # Grade level 8 has no entire year: the period containing today, with its own window.
        self.assertEqual(info(client_b), [{"studentId": STUDENT_B, "termId": 5002, "start": "2031-02-16",
                                           "end": "2031-08-31", "gradingPeriodType": "secondInterim"}])
        self.assertEqual(client_b.session.sent("grades", "get-grading-periods-for-term"), [{"termId": 5002}])
        # Only the grade inside that period is kept.
        self.assertEqual([g["id"] for g in result_b["grades"]], [82])
        self.assertEqual(result_b["grading_period_type"], "secondInterim")

    async def test_grade_level_selects_the_periods_of_the_student(self):
        for level, expected in ((7, ("entireYear", "2030-09-01", "2031-08-31")),
                                (8, ("halfYear", "2030-09-01", "2031-02-15"))):
            with self.subTest(grade_level=level):
                school = School(student_id=STUDENT_B, term=TERM_B, periods=PERIODS_B, grade_level=level,
                                subjects=SUBJECTS_B, info=info_b())
                client = make_client(school)
                await client.get_grades(STUDENT_B, date(2030, 10, 1))
                sent = client.session.sent("grades", "get-grading-information-for-student")[0]
                self.assertEqual((sent["gradingPeriodType"], sent["start"], sent["end"]), expected)

    async def test_student_without_any_period_uses_the_undefined_period(self):
        school = School(student_id=STUDENT_B, term=TERM_B, periods=[], subjects=SUBJECTS_B, info=info_b())
        client = make_client(school)
        await client.get_grades(STUDENT_B, date(2031, 3, 1))
        self.assertEqual(client.session.sent("grades", "get-grading-information-for-student"), [{
            "studentId": STUDENT_B, "termId": 5002, "start": "2030-03-01", "end": "2032-03-01",
            "gradingPeriodType": "undefinedPeriod",
        }])

    async def test_today_defaults_to_the_current_date(self):
        school = School(student_id=STUDENT_B, term=TERM_B, periods=[], subjects=SUBJECTS_B)
        client = make_client(school)
        await client.get_grades(STUDENT_B)
        sent = client.session.sent("grades", "get-grading-information-for-student")[0]
        today = date.today()
        self.assertEqual(sent["start"], (today.replace(year=today.year - 1) if (today.month, today.day) != (2, 29)
                                         else date(today.year - 1, 3, 1)).isoformat())


PERIODS_TWO_HALF_YEARS = [
    period(21, "halfYear", "2030-09-01", "2031-01-31"),
    period(22, "halfYear", "2031-02-01", "2031-07-31"),
]


def info_two_periods():
    return {
        "courses": [{"id": 11, "subjectId": 21}],
        "indiviualGrades": [
            {"id": 1, "value": "0~5", "date": "2030-10-05", "courseId": 11, "studentId": STUDENT_A},
            {"id": 2, "value": "0~2", "date": "2031-02-05", "courseId": 11, "studentId": STUDENT_A},
            {"id": 3, "value": "0~2", "date": "2031-07-31", "courseId": 11, "studentId": STUDENT_A},
            {"id": 4, "value": "0~6", "date": "2031-08-01", "courseId": 11, "studentId": STUDENT_A},
        ],
        "gradingEvents": [
            {"id": 51, "courseId": 11, "date": "2030-12-01",
             "grades": [{"id": 501, "value": "0~6", "studentId": STUDENT_A}]},
            {"id": 52, "courseId": 11, "date": "2031-03-01",
             "grades": [{"id": 502, "value": "0~4", "studentId": STUDENT_A}]},
        ],
        "finalGrades": [],
    }


class SelectedPeriodTests(ApiTestCase):
    """Grades are kept for the period that was selected, not for another one of its type."""

    def school(self):
        return School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_TWO_HALF_YEARS,
                      subjects=SUBJECTS_A, info=info_two_periods())

    async def test_only_grades_of_the_selected_period_are_kept(self):
        for today, expected in ((date(2031, 3, 1), [2, 502, 3]), (date(2030, 11, 1), [1, 501])):
            with self.subTest(today=today):
                client = make_client(self.school())
                result = await client.get_grades(STUDENT_A, today)
                self.assertEqual(sorted(g["id"] for g in result["grades"]), sorted(expected))
                self.assertEqual(result["grading_period_type"], "halfYear")
                # The request still names the whole type, as the web client sends it.
                sent = client.session.sent("grades", "get-grading-information-for-student")[0]
                self.assertEqual((sent["start"], sent["end"], sent["gradingPeriodType"]),
                                 ("2030-09-01", "2031-07-31", "halfYear"))

    async def test_period_boundaries_are_inclusive(self):
        result = await make_client(self.school()).get_grades(STUDENT_A, date(2031, 3, 1))
        dates = {g["id"]: g["date"] for g in result["grades"]}
        self.assertEqual(dates[3], "2031-07-31")        # last day of the period
        self.assertNotIn(4, dates)                      # the day after


class GradesAnswerTests(ApiTestCase):
    async def fetch(self, school=None, today=date(2031, 3, 1)):
        school = school or School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A,
                                  settings=SETTINGS_A, info=info_a())
        return await make_client(school).get_grades(STUDENT_A, today)

    async def test_individual_event_and_final_grades_with_their_courses(self):
        result = await self.fetch()
        self.assertEqual(
            [(g["id"], g["kind"], g["subject"].get("abbreviation"), g["value"], g["numeric_value"],
              g["grading_system"], g["date"]) for g in result["grades"]],
            [
                (1, "individual", "Ma", "2", 2.0, 0, "2030-10-05"),
                (2, "individual", "Ma", "3+", 2.7, 0, "2030-11-05"),
                (3, "individual", "De", "4", 4.0, 0, "2030-12-05"),
                (4, "individual", "De", "11", 11.0, 1, "2030-12-06"),
                (5, "individual", "De", "n. b.", None, 0, "2030-12-07"),
                (501, "grading_event", "De", "2-", 2.3, 0, "2031-01-10"),
            ],
        )
        by_id = {g["id"]: g for g in result["grades"]}
        self.assertEqual(by_id[1]["subject"], {"name": "Mathematik", "abbreviation": "Ma"})
        self.assertEqual(by_id[1]["topic"], "Test A")
        # Weightings are passed on as delivered; none is invented or applied.
        self.assertEqual((by_id[1]["weighting"], by_id[2]["weighting"], by_id[3]["weighting"]), (1, 2, None))
        self.assertEqual(by_id[501]["weighting"], 2)       # the event's weighting, as the web client reads it
        self.assertEqual(by_id[501]["topic"], "Klassenarbeit")
        self.assertEqual(result["grading_period_type"], "entireYear")
        # Final grades: only relevant period types, with value, resolved by subject id or official key.
        self.assertEqual(
            [(g["subject"].get("name"), g["value"], g["grading_period_type"], g["is_authorized"])
             for g in result["final_grades"]],
            [("Mathematik", "2", "firstSemester", True), ("Deutsch", "3", "entireYear", None)],
        )
        # Dropped: other student, outside the period, no value / garbage value / no date, not an object.
        self.assertTrue({6, 7, 8, 9, 10, 52}.isdisjoint(by_id))

    async def test_course_without_a_regular_subject_uses_the_special_subject(self):
        info = info_a()
        info["indiviualGrades"] = [{"id": 1, "value": "0~1", "date": "2030-10-05", "courseId": 13,
                                    "studentId": STUDENT_A}]
        info["gradingEvents"], info["finalGrades"] = [], []
        result = await self.fetch(School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A,
                                         subjects=SUBJECTS_A, info=info))
        self.assertEqual(result["grades"][0]["subject"], {"name": "Projektkurs Beispiel", "abbreviation": "Proj"})

    async def test_unknown_course_keeps_the_grade_without_a_subject(self):
        info = empty_info()
        info["indiviualGrades"] = [{"id": 1, "value": "0~2", "date": "2030-10-05", "courseId": 999,
                                    "studentId": STUDENT_A}]
        result = await self.fetch(School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, info=info))
        self.assertEqual((result["grades"][0]["subject"], result["grades"][0]["value"]), ({}, "2"))

    async def test_valid_empty_answer_is_an_empty_result_not_an_error(self):
        result = await self.fetch(School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A))
        self.assertEqual(result, {"grades": [], "final_grades": [], "grading_period_type": "entireYear"})

    async def test_missing_settings_row_uses_the_web_clients_default_tendency(self):
        info = empty_info()
        info["indiviualGrades"] = [{"id": 1, "value": "0~2+", "date": "2030-10-05", "courseId": 11,
                                    "studentId": STUDENT_A}]
        result = await self.fetch(School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, settings=[],
                                         info=info))
        self.assertEqual(result["grades"][0]["numeric_value"], 2.0)

    async def test_missing_or_malformed_answer_fields_are_invalid_responses(self):
        for name in ("courses", "indiviualGrades", "gradingEvents", "finalGrades"):
            for broken in ("delete", None, "x", {}):
                with self.subTest(field=name, broken=repr(broken)):
                    info = info_a()
                    if broken == "delete":
                        del info[name]
                    else:
                        info[name] = broken
                    school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, info=info)
                    with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
                        await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
                    self.assertEqual(caught.exception.reason, "invalid_response")
                    self.assertIsNone(caught.exception.api_status)
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A)
        for payload in (None, [], "x"):
            school.info = payload
            with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
                await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
            self.assertEqual(caught.exception.reason, "invalid_response")

    async def test_unusable_term_student_or_lists_are_invalid_responses(self):
        cases = {
            "no term": dict(term=None),
            "term without id": dict(term={"start": "2030-08-01"}),
            "term id is text": dict(term={"id": "5001"}),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                school = School(student_id=STUDENT_A, **{"term": TERM_A, "periods": PERIODS_A, **kwargs})
                with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
                    await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
                self.assertEqual(caught.exception.reason, "invalid_response")
        for endpoint, value in ((("grades", "get-grading-periods-for-term"), {"x": 1}),
                                (("main", "get-grading-system-settings-of-term"), None),
                                (("grades", "poqa"), "x")):
            with self.subTest(endpoint=endpoint[1]):
                school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A)
                school.overrides[endpoint] = {"status": 200, "data": value}
                with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
                    await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
                self.assertEqual(caught.exception.reason, "invalid_response")

    async def test_unknown_student_is_an_invalid_response(self):
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A)
        with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
            await make_client(school).get_grades(123, date(2031, 3, 1))
        self.assertEqual(caught.exception.reason, "invalid_response")

    async def test_model_answer_in_a_second_status_envelope_is_accepted(self):
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A, info=info_a())
        original = school.handle

        def wrapped(request):
            result = original(request)
            if request["endpointName"] == "poqa":
                return {"status": 200, "data": {"status": 200, "data": result["data"]}}
            return result

        school.handle = wrapped
        result = await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
        self.assertEqual(result["grades"][0]["subject"]["abbreviation"], "Ma")
        school.handle = original
        school.overrides[("grades", "poqa")] = {"status": 200, "data": {"status": 500, "data": None}}
        with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
            await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
        self.assertEqual((caught.exception.reason, caught.exception.api_status), ("module_error", 500))

    async def test_a_failing_step_reports_its_nested_status_and_stops(self):
        steps = (
            ("main", "get-current-term"), ("grades", "get-grading-periods-for-term"),
            ("grades", "poqa"), ("main", "get-grading-system-settings-of-term"),
            ("grades", "get-grading-information-for-student"),
        )
        for step in steps:
            for code in (404, 500):
                with self.subTest(step=step[1], code=code):
                    school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A,
                                    subjects=SUBJECTS_A, info=info_a())
                    school.overrides[step] = code
                    client = make_client(school)
                    with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
                        await client.get_grades(STUDENT_A, date(2031, 3, 1))
                    self.assertEqual((caught.exception.reason, caught.exception.api_status),
                                     ("module_error", code))
                    self.assertEqual(self.api.failure_api_status(caught.exception), code)
                    self.assertFalse(caught.exception.retryable)
                    self.assertNotIn("synthetic", str(caught.exception))
                    # No retry of the failing step; nothing after the information call.
                    self.assertLessEqual(len(client.session.batches), 3)
                    if step[1] == "get-grading-information-for-student":
                        self.assertEqual(len(client.session.sent(*step)), 1)

    async def test_malformed_course_and_grading_event_rows_do_not_discard_valid_grades(self):
        bad_ids = ([1], {"a": 1}, None, True, 1.5, "")
        info = {
            "courses": [
                {"id": 11, "subjectId": 21},
                {"id": [12], "subjectId": 22},                                   # unusable id
                {"id": {"x": 1}, "subjectId": 22},
                {"id": 13, "subjectId": [21]},                                   # unusable subject id
                {"id": 14, "subjectId": None, "specialSubject": {"id": [5], "name": "Kaputt"}},
                {"id": 15, "subjectId": None, "specialSubject": "text"},
                {"id": 16, "subjectId": 22, "specialSubject": None},
                "not an object", None, 7,
            ],
            "indiviualGrades": [
                {"id": 1, "value": "0~2", "date": "2030-10-05", "courseId": 11, "studentId": STUDENT_A},
                *({"id": 100 + i, "value": "0~3", "date": "2030-10-06", "courseId": bad,
                   "studentId": STUDENT_A} for i, bad in enumerate(bad_ids)),
                {"id": [2], "value": "0~3", "date": "2030-10-07", "courseId": 11, "studentId": STUDENT_A},
                {"id": 3, "value": ["0~3"], "date": "2030-10-08", "courseId": 11, "studentId": STUDENT_A},
                {"id": 4, "value": "0~3", "date": {"d": 1}, "courseId": 11, "studentId": STUDENT_A},
                {"id": 5, "value": "0~3", "date": "2030-10-09", "courseId": 13, "studentId": STUDENT_A,
                 "weighting": "viel", "topic": ["x"]},
                {"id": 6, "value": "0~3", "date": "2030-10-10", "courseId": 16, "studentId": STUDENT_A},
            ],
            "gradingEvents": [
                {"id": 51, "courseId": 11, "date": "2030-11-01", "weighting": 2,
                 "grades": [{"id": 501, "value": "0~1", "studentId": STUDENT_A}]},
                {"id": 52, "courseId": [11], "date": "2030-11-02",
                 "grades": [{"id": 502, "value": "0~2", "studentId": STUDENT_A}]},
                {"id": 53, "courseId": 11, "date": "2030-11-03", "grades": "nope"},
                {"id": 54, "courseId": 11, "date": "2030-11-04", "grades": {"id": 1}},
                {"id": 55, "courseId": 11, "date": "2030-11-05",
                 "grades": ["x", None, {"id": 503, "value": 5, "studentId": STUDENT_A},
                            {"id": 504, "value": "0~4", "studentId": STUDENT_A}]},
                {"id": 56, "courseId": 11, "date": ["2030-11-06"], "grades": []},
                {"id": [57], "courseId": 11, "date": "2030-11-07",
                 "grades": [{"id": [505], "value": "0~3", "studentId": STUDENT_A}]},
                "not an object", None,
            ],
            "finalGrades": [
                {"id": 601, "studentId": STUDENT_A, "subjectId": 21, "gradingPeriodType": "entireYear",
                 "value": "0~2"},
                {"id": 602, "studentId": STUDENT_A, "subjectId": [21], "gradingPeriodType": "entireYear",
                 "value": "0~2"},
                {"id": 603, "studentId": STUDENT_A, "gradingPeriodType": ["entireYear"], "value": "0~2"},
                {"id": 604, "studentId": STUDENT_A, "specialSubjectId": {"a": 1},
                 "gradingPeriodType": "entireYear", "value": "0~2"},
                {"id": 605, "studentId": STUDENT_A, "officialSubjectKey": ["D"],
                 "gradingPeriodType": "entireYear", "value": "0~2"},
                {"id": 606, "studentId": STUDENT_A, "subjectId": 22, "gradingPeriodType": "entireYear",
                 "value": "0~3"},
                "not an object",
            ],
        }
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A,
                        settings=SETTINGS_A, info=info)
        result = await make_client(school).get_grades(STUDENT_A, date(2031, 3, 1))
        grades = result["grades"]
        by_id = {g["id"]: g for g in grades if g["id"] is not None}
        # Every row with a usable grade survives, whatever sits around it; the rows with an
        # unusable grade value or date (3, 4, 503, 56 and the non-object rows) are the only ones lost.
        self.assertEqual(sorted(by_id), [1, 5, 6, 100, 101, 102, 103, 104, 105, 501, 502, 504])
        self.assertEqual(len(grades), 14)                    # two more rows came without a usable id
        self.assertEqual([g["id"] for g in grades if g["id"] is None and g["kind"] == "individual"], [None])
        self.assertEqual(by_id[1]["subject"]["abbreviation"], "Ma")
        self.assertEqual(by_id[501]["numeric_value"], 1.0)
        self.assertEqual(by_id[504]["numeric_value"], 4.0)
        self.assertEqual(by_id[501]["weighting"], 2)
        self.assertIsNone(by_id[5]["weighting"])             # non-numeric weighting
        self.assertIsNone(by_id[5]["topic"])                 # non-text topic
        self.assertEqual(by_id[6]["subject"]["abbreviation"], "De")
        # A row of an unusable course or subject id keeps its grade, only without a subject.
        for unusable in (5, 100, 101, 102, 103, 104, 105, 502):
            self.assertEqual(by_id[unusable]["subject"], {}, unusable)
        self.assertTrue(all(g["course_id"] is None or isinstance(g["course_id"], (int, str)) for g in grades))
        # Final grades: the row with an unusable period type is dropped, the others are kept.
        finals = {g["id"]: g for g in result["final_grades"]}
        self.assertEqual(sorted(finals), [601, 602, 604, 605, 606])
        self.assertEqual(finals[601]["subject"]["abbreviation"], "Ma")
        self.assertEqual(finals[606]["subject"]["abbreviation"], "De")
        for unresolved in (602, 604, 605):
            self.assertEqual(finals[unresolved]["subject"], {})

    async def test_nested_permission_error_is_access_denied_not_a_login_failure(self):
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, info=info_a())
        school.overrides[("grades", "get-grading-information-for-student")] = 403
        client = make_client(school)
        client.authenticate = AsyncMock()
        with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
            await client.get_grades(STUDENT_A, date(2031, 3, 1))
        self.assertEqual((caught.exception.reason, caught.exception.api_status), ("access_denied", 403))
        self.assertNotIsInstance(caught.exception, self.api.SchulmanagerAuthError)


# --------------------------------------------------------------------------- coordinator and sensors


class CoordinatorTestCase(unittest.IsolatedAsyncioTestCase):
    T1, T2, T3 = datetime(2031, 3, 2, 8, 0), datetime(2031, 3, 2, 8, 15), datetime(2031, 3, 2, 8, 30)

    @classmethod
    def setUpClass(cls):
        cls.coordinator_module = loaded().coordinator
        cls.api = loaded().api
        cls.sensor = loaded().sensor

    def lesson(self, number, subject):
        return {
            "date": "2031-03-02", "type": "regularLesson",
            "classHour": {"id": number, "number": str(number), "from": "08:00:00", "until": "08:45:00"},
            "actualLesson": {"lessonId": number, "subject": {"name": subject}},
        }

    def school_a(self, **kwargs):
        defaults = dict(
            student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A,
            settings=SETTINGS_A, info=info_a(),
            lessons=[self.lesson(1, "Mathematik")],
            exams=[{"id": 1, "date": "2031-03-10", "subject": {"name": "Mathematik"}}],
            homework=[{"date": "2031-03-03", "subject": "Mathematik", "homework": "Aufgabe 1"}],
        )
        defaults.update(kwargs)
        return School(**defaults)

    def coordinator(self, schools, **options):
        """schools: {institution id: School}; one student per school."""
        apis = {}
        students = []
        for institution_id, school in schools.items():
            apis[institution_id] = make_client(school)
            students.append({"id": school.student_id, "firstname": "Test", "lastname": "Kind",
                             "_institution_id": institution_id})
        options = {"include_homework": True, "include_grades": True, "include_exams": True,
                   "include_letters": False, **options}
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(), api_instances=apis, options=options)
        coordinator.students = students
        return coordinator

    async def refresh(self, coordinator, when):
        with patch.object(self.coordinator_module, "_now_local", return_value=when):
            coordinator.data = await coordinator._async_update_data()
        return coordinator.data

    def sensors(self, coordinator, student_id, institution_id):
        info = {"firstname": "Test", "lastname": "Kind", "_institution_id": institution_id}
        overall = self.sensor.GradesOverallAverageSensor(coordinator, student_id, info)
        subjects = self.sensor._collect_grade_subjects(coordinator.get_student_data(student_id, institution_id))
        per_subject = {
            key: self.sensor.GradeSubjectAverageSensor(
                coordinator, student_id, info, key, value["abbrev"], value["name"])
            for key, value in subjects.items()
        }
        return overall, per_subject


class GradesThroughCoordinatorTests(CoordinatorTestCase):
    async def test_grades_reach_the_existing_sensors(self):
        coordinator = self.coordinator({1: self.school_a()})
        data = await self.refresh(coordinator, self.T1)
        student = data["students"][STUDENT_A]
        self.assertEqual(student["_sources"]["grades"]["status"], "ok")
        self.assertEqual(student["_sources"]["grades"]["last_error"], "")
        self.assertNotIn("last_api_status", student["_sources"]["grades"])
        overall, per_subject = self.sensors(coordinator, STUDENT_A, 1)
        # Unweighted mean of the 1-6 grades, as before: 2, 2.7 (3+), 4 and 2.3 (2-);
        # points, annotations and final grades never enter an average.
        self.assertEqual(overall.native_value, 2.75)
        self.assertEqual(overall.extra_state_attributes, {
            "subjects": {"Ma": 2.35, "De": 3.15}, "total_numeric_grades": 4,
            # Additive labels: the average is the integration's own, unweighted calculation.
            "excluded_grades": 2, "average_type": "unweighted", "official_average": False,
            "grading_system": "grade_1_6", "average_released": None, "release_stage": None,
            "availability": "available"})
        self.assertEqual(set(per_subject), {"Ma", "De"})
        self.assertEqual(per_subject["Ma"].native_value, 2.35)
        self.assertEqual(per_subject["De"].native_value, 3.15)
        self.assertEqual(per_subject["De"].extra_state_attributes, {
            "subject": "Deutsch", "subject_abbrev": "De", "grades_count": 2,
            "average_type": "unweighted", "official_average": False, "grading_system": "grade_1_6",
            "average_released": None, "release_stage": None, "availability": "available"})
        # Entity identity is unchanged.
        self.assertEqual(overall._attr_unique_id, f"schulmanager_grades_overall_{STUDENT_A}")
        self.assertEqual(per_subject["Ma"]._attr_unique_id, f"schulmanager_grades_avg_{STUDENT_A}_ma")
        # Names are short and translated; Home Assistant puts the student's device name first.
        self.assertEqual(overall._attr_translation_key, "grades_overall_average")
        self.assertEqual(per_subject["Ma"]._attr_translation_key, "grades_average_subject")
        self.assertEqual(per_subject["Ma"]._attr_translation_placeholders, {"subject": "Ma"})

    async def test_valid_empty_answer_replaces_previous_grades(self):
        school = self.school_a()
        coordinator = self.coordinator({1: school})
        await self.refresh(coordinator, self.T1)
        school.info = empty_info()
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["students"][STUDENT_A]["grades"]["grades"], [])
        overall, per_subject = self.sensors(coordinator, STUDENT_A, 1)
        self.assertIsNone(overall.native_value)
        self.assertEqual(per_subject, {})
        self.assertEqual(data["students"][STUDENT_A]["_sources"]["grades"]["status"], "ok")

    async def test_points_and_annotations_alone_give_no_average(self):
        info = empty_info()
        info["courses"] = [{"id": 11, "subjectId": 21}]
        info["indiviualGrades"] = [
            {"id": 1, "value": "1~12", "date": "2030-10-05", "courseId": 11, "studentId": STUDENT_A},
            {"id": 2, "value": "0~~DE-ST-B", "date": "2030-10-06", "courseId": 11, "studentId": STUDENT_A},
        ]
        coordinator = self.coordinator({1: self.school_a(info=info)})
        await self.refresh(coordinator, self.T1)
        overall, per_subject = self.sensors(coordinator, STUDENT_A, 1)
        self.assertIsNone(overall.native_value)
        self.assertIsNone(per_subject["Ma"].native_value)

    async def test_two_schools_keep_their_own_assignments_and_sensor_values(self):
        school_b = School(student_id=STUDENT_B, term=TERM_B, periods=PERIODS_B, grade_level=8,
                          subjects=SUBJECTS_B, info=info_b())
        coordinator = self.coordinator({1: self.school_a(), 2: school_b})
        data = await self.refresh(coordinator, self.T1)
        sent_a = coordinator.api_instances[1].session.sent("grades", "get-grading-information-for-student")
        sent_b = coordinator.api_instances[2].session.sent("grades", "get-grading-information-for-student")
        self.assertEqual([(p["termId"], p["gradingPeriodType"]) for p in sent_a], [(5001, "entireYear")])
        self.assertEqual([(p["termId"], p["gradingPeriodType"]) for p in sent_b], [(5002, "secondInterim")])
        self.assertEqual(sent_a[0]["studentId"], STUDENT_A)
        self.assertEqual(sent_b[0]["studentId"], STUDENT_B)
        overall_a, _ = self.sensors(coordinator, STUDENT_A, 1)
        overall_b, per_subject_b = self.sensors(coordinator, STUDENT_B, 2)
        self.assertEqual(overall_a.native_value, 2.75)
        self.assertEqual(overall_b.native_value, 3.0)
        self.assertEqual(set(per_subject_b), {"Ph"})
        self.assertEqual(data["students"][STUDENT_B]["grades"]["grading_period_type"], "secondInterim")


class RegressionThroughCoordinatorTests(CoordinatorTestCase):
    async def test_sensors_average_only_the_selected_period(self):
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_TWO_HALF_YEARS,
                        subjects=SUBJECTS_A, info=info_two_periods())
        coordinator = self.coordinator({1: school})
        data = await self.refresh(coordinator, self.T1)         # 2031-03-02: second half year
        self.assertEqual(sorted(g["id"] for g in data["students"][STUDENT_A]["grades"]["grades"]),
                         [2, 3, 502])
        overall, _ = self.sensors(coordinator, STUDENT_A, 1)
        self.assertEqual(overall.native_value, round((2 + 2 + 4) / 3, 2))
        self.assertEqual(overall.extra_state_attributes["total_numeric_grades"], 3)

    async def test_malformed_rows_around_valid_ones_reach_the_sensors(self):
        info = empty_info()
        info["courses"] = [{"id": 21 - 10, "subjectId": 21}, {"id": [1], "subjectId": 22}, None]
        info["indiviualGrades"] = [
            {"id": 1, "value": "0~2", "date": "2031-03-01", "courseId": 11, "studentId": STUDENT_A},
            {"id": 2, "value": "0~3", "date": "2031-03-01", "courseId": [11], "studentId": STUDENT_A},
            {"id": 3, "value": "0~4", "date": "2031-03-01", "courseId": 11, "studentId": STUDENT_A},
        ]
        info["gradingEvents"] = [{"id": 5, "courseId": {"x": 1}, "date": 7, "grades": 3}]
        school = School(student_id=STUDENT_A, term=TERM_A, periods=PERIODS_A, subjects=SUBJECTS_A, info=info)
        coordinator = self.coordinator({1: school})
        data = await self.refresh(coordinator, self.T1)
        source = data["students"][STUDENT_A]["_sources"]["grades"]
        self.assertEqual((source["status"], source["last_error"]), ("ok", ""))
        overall, per_subject = self.sensors(coordinator, STUDENT_A, 1)
        self.assertEqual(overall.native_value, 3.0)             # 2, 3 and 4
        self.assertEqual(per_subject["Ma"].native_value, 3.0)   # 2 and 4: the row without a usable course has no subject
        self.assertEqual(per_subject["Ma"].extra_state_attributes["grades_count"], 2)
        self.assertEqual(overall.extra_state_attributes["total_numeric_grades"], 3)


class FailureIsolationTests(CoordinatorTestCase):
    """Nested 404/500 inside an HTTP 200 answer: last valid data stays, everything else refreshes."""

    async def test_module_failures_keep_last_valid_state_and_never_block_other_sources(self):
        school = self.school_a()
        coordinator = self.coordinator({1: school})
        first = (await self.refresh(coordinator, self.T1))["students"][STUDENT_A]
        self.assertEqual(first["_sources"]["homework"]["status"], "ok")
        self.assertEqual(len(first["schedule"]), 1)
        self.assertEqual(len(first["exams"]["data"]), 1)
        homework_before = copy.deepcopy(first["homework"])
        grades_before = copy.deepcopy(first["grades"])
        self.assertTrue(grades_before["grades"])

        # Reported failure of the real account: grades 404, homework 500, the rest works.
        school.overrides[("grades", "get-grading-information-for-student")] = 404
        school.overrides[("classbook", "get-homework")] = 500
        school.lessons = [self.lesson(1, "Mathematik"), self.lesson(2, "Deutsch")]
        school.exams = [{"id": 1, "date": "2031-03-10", "subject": {"name": "Mathematik"}},
                        {"id": 2, "date": "2031-03-11", "subject": {"name": "Deutsch"}}]
        second = (await self.refresh(coordinator, self.T2))["students"][STUDENT_A]
        sources = second["_sources"]
        self.assertEqual((sources["grades"]["status"], sources["grades"]["last_error"],
                          sources["grades"]["last_api_status"]), ("stale", "module_error", 404))
        self.assertEqual((sources["homework"]["status"], sources["homework"]["last_error"],
                          sources["homework"]["last_api_status"]), ("stale", "module_error", 500))
        self.assertEqual(sources["grades"]["last_success"], self.T1.isoformat())
        self.assertEqual(second["grades"], grades_before)           # last valid state kept
        self.assertEqual(second["homework"], homework_before)
        # Schedule and exams were refreshed in the same pass.
        self.assertEqual(len(second["schedule"]), 2)
        self.assertEqual(len(second["exams"]["data"]), 2)
        self.assertEqual(sources["schedule"]["last_success"], self.T2.isoformat())
        self.assertEqual(sources["exams"]["last_success"], self.T2.isoformat())
        self.assertNotIn("last_api_status", sources["schedule"])
        self.assertNotIn("last_api_status", sources["exams"])
        # The failing sources are still queried on the next refresh (no automatic disabling).
        session = coordinator.api_instances[1].session
        self.assertEqual(len(session.sent("classbook", "get-homework")), 2)
        self.assertEqual(len(session.sent("grades", "get-grading-information-for-student")), 2)
        # Sensors keep the last valid values while the source is stale.
        overall, _ = self.sensors(coordinator, STUDENT_A, 1)
        self.assertEqual(overall.native_value, 2.75)

        # Recovery clears the code, replaces the content, and keeps asking.
        school.overrides.clear()
        school.info["indiviualGrades"] = [
            {"id": 1, "value": "0~1", "date": "2030-10-05", "courseId": 11, "studentId": STUDENT_A}]
        school.info["gradingEvents"] = []
        school.homework = []
        third = (await self.refresh(coordinator, self.T3))["students"][STUDENT_A]
        sources = third["_sources"]
        for name in ("grades", "homework", "schedule", "exams"):
            self.assertEqual(sources[name]["status"], "ok", name)
            self.assertEqual(sources[name]["last_error"], "")
            self.assertNotIn("last_api_status", sources[name])
            self.assertEqual(sources[name]["last_success"], self.T3.isoformat())
        self.assertEqual(third["homework"]["data"], [])              # valid empty answer replaces
        self.assertEqual([g["id"] for g in third["grades"]["grades"]], [1])
        overall, _ = self.sensors(coordinator, STUDENT_A, 1)
        self.assertEqual(overall.native_value, 1.0)
        self.assertEqual(len(session.sent("classbook", "get-homework")), 3)

    async def test_each_grade_step_failure_is_reported_with_its_own_code(self):
        for step, code in ((("main", "get-current-term"), 404),
                           (("grades", "get-grading-periods-for-term"), 500),
                           (("grades", "poqa"), 500),
                           (("grades", "get-grading-information-for-student"), 404)):
            with self.subTest(step=step[1], code=code):
                school = self.school_a()
                coordinator = self.coordinator({1: school}, include_homework=False)
                await self.refresh(coordinator, self.T1)
                school.overrides[step] = code
                student = (await self.refresh(coordinator, self.T2))["students"][STUDENT_A]
                grades = student["_sources"]["grades"]
                self.assertEqual((grades["status"], grades["last_error"], grades["last_api_status"]),
                                 ("stale", "module_error", code))
                self.assertEqual(student["_sources"]["schedule"]["status"], "ok")
                self.assertTrue(student["grades"]["grades"])

    async def test_failures_are_independent_per_school(self):
        school_b = School(student_id=STUDENT_B, term=TERM_B, periods=PERIODS_B, grade_level=8,
                          subjects=SUBJECTS_B, info=info_b())
        school_a = self.school_a()
        coordinator = self.coordinator({1: school_a, 2: school_b})
        await self.refresh(coordinator, self.T1)
        school_a.overrides[("grades", "get-grading-information-for-student")] = 404
        data = await self.refresh(coordinator, self.T2)
        self.assertEqual(data["students"][STUDENT_A]["_sources"]["grades"]["last_api_status"], 404)
        self.assertEqual(data["students"][STUDENT_B]["_sources"]["grades"]["status"], "ok")
        self.assertNotIn("last_api_status", data["students"][STUDENT_B]["_sources"]["grades"])

    async def test_first_refresh_with_failures_leaves_empty_defaults_and_unavailable_sources(self):
        school = self.school_a()
        school.overrides[("grades", "get-grading-information-for-student")] = 404
        school.overrides[("classbook", "get-homework")] = 500
        coordinator = self.coordinator({1: school})
        student = (await self.refresh(coordinator, self.T1))["students"][STUDENT_A]
        self.assertEqual(student["grades"], {"grades": []})
        self.assertEqual(student["homework"], {"homeworks": []})
        self.assertEqual(student["_sources"]["grades"]["status"], "not_loaded")
        self.assertEqual(student["_sources"]["homework"]["status"], "not_loaded")
        self.assertEqual(student["_sources"]["schedule"]["status"], "ok")
        self.assertEqual(len(student["exams"]["data"]), 1)


class HomeworkRequestTests(CoordinatorTestCase):
    """The homework call is the web client's own; its answers are read in every supported shape."""

    ITEMS = [
        {"date": "2031-03-04", "subject": "Deutsch", "homework": "Text lesen"},
        {"date": "2031-03-03", "subject": "Mathematik", "homework": "Aufgabe 1"},
    ]

    async def test_request_matches_the_web_client_and_all_shapes_reach_the_coordinator(self):
        response_utils = loaded().response_utils
        for envelope in ("data", "nested", "top"):
            with self.subTest(envelope=envelope):
                school = self.school_a(homework=copy.deepcopy(self.ITEMS))
                school.homework_envelope = envelope
                coordinator = self.coordinator({1: school}, include_grades=False)
                student = (await self.refresh(coordinator, self.T1))["students"][STUDENT_A]
                self.assertEqual(coordinator.api_instances[1].session.sent("classbook", "get-homework"),
                                 [{"student": {"id": STUDENT_A}}])
                self.assertEqual(response_utils.items_or_empty(student["homework"], "homeworks"), self.ITEMS)
                self.assertEqual(student["_sources"]["homework"]["status"], "ok")
                self.assertEqual(response_utils.homework_subject(self.ITEMS[0]), "Deutsch")
                self.assertEqual(response_utils.homework_text(self.ITEMS[0]), "Text lesen")

    async def test_empty_answers_in_every_shape_are_valid_content(self):
        for envelope in ("data", "nested", "top"):
            with self.subTest(envelope=envelope):
                school = self.school_a(homework=[])
                school.homework_envelope = envelope
                coordinator = self.coordinator({1: school}, include_grades=False)
                student = (await self.refresh(coordinator, self.T1))["students"][STUDENT_A]
                self.assertEqual(student["_sources"]["homework"]["status"], "ok")
                self.assertEqual(student["_sources"]["homework"]["last_error"], "")

    async def test_nested_404_and_500_under_http_200_are_module_errors_without_inferences(self):
        for code in (404, 500):
            with self.subTest(code=code):
                school = self.school_a(homework=copy.deepcopy(self.ITEMS))
                client = make_client(school)
                school.overrides[("classbook", "get-homework")] = code
                with self.assertRaises(self.api.SchulmanagerAPIError) as caught:
                    await client.get_homework(STUDENT_A)
                self.assertEqual((caught.exception.reason, caught.exception.api_status), ("module_error", code))
                self.assertNotEqual(caught.exception.reason, "access_denied")   # no release state inferred
                self.assertFalse(caught.exception.retryable)
                self.assertEqual(len(client.session.batches), 1)                # no retry, no extra probe


if __name__ == "__main__":
    unittest.main()
