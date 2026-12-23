"""Homework semantics: what the ``date`` means and what the sensors, list and calendar claim.

Synthetic only. The web client lists homework by day and has no due date, completion
state or per-student state for it (static web-client analysis, see
documentation/Homework_API_Documentation.md). These tests pin down that nothing in
the integration turns that date into a due date or an overdue state.
"""
from __future__ import annotations

import asyncio
import enum
import functools
import importlib.util
import inspect
import sys
import types
import unittest
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional
from unittest.mock import Mock, patch

from aioschulmanager import parsing

sys.path.insert(0, str(Path(__file__).parent))
import test_calendar as calendar_tests  # noqa: E402

TODAY = date(2031, 3, 5)           # a Wednesday, synthetic


class SensorViews:
    """The library's homework views as sensor.py calls them: with Home Assistant's local date."""

    def __init__(self, today):
        self.today = today

    def __getattr__(self, name):
        value = getattr(parsing, name, None)
        if value is None:
            value = getattr(parsing.homework, name)
        if callable(value) and "today" in inspect.signature(value).parameters:
            return functools.partial(value, today=self.today)
        return value


def hw(day, subject="Mathematik", text="Aufgabe 1", **extra):
    item = {"subject": subject, "homework": text}
    if day is not None:
        item["date"] = day
    item.update(extra)
    return item


def student(items, shape="data"):
    if shape == "data":
        return {"homework": {"status": 200, "data": items}}
    if shape == "nested":
        return {"homework": {"status": 200, "data": {"homeworks": items}}}
    return {"homework": {"status": 200, "homeworks": items}}


ITEMS = [
    hw("2031-03-05", "Deutsch", "Text lesen"),
    hw("2031-03-05", "Chemie", "Arbeitsblatt"),
    hw("2031-03-06", "Biologie", "Buch S. 43"),
    hw("2031-03-10", "Englisch", "Vokabeln"),
    hw("2031-03-13", "Kunst", "Skizze"),               # beyond 7 days
    hw("2031-02-20", "Musik", "Lied üben"),            # long past
    hw("2031-03-04", "Physik", "Versuch"),
    hw(None, "Ethik", "Ohne Datum"),
    hw("kein-datum", "Religion", "Kaputtes Datum"),
]


