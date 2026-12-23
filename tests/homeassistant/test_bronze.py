"""Quality-scale Bronze rules: entity identity, actions without an entry (synthetic data).

The unique IDs, entity IDs and device links below were recorded on the code before the
``entity.py`` / ``runtime_data`` / ``async_setup`` refactoring. A changed unique ID would
orphan a user's entity (history, name, area), so any difference here is a regression.
"""
from unittest.mock import patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from test_features import world  # noqa: F401  (fixture)
from test_http import DOMAIN, add, server  # noqa: F401  (fixture)
from test_sensitive import Classbook, absence_days, sick_notes, statistics, term, unexcused

ACTIONS = ("clear_cache", "refresh", "clear_debug", "get_schedule")
EVERYTHING = {
    "include_grades": True, "include_sick_notes": True, "include_classbook": True,
    "include_absences": True, "include_learning": True,
}
GRADE_SUBJECTS = {"Ma": {"name": "Mathematik", "abbrev": "Ma"}, "Bio Kurs": {"name": "Biologie", "abbrev": "Bio Kurs"}}


def snapshot(hass, entry):
    """(domain, unique_id, entity_id, device identifiers, has_entity_name, translation_key, original_name).

    The random entry ID is replaced by ``ENTRY`` so the recording is stable.
    """
    devices = dr.async_get(hass)
    rows: list = []
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        device = devices.async_get(entity.device_id) if entity.device_id else None
        rows.append((
            entity.domain, entity.unique_id, entity.entity_id,
            sorted("|".join(identifier) for identifier in device.identifiers) if device else None,
            entity.has_entity_name, entity.translation_key, entity.original_name,
        ))
    return [
        [value.replace(entry.entry_id, "ENTRY") if isinstance(value, str)
         else [part.replace(entry.entry_id, "ENTRY") for part in value] if isinstance(value, list) else value
         for value in row]
        for row in sorted(rows)
    ]


async def setup_everything(hass, world):  # noqa: F811
    """Two schools, a teacher, every opt-in source and grade subjects: every entity class."""
    world.modules = [{"name": name} for name in (
        "classbook", "sick", "grades", "meetings", "parenttalks", "conferences", "learning",
    )]
    world.teachers[901] = [{"id": 55, "firstname": "Tina", "lastname": "Lehrer", "abbreviation": "TL"}]
    world.handlers.update({
        "get-unexcused-sick-notes": unexcused, "get-current-term": term,
        "get-entry-statistics": lambda uid, req: None, "get-statistics": statistics,
        "get-student-absence-statistic": absence_days,
    })
    classbook = Classbook()
    world.answers[("sick", "get-sick-notes")] = sick_notes(901, {"moduleName": "sick"})
    world.handlers["get-classbook-entries"] = classbook
    with patch(f"custom_components.{DOMAIN}.sensor._collect_grade_subjects", return_value=GRADE_SUBJECTS):
        entry = await add(hass)
        hass.config_entries.async_update_entry(entry, options={**entry.options, **EVERYTHING})
        await hass.async_block_till_done()
    return entry


async def test_unique_ids_are_unchanged_for_every_entity(hass, world):  # noqa: F811
    entry = await setup_everything(hass, world)
    assert snapshot(hass, entry) == EXPECTED


async def test_actions_exist_after_async_setup_without_an_entry(hass, enable_custom_integrations):
    assert await async_setup_component(hass, DOMAIN, {})
    for action in ACTIONS:
        assert hass.services.has_service(DOMAIN, action), action


@pytest.mark.parametrize("action", ACTIONS)
async def test_action_without_a_loaded_entry_raises(hass, enable_custom_integrations, action):
    assert await async_setup_component(hass, DOMAIN, {})
    if action == "clear_debug":
        # Removes files of the integration's own debug folder; needs no entry.
        await hass.services.async_call(DOMAIN, action, {}, blocking=True)
        return
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, action, {}, blocking=True, return_response=action == "get_schedule",
        )
    assert raised.value.translation_key == "no_loaded_entry"


async def test_actions_stay_and_raise_after_the_last_entry_is_unloaded(hass, server):  # noqa: F811
    entry = await add(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    for action in ACTIONS:
        assert hass.services.has_service(DOMAIN, action), action
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "refresh", {}, blocking=True)
    # The entry ID of an unloaded entry is named, as before.
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "get_schedule", {"config_entry_id": entry.entry_id}, blocking=True, return_response=True,
        )
    assert raised.value.translation_key == "config_entry_not_loaded"


async def test_runtime_data_is_typed_and_left_out_of_hass_data(hass, server):  # noqa: F811
    entry = await add(hass)
    runtime = entry.runtime_data
    assert runtime.coordinator.config_entry is entry
    assert set(runtime.api_instances) == {1, 2}
    assert DOMAIN not in hass.data


