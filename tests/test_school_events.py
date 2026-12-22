"""Offline tests for the school calendar parser and the excluded-subjects filter.

Synthetic answers in the documented shape of `calendar/get-events-for-user`; the
shape itself is not verified against the live server.
"""
from datetime import date, datetime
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


events_module = load("school_events")
filter_module = load("schedule_filter")
BERLIN = ZoneInfo("Europe/Berlin")
WINDOW = (date(2026, 9, 1), date(2027, 3, 1))


def parse(non_recurring=(), recurring=(), categories=None):
    raw = {"nonRecurringEvents": list(non_recurring), "recurringEvents": list(recurring)}
    return events_module.parse_events(
        raw, events_module.parse_categories(categories), *WINDOW, BERLIN)


def series(pattern, start="2026-09-07T05:00:00.000Z", end="2026-09-07T06:00:00.000Z", all_day=False):
    return {"id": 9, "summary": "Serie", "start": start, "end": end, "allDay": all_day,
            "recurrencePattern": {"start": start, **pattern}}


class ParseTests(unittest.TestCase):
    def test_all_day_end_is_inclusive_in_the_api(self):
        [event] = parse([{"id": 1, "summary": "Tag der Deutschen Einheit", "allDay": True, "categoryId": -1,
                          "start": "2026-10-03T00:00:00.000Z", "end": "2026-10-03T00:00:00.000Z"}])
        self.assertEqual((event.start, event.end), (date(2026, 10, 3), date(2026, 10, 4)))
        self.assertTrue(event.is_holiday)
        self.assertTrue(event.covers(date(2026, 10, 3), BERLIN))
        self.assertFalse(event.covers(date(2026, 10, 4), BERLIN))
        self.assertEqual(event.category, "Ferien/Feiertage")

    def test_timed_event_is_local_time(self):
        [event] = parse([{"id": 2, "summary": "Elternabend", "start": "2026-09-23T16:00:00.000Z",
                          "end": "2026-09-23T18:00:00.000Z", "categoryId": 3}], categories=[{"id": 3, "name": "Schule"}])
        self.assertEqual(event.start, datetime(2026, 9, 23, 18, 0, tzinfo=BERLIN))
        self.assertEqual(event.category, "Schule")
        self.assertFalse(event.is_holiday)

    def test_unknown_shapes(self):
        for raw in (None, [], {"events": []}, "x"):
            self.assertIsNone(events_module.parse_events(raw, {}, *WINDOW, BERLIN))
        self.assertEqual(parse([None, {"summary": "ohne Start"}, {"start": "kaputt"}]), [])
        self.assertEqual(events_module.parse_categories({"bad": 1}), {-1: "Ferien/Feiertage"})

    def test_events_outside_the_window_are_dropped(self):
        self.assertEqual(parse([{"id": 3, "start": "2027-06-01T08:00:00Z", "end": "2027-06-01T09:00:00Z"}]), [])


class RecurrenceTests(unittest.TestCase):
    def starts(self, events):
        return [event.start.date().isoformat() if isinstance(event.start, datetime) else event.start.isoformat()
                for event in events]

    def test_weekly_every_second_week_until_end(self):
        events = parse(recurring=[series({"frequency": "Weekly", "interval": 2, "end": "2026-10-05T00:00:00Z"})])
        self.assertEqual(self.starts(events), ["2026-09-07", "2026-09-21", "2026-10-05"])
        # 07:00 local in summer stays 07:00 local
        self.assertEqual(events[0].start.hour, 7)

    def test_wall_clock_time_is_kept_across_dst(self):
        events = parse(recurring=[series({"frequency": "Weekly", "interval": 1, "end": "2026-11-02T00:00:00Z"})])
        self.assertEqual({event.start.astimezone(BERLIN).hour for event in events}, {7})

    def test_monthly_nth_weekday_sunday_is_zero(self):
        # second Tuesday (JavaScript weekday 2) of every month
        events = parse(recurring=[series({"frequency": "Monthly", "interval": 1, "weekday": 2, "weekdayInMonth": 2,
                                          "end": "2026-12-31T00:00:00Z"},
                                         start="2026-09-08T05:00:00Z", end="2026-09-08T06:00:00Z")])
        self.assertEqual(self.starts(events), ["2026-09-08", "2026-10-13", "2026-11-10", "2026-12-08"])

    def test_monthly_by_day_skips_short_months(self):
        events = parse(recurring=[series({"frequency": "Monthly", "interval": 1, "monthday": 31,
                                          "end": "2027-01-31T00:00:00Z"},
                                         start="2026-10-31T00:00:00Z", end="2026-10-31T00:00:00Z", all_day=True)])
        self.assertEqual(self.starts(events), ["2026-10-31", "2026-12-31", "2027-01-31"])

    def test_open_series_stops_at_the_window(self):
        events = parse(recurring=[series({"frequency": "Daily", "interval": 7})])
        self.assertTrue(events and events[-1].start.date() <= WINDOW[1])

    def test_unknown_frequency_is_skipped(self):
        self.assertEqual(parse(recurring=[series({"frequency": "Hourly"})]), [])


