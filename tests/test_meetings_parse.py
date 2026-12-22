"""Offline tests for the meetings / parent talks / conferences / learning parsers.

Synthetic answers. Only the requests and the list type of the answers are verified
live (with empty lists); the item fields are partly guessed, see
documentation/Meetings.md.
"""
from datetime import UTC, date, datetime, timedelta
import importlib.util
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components/schulmanager_online"


def load(name):
    spec = importlib.util.spec_from_file_location(f"_sm_{name}", COMPONENT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up
    spec.loader.exec_module(module)
    return module


mp = load("meetings_parse")
BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


class ItemTimesTests(unittest.TestCase):
    def test_start_and_end_timestamps(self):
        start, end, all_day = mp.item_times(
            {"start": "2027-01-12T15:00:00.000Z", "end": "2027-01-12T15:10:00.000Z"}, BERLIN
        )
        self.assertFalse(all_day)
        self.assertEqual(start, datetime(2027, 1, 12, 15, tzinfo=UTC))
        self.assertEqual(end - start, timedelta(minutes=10))

    def test_date_with_local_time_fields(self):
        start, end, all_day = mp.item_times({"date": "2027-01-12", "startTime": "16:30", "endTime": "16:45"}, BERLIN)
        self.assertEqual((start, end, all_day), (
            datetime(2027, 1, 12, 16, 30, tzinfo=BERLIN), datetime(2027, 1, 12, 16, 45, tzinfo=BERLIN), False,
        ))

    def test_time_in_nested_slot(self):
        start, _, _ = mp.item_times({"date": "2027-01-12", "slot": {"from": "17:00:00"}}, BERLIN)
        self.assertEqual(start, datetime(2027, 1, 12, 17, tzinfo=BERLIN))

    def test_date_only_is_all_day(self):
        self.assertEqual(
            mp.item_times({"date": "2027-01-12T00:00:00.000Z"}, BERLIN),
            (date(2027, 1, 12), date(2027, 1, 13), True),
        )

    def test_missing_or_impossible_end_uses_length(self):
        start, end, _ = mp.item_times({"start": "2027-01-12T15:00:00Z", "end": "2027-01-12T14:00:00Z"}, BERLIN, 20)
        self.assertEqual(end - start, timedelta(minutes=20))

    def test_unusable_dates_are_none(self):
        for item in ({}, {"date": "soon"}, {"start": 12}, {"startTime": "16:30"}, {"date": None}):
            with self.subTest(item=item):
                self.assertIsNone(mp.item_times(item, BERLIN))


class MeetingTests(unittest.TestCase):
    def test_booked_meeting_with_teacher_cancelled_left_out(self):
        items = mp.parse_meetings([
            {"id": 1, "date": "2027-01-12", "startTime": "16:30", "studentId": 101,
             "teacher": {"id": 9, "firstname": "Eva", "lastname": "Lehrer"}},
            {"id": 2, "date": "2027-01-13", "cancelled": True, "studentId": 101},
            {"id": 3, "note": "no date"},
            "odd",
        ], BERLIN)
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0].teacher, items[0].summary, items[0].student_id), ("Eva Lehrer", "Eva Lehrer", 101))
        self.assertTrue(items[0].for_student("101"))
        self.assertFalse(items[0].for_student(202))

    def test_odd_shape_is_unknown(self):
        for data in (None, {}, "x", 3):
            self.assertIsNone(mp.parse_meetings(data, BERLIN))
            self.assertIsNone(mp.parse_conferences(data, BERLIN))
            self.assertIsNone(mp.parse_rounds(data, BERLIN, NOW))

    def test_conference_without_student_is_general(self):
        items = mp.parse_conferences([{"id": 7, "name": "Klassenkonferenz", "start": "2027-02-01T14:00:00Z"}], BERLIN)
        self.assertEqual(items[0].summary, "Klassenkonferenz")
        self.assertIsNone(items[0].student_id)
        self.assertTrue(items[0].for_student(202))
        self.assertEqual(items[0].end - items[0].start, timedelta(minutes=60))


