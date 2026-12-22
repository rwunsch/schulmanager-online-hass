"""Rules of the School status and Last fetch sensors (synthetic, offline)."""
from datetime import date, timedelta
import importlib.util
from pathlib import Path
import unittest

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "schulmanager_online"
spec = importlib.util.spec_from_file_location("status_rules", COMPONENT / "status_rules.py")
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)

TODAY = date(2030, 1, 7)


def day(offset):
    return TODAY + timedelta(days=offset)


def status(changes=0, homework=(), exams=()):
    return rules.school_status(TODAY, changes_today=changes, homework_dates=homework, exam_dates=exams)


class SchoolStatusTests(unittest.TestCase):
    def test_green_without_reasons(self):
        self.assertEqual(status(homework=[day(0), day(-3)], exams=[day(-1), day(4)]), ("green", []))

    def test_unknown_inputs_add_no_reason(self):
        self.assertEqual(
            rules.school_status(TODAY, changes_today=None, homework_dates=None, exam_dates=None), ("green", [])
        )

    def test_yellow(self):
        self.assertEqual(status(homework=[day(1)]), ("yellow", ["homework_tomorrow"]))
        self.assertEqual(status(exams=[day(2)]), ("yellow", ["exam_soon"]))
        self.assertEqual(status(exams=[day(3)]), ("yellow", ["exam_soon"]))

    def test_red(self):
        self.assertEqual(status(exams=[day(0)]), ("red", ["exam_today"]))
        self.assertEqual(status(exams=[day(1)]), ("red", ["exam_tomorrow"]))
        self.assertEqual(status(changes=2), ("red", ["changes_today"]))

    def test_every_reason_is_listed_in_a_fixed_order(self):
        self.assertEqual(
            status(changes=1, homework=[day(1)], exams=[day(3), day(1), day(0)]),
            ("red", ["exam_today", "exam_tomorrow", "changes_today", "homework_tomorrow", "exam_soon"]),
        )

    def test_parse_day(self):
        self.assertEqual(rules.parse_day("2030-01-07"), TODAY)
        self.assertEqual(rules.parse_day("2030-01-07T08:00:00"), TODAY)
        self.assertEqual(rules.parse_day(TODAY), TODAY)
        for value in (None, "", "07.01.2030", "2030-13-01", 20300107, {"date": "2030-01-07"}):
            self.assertIsNone(rules.parse_day(value))


class FetchStatusTests(unittest.TestCase):
    def test_coordinator_sources(self):
        state = rules.coordinator_source_state
        self.assertEqual(state({"status": "ok"}), "ok")
        self.assertEqual(state({"status": "unavailable", "availability": "not_released"}), "not_active")
        self.assertEqual(state({"status": "stale", "last_error": "timeout"}), "error")
        self.assertEqual(state({"status": "not_loaded", "last_error": "access_denied"}), "refused")
        self.assertEqual(state({"status": "stale", "last_error": "module_error", "last_api_status": 403}), "refused")
        self.assertEqual(state({"status": "stale", "last_error": "module_error", "last_api_status": 500}), "error")
        for value in (None, {}, {"status": "odd"}, "ok"):
            self.assertEqual(state(value), "skipped")

    def test_meetings_and_availability(self):
        self.assertEqual(
            [rules.meetings_part_state(s) for s in ("ok", "refused", "error", "not_active", "not_asked", None)],
            ["ok", "refused", "error", "not_active", "skipped", "skipped"],
        )
        self.assertEqual(
            [rules.availability_state(s) for s in
             ("available", "empty", "not_active", "not_released", "access_denied", "api_error", "unknown")],
            ["ok", "ok", "not_active", "not_active", "refused", "error", "skipped"],
        )

    def test_combine_shows_the_worst_state_and_the_oldest_success(self):
        combined = rules.combine([
            ("ok", "2030-01-07T08:00:00+01:00"), ("error", "2030-01-07T06:00:00+01:00"), ("not_active", None),
        ])
        self.assertEqual(combined, {"status": "error", "last_success": "2030-01-07T06:00:00+01:00"})
        self.assertEqual(rules.combine([("not_active", None), ("ok", None)])["status"], "ok")
        self.assertEqual(rules.combine([("refused", None), ("ok", None)])["status"], "refused")
        self.assertEqual(rules.combine([]), {"status": "skipped", "last_success": None})

    def test_failing(self):
        sources = {"a": {"status": "ok"}, "b": {"status": "error"}, "c": {"status": "refused"},
                   "d": {"status": "not_active"}, "e": {"status": "skipped"}}
        self.assertEqual(rules.failing(sources), ["b", "c"])


if __name__ == "__main__":
    unittest.main()