class ReviewFixTests(unittest.TestCase):
    """All-day boundaries in both possible shapes, and long-running series."""

    def test_all_day_at_utc_midnight_uses_the_utc_date(self):
        [event] = parse([{"id": 1, "summary": "Feiertag", "allDay": True,
                          "start": "2026-10-03T00:00:00.000Z", "end": "2026-10-03T00:00:00.000Z"}])
        self.assertEqual((event.start, event.end), (date(2026, 10, 3), date(2026, 10, 4)))

    def test_all_day_at_local_midnight_uses_the_local_date(self):
        # Local midnight in Berlin sent as UTC: 22:00Z in summer, 23:00Z in winter.
        [summer] = parse([{"id": 1, "summary": "Feiertag", "allDay": True,
                           "start": "2026-10-02T22:00:00.000Z", "end": "2026-10-02T22:00:00.000Z"}])
        self.assertEqual((summer.start, summer.end), (date(2026, 10, 3), date(2026, 10, 4)))
        [winter] = parse([{"id": 2, "summary": "Ferien", "allDay": True, "categoryId": -1,
                           "start": "2026-12-20T23:00:00.000Z", "end": "2027-01-04T23:00:00.000Z"}])
        self.assertEqual((winter.start, winter.end), (date(2026, 12, 21), date(2027, 1, 6)))

    def test_recurring_all_day_at_local_midnight(self):
        events = parse(recurring=[series({"frequency": "Weekly", "interval": 1, "end": "2026-09-21T22:00:00Z"},
                                         start="2026-09-06T22:00:00Z", end="2026-09-06T22:00:00Z", all_day=True)])
        self.assertEqual([e.start.isoformat() for e in events], ["2026-09-07", "2026-09-14", "2026-09-21"])

    def test_old_daily_series_still_reaches_the_window(self):
        # Started 2020: more than MAX_OCCURRENCES days before the window.
        events = parse(recurring=[series({"frequency": "Daily", "interval": 1},
                                         start="2020-01-01T07:00:00Z", end="2020-01-01T08:00:00Z")])
        self.assertEqual(events[0].start.date(), WINDOW[0])
        self.assertEqual(events[-1].start.date(), WINDOW[1])
        self.assertEqual(len(events), (WINDOW[1] - WINDOW[0]).days + 1)

    def test_old_weekly_series_still_reaches_the_window(self):
        # More than MAX_OCCURRENCES weeks before the window.
        events = parse(recurring=[series({"frequency": "Weekly", "interval": 1},
                                         start="1990-01-01T07:00:00Z", end="1990-01-01T08:00:00Z")])
        self.assertEqual(len(events), 26)
        self.assertTrue(all(WINDOW[0] <= e.start.date() <= WINDOW[1] for e in events))
        self.assertTrue(all((e.start.date() - date(1990, 1, 1)).days % 7 == 0 for e in events))

    def test_multi_day_occurrence_starting_before_the_window_is_kept(self):
        # A three-day block every week; the one starting 30 Aug reaches 1 Sep.
        events = parse(recurring=[series({"frequency": "Weekly", "interval": 1},
                                         start="1999-08-29T00:00:00Z", end="1999-08-31T00:00:00Z", all_day=True)])
        self.assertEqual(events[0].start, date(2026, 8, 30))

    def test_the_cap_counts_only_occurrences_in_the_window(self):
        cap = events_module.MAX_OCCURRENCES
        days = list(events_module.occurrences(
            {"frequency": "Daily", "interval": 1}, date(2000, 1, 1), date(2030, 1, 1), date(2027, 1, 1)))
        self.assertEqual(days[0], date(2027, 1, 1))
        self.assertEqual(len(days), min(cap, (date(2030, 1, 1) - date(2027, 1, 1)).days + 1))


class ExcludedSubjectsTests(unittest.TestCase):
    def test_abbreviation_or_name_case_insensitive(self):
        lessons = [
            {"subject_abbreviation": "Ku", "subject_name": "Kunst"},
            {"subject_abbreviation": "M", "subject_name": "Mathe"},
            {"subject_abbreviation": "", "subject_name": "", "original_subject_abbreviation": "MU"},
            {"type": "freeHour"},
        ]
        kept = filter_module.filter_excluded(lessons, {"excluded_subjects": " ku, mu ,mathe"})
        self.assertEqual(kept, [{"type": "freeHour"}])
        self.assertEqual(filter_module.filter_excluded(lessons, {}), lessons)
        self.assertEqual(filter_module.filter_excluded(lessons, {"excluded_subjects": 5}), lessons)


if __name__ == "__main__":
    unittest.main()
