"""Grade model details: grading blocks, weightings, grading systems and what averages claim.

Synthetic only. The field names (``blockPresets``, ``typePresets``, ``gradingBlockId``,
``gradeTypeId``) come from static analysis of the public web client; they are not
recorded from an account. Nothing here is an observed API answer.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import test_grades as grades_tests  # noqa: E402
import test_module_status as module_tests  # noqa: E402
from test_grades import STUDENT_A  # noqa: E402

COURSE_MA, COURSE_DE = 11, 12


def block_preset(course_id, block_id, name, weighting, abbreviation=None):
    return {"courseId": course_id, "weighting": weighting, "gradingBlock": {
        "id": block_id, "name": name, "abbreviation": abbreviation, "orderIndex": block_id}}


def type_preset(course_id, block_id, type_id, name):
    return {"courseId": course_id, "gradingBlockId": block_id,
            "gradeType": {"id": type_id, "name": name, "abbreviation": name[:2], "orderIndex": type_id}}


def info_with_blocks():
    info = grades_tests.empty_info()
    info.update({
        "courses": [{"id": COURSE_MA, "subjectId": 21}, {"id": COURSE_DE, "subjectId": 22}],
        "blockPresets": [
            block_preset(COURSE_MA, 1, "Schriftliche Noten", 2),
            block_preset(COURSE_MA, 2, "Mündliche Noten", 1),
            block_preset(COURSE_DE, 1, "Schriftlich", 3),
        ],
        "typePresets": [
            type_preset(COURSE_MA, 1, 5, "Schulaufgabe"),
            type_preset(COURSE_MA, 2, 6, "Abfrage"),
        ],
        "indiviualGrades": [
            {"id": 1, "value": "0~2", "date": "2030-10-05", "weighting": 1, "courseId": COURSE_MA,
             "studentId": STUDENT_A, "gradingBlockId": 2, "gradeTypeId": 6},
            {"id": 2, "value": "0~4", "date": "2030-10-06", "weighting": 3, "courseId": COURSE_MA,
             "studentId": STUDENT_A, "gradingBlockId": 2, "gradeTypeId": 6},
            {"id": 3, "value": "0~3", "date": "2030-10-07", "courseId": COURSE_DE,   # no weighting
             "studentId": STUDENT_A, "gradingBlockId": 1, "gradeTypeId": 9},         # unknown type
        ],
        "gradingEvents": [
            {"id": 51, "courseId": COURSE_MA, "date": "2030-11-10", "weighting": 2, "topic": "Arbeit",
             "gradingBlockId": 1, "gradeTypeId": 5,
             "grades": [{"id": 501, "value": "0~1", "studentId": STUDENT_A, "weighting": None}]},
        ],
    })
    return info


class BlockAndWeightingTests(grades_tests.ApiTestCase):
    def build(self, info, **kwargs):
        utils = grades_tests.grades_utils()
        from datetime import date
        defaults = dict(student_id=STUDENT_A, subjects=grades_tests.SUBJECTS_A, period_type="entireYear",
                        span=(date(2030, 8, 1), date(2031, 7, 31)), final_types=[], tendency=None)
        defaults.update(kwargs)
        return utils.build_grades_payload(info, **defaults)

    def test_blocks_and_types_are_named_and_weights_pass_through_unchanged(self):
        grades = {g["id"]: g for g in self.build(info_with_blocks())["grades"]}
        self.assertEqual(grades[1]["grading_block"],
                         {"id": 2, "name": "Mündliche Noten", "abbreviation": None, "weighting": 1})
        self.assertEqual(grades[1]["grade_type"],
                         {"id": 6, "name": "Abfrage", "abbreviation": "Ab"})
        self.assertEqual((grades[1]["weighting"], grades[2]["weighting"]), (1, 3))
        # The event's grade carries the event's weighting when it has none of its own.
        self.assertEqual(grades[501]["weighting"], 2)
        self.assertEqual(grades[501]["grading_block"]["name"], "Schriftliche Noten")
        self.assertEqual(grades[501]["grading_block"]["weighting"], 2)   # the block's own weight
        # Missing weighting stays missing: nothing is invented.
        self.assertIsNone(grades[3]["weighting"])

    def test_blocks_are_per_course_and_unknown_references_stay_empty(self):
        grades = {g["id"]: g for g in self.build(info_with_blocks())["grades"]}
        # Block id 1 means something else in another course.
        self.assertEqual(grades[3]["grading_block"]["name"], "Schriftlich")
        self.assertEqual(grades[3]["grading_block"]["weighting"], 3)
        self.assertIsNone(grades[3]["grade_type"])        # type 9 is not defined for that course

    def test_answers_without_presets_work_as_before(self):
        info = info_with_blocks()
        del info["blockPresets"], info["typePresets"]
        for grade in self.build(info)["grades"]:
            self.assertIsNone(grade["grading_block"])
            self.assertIsNone(grade["grade_type"])

    def test_malformed_presets_are_skipped_one_by_one(self):
        info = info_with_blocks()
        info["blockPresets"] += [None, "x", {"courseId": COURSE_MA}, {"courseId": [1], "gradingBlock": {"id": 3}},
                                 {"courseId": COURSE_MA, "gradingBlock": {"id": [1]}},
                                 {"courseId": COURSE_MA, "gradingBlock": "x"},
                                 block_preset(COURSE_MA, 7, "Mit Gewicht als Text", "viel")]
        info["typePresets"] += [None, 5, {"gradeType": {"id": 1}}, {"courseId": 1, "gradeType": []}]
        grades = {g["id"]: g for g in self.build(info)["grades"]}
        self.assertEqual(len(grades), 4)
        self.assertEqual(grades[1]["grading_block"]["name"], "Mündliche Noten")
        info["blockPresets"] = "not a list"
        info["typePresets"] = {"a": 1}
        self.assertEqual(len(self.build(info)["grades"]), 4)

    def test_a_block_weighting_that_is_not_a_number_is_not_taken_over(self):
        info = info_with_blocks()
        info["blockPresets"] = [block_preset(COURSE_MA, 2, "Mündlich", "viel"),
                                block_preset(COURSE_MA, 1, "Schriftlich", True)]
        grades = {g["id"]: g for g in self.build(info)["grades"]}
        self.assertIsNone(grades[1]["grading_block"]["weighting"])
        self.assertIsNone(grades[501]["grading_block"]["weighting"])

    def test_final_grades_are_kept_apart_and_never_carry_blocks(self):
        info = info_with_blocks()
        info["finalGrades"] = [{"id": 601, "studentId": STUDENT_A, "subjectId": 21,
                                "gradingPeriodType": "entireYear", "value": "0~2"}]
        payload = self.build(info, final_types=["entireYear"])
        self.assertEqual(len(payload["final_grades"]), 1)
        self.assertEqual(payload["final_grades"][0]["kind"], "final")
        self.assertIsNone(payload["final_grades"][0]["grading_block"])
        self.assertNotIn(601, [g["id"] for g in payload["grades"]])


class AveragesAreLabelledTests(module_tests.CoordinatorGateTests):
    def info(self):
        return info_with_blocks()

    def school(self, **kwargs):
        kwargs.setdefault("info", self.info())
        return super().school(**kwargs)

    async def sensors_for(self, **settings_kwargs):
        school = self.school(module_settings=module_tests.settings_map(homework=True, **settings_kwargs))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        return coordinator, self.sensors(coordinator, STUDENT_A, 1)

    async def test_averages_are_unweighted_whatever_the_weightings_are(self):
        # Mathematik: 2 (weight 1), 4 (weight 3), event 1 (weight 2): unweighted mean 7/3.
        # A weighted mean would be 11/6 = 1.83 (or 13/6 ...); the integration does not apply it.
        _, (overall, per_subject) = await self.sensors_for(grades=True, final=True)
        self.assertEqual(per_subject["Ma"].native_value, 2.33)
        attributes = per_subject["Ma"].extra_state_attributes
        self.assertEqual(attributes["average_type"], "unweighted")
        self.assertIs(attributes["official_average"], False)
        self.assertEqual(attributes["grading_system"], "grade_1_6")
        self.assertEqual(overall.extra_state_attributes["average_type"], "unweighted")

    async def test_released_average_stage_exposes_the_value(self):
        _, (overall, _) = await self.sensors_for(grades=True, final=True)
        self.assertEqual(overall.native_value, 2.5)
        self.assertIs(overall.extra_state_attributes["average_released"], True)
        self.assertEqual(overall.extra_state_attributes["release_stage"], "all")

    async def test_single_grades_alone_keep_the_average_and_say_it_is_not_released(self):
        coordinator, (overall, per_subject) = await self.sensors_for(grades=True, final=False)
        student = coordinator.data["students"][STUDENT_A]
        # The single grades themselves are delivered and kept.
        self.assertEqual(len(student["grades"]["grades"]), 4)
        # The integration's own average stays the state; the attribute says the school
        # does not show averages.
        self.assertEqual(overall.native_value, 2.5)
        self.assertEqual(per_subject["Ma"].native_value, 2.33)
        attributes = overall.extra_state_attributes
        self.assertIs(attributes["average_released"], False)
        self.assertEqual(attributes["release_stage"], "grades")
        self.assertEqual(attributes["subjects"]["Ma"], 2.33)
        self.assertIs(per_subject["Ma"].extra_state_attributes["average_released"], False)
        # The count of grades itself is not an average and stays visible.
        self.assertEqual(per_subject["Ma"].extra_state_attributes["grades_count"], 3)

    async def test_final_grades_only_and_no_release_give_no_average(self):
        for grades, final, stage in ((False, True, "final_grades"), (False, False, "none")):
            with self.subTest(stage=stage):
                _, (overall, per_subject) = await self.sensors_for(grades=grades, final=final)
                if stage == "none":
                    self.assertIsNone(overall.native_value)
                    self.assertEqual(per_subject, {})
                else:
                    # Grades that were delivered keep their computed average.
                    self.assertEqual(overall.native_value, 2.5)
                    self.assertIs(overall.extra_state_attributes["average_released"], False)
                    self.assertEqual(overall.extra_state_attributes["release_stage"], stage)

    async def test_unknown_release_does_not_withhold_the_average(self):
        school = self.school(active=None, module_settings=None)
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        overall, _ = self.sensors(coordinator, STUDENT_A, 1)
        self.assertEqual(overall.native_value, 2.5)
        self.assertIsNone(overall.extra_state_attributes["average_released"])

    async def test_points_and_1_6_grades_are_never_mixed(self):
        info = self.info()
        info["indiviualGrades"] += [
            {"id": 20, "value": "1~13", "date": "2030-10-08", "courseId": COURSE_MA,
             "studentId": STUDENT_A, "gradingBlockId": 2, "gradeTypeId": 6},
            {"id": 21, "value": "1~2", "date": "2030-10-09", "courseId": COURSE_MA,
             "studentId": STUDENT_A, "gradingBlockId": 2, "gradeTypeId": 6},
            {"id": 22, "value": "0~~DE-ST-NB", "date": "2030-10-10", "courseId": COURSE_MA,
             "studentId": STUDENT_A},
        ]
        school = self.school(info=info, module_settings=module_tests.settings_map(grades=True, final=True))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        overall, _ = self.sensors(coordinator, STUDENT_A, 1)
        self.assertEqual(overall.native_value, 2.5)               # unchanged by 13 and 2 points
        attributes = overall.extra_state_attributes
        self.assertEqual(attributes["total_numeric_grades"], 4)
        self.assertEqual(attributes["excluded_grades"], 3)        # two point grades, one annotation
        entries = coordinator.data["students"][STUDENT_A]["grades"]["grades"]
        self.assertEqual(sorted({g["grading_system"] for g in entries}), [0, 1])

    async def test_a_school_with_only_points_gives_no_1_6_average(self):
        info = grades_tests.empty_info()
        info["courses"] = [{"id": COURSE_MA, "subjectId": 21}]
        info["indiviualGrades"] = [
            {"id": 1, "value": "1~12", "date": "2030-10-05", "courseId": COURSE_MA, "studentId": STUDENT_A},
            {"id": 2, "value": "1~9", "date": "2030-10-06", "courseId": COURSE_MA, "studentId": STUDENT_A},
        ]
        school = self.school(info=info, module_settings=module_tests.settings_map(grades=True, final=True))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        overall, _ = self.sensors(coordinator, STUDENT_A, 1)
        self.assertIsNone(overall.native_value)
        self.assertEqual(overall.extra_state_attributes["excluded_grades"], 2)


class OverviewTests(module_tests.CoordinatorGateTests):
    """The dashboard overview groups what the school delivered by subject; nothing more."""

    def school(self, **kwargs):
        info = info_with_blocks()
        info["finalGrades"] = [
            {"id": 601, "studentId": STUDENT_A, "subjectId": 21, "gradingPeriodType": "entireYear",
             "value": "0~2", "isAuthorized": True},
            {"id": 602, "studentId": STUDENT_A, "subjectId": 22, "gradingPeriodType": "firstSemester",
             "value": "1~11"},                                     # points stay points
        ]
        kwargs.setdefault("info", info)
        return super().school(**kwargs)

    async def overview(self, **settings_kwargs):
        school = self.school(module_settings=module_tests.settings_map(homework=True, **settings_kwargs))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        sensor = self.sensor.GradesOverviewSensor(
            coordinator, STUDENT_A, {"firstname": "Test", "lastname": "Kind", "_institution_id": 1})
        return sensor

    async def test_grades_are_grouped_by_subject_with_blocks_and_final_grades(self):
        sensor = await self.overview(grades=True, final=True)
        self.assertEqual(sensor.native_value, 4)
        attributes = sensor.extra_state_attributes
        subjects = {s["abbreviation"]: s for s in attributes["subjects"]}
        self.assertEqual(set(subjects), {"Ma", "De"})
        self.assertEqual([s["subject"] for s in attributes["subjects"]], ["Deutsch", "Mathematik"])
        ma = subjects["Ma"]
        self.assertEqual([(g["date"], g["value"], g["kind"], g["block"], g["weighting"]) for g in ma["grades"]], [
            ("2030-10-05", "2", "individual", "Mündliche Noten", 1),
            ("2030-10-06", "4", "individual", "Mündliche Noten", 3),
            ("2030-11-10", "1", "grading_event", "Schriftliche Noten", 2),
        ])
        self.assertEqual(ma["final_grades"], [{"value": "2", "period": "entireYear", "authorized": True}])
        self.assertEqual(subjects["De"]["final_grades"][0]["value"], "11")     # a points value, not a grade 1-6
        self.assertEqual(ma["average"], 2.33)
        self.assertEqual(subjects["De"]["average"], 3.0)
        self.assertEqual(attributes["average_type"], "unweighted")
        self.assertIs(attributes["official_average"], False)
        self.assertEqual(attributes["availability"], "available")
        self.assertFalse(attributes["truncated"])

    async def test_final_grades_never_enter_the_subject_average(self):
        sensor = await self.overview(grades=True, final=True)
        subjects = {s["abbreviation"]: s for s in sensor.extra_state_attributes["subjects"]}
        self.assertEqual(subjects["Ma"]["grades_count"], 3)      # final grade of "2" is not counted

    async def test_withheld_average_leaves_the_grades_visible(self):
        sensor = await self.overview(grades=True, final=False)
        attributes = sensor.extra_state_attributes
        self.assertIs(attributes["average_released"], False)
        self.assertEqual(sensor.native_value, 4)
        for subject in attributes["subjects"]:
            self.assertIsNotNone(subject["average"])
            self.assertTrue(subject["grades"])

    async def test_grades_none_with_final_grades_list(self):
        sensor_module = self.sensor
        overview = sensor_module.build_grades_overview({"grades": {
            "grades": None,
            "final_grades": [{"subject": {"name": "Mathematik", "abbreviation": "Ma"}, "value": "2"}],
        }})
        self.assertEqual(overview["count"], 0)
        self.assertEqual(overview["subjects"][0]["final_grades"][0]["value"], "2")
        self.assertIsNone(overview["subjects"][0]["average"])

    async def test_empty_and_unavailable_states(self):
        school = self.school(info=grades_tests.empty_info(),
                             module_settings=module_tests.settings_map(grades=True, final=True))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        sensor = self.sensor.GradesOverviewSensor(
            coordinator, STUDENT_A, {"firstname": "Test", "lastname": "Kind", "_institution_id": 1})
        self.assertEqual((sensor.native_value, sensor.extra_state_attributes["subjects"]), (0, []))
        self.assertEqual(sensor.extra_state_attributes["availability"], "empty")

        school = self.school(active=("classbook",),
                             module_settings=module_tests.settings_map(homework=True))
        school.overrides[module_tests.GRADING_INFO] = 403  # unlisted grades: not_active once refused
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        sensor = self.sensor.GradesOverviewSensor(
            coordinator, STUDENT_A, {"firstname": "Test", "lastname": "Kind", "_institution_id": 1})
        self.assertEqual(sensor.extra_state_attributes["availability"], "not_active")
        self.assertEqual(sensor.native_value, 0)

    async def test_the_overview_is_capped_and_says_so(self):
        info = info_with_blocks()
        info["indiviualGrades"] = [
            {"id": 1000 + i, "value": "0~2", "date": "2030-10-05", "courseId": COURSE_MA,
             "studentId": STUDENT_A, "gradingBlockId": 2, "gradeTypeId": 6}
            for i in range(self.sensor.OVERVIEW_MAX_GRADES + 5)
        ]
        info["gradingEvents"] = []
        school = self.school(info=info, module_settings=module_tests.settings_map(grades=True, final=True))
        coordinator = self.coordinator({1: school}, include_homework=False)
        await self.refresh(coordinator, self.T1)
        sensor = self.sensor.GradesOverviewSensor(
            coordinator, STUDENT_A, {"firstname": "Test", "lastname": "Kind", "_institution_id": 1})
        attributes = sensor.extra_state_attributes
        self.assertEqual(sensor.native_value, self.sensor.OVERVIEW_MAX_GRADES + 5)
        self.assertEqual(attributes["shown_count"], self.sensor.OVERVIEW_MAX_GRADES)
        self.assertTrue(attributes["truncated"])
        self.assertEqual(attributes["subjects"][0]["grades_count"], self.sensor.OVERVIEW_MAX_GRADES + 5)

    def test_the_large_list_is_not_recorded(self):
        self.assertIn("subjects", self.sensor.GradesOverviewSensor._unrecorded_attributes)


if __name__ == "__main__":
    unittest.main()