class SensorTests(unittest.TestCase):
    def setUp(self):
        self.hs = SensorViews(TODAY)
        self.data = student(ITEMS)

    def subjects(self, attributes):
        return [item["subject"] for item in attributes["homework"]]

    def test_today_and_tomorrow_count_items_dated_that_day(self):
        hs = self.hs
        self.assertEqual(hs.get_homework_due_today_count(self.data), "2")
        self.assertEqual(self.subjects(hs.get_homework_due_today_attributes(self.data)), ["Chemie", "Deutsch"])
        self.assertEqual(hs.get_homework_due_tomorrow_count(self.data), "1")
        self.assertEqual(self.subjects(hs.get_homework_due_tomorrow_attributes(self.data)), ["Biologie"])

    def test_upcoming_is_the_next_seven_days_after_today_sorted(self):
        attributes = self.hs.get_homework_upcoming_attributes(self.data)
        self.assertEqual(self.hs.get_homework_upcoming_count(self.data), "2")
        self.assertEqual(self.subjects(attributes), ["Biologie", "Englisch"])
        self.assertEqual([i["days_until_date"] for i in attributes["homework"]], [1, 5])

    def test_overdue_is_unknown_and_never_counts_past_items(self):
        # Past items without a completion state are not "overdue": there is no due date.
        self.assertIsNone(self.hs.get_homework_overdue_count(self.data))
        attributes = self.hs.get_homework_overdue_attributes(self.data)
        self.assertEqual(attributes["homework"], [])
        self.assertIsNone(attributes["count"])
        self.assertEqual(attributes["reason"], "no_due_date_in_schulmanager_data")
        self.assertIsNone(self.hs.get_homework_overdue_count(student([])))

    def test_attributes_never_claim_a_due_date(self):
        for func in (self.hs.get_homework_due_today_attributes, self.hs.get_homework_due_tomorrow_attributes,
                     self.hs.get_homework_upcoming_attributes, self.hs.get_homework_overdue_attributes,
                     self.hs.get_homework_recent_attributes):
            attributes = func(self.data)
            self.assertEqual(attributes["date_meaning"], "lesson_date")
            self.assertIs(attributes["due_date_available"], False)
            for item in attributes["homework"]:
                self.assertNotIn("completed", item)
                self.assertNotIn("days_overdue", item)

    def test_items_without_a_valid_date_belong_to_no_day_but_are_counted(self):
        attributes = self.hs.get_homework_due_today_attributes(self.data)
        self.assertEqual(attributes["undated_count"], 2)
        for func in (self.hs.get_homework_due_today_count, self.hs.get_homework_due_tomorrow_count,
                     self.hs.get_homework_upcoming_count, self.hs.get_homework_recent_count):
            func(self.data)      # no TypeError on a missing or malformed date

    def test_missing_id_completion_and_due_fields_are_not_needed(self):
        data = student([{"date": "2031-03-05", "subject": "Deutsch", "homework": "Text"}])
        self.assertEqual(self.hs.get_homework_due_today_count(data), "1")
        # Fields nobody confirmed are ignored even when present.
        data = student([hw("2031-03-05", completed=True, dueDate="2031-03-01", id="x")])
        self.assertEqual(self.hs.get_homework_due_today_count(data), "1")
        self.assertEqual(self.hs.get_homework_due_today_attributes(data)["homework"][0],
                         {"subject": "Mathematik", "homework": "Aufgabe 1", "date": "2031-03-05"})

    def test_every_answer_shape_gives_the_same_result(self):
        counts = {self.hs.get_homework_due_today_count(student(ITEMS, shape))
                  for shape in ("data", "nested", "top")}
        self.assertEqual(counts, {"2"})

    def test_empty_missing_and_malformed_homework(self):
        for data in ({}, {"homework": None}, {"homework": {}}, {"homework": {"data": []}},
                     {"homework": {"data": "x"}}, {"homework": {"data": [None, 5, "x"]}}):
            self.assertEqual(self.hs.get_homework_due_today_count(data), "0", repr(data))
            self.assertEqual(self.hs.get_homework_upcoming_attributes(data)["count"], 0)

    def test_subject_objects_are_read_like_plain_subjects(self):
        data = student([{"date": "2031-03-05", "subject": {"name": "Deutsch"}, "homework": "T"}])
        self.assertEqual(self.hs.get_homework_due_today_attributes(data)["homework"][0]["subject"], "Deutsch")

    def test_grouped_by_date_newest_first_like_the_web_client(self):
        groups = self.hs.group_homework_by_date(self.data)
        self.assertEqual([g["date"] for g in groups],
                         ["2031-03-13", "2031-03-10", "2031-03-06", "2031-03-05",
                          "2031-03-04", "2031-02-20", None])
        today = next(g for g in groups if g["date"] == "2031-03-05")
        self.assertEqual([i["subject"] for i in today["items"]], ["Deutsch", "Chemie"])
        self.assertEqual(len(groups[-1]["items"]), 2)
        self.assertEqual(self.hs.group_homework_by_date({}), [])


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.hs = SensorViews(TODAY)

    def test_overview_groups_by_date_and_drops_old_items_from_the_attribute_only(self):
        data = student(ITEMS + [hw("2030-12-01", "Latein", "Sehr alt")])
        attributes = self.hs.get_homework_overview_attributes(data)
        dates = [g["date"] for g in attributes["by_date"]]
        self.assertEqual(dates, ["2031-03-13", "2031-03-10", "2031-03-06", "2031-03-05",
                                 "2031-03-04", "2031-02-20", None])
        self.assertNotIn("2030-12-01", dates)                 # older than 28 days
        self.assertEqual(attributes["count"], 10)
        self.assertEqual(self.hs.get_homework_overview_count(data), "10")
        self.assertEqual(attributes["shown_count"], 9)
        self.assertTrue(attributes["truncated"])
        self.assertIs(attributes["due_date_available"], False)

    def test_overview_is_capped(self):
        items = [hw("2031-03-05", f"Fach {i}", "x") for i in range(self.hs.OVERVIEW_MAX_ITEMS + 10)]
        attributes = self.hs.get_homework_overview_attributes(student(items))
        self.assertEqual(attributes["shown_count"], self.hs.OVERVIEW_MAX_ITEMS)
        self.assertTrue(attributes["truncated"])

    def test_empty_overview(self):
        attributes = self.hs.get_homework_overview_attributes({})
        self.assertEqual((attributes["by_date"], attributes["count"], attributes["truncated"]), ([], 0, False))


class CalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = calendar_tests.load_calendar()

    def event(self, item):
        coordinator = Mock()
        coordinator.config_entry.options = {}
        calendar = self.module.SchulmanagerOnlineCalendar(
            coordinator, student_id=1, student_name="Test Student", calendar_type="homework")
        with patch.object(self.module, "_LOGGER"):
            return calendar._create_homework_event(item)

    def test_event_never_says_due(self):
        event = self.event(hw("2031-03-05", "Deutsch", "Text lesen"))
        self.assertEqual(event.summary, "📝 Deutsch - Text lesen")
        self.assertIn("Date: 2031-03-05", event.description)
        self.assertIn("no due date", event.description)
        self.assertNotIn("Due Date", event.description)
        self.assertEqual(event.start.date(), date(2031, 3, 5))

    def test_event_without_text_is_not_titled_due(self):
        event = self.event({"date": "2031-03-05", "subject": "Deutsch"})
        self.assertEqual(event.summary, "📝 Deutsch - Homework")

    def test_items_without_a_usable_date_make_no_event(self):
        self.assertIsNone(self.event(hw(None)))
        self.assertIsNone(self.event(hw("kein-datum")))


