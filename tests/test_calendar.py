"""Offline calendar regressions using synthetic lessons and a minimal HA surface.

Import the actual calendar module, constants and free-hour helpers. Only HA's
entity/event types and the coordinator import are replaced; these are unit
tests, not a running Home Assistant integration test.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

# Imported outside the private sys.modules snapshots below, so the integration and the
# tests share one copy of the library (one set of exception classes).
import aioschulmanager  # noqa: F401
import aioschulmanager.parsing  # noqa: F401


PACKAGE_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "schulmanager_online"
# Home Assistant's configured time zone in these tests (the calendar follows it).
TIMEZONE = ZoneInfo("Europe/Berlin")


def stub_dt_util(modules):
    """homeassistant.util.dt with the two functions the integration uses."""
    modules["homeassistant.util"].dt = modules["homeassistant.util.dt"]
    modules["homeassistant.util.dt"].now = lambda: datetime.now(TIMEZONE)
    modules["homeassistant.util.dt"].get_default_time_zone = lambda: TIMEZONE


def load_calendar():
    """Keep the HA stubs private so existing sensor tests remain independent."""
    package_name = "_schulmanager_calendar_tests"
    package = types.ModuleType(package_name)
    package.__path__ = [str(PACKAGE_PATH)]
    modules = {package_name: package}
    for name in (
        "homeassistant", "homeassistant.components", "homeassistant.components.calendar",
        "homeassistant.config_entries", "homeassistant.const", "homeassistant.core",
        "homeassistant.exceptions", "homeassistant.helpers", "homeassistant.helpers.device_registry",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.update_coordinator", f"{package_name}.coordinator",
        "homeassistant.util", "homeassistant.util.dt",
    ):
        modules[name] = types.ModuleType(name)
    stub_dt_util(modules)

    @dataclass
    class CalendarEvent:
        start: datetime
        end: datetime
        summary: str
        description: str

    class CalendarEntity:
        pass

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    modules["homeassistant.components.calendar"].CalendarEntity = CalendarEntity
    modules["homeassistant.components.calendar"].CalendarEvent = CalendarEvent
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.const"].Platform = types.SimpleNamespace(
        SENSOR="sensor", CALENDAR="calendar", BUTTON="button", TODO="todo"
    )
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.exceptions"].ServiceValidationError = type("ServiceValidationError", (Exception,), {})
    modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
    modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity
    modules[f"{package_name}.coordinator"].SchulmanagerDataUpdateCoordinator = object
    spec = importlib.util.spec_from_file_location(f"{package_name}.calendar", PACKAGE_PATH / "calendar.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


def load_calendar_with_coordinator():
    """Load the real coordinator and the real calendar as siblings of one private package.

    Only Home Assistant's own types are stubbed; the coordinator is the integration's
    actual module, so its output is what the calendar has to cope with.
    """
    package_name = "_schulmanager_contract_tests"
    package = types.ModuleType(package_name)
    package.__path__ = [str(PACKAGE_PATH)]
    modules = {package_name: package}
    for name in (
        "homeassistant", "homeassistant.components", "homeassistant.components.calendar",
        "homeassistant.config_entries", "homeassistant.const", "homeassistant.core",
        "homeassistant.exceptions", "homeassistant.helpers", "homeassistant.helpers.device_registry",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.update_coordinator", "homeassistant.util", "homeassistant.util.dt",
    ):
        modules[name] = types.ModuleType(name)

    @dataclass
    class CalendarEvent:
        start: datetime
        end: datetime
        summary: str
        description: str

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    class DataUpdateCoordinator:
        def __init__(self, hass, logger, name, update_interval, config_entry=None):
            self.config_entry = config_entry
            self.data = None

    modules["homeassistant.components.calendar"].CalendarEntity = type("CalendarEntity", (), {})
    modules["homeassistant.components.calendar"].CalendarEvent = CalendarEvent
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.const"].Platform = types.SimpleNamespace(
        SENSOR="sensor", CALENDAR="calendar", BUTTON="button", TODO="todo"
    )
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.exceptions"].ConfigEntryAuthFailed = type("ConfigEntryAuthFailed", (Exception,), {})
    modules["homeassistant.exceptions"].ServiceValidationError = type("ServiceValidationError", (Exception,), {})
    modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
    modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity
    modules["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = DataUpdateCoordinator
    modules["homeassistant.helpers.update_coordinator"].UpdateFailed = type("UpdateFailed", (Exception,), {})
    stub_dt_util(modules)
    loaded = {}
    with patch.dict(sys.modules, modules):
        for name in ("coordinator", "calendar"):
            spec = importlib.util.spec_from_file_location(f"{package_name}.{name}", PACKAGE_PATH / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[f"{package_name}.{name}"] = module
            spec.loader.exec_module(module)
            loaded[name] = module
    return loaded["coordinator"], loaded["calendar"]


class CalendarRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_calendar()

    def setUp(self):
        self.coordinator = Mock()
        self.coordinator.config_entry.options = {}
        # coordinator.data["class_hours"] is the grid of the school processed last, which
        # may be another school's: the calendar must not read it.
        self.coordinator.data = {
            "class_hours": [{"number": 2, "from": "10:00:00", "until": "10:45:00"}]
        }
        self.calendar = self.module.SchulmanagerOnlineCalendar(
            self.coordinator, student_id=1, student_name="Test Student", calendar_type="schedule"
        )
        self.start = datetime(2026, 10, 22, tzinfo=TIMEZONE)
        self.end = datetime(2026, 10, 23, tzinfo=TIMEZONE)
        self.logger = patch.object(self.module, "_LOGGER").start()
        self.addCleanup(patch.stopall)

    def tearDown(self):
        self.logger.warning.assert_not_called()
        self.logger.error.assert_not_called()

    def lesson(self, **overrides):
        result = {
            "date": "2026-10-22", "subject": "Mathematics", "room": "R101",
            "class_hour_number": 2,
            "start_time": "09:10:00", "end_time": "09:55:00",       # as resolved by the coordinator
            "type": "regularLesson", "teachers": [{"name": "Test Teacher"}],
        }
        result.update(overrides)
        return result

    def events(self, lessons):
        self.coordinator.get_student_data.return_value = {"schedule": lessons}
        return asyncio.run(self.calendar.async_get_events(None, self.start, self.end))

    def test_subject_fallbacks_create_events_with_and_without_room(self):
        for fields, expected in (
            ({"subject": None}, "Lesson"),
            ({"subject": None, "subject_name": "Robotics"}, "Robotics"),
            ({"subject": None, "subject_name": None}, "Lesson"),
            ({"subject": "", "subject_name": "Robotics"}, "Robotics"),
            ({"subject": "", "subject_name": ""}, "Lesson"),
            ({"subject": "Mathematics", "subject_name": "Other"}, "Mathematics"),
        ):
            for room in ("R101", ""):
                with self.subTest(fields=fields, room=room):
                    events = self.events([self.lesson(**fields, room=room)])
                    self.assertEqual(len(events), 1)
                    event = events[0]
                    self.assertEqual(event.summary, expected + (f" ({room})" if room else ""))
                    self.assertIn(f"Subject: {expected}", event.description)
                    self.assertIn("Class Hour: 2", event.description)

    def test_missing_subject_key_uses_name_or_default(self):
        for name, expected in (("Robotics", "Robotics"), (None, "Lesson")):
            with self.subTest(name=name):
                lesson = self.lesson(subject_name=name)
                del lesson["subject"]
                event = self.calendar._create_lesson_event(lesson)
                self.assertIsNotNone(event)
                self.assertEqual(event.summary, f"{expected} (R101)")

    def test_unnumbered_lessons_keep_actual_times_and_omit_class_hour(self):
        for hour in (None, "", "missing"):
            with self.subTest(hour=hour):
                lesson = self.lesson(
                    subject=None, subject_name="Robotics AG", class_hour_number=hour,
                    start_time="14:17:00", end_time="15:42:00",
                )
                if hour == "missing":
                    del lesson["class_hour_number"]
                with patch.object(self.module, "resolve_period_times") as times:
                    events = self.events([lesson])
                    times.assert_not_called()
                self.assertEqual(len(events), 1)
                event = events[0]
                self.assertEqual(event.summary, "Robotics AG (R101)")
                self.assertEqual(event.start, self.start.replace(hour=14, minute=17))
                self.assertEqual(event.end, self.start.replace(hour=15, minute=42))
                self.assertNotIn("Class Hour:", event.description)

    def test_numbered_lessons_use_the_times_the_coordinator_resolved(self):
        for hour in (2, "2"):
            with self.subTest(hour=hour):
                event = self.calendar._create_lesson_event(self.lesson(class_hour_number=hour))
                self.assertIsNotNone(event)
                # Not the shared grid in coordinator.data (10:00-10:45), which can belong to another school.
                self.assertEqual(event.start, self.start.replace(hour=9, minute=10))
                self.assertEqual(event.end, self.start.replace(hour=9, minute=55))
                self.assertIn("Class Hour: 2", event.description)
                self.assertIn("Teacher: Test Teacher", event.description)

    def test_explicit_lesson_times_are_kept_for_numbered_lessons(self):
        event = self.calendar._create_lesson_event(self.lesson(start_time="14:00:00", end_time="15:00:00"))
        self.assertEqual(event.start, self.start.replace(hour=14))
        self.assertEqual(event.end, self.start.replace(hour=15))
        self.assertIn("Class Hour: 2", event.description)

    def test_numbered_lesson_without_times_falls_back_to_the_built_in_table_not_the_shared_grid(self):
        for missing in (("start_time", "end_time"), ("end_time",), ("start_time",)):
            with self.subTest(missing=missing):
                lesson = self.lesson()
                for key in missing:
                    del lesson[key]
                event = self.calendar._create_lesson_event(lesson)
                built_in = (self.start.replace(hour=8, minute=48), self.start.replace(hour=9, minute=33))
                given = (self.start.replace(hour=9, minute=10), self.start.replace(hour=9, minute=55))
                self.assertEqual(event.start, built_in[0] if "start_time" in missing else given[0])
                self.assertEqual(event.end, built_in[1] if "end_time" in missing else given[1])

    def test_unnumbered_named_lesson_does_not_drop_event(self):
        event = self.calendar._create_lesson_event(self.lesson(
            subject="Robotics AG", class_hour_number=None,
            start_time="14:17:00", end_time="15:42:00",
        ))
        self.assertIsNotNone(event)
        self.assertEqual(event.start, self.start.replace(hour=14, minute=17))
        self.assertEqual(event.end, self.start.replace(hour=15, minute=42))
        self.assertNotIn("Class Hour:", event.description)

    def test_substitutions_and_cancellations_preserve_highlighting(self):
        for fields, highlighted, plain in (
            ({"type": "substitution"}, "🔄 Lesson (R101)", "Lesson (R101)"),
            ({"is_substitution": True}, "🔄 Lesson (R101)", "Lesson (R101)"),
            ({"type": "cancelledLesson"}, "❌ Lesson (Cancelled) (R101)", "X Lesson (Cancelled) (R101)"),
        ):
            for highlight, expected in ((True, highlighted), (False, plain)):
                with self.subTest(fields=fields, highlight=highlight):
                    self.coordinator.config_entry.options = {self.module.OPT_SCHEDULE_HIGHLIGHT: highlight}
                    events = self.events([self.lesson(subject=None, **fields)])
                    self.assertEqual(len(events), 1)
                    self.assertEqual(events[0].summary, expected)

    def test_replacement_wins_over_cancellation_regardless_of_order(self):
        cancelled = self.lesson(type="cancelledLesson")
        replacement = self.lesson(subject=None, subject_name="Robotics", type="substitution")
        for lessons in ([cancelled, replacement], [replacement, cancelled]):
            with self.subTest(cancelled_first=lessons[0] is cancelled):
                events = self.events(lessons)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].summary, "🔄 Robotics (R101)")

    def test_cancelled_only_group_is_deduplicated_and_can_be_hidden(self):
        lessons = [self.lesson(type="cancelledLesson")] * 2
        self.assertEqual(len(self.events(lessons)), 1)
        self.coordinator.config_entry.options = {
            self.module.OPT_SCHEDULE_HIGHLIGHT: False,
            self.module.OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT: True,
        }
        self.assertEqual(self.events(lessons), [])

    def test_unnumbered_lessons_at_different_times_are_both_returned(self):
        lessons = [self.lesson(
            subject=None, class_hour_number=None,
            start_time=start, end_time=end,
        ) for start, end in (("14:17:00", "15:00:00"), ("15:10:00", "15:42:00"))]
        events = self.events(list(reversed(lessons)))
        self.assertEqual(len(events), 2)
        self.assertEqual([event.start.hour for event in events], [14, 15])

    def test_free_hours_and_out_of_range_lessons_are_excluded(self):
        for fields in ({"type": "freeHour"}, {"is_free_hour": True}, {"date": "2026-10-24"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.events([self.lesson(**fields)]), [])


class CoordinatorToCalendarContractTest(unittest.IsolatedAsyncioTestCase):
    """Raw API lessons -> real coordinator refresh -> real calendar events (synthetic data only)."""

    NOW = datetime(2026, 10, 21, 8, 0)  # naive wall-clock time, as the coordinator's _now_local returns it
    DAY = "2026-10-22"
    GRID = [  # this school's own class hours, deliberately unlike the built-in table
        {"number": 1, "from": "07:30:00", "until": "08:15:00"},
        {"number": 2, "from": "09:10:00", "until": "09:55:00"},
        {"number": 3, "from": "10:15:00", "until": "11:00:00"},
    ]

    @classmethod
    def setUpClass(cls):
        cls.coordinator_module, cls.calendar_module = load_calendar_with_coordinator()

    @staticmethod
    def raw(lesson_type, subject, hour=2, room="R101", teacher="Test Teacher", original=None,
            date=None, lesson_id=None, **extra):
        lesson = {
            "date": date or CoordinatorToCalendarContractTest.DAY, "type": lesson_type,
            "actualLesson": {
                "subject": {"name": subject}, "room": {"name": room},
                "teachers": [{"firstname": "Test", "lastname": teacher, "abbreviation": "TT"}],
            },
        }
        if hour is not None:
            lesson["classHour"] = {"number": hour}
        if lesson_id is not None:
            lesson["actualLesson"]["lessonId"] = lesson_id
        if original:
            lesson["originalLessons"] = [{"subject": {"name": original}}]
        lesson.update(extra)
        return lesson

    async def calendar_events(self, raw_lessons, class_hours=None, options=None, through="2026-10-22"):
        api = Mock(
            auth_rejected=False,
            get_schedule=AsyncMock(return_value={"lessons": raw_lessons}),
            get_class_hours=AsyncMock(return_value=self.GRID if class_hours is None else class_hours),
        )
        coordinator = self.coordinator_module.SchulmanagerDataUpdateCoordinator(
            hass=Mock(), api_instances={1: api},
            options={"include_homework": False, "include_exams": False, "include_letters": False},
        )
        coordinator.students = [{"id": 5, "_institution_id": 1}]
        with patch.object(self.coordinator_module, "_now_local", return_value=self.NOW):
            coordinator.data = await coordinator._async_update_data()
        coordinator.config_entry = Mock(options=options or {})
        calendar = self.calendar_module.SchulmanagerOnlineCalendar(
            coordinator, student_id=5, student_name="Test Student", calendar_type="schedule"
        )
        day = datetime(2026, 10, 22, tzinfo=TIMEZONE)
        last = datetime.fromisoformat(through).replace(hour=23, tzinfo=TIMEZONE)
        with patch.object(self.calendar_module, "_LOGGER") as logger:
            events = await calendar.async_get_events(None, day, last)
            logger.warning.assert_not_called()
            logger.error.assert_not_called()
        return coordinator.data["students"][5]["schedule"], events

    async def test_coordinator_contract_exposes_class_hour_number_but_not_raw_class_hour(self):
        schedule, _ = await self.calendar_events([self.raw("regularLesson", "Mathematics")])
        lesson = next(item for item in schedule if item["subject"] == "Mathematics")
        self.assertEqual(lesson["class_hour_number"], 2)
        self.assertNotIn("classHour", lesson)

    async def test_cancellation_and_replacement_show_the_replacement_once_in_both_orders(self):
        cancelled = self.raw("cancelledLesson", "Mathematics")
        replacement = self.raw("substitution", "Robotics", original="Mathematics")
        for lessons in ([cancelled, replacement], [replacement, cancelled]):
            with self.subTest(cancelled_first=lessons[0] is cancelled):
                _, events = await self.calendar_events(lessons)
                self.assertEqual([event.summary for event in events], ["🔄 Robotics (R101)"])

    async def test_replacement_without_original_subject_still_replaces_the_only_cancellation(self):
        for lessons in ([self.raw("cancelledLesson", "Mathematics"), self.raw("substitution", "Robotics")],
                        [self.raw("substitution", "Robotics"), self.raw("cancelledLesson", "Mathematics")]):
            _, events = await self.calendar_events(lessons)
            self.assertEqual([event.summary for event in events], ["🔄 Robotics (R101)"])

    async def test_lone_cancellation_follows_the_display_options(self):
        lessons = [self.raw("cancelledLesson", "Mathematics")]
        _, events = await self.calendar_events(lessons)
        self.assertEqual([event.summary for event in events], ["❌ Mathematics (Cancelled) (R101)"])
        _, events = await self.calendar_events(lessons, options={self.calendar_module.OPT_SCHEDULE_HIGHLIGHT: False})
        self.assertEqual([event.summary for event in events], ["X Mathematics (Cancelled) (R101)"])
        _, events = await self.calendar_events(lessons, options={
            self.calendar_module.OPT_SCHEDULE_HIGHLIGHT: False,
            self.calendar_module.OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT: True,
        })
        self.assertEqual(events, [])

    async def test_parallel_courses_in_the_same_hour_stay_separate(self):
        lessons = [self.raw("regularLesson", "Religion", room="R1"), self.raw("regularLesson", "Ethics", room="R2")]
        _, events = await self.calendar_events(lessons)
        self.assertEqual(sorted(event.summary for event in events), ["Ethics (R2)", "Religion (R1)"])

    async def test_cancelled_course_next_to_a_parallel_course_keeps_both(self):
        lessons = [self.raw("cancelledLesson", "Religion", room="R1"), self.raw("regularLesson", "Ethics", room="R2")]
        _, events = await self.calendar_events(lessons)
        self.assertEqual(sorted(event.summary for event in events),
                         ["Ethics (R2)", "❌ Religion (Cancelled) (R1)"])

    async def test_replacement_removes_only_its_own_cancellation_next_to_a_parallel_course(self):
        lessons = [
            self.raw("cancelledLesson", "Religion", room="R1"),
            self.raw("regularLesson", "Ethics", room="R2"),
            self.raw("substitution", "Robotics", room="R1", original="Religion"),
        ]
        for ordered in (lessons, list(reversed(lessons))):
            _, events = await self.calendar_events(ordered)
            self.assertEqual(sorted(event.summary for event in events), ["Ethics (R2)", "🔄 Robotics (R1)"])

    async def test_two_cancelled_courses_and_one_replacement_hide_the_matching_cancellation_only(self):
        lessons = [
            self.raw("cancelledLesson", "Religion", room="R1"),
            self.raw("cancelledLesson", "Ethics", room="R2"),
            self.raw("substitution", "Robotics", room="R1", original="Religion"),
        ]
        _, events = await self.calendar_events(lessons)
        self.assertEqual(sorted(event.summary for event in events),
                         ["❌ Ethics (Cancelled) (R2)", "🔄 Robotics (R1)"])

    async def test_unnumbered_lessons_are_never_grouped(self):
        lessons = [
            self.raw("regularLesson", "Robotics AG", hour=None, classHour={"from": "14:17:00", "until": "15:00:00"}),
            self.raw("regularLesson", "Chess AG", hour=None, classHour={"from": "14:17:00", "until": "15:00:00"}),
            self.raw("cancelledLesson", "Choir AG", hour=None, classHour={"from": "15:10:00", "until": "15:42:00"}),
            self.raw("substitution", "Band AG", hour=None, classHour={"from": "15:10:00", "until": "15:42:00"}),
        ]
        _, events = await self.calendar_events(lessons)
        self.assertEqual(len(events), 4)
        self.assertTrue(all("Class Hour" not in event.description for event in events))

    async def test_other_hours_and_days_are_not_affected_by_a_replacement(self):
        lessons = [
            self.raw("cancelledLesson", "Mathematics", hour=2),
            self.raw("substitution", "Robotics", hour=3, original="Mathematics"),
            self.raw("cancelledLesson", "Art", hour=1),
        ]
        _, events = await self.calendar_events(lessons)
        self.assertEqual(sorted(event.summary for event in events),
                         ["❌ Art (Cancelled) (R101)", "❌ Mathematics (Cancelled) (R101)", "🔄 Robotics (R101)"])

    async def test_school_grid_times_and_explicit_api_times_survive_deduplication(self):
        lessons = [
            self.raw("cancelledLesson", "Mathematics", hour=2),
            self.raw("substitution", "Robotics", hour=2, original="Mathematics"),   # no times of its own
            self.raw("regularLesson", "Physics", hour=3, classHour={"number": 3, "from": "10:20:00", "until": "11:05:00"}),
        ]
        _, events = await self.calendar_events(lessons)
        by_summary = {event.summary: event for event in events}
        robotics, physics = by_summary["🔄 Robotics (R101)"], by_summary["Physics (R101)"]
        day = datetime(2026, 10, 22, tzinfo=TIMEZONE)
        # The school's own grid fills the missing times (not the built-in table: hour 2 is 08:48-09:33 there).
        self.assertEqual((robotics.start, robotics.end), (day.replace(hour=9, minute=10), day.replace(hour=9, minute=55)))
        # Explicit API times win over the grid (10:15-11:00).
        self.assertEqual((physics.start, physics.end), (day.replace(hour=10, minute=20), day.replace(hour=11, minute=5)))

    async def test_identical_lessons_on_different_days_stay_visible(self):
        lessons = [self.raw("regularLesson", "Mathematics", date=d) for d in ("2026-10-22", "2026-10-23")]
        lessons += [self.raw("cancelledLesson", "Art", date=d) for d in ("2026-10-22", "2026-10-23")]
        _, events = await self.calendar_events(lessons, through="2026-10-23")
        self.assertEqual(sorted((e.start.day, e.summary) for e in events), [
            (22, "Mathematics (R101)"), (22, "❌ Art (Cancelled) (R101)"),
            (23, "Mathematics (R101)"), (23, "❌ Art (Cancelled) (R101)"),
        ])

    async def test_identical_lessons_in_different_hours_stay_visible(self):
        lessons = [self.raw("regularLesson", "Mathematics", hour=h) for h in (1, 2, 3)]
        _, events = await self.calendar_events(lessons)
        self.assertEqual([e.start.hour for e in events], [7, 9, 10])

    async def test_independent_courses_with_different_lesson_ids_stay_visible(self):
        for kind in ("regularLesson", "cancelledLesson"):
            with self.subTest(kind=kind):
                lessons = [self.raw(kind, "Mathematics", lesson_id=i) for i in (101, 102)]
                _, events = await self.calendar_events(lessons)
                self.assertEqual(len(events), 2)

    async def test_repeats_of_one_entry_with_the_same_lesson_id_collapse(self):
        lessons = [self.raw("regularLesson", "Mathematics", lesson_id=101)] * 2
        _, events = await self.calendar_events(lessons)
        self.assertEqual(len(events), 1)

    async def test_explicit_other_original_subject_keeps_the_unrelated_cancellation(self):
        for lessons in (
            [self.raw("cancelledLesson", "Art"), self.raw("substitution", "Robotics", original="Mathematics")],
            [self.raw("substitution", "Robotics", original="Mathematics"), self.raw("cancelledLesson", "Art")],
        ):
            _, events = await self.calendar_events(lessons)
            self.assertEqual(sorted(e.summary for e in events),
                             ["❌ Art (Cancelled) (R101)", "🔄 Robotics (R101)"])

    async def test_missing_original_subject_pairs_only_with_a_missing_one(self):
        lessons = [
            self.raw("cancelledLesson", "Art", room="R1"),
            self.raw("substitution", "Robotics", room="R2", original="Mathematics"),   # states another original
            self.raw("substitution", "Chess", room="R3"),                              # states none
        ]
        _, events = await self.calendar_events(lessons)
        self.assertEqual(sorted(e.summary for e in events), ["🔄 Chess (R3)", "🔄 Robotics (R2)"])

    async def test_duplicate_cancellations_with_a_matching_replacement_give_one_event(self):
        for original in ("Mathematics", None):
            for duplicates in (2, 3):
                with self.subTest(original=original, duplicates=duplicates):
                    lessons = [self.raw("cancelledLesson", "Mathematics")] * duplicates
                    lessons.append(self.raw("substitution", "Robotics", original=original))
                    for ordered in (lessons, list(reversed(lessons))):
                        _, events = await self.calendar_events(ordered)
                        self.assertEqual([e.summary for e in events], ["🔄 Robotics (R101)"])

    async def test_duplicate_replacements_are_removed_before_pairing(self):
        lessons = [self.raw("cancelledLesson", "Mathematics")] + [self.raw("substitution", "Robotics")] * 2
        _, events = await self.calendar_events(lessons)
        self.assertEqual([e.summary for e in events], ["🔄 Robotics (R101)"])

    async def test_free_hours_from_the_coordinator_do_not_create_events(self):
        schedule, events = await self.calendar_events([
            self.raw("regularLesson", "Mathematics", hour=1),
            self.raw("regularLesson", "Physics", hour=3),
        ])
        self.assertTrue(any(item.get("type") == "freeHour" or item.get("is_free_hour") for item in schedule))
        self.assertEqual([event.summary for event in events], ["Mathematics (R101)", "Physics (R101)"])


if __name__ == "__main__":
    unittest.main()