# Recorded on 62b706c (before the refactoring), 91 entities.
EXPECTED = [
    ["binary_sensor", "schulmanager_holiday_101", "binary_sensor.anna_test_holiday", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "holiday", "Holiday"],
    ["binary_sensor", "schulmanager_holiday_202", "binary_sensor.ben_test_holiday", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "holiday", "Holiday"],
    ["binary_sensor", "schulmanager_schedule_changed_101", "binary_sensor.anna_test_schedule_changed", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "schedule_changed", "Schedule Changed"],
    ["binary_sensor", "schulmanager_schedule_changed_202", "binary_sensor.ben_test_schedule_changed", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "schedule_changed", "Schedule Changed"],
    ["binary_sensor", "schulmanager_school_today_101", "binary_sensor.anna_test_school_today", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "school_today", "School Today"],
    ["binary_sensor", "schulmanager_school_today_202", "binary_sensor.ben_test_school_today", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "school_today", "School Today"],
    ["binary_sensor", "schulmanager_sick_today_101", "binary_sensor.anna_test_sick_today", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "sick_today", "Sick Today"],
    ["binary_sensor", "schulmanager_sick_today_202", "binary_sensor.ben_test_sick_today", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "sick_today", "Sick Today"],
    ["button", "schulmanager_refresh_ENTRY", "button.schulmanager_online_refresh", ["schulmanager_online|service_ENTRY"], True, "refresh", "Refresh"],
    ["calendar", "schulmanager_classbook_101", "calendar.anna_test_class_book", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "classbook", "Class Book"],
    ["calendar", "schulmanager_classbook_202", "calendar.ben_test_class_book", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "classbook", "Class Book"],
    ["calendar", "schulmanager_exams_101", "calendar.anna_test_exams", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "exams", "Exams"],
    ["calendar", "schulmanager_exams_202", "calendar.ben_test_exams", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "exams", "Exams"],
    ["calendar", "schulmanager_homework_101", "calendar.anna_test_homework", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework", "Homework"],
    ["calendar", "schulmanager_homework_202", "calendar.ben_test_homework", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework", "Homework"],
    ["calendar", "schulmanager_parent_teacher_meetings_101", "calendar.anna_test_parent_teacher_meetings", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "parent_teacher_meetings", "Parent-Teacher Meetings"],
    ["calendar", "schulmanager_parent_teacher_meetings_202", "calendar.ben_test_parent_teacher_meetings", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "parent_teacher_meetings", "Parent-Teacher Meetings"],
    ["calendar", "schulmanager_schedule_101", "calendar.anna_test_lessons", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "schedule", "Lessons"],
    ["calendar", "schulmanager_schedule_202", "calendar.ben_test_lessons", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "schedule", "Lessons"],
    ["calendar", "schulmanager_schedule_teacher_1_55", "calendar.tina_lehrer_lessons", ["schulmanager_online|teacher_1_55"], True, "schedule", "Lessons"],
    ["calendar", "schulmanager_school_calendar_101", "calendar.anna_test_school_calendar", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "school_calendar", "School Calendar"],
    ["calendar", "schulmanager_school_calendar_202", "calendar.ben_test_school_calendar", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "school_calendar", "School Calendar"],
    ["calendar", "schulmanager_sick_notes_101", "calendar.anna_test_sick_notes", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "sick_notes", "Sick Notes"],
    ["calendar", "schulmanager_sick_notes_202", "calendar.ben_test_sick_notes", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "sick_notes", "Sick Notes"],
    ["sensor", "schulmanager_absences_101", "sensor.anna_test_absences", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "absences", "Absences"],
    ["sensor", "schulmanager_absences_202", "sensor.ben_test_absences", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "absences", "Absences"],
    ["sensor", "schulmanager_changes_detected_101", "sensor.anna_test_changes_detected", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "changes_detected", "Changes Detected"],
    ["sensor", "schulmanager_changes_detected_202", "sensor.ben_test_changes_detected", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "changes_detected", "Changes Detected"],
    ["sensor", "schulmanager_classbook_entries_101", "sensor.anna_test_class_book_entries", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "classbook_entries", "Class Book Entries"],
    ["sensor", "schulmanager_classbook_entries_202", "sensor.ben_test_class_book_entries", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "classbook_entries", "Class Book Entries"],
    ["sensor", "schulmanager_exams_next_week_101", "sensor.anna_test_exams_next_week", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "exams_next_week", "Exams Next Week"],
    ["sensor", "schulmanager_exams_next_week_202", "sensor.ben_test_exams_next_week", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "exams_next_week", "Exams Next Week"],
    ["sensor", "schulmanager_exams_this_week_101", "sensor.anna_test_exams_this_week", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "exams_this_week", "Exams This Week"],
    ["sensor", "schulmanager_exams_this_week_202", "sensor.ben_test_exams_this_week", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "exams_this_week", "Exams This Week"],
    ["sensor", "schulmanager_exams_today_101", "sensor.anna_test_exams_today", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "exams_today", "Exams Today"],
    ["sensor", "schulmanager_exams_today_202", "sensor.ben_test_exams_today", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "exams_today", "Exams Today"],
    ["sensor", "schulmanager_exams_upcoming_101", "sensor.anna_test_exams_upcoming", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "exams_upcoming", "Exams Upcoming"],
    ["sensor", "schulmanager_exams_upcoming_202", "sensor.ben_test_exams_upcoming", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "exams_upcoming", "Exams Upcoming"],
    ["sensor", "schulmanager_grades_avg_101_bio_kurs", "sensor.anna_test_grades_average_bio_kurs", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "grades_average_subject", "Grades Average Bio Kurs"],
    ["sensor", "schulmanager_grades_avg_101_ma", "sensor.anna_test_grades_average_ma", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "grades_average_subject", "Grades Average Ma"],
    ["sensor", "schulmanager_grades_avg_202_bio_kurs", "sensor.ben_test_grades_average_bio_kurs", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "grades_average_subject", "Grades Average Bio Kurs"],
    ["sensor", "schulmanager_grades_avg_202_ma", "sensor.ben_test_grades_average_ma", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "grades_average_subject", "Grades Average Ma"],
    ["sensor", "schulmanager_grades_overall_101", "sensor.anna_test_grades_overall_average", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "grades_overall_average", "Grades Overall Average"],
    ["sensor", "schulmanager_grades_overall_202", "sensor.ben_test_grades_overall_average", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "grades_overall_average", "Grades Overall Average"],
    ["sensor", "schulmanager_grades_overview_101", "sensor.anna_test_grades_overview", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "grades_overview", "Grades Overview"],
    ["sensor", "schulmanager_grades_overview_202", "sensor.ben_test_grades_overview", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "grades_overview", "Grades Overview"],
    ["sensor", "schulmanager_homework_due_today_101", "sensor.anna_test_homework_due_today", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework_due_today", "Homework Due Today"],
    ["sensor", "schulmanager_homework_due_today_202", "sensor.ben_test_homework_due_today", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework_due_today", "Homework Due Today"],
    ["sensor", "schulmanager_homework_due_tomorrow_101", "sensor.anna_test_homework_due_tomorrow", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework_due_tomorrow", "Homework Due Tomorrow"],
    ["sensor", "schulmanager_homework_due_tomorrow_202", "sensor.ben_test_homework_due_tomorrow", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework_due_tomorrow", "Homework Due Tomorrow"],
    ["sensor", "schulmanager_homework_overdue_101", "sensor.anna_test_homework_overdue", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework_overdue", "Homework Overdue"],
    ["sensor", "schulmanager_homework_overdue_202", "sensor.ben_test_homework_overdue", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework_overdue", "Homework Overdue"],
    ["sensor", "schulmanager_homework_overview_101", "sensor.anna_test_homework_overview", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework_overview", "Homework Overview"],
    ["sensor", "schulmanager_homework_overview_202", "sensor.ben_test_homework_overview", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework_overview", "Homework Overview"],
    ["sensor", "schulmanager_homework_upcoming_101", "sensor.anna_test_homework_upcoming", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework_upcoming", "Homework Upcoming"],
    ["sensor", "schulmanager_homework_upcoming_202", "sensor.ben_test_homework_upcoming", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework_upcoming", "Homework Upcoming"],
    ["sensor", "schulmanager_last_fetch_ENTRY", "sensor.schulmanager_online_last_fetch", ["schulmanager_online|service_ENTRY"], True, "last_fetch", "Last fetch"],
    ["sensor", "schulmanager_lesson_current_101", "sensor.anna_test_current_lesson", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lesson_current", "Current Lesson"],
    ["sensor", "schulmanager_lesson_current_202", "sensor.ben_test_current_lesson", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lesson_current", "Current Lesson"],
    ["sensor", "schulmanager_lesson_current_teacher_1_55", "sensor.tina_lehrer_current_lesson", ["schulmanager_online|teacher_1_55"], True, "lesson_current", "Current Lesson"],
    ["sensor", "schulmanager_lesson_next_101", "sensor.anna_test_next_lesson", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lesson_next", "Next Lesson"],
    ["sensor", "schulmanager_lesson_next_202", "sensor.ben_test_next_lesson", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lesson_next", "Next Lesson"],
    ["sensor", "schulmanager_lesson_next_teacher_1_55", "sensor.tina_lehrer_next_lesson", ["schulmanager_online|teacher_1_55"], True, "lesson_next", "Next Lesson"],
    ["sensor", "schulmanager_lessons_changes_today_101", "sensor.anna_test_changes_today", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lessons_changes_today", "Changes Today"],
    ["sensor", "schulmanager_lessons_changes_today_202", "sensor.ben_test_changes_today", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lessons_changes_today", "Changes Today"],
    ["sensor", "schulmanager_lessons_next_school_day_101", "sensor.anna_test_lessons_next_school_day", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lessons_next_school_day", "Lessons Next School Day"],
    ["sensor", "schulmanager_lessons_next_school_day_202", "sensor.ben_test_lessons_next_school_day", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lessons_next_school_day", "Lessons Next School Day"],
    ["sensor", "schulmanager_lessons_next_week_101", "sensor.anna_test_lessons_next_week", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lessons_next_week", "Lessons Next Week"],
    ["sensor", "schulmanager_lessons_next_week_202", "sensor.ben_test_lessons_next_week", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lessons_next_week", "Lessons Next Week"],
    ["sensor", "schulmanager_lessons_this_week_101", "sensor.anna_test_lessons_this_week", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lessons_this_week", "Lessons This Week"],
    ["sensor", "schulmanager_lessons_this_week_202", "sensor.ben_test_lessons_this_week", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lessons_this_week", "Lessons This Week"],
    ["sensor", "schulmanager_lessons_today_101", "sensor.anna_test_lessons_today", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lessons_today", "Lessons Today"],
    ["sensor", "schulmanager_lessons_today_202", "sensor.ben_test_lessons_today", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lessons_today", "Lessons Today"],
    ["sensor", "schulmanager_lessons_tomorrow_101", "sensor.anna_test_lessons_tomorrow", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "lessons_tomorrow", "Lessons Tomorrow"],
    ["sensor", "schulmanager_lessons_tomorrow_202", "sensor.ben_test_lessons_tomorrow", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "lessons_tomorrow", "Lessons Tomorrow"],
    ["sensor", "schulmanager_new_learning_units_101", "sensor.anna_test_new_learning_units", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "new_learning_units", "New Learning Units"],
    ["sensor", "schulmanager_new_learning_units_202", "sensor.ben_test_new_learning_units", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "new_learning_units", "New Learning Units"],
    ["sensor", "schulmanager_next_parent_teacher_meeting_101", "sensor.anna_test_next_parent_teacher_meeting", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "next_parent_teacher_meeting", "Next Parent-Teacher Meeting"],
    ["sensor", "schulmanager_next_parent_teacher_meeting_202", "sensor.ben_test_next_parent_teacher_meeting", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "next_parent_teacher_meeting", "Next Parent-Teacher Meeting"],
    ["sensor", "schulmanager_school_end_101", "sensor.anna_test_school_end", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "school_end", "School End"],
    ["sensor", "schulmanager_school_end_202", "sensor.ben_test_school_end", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "school_end", "School End"],
    ["sensor", "schulmanager_school_start_101", "sensor.anna_test_school_start", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "school_start", "School Start"],
    ["sensor", "schulmanager_school_start_202", "sensor.ben_test_school_start", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "school_start", "School Start"],
    ["sensor", "schulmanager_school_status_101", "sensor.anna_test_school_status", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "school_status", "School status"],
    ["sensor", "schulmanager_school_status_202", "sensor.ben_test_school_status", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "school_status", "School status"],
    ["sensor", "schulmanager_unread_letters_ENTRY_1", "sensor.schulmanager_online_unread_letters_schule_1", ["schulmanager_online|service_ENTRY"], True, "unread_letters_school", "Unread Letters Schule 1"],
    ["sensor", "schulmanager_unread_letters_ENTRY_2", "sensor.schulmanager_online_unread_letters_schule_2", ["schulmanager_online|service_ENTRY"], True, "unread_letters_school", "Unread Letters Schule 2"],
    ["sensor", "schulmanager_unread_messages_ENTRY_1", "sensor.schulmanager_online_unread_messages_schule_1", ["schulmanager_online|service_ENTRY"], True, "unread_messages_school", "Unread Messages Schule 1"],
    ["sensor", "schulmanager_unread_messages_ENTRY_2", "sensor.schulmanager_online_unread_messages_schule_2", ["schulmanager_online|service_ENTRY"], True, "unread_messages_school", "Unread Messages Schule 2"],
    ["todo", "schulmanager_homework_todo_101", "todo.anna_test_homework_list", ["schulmanager_online|101", "schulmanager_online|student_101"], True, "homework_list", "Homework List"],
    ["todo", "schulmanager_homework_todo_202", "todo.ben_test_homework_list", ["schulmanager_online|202", "schulmanager_online|student_202"], True, "homework_list", "Homework List"],
]