class RoundTests(unittest.TestCase):
    def rounds(self):
        return [
            {"id": 1, "label": "Elternsprechtag Januar", "appointmentLength": 10,
             "inscriptionStart": "2026-12-01T00:00:00Z", "inscriptionEnd": "2027-01-05T00:00:00Z",
             "start": "2027-01-12T14:00:00Z", "end": "2027-01-12T19:00:00Z",
             "appointments": [
                 {"id": 11, "start": "2027-01-12T15:00:00Z", "studentId": 101, "teacherId": 5, "cancelled": False},
                 {"id": 12, "start": "2027-01-12T15:10:00Z", "studentId": 101, "cancelled": True},
                 {"id": 13, "start": "2027-01-12T15:20:00Z", "end": "2027-01-12T15:30:00Z", "studentId": 202},
             ]},
            {"id": 2, "label": "Not yet visible", "inscriptionStart": "2027-03-01T00:00:00Z",
             "inscriptionEnd": "2027-03-10T00:00:00Z",
             "appointments": [{"id": 21, "start": "2027-03-20T15:00:00Z", "studentId": 101}]},
        ]

    def test_appointments_and_open_booking(self):
        items, booking = mp.parse_rounds(self.rounds(), BERLIN, NOW)
        self.assertEqual([i.uid for i in items], ["schulmanager_parent_talk_11", "schulmanager_parent_talk_13"])
        self.assertEqual(items[0].summary, "Elternsprechtag Januar")
        self.assertEqual(items[0].end - items[0].start, timedelta(minutes=10))
        self.assertEqual(booking, {"label": "Elternsprechtag Januar", "until": "2027-01-05T00:00:00+00:00"})

    def test_booking_closed_after_inscription_end(self):
        _, booking = mp.parse_rounds(self.rounds(), BERLIN, datetime(2027, 1, 6, tzinfo=UTC))
        self.assertIsNone(booking)

    def test_round_without_appointments(self):
        items, booking = mp.parse_rounds([{"label": "R", "appointments": None}], BERLIN, NOW)
        self.assertEqual((items, booking), ([], None))


class LearningTests(unittest.TestCase):
    COURSES = [{"id": 5, "name": "Biologie"}, {"id": 6, "name": "Chemie"}, "odd"]

    def test_map_of_course_to_units(self):
        courses = mp.parse_courses(self.COURSES)
        self.assertEqual(
            mp.parse_new_units({"5": [{"id": 1}, {"id": 2}], "6": []}, courses),
            [{"course": "Biologie", "count": 2}],
        )

    def test_list_of_course_entries_and_flat_units(self):
        courses = mp.parse_courses(self.COURSES)
        self.assertEqual(
            mp.parse_new_units([{"id": 6, "count": 3}, {"course": {"id": 5}, "units": [{}]}], courses),
            [{"course": "Biologie", "count": 1}, {"course": "Chemie", "count": 3}],
        )
        self.assertEqual(
            mp.parse_new_units([{"id": 1, "courseId": 5}, {"id": 2, "courseId": 5}], courses),
            [{"course": "Biologie", "count": 2}],
        )

    def test_unknown_course_and_odd_shapes(self):
        self.assertEqual(mp.parse_new_units({"9": 1}, None), [{"course": "Course 9", "count": 1}])
        for data in (None, "x", [1], [{"title": "no course"}], {"5": "many"}):
            with self.subTest(data=data):
                self.assertIsNone(mp.parse_new_units(data, {}))
        self.assertIsNone(mp.parse_courses({"id": 1}))


class ResultTests(unittest.TestCase):
    def test_inner_envelope_of_model_query(self):
        self.assertEqual(mp.result_payload([{"status": 200, "data": {"status": 200, "data": [1]}}], 0), (200, [1]))
        self.assertEqual(mp.result_payload([{"status": 403}], 0), (403, None))
        self.assertEqual(mp.result_payload([], 0), (None, None))
        self.assertEqual(mp.result_payload([{"status": "200", "data": []}], 0), (None, []))


if __name__ == "__main__":
    unittest.main()