def load_todo():
    package_name = "_schulmanager_todo_tests"
    package = types.ModuleType(package_name)
    package.__path__ = [str(calendar_tests.PACKAGE_PATH)]
    modules = {package_name: package}
    for name in (
        "homeassistant", "homeassistant.components", "homeassistant.components.todo",
        "homeassistant.components.todo.const", "homeassistant.config_entries", "homeassistant.const",
        "homeassistant.core", "homeassistant.exceptions", "homeassistant.helpers",
        "homeassistant.helpers.device_registry",
        "homeassistant.helpers.entity_platform", "homeassistant.helpers.storage",
        "homeassistant.helpers.update_coordinator",
        f"{package_name}.coordinator",
    ):
        modules[name] = types.ModuleType(name)

    class TodoItemStatus(enum.Enum):
        NEEDS_ACTION = "needs_action"
        COMPLETED = "completed"

    @dataclass
    class TodoItem:
        summary: Optional[str] = None
        uid: Optional[str] = None
        status: Optional[TodoItemStatus] = None
        due: object = None
        description: Optional[str] = None
        completed: object = None

    class CoordinatorEntity:
        available = True

        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

        def _handle_coordinator_update(self):
            pass

    modules["homeassistant.components.todo"].TodoItem = TodoItem
    modules["homeassistant.components.todo"].TodoItemStatus = TodoItemStatus
    modules["homeassistant.components.todo"].TodoListEntity = type("TodoListEntity", (), {})
    modules["homeassistant.components.todo"].TodoListEntityFeature = types.SimpleNamespace(
        UPDATE_TODO_ITEM=4, DELETE_TODO_ITEM=2)
    modules["homeassistant.helpers.storage"].Store = Mock
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.const"].Platform = types.SimpleNamespace(
        SENSOR="sensor", CALENDAR="calendar", BUTTON="button", TODO="todo")
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.core"].callback = lambda func: func
    modules["homeassistant.exceptions"].ServiceValidationError = type("ServiceValidationError", (Exception,), {})
    modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
    modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity
    modules[f"{package_name}.coordinator"].SchulmanagerDataUpdateCoordinator = object
    spec = importlib.util.spec_from_file_location(
        f"{package_name}.todo", calendar_tests.PACKAGE_PATH / "todo.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module, TodoItemStatus


class TodoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module, cls.status = load_todo()

    def entity(self, student_data):
        coordinator = Mock()
        coordinator.get_student_data.return_value = student_data
        return self.module.HomeworkTodoList(
            coordinator, {"id": 7, "firstname": "Test", "lastname": "Kind"}, Mock(), {}
        )

    def test_list_reads_every_answer_shape_and_sorts_newest_first(self):
        for shape in ("data", "nested", "top"):
            entity = self.entity(student(ITEMS, shape))
            entity._handle_coordinator_update()
            titles = [item.summary for item in entity._attr_todo_items]
            self.assertEqual(len(titles), len(ITEMS), shape)
            self.assertEqual(titles[0], "[2031-03-13] Kunst: Skizze", shape)
            self.assertTrue(titles[-1].startswith(("Ethik", "Religion")), shape)

    def test_items_carry_no_due_date_and_start_open(self):
        entity = self.entity(student(ITEMS))
        entity._handle_coordinator_update()
        for item in entity._attr_todo_items:
            self.assertIsNone(item.due)
            self.assertEqual(item.status, self.status.NEEDS_ACTION)

    def test_local_status_survives_a_refresh_and_is_not_schulmanager_data(self):
        entity = self.entity(student(ITEMS))
        entity._handle_coordinator_update()
        first = entity._attr_todo_items[0]
        entity.async_write_ha_state = Mock()
        asyncio.run(entity.async_update_todo_item(
            self.module.TodoItem(uid=first.uid, status=self.status.COMPLETED)))
        entity._handle_coordinator_update()
        self.assertEqual(entity._attr_todo_items[0].status, self.status.COMPLETED)

    def test_subject_objects_and_missing_fields_do_not_break_the_list(self):
        entity = self.entity(student([
            {"date": "2031-03-05", "subject": {"name": "Deutsch"}, "homework": "Text"},
            {"date": "2031-03-05"},
            {"subject": "Kunst"},
        ]))
        entity._handle_coordinator_update()
        self.assertEqual(len(entity._attr_todo_items), 2)

    def test_missing_student_data_gives_an_empty_list(self):
        entity = self.entity(None)
        entity._handle_coordinator_update()
        self.assertEqual(entity._attr_todo_items, [])


if __name__ == "__main__":
    unittest.main()
