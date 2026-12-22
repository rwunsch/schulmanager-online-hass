"""Render the published YAML templates using only invented in-memory states.

This checks the templates and renders PNGs and optional offline HTML. It does
not emulate Lovelace, log in to Home Assistant, or load the public API.
"""
from datetime import datetime, timedelta
from html import escape
from ast import literal_eval
from pathlib import Path
import argparse
import json
from zoneinfo import ZoneInfo

from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from jinja2.nativetypes import NativeEnvironment
import markdown
import yaml

GALLERY = Path(__file__).resolve().parents[1]
DEMO_TIME = datetime(2031, 2, 3, 11, 0, tzinfo=ZoneInfo("Europe/Berlin"))
DEMO_DAY = DEMO_TIME.date().isoformat()
CALENDAR = "calendar.example_school_overrides"
RULE_SENSOR = "sensor.schulmanager_gallery_calendar_rules"
TODAY = "sensor.example_lessons_today"
BREAKDOWN = (
    ("01-quick-start.yaml", "01-einstieg", 0, "01", "Schnellstart", "Jetzt, danach und die nächsten Einträge auf einen Blick."),
    ("02-day-and-week.yaml", "02-tagesplan", 0, "02", "Tagesplan mit Änderungen", "Vertretung, Ausfall und Prüfung direkt am betroffenen Eintrag."),
    ("02-day-and-week.yaml", "02-wochenplan", 1, "02", "Die Schulwoche", "Fünf Tage im Überblick – mit Schultermin und unnummerierter AG."),
    ("03-calendar-overrides.yaml", "03-kalenderregeln", 0, "03", "Platz für eigene Termine", "Projekttag, ausgeblendete Stunde und eine zusätzliche AG."),
    ("04-badges.yaml", "04-badges", 0, "04", "Schulstatus als Badges", "Fünf Kennzahlen aus dem Stundenplan, direkt oben im Dashboard."),
    ("05-week-grid.yaml", "05-wochentafel", 0, "05", "Die ganze Woche als Tafel", "Montag bis Freitag, mit Zeiten, Räumen, Änderungen und Prüfungen."),
    ("06-grades.yaml", "06-noten", 0, "06", "Noten nach Fach", "Einzelnoten, Notenbereiche, Endnoten und ein klar gekennzeichneter eigener Durchschnitt."),
    ("07-homework.yaml", "07-hausaufgaben", 0, "07", "Hausaufgaben nach Datum", "Nach Tag gruppiert, ohne erfundene Fälligkeit."),
)


def yaml_file(filename):
    return yaml.safe_load((GALLERY / "examples" / filename).read_text())


def lesson(day, hour, time, subject, room="", teacher="", kind="regularLesson", **fields):
    return {
        "date": day, "class_hour": hour, "time": time, "subject": subject,
        "type": kind, "room": room, "teacher": teacher, **fields,
    }


GRADES = "sensor.example_grades_overview"
HOMEWORK = "sensor.example_homework_overview"


def grade(day, value, kind, block, weighting, system=0):
    return {"date": day, "value": value, "kind": kind, "grading_system": system,
            "weighting": weighting, "block": block, "type": ""}


def grades_overview():
    """Fictional grades by subject, shaped like the Grades Overview sensor (no real data)."""
    written, oral = "Schriftliche Noten", "Mündliche Noten"
    subjects = [
        {"subject": "Biologie", "abbreviation": "Bio", "grades_count": 2, "average": 2.5,
         "grades": [grade("2030-11-14", "2", "individual", oral, 1),
                    grade("2031-01-16", "3", "grading_event", written, 2)],
         "final_grades": []},
        {"subject": "Deutsch", "abbreviation": "De", "grades_count": 3, "average": 2.77,
         "grades": [grade("2030-10-09", "2+", "individual", oral, 1),
                    grade("2030-12-04", "3", "grading_event", written, 2),
                    grade("2031-01-22", "3-", "individual", oral, 1)],
         "final_grades": [{"value": "3", "period": "firstSemester", "authorized": True}]},
        {"subject": "Mathematik", "abbreviation": "Ma", "grades_count": 3, "average": 2.0,
         "grades": [grade("2030-10-17", "1", "individual", oral, 1),
                    grade("2030-12-12", "2", "grading_event", written, 2),
                    grade("2031-01-29", "3", "grading_event", written, 2)],
         "final_grades": [{"value": "2", "period": "firstSemester", "authorized": True}]},
        {"subject": "Sport", "abbreviation": "Sp", "grades_count": 0, "average": "",
         "grades": [grade("2031-01-20", "12", "individual", oral, 1, system=1)],
         "final_grades": []},
    ]
    return {
        "subjects": subjects, "grading_period_type": "entireYear", "count": 9, "shown_count": 9,
        "truncated": False, "average_type": "unweighted", "official_average": False,
        "grading_system": "grade_1_6", "average_released": True, "release_stage": "all",
        "availability": "available", "source_status": {"status": "ok"},
    }


def homework_overview():
    """Fictional homework grouped by date, shaped like the Homework Overview sensor."""
    def day(offset):
        return (DEMO_TIME + timedelta(days=offset)).date().isoformat()

    def item(subject, text, offset):
        return {"subject": subject, "homework": text, "date": day(offset)}

    groups = [
        {"date": day(3), "items": [item("Deutsch", "Aufsatz überarbeiten", 3)]},
        {"date": day(1), "items": [item("Biologie", "Buch S. 43, Aufgabe 3", 1),
                                   item("Englisch", "Vokabeln Unit 4 lernen", 1)]},
        {"date": day(0), "items": [item("Mathematik", "Arbeitsblatt 7, Aufgaben 1–4", 0)]},
        {"date": "2031-01-31", "items": [item("Kunst", "Skizze zum Thema Weltraum", 0) | {"date": "2031-01-31"}]},
    ]
    return {
        "by_date": groups, "count": 5, "shown_count": 5, "truncated": False,
        "window_days_back": 28, "date_meaning": "lesson_date", "due_date_available": False,
        "availability": "available", "source_status": {"status": "ok"},
    }


def demo_fixture():
    """Only deterministic fictional records; every data source is declared here."""
    today = [
        lesson(DEMO_DAY, 1, "08:10-08:55", "Mathematik", "D-101", "Demo-Lehrkraft A"),
        lesson(DEMO_DAY, 2, "09:00-09:45", "Englisch", "D-204", "Demo-Lehrkraft B",
               "changedLesson", original_room="D-102"),
        lesson(DEMO_DAY, 3, "10:00-10:45", "Sport", "Demo-Halle", "", "cancelledLesson"),
        lesson(DEMO_DAY, 4, "10:50-11:35", "Biologie", "D-305", "Demo-Lehrkraft C"),
        lesson(DEMO_DAY, 5, "11:45-12:30", "Kunst", "D-011", "Demo-Lehrkraft D"),
    ]
    today.append(lesson(DEMO_DAY, 6, "12:45-13:25", "Technik", "D-207", "Demo E"))
    week = list(today)
    times = ("08:10-08:55", "09:00-09:45", "10:00-10:45", "10:50-11:35", "11:45-12:30", "12:45-13:25")
    for offset, subjects in enumerate([
        ("Deutsch", "Physik", "Informatik", "Geografie", "Sport", "Geschichte"),
        ("Politik", "Musik", "Mathematik", "Englisch", "Chemie", ""),
        ("Deutsch", "Geografie", "Kunst", "Ethik", "Französisch", "Mathematik"),
        ("Medienwerkstatt", "Mathematik", "Französisch", "Biologie", "Musik", "Deutsch"),
    ], 1):
        day = (DEMO_TIME + timedelta(days=offset)).date().isoformat()
        week.extend(lesson(day, hour, time, subject, "D-101" if subject else "", "Demo E" if subject else "",
                           kind="freeHour" if not subject else "event" if subject == "Medienwerkstatt" else "regularLesson")
                    for hour, (time, subject) in enumerate(zip(times, subjects), 1))
    wednesday = (DEMO_TIME + timedelta(days=2)).date().isoformat()
    thursday = (DEMO_TIME + timedelta(days=3)).date().isoformat()
    friday = (DEMO_TIME + timedelta(days=4)).date().isoformat()
    week.append(lesson(wednesday, 7, "13:35-14:15", "Zeichenwerkstatt", "D-011", "Demo F"))
    week.append(lesson(thursday, "", "14:10-15:20", "Schach-AG", "D-104"))
    biology = {"date": DEMO_DAY, "class_hour": 4, "subject": "Biologie", "title": "Zellkunde", "time": "10:50-11:35"}
    french = {"date": friday, "class_hour": 3, "subject": "Französisch", "title": "Wortschatz", "time": "10:00-10:45"}
    states = {
        TODAY: ("6", {"lessons": today, "data_status": "loaded"}),
        "sensor.example_lessons_this_week": (str(len(week)), {"lessons": week, "data_status": "loaded"}),
        "sensor.example_current_lesson": ("Biologie", {"subject": "Biologie", "room": "D-305"}),
        "sensor.example_next_lesson": ("Kunst", {"subject": "Kunst"}),
        "sensor.example_exams_today": ("1", {"exams": [biology]}),
        "sensor.example_exams_this_week": ("2", {"exams": [biology, french]}),
        "sensor.example_lessons_next_school_day": ("6", {"lessons": [r for r in week if r["date"] ==
            (DEMO_TIME + timedelta(days=1)).date().isoformat()], "data_status": "loaded"}),
        "sensor.example_lessons_changes_today": ("2", {"count": 2}),
        "sensor.example_exams_upcoming": ("2", {"exams": [biology, french]}),
        GRADES: ("9", grades_overview()),
        HOMEWORK: ("5", homework_overview()),
    }

    def event(start, end, summary, description, location=""):
        return {
            "start": f"{DEMO_DAY}T{start}:00+01:00", "end": f"{DEMO_DAY}T{end}:00+01:00",
            "summary": summary, "description": description, "location": location,
        }

    events = [
        event("08:10", "09:45", "Projekttag Weltraum",
              "Action: replace\nClass Hour: 1-2\nRoom: Demo-Aula\nTeacher: Demo-Projektteam"),
        event("10:00", "10:45", "Privater Platzhalter", "Action: hide\nClass Hour: 3"),
        event("14:17", "15:42", "Roboter-AG",
              "Class Hour: 8\nRaum: D-408\nLehrer: Demo-AG-Team"),
    ]
    return states, events


class NativeSandbox(SandboxedEnvironment, NativeEnvironment):
    pass


def environment(states, native=False):
    """Model the specific HA helpers used here, keeping strict Jinja errors."""
    env = (NativeSandbox if native else SandboxedEnvironment)(undefined=StrictUndefined)

    def state(entity):
        return states.get(entity, ("unknown", {}))[0]

    def attr(entity, key):
        return states.get(entity, ("unknown", {}))[1].get(key)

    def as_datetime(value, default=None):
        try:
            return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return default

    env.globals.update(
        now=lambda: DEMO_TIME, timedelta=timedelta, states=state, state_attr=attr,
        has_value=lambda entity: state(entity) not in {"unknown", "unavailable"},
        is_state=lambda entity, value: state(entity) == value,
        as_datetime=as_datetime, as_local=lambda value: value.astimezone(DEMO_TIME.tzinfo),
    )
    return env


def rules_for(result):
    sensor = yaml_file("03-calendar-bridge.yaml")["template"][0]["sensor"][0]
    env = environment({}, native=True)
    state = env.from_string(sensor["state"]).render(result=result)
    date = env.from_string(sensor["attributes"]["date"]).render(result=result)
    rules = env.from_string(sensor["attributes"]["rules"]).render(result=result)
    assert isinstance(rules, list), rules
    return state, {"date": date, "rules": rules}


def cards(filename, index, states):
    view = yaml_file(filename)["views"][index]
    if "badges" in view:
        data = badge_values(states)
        badges = "".join(
            f'<li style="--badge-color:{escape(badge["color"])}"><span>{escape(badge["name"])}</span>'
            f'<strong>{escape(data[badge["entity"]])}</strong></li>'
            for badge in view["badges"]
        )
        return [("Übersicht am oberen Rand", f'<ul class="badges">{badges}</ul>')]
    return [
        (card["title"], environment(states).from_string(card["content"]).render())
        for card in view["cards"] if card.get("type") == "markdown"
    ]


def badge_values(states):
    sensors = yaml_file("04-badge-sensors.yaml")["template"][0]["sensor"]
    env = environment(states)
    return {
        sensor["default_entity_id"]: env.from_string(sensor["state"]).render(sensor["variables"]).strip()
        for sensor in sensors
    }


def automated_checks(source, events):
    checks = []

    def check(key, condition):
        checks.append((key, bool(condition)))
        assert condition, key

    bridge = yaml_file("03-calendar-bridge.yaml")["template"][0]
    check("bridge-calendar-response-contract", bridge["actions"][0]["target"]["entity_id"]
          == bridge["actions"][1]["variables"]["calendar_id"] == CALENDAR)
    state, attrs = rules_for({"events": events})
    check("calendar-add-hide-replace-parse", state == "ready" and
          [r["action"] for r in attrs["rules"]] == ["replace", "hide", "add"])
    check("calendar-missing-response", rules_for(None)[0] == "unavailable")
    check("calendar-empty-response", rules_for({"events": []}) == ("ready", {"date": DEMO_DAY, "rules": []}))
    invalid = [{**events[0], "description": "Action: replace\nClass Hour: 4-2"},
               {**events[0], "description": "Action: hide\nClass Hour: 1-2-3"},
               {**events[0], "start": DEMO_DAY, "end": "2031-02-04"},
               {**events[0], "end": "2031-02-04T08:10:00+01:00"}]
    check("calendar-invalid-ranges-and-all-day-skipped", not rules_for({"events": invalid})[1]["rules"])
    check("calendar-utc-conversion", rules_for({"events": [{**events[0],
          "start": f"{DEMO_DAY}T07:10:00Z", "end": f"{DEMO_DAY}T08:45:00Z"}]})[1]["rules"][0]["time"] == "08:10–09:45")

    unavailable = dict(source)
    unavailable[TODAY] = ("unavailable", source[TODAY][1])
    first = "\n".join(content for _, content in cards("01-quick-start.yaml", 0, source))
    check("basic-current-and-next", "Jetzt" in first and "Biologie" in first and "Kunst" in first)
    day = cards("02-day-and-week.yaml", 0, source)[0][1]
    check("day-three-statuses-and-previous-room", all(token in day for token in
          ["🟠 Änderung", "🔴 Ausfall", "🟣 Prüfung: Zellkunde", "vorher D-102"]))
    week = cards("02-day-and-week.yaml", 1, source)[0][1]
    check("week-order-and-unnumbered-ag", all(token in week for token in
          ["Mo 03.02.", "Fr 07.02.", "Schach-AG", "14:10-15:20", "Medienwerkstatt"]))
    no_exams = {k: v for k, v in source.items() if not k.endswith("exams_today")}
    check("missing-exam-sensor", "🟣 Prüfung:" not in cards("02-day-and-week.yaml", 0, no_exams)[0][1])
    check("day-unavailable", "Keine Stundenplandaten verfügbar." in cards("02-day-and-week.yaml", 0, unavailable)[0][1])
    stale = {**source, TODAY: ("5", {**source[TODAY][1], "data_status": "stale"})}
    check("day-stale-warning", "zuletzt geladenen Daten" in cards("02-day-and-week.yaml", 0, stale)[0][1])
    off_day_exam = {"date": "2031-02-04", "class_hour": 4, "subject": "Biologie", "title": "Falscher Tag"}
    wrong_exams = {**source, "sensor.example_exams_today": ("2", {"exams": [
        off_day_exam, {**off_day_exam, "date": DEMO_DAY, "class_hour": 1, "title": "Falsche Stunde"}
    ]})}
    check("exam-match-requires-date-subject-and-period", "🟣 Prüfung:" not in cards("02-day-and-week.yaml", 0, wrong_exams)[0][1])
    unsafe = {**source, TODAY: ("1", {"lessons": [lesson(DEMO_DAY, 1, "08:10-08:55", '<script>alert(1)</script>')]})}
    check("lesson-text-is-escaped", "&lt;script&gt;" in cards("02-day-and-week.yaml", 0, unsafe)[0][1])

    merged = cards("03-calendar-overrides.yaml", 0, {**source, RULE_SENSOR: (state, attrs)})[0][1]
    check("replace-shows-once-and-hides-originals", merged.count("Projekttag Weltraum") == 1
          and all(subject not in merged for subject in ("Mathematik", "Englisch", "Sport")))
    check("additional-ag-preserves-actual-time-and-remaining-lessons", all(token in merged
          for token in ["Roboter-AG", "14:17–15:42", "Ausgeblendet: 3", "Biologie"]))
    fallback = cards("03-calendar-overrides.yaml", 0, source)[0][1]
    check("missing-calendar-retains-school-plan", "Kalenderregeln sind nicht verfügbar" in fallback and "Mathematik" in fallback)
    check("yesterday-rules-never-override-today", "Projekttag Weltraum" not in cards(
        "03-calendar-overrides.yaml", 0, {**source, RULE_SENSOR: (state, {**attrs, "date": "2031-02-02"})}
    )[0][1])
    check("local-ag-available-without-school-plan", "Roboter-AG" in cards(
        "03-calendar-overrides.yaml", 0, {**unavailable, RULE_SENSOR: (state, attrs)}
    )[0][1])
    values = badge_values(source)
    check("badge-calculations", list(values.values()) == [
        "Biologie · D-305", "5 Std. · Aus 13:25", "2 Änderungen", "6 Std. · Aus 13:25", "Französisch · in 4 T.",
    ])
    duplicate = {**source, TODAY: ("7", {"lessons": source[TODAY][1]["lessons"] + [
        {**source[TODAY][1]["lessons"][0], "class_hour": "1"},
        lesson(DEMO_DAY, "", "14:00:00-15:10:00", "Demo-AG"),
        lesson(DEMO_DAY, 7, "15:30-16:15", "Ausfall", kind="cancelledLesson"),
        lesson(DEMO_DAY, 8, "16:20-17:05", "", kind="freeHour"),
    ]})}
    check("badge-deduplicates-count-and-uses-last-active-end", badge_values(duplicate)[
        "sensor.schulmanager_gallery_today"] == "5 Std. · Aus 15:10")
    bad_source = {**source, TODAY: ("0", {"lessons": [], "data_status": "stale"})}
    check("badge-stale-is-not-empty", badge_values(bad_source)["sensor.schulmanager_gallery_today"] == "Keine Daten")
    empty_source = {**source, TODAY: ("0", {"lessons": [], "data_status": "loaded"})}
    check("badge-valid-empty-is-distinct", badge_values(empty_source)["sensor.schulmanager_gallery_today"] == "Kein Unterricht")
    check("badge-no-placeholder-data-for-missing-sources", set(badge_values({}).values()) == {"Keine Daten"})
    weeksrc = "sensor.example_lessons_this_week"
    grid = cards("05-week-grid.yaml", 0, source)[0][1]
    check("grid-date-and-period-dimensions", all(day in grid for day in
          ["Mo 03.02.", "Di 04.02.", "Mi 05.02.", "Do 06.02.", "Fr 07.02.", "<th>7</th>"]))
    check("grid-shows-distinct-states-and-unnumbered-ag", all(token in grid for token in
          ["🟢 Jetzt", "🟠 Geändert", "🔴 Ausfall", "🟣 Prüfung: Wortschatz", "🟣 Prüfung: Zellkunde",
           "Frei", "Raum vorher: D-102", "Schach-AG", "Weitere", "Zeichenwerkstatt"]))
    check("grid-exam-is-matched-once-to-its-slot", grid.count("🟣 Prüfung: Wortschatz") == 1)
    check("grid-empty-and-unavailable-have-different-text",
          "keine Einträge" in cards("05-week-grid.yaml", 0, {**source, weeksrc: ("0", {"lessons": []})})[0][1]
          and "Keine Stundenplandaten" in cards("05-week-grid.yaml", 0, {})[0][1])
    weekend_and_tall = {**source, weeksrc: ("2", {"lessons": [
        lesson((DEMO_TIME + timedelta(days=5)).date().isoformat(), 1, "08:10-08:55", "Wochenend-Termin"),
        lesson(DEMO_DAY, 9, "15:00-15:45", "Späte Demo-Stunde"),
    ]})}
    grid_variant = cards("05-week-grid.yaml", 0, weekend_and_tall)[0][1]
    check("grid-keeps-later-periods-and-excludes-weekends", "<th>9</th>" in grid_variant
          and "Späte Demo-Stunde" in grid_variant and "Wochenend-Termin" not in grid_variant)

    grades_checks(source, check)

    package = yaml.safe_load(demo_package(source))
    rendered_ids = {}
    runtime = environment(source)
    for sensor in package["template"][0]["sensor"]:
        entity = sensor["default_entity_id"]
        for key, value in sensor.get("attributes", {}).items():
            if key in {"lessons", "exams"}:
                rendered = literal_eval(runtime.from_string(value).render())
                assert isinstance(rendered, list) and rendered == source[entity][1][key]
        rendered_ids[entity] = sensor["state"]
    check("demo-package-generates-all-expected-entities", rendered_ids.keys() == source.keys())
    return checks, {**source, RULE_SENSOR: (state, attrs)}


def grades_checks(source, check):
    """Grades and homework examples: grouping, labels and every empty or error state."""
    def grades(**changes):
        state, attrs = source[GRADES]
        return cards("06-grades.yaml", 0, {**source, GRADES: (state, {**attrs, **changes})})[0][1]

    def homework(**changes):
        state, attrs = source[HOMEWORK]
        return cards("07-homework.yaml", 0, {**source, HOMEWORK: (state, {**attrs, **changes})})[0][1]

    page = grades()
    check("grades-grouped-by-subject-with-blocks-and-weights", all(token in page for token in [
        "Biologie", "Deutsch", "Mathematik", "Mündliche Noten", "Schriftliche Noten", "×2", "14.11."]))
    check("grades-final-grades-have-their-own-column-and-period", "<th>Endnote</th>" in page
          and "(1. Halbjahr)" in page and "<strong>2</strong> (1. Halbjahr)" in page)
    check("grades-period-is-named", "Bewertungszeitraum:** Gesamtes Schuljahr" in page
          or "Gesamtes Schuljahr" in page)
    check("grades-average-is-labelled-unweighted-and-not-official",
          "<th>Ø (eigene Berechnung)</th>" in page and "ungewichtete" in page
          and "offizielle Schulmanager-Durchschnitt" in page and "2,50" in page)
    check("grades-points-are-marked-and-get-no-average", "<strong>12</strong> P." in page
          and "<td>–</td> </tr>" in page)
    withheld = grades(average_released=False)
    check("grades-withheld-average-is-explained-not-shown", "keine Durchschnitte frei" in withheld
          and "offizielle Schulmanager-Durchschnitt" not in withheld)
    check("grades-not-active-not-released-empty-and-missing-differ",
          len({grades(availability="not_active", subjects=[]), grades(availability="not_released", subjects=[]),
               grades(subjects=[]), cards("06-grades.yaml", 0, {})[0][1]}) == 4)
    check("grades-state-texts", "nicht aktiv" in grades(availability="not_active")
          and "nicht freigegeben" in grades(availability="not_released")
          and "noch keine Noten" in grades(subjects=[]) and "Keine Notendaten" in cards("06-grades.yaml", 0, {})[0][1])
    check("grades-stale-warning", "zuletzt geladenen Daten" in grades(source_status={"status": "stale"}))
    check("grades-truncation-is-announced", "ersten 9 von 12" in grades(truncated=True, count=12))
    check("grades-text-is-escaped", "&lt;script&gt;" in grades(subjects=[{
        "subject": "<script>alert(1)</script>", "abbreviation": "x", "grades": [], "final_grades": [],
        "average": "", "grades_count": 0}]))
    check("grades-subject-without-name-is-labelled", "Ohne Fach" in grades(subjects=[{
        "subject": "", "abbreviation": "", "grades": [], "final_grades": [], "average": "", "grades_count": 0}]))

    page = homework()
    check("homework-grouped-by-date-newest-first",
          page.index("Do 06.02.") < page.index("Di 04.02.") < page.index("Mo 03.02.") < page.index("Fr 31.01."))
    check("homework-subject-and-task-per-row", all(token in page for token in [
        "Biologie", "Buch S. 43, Aufgabe 3", "Mathematik", "Arbeitsblatt 7"]))
    check("homework-never-claims-due-or-overdue", "überfällig" not in page.lower()
          and "fällig am" not in page.lower() and "kein Fälligkeitsdatum" in page)
    check("homework-date-is-explained-as-lesson-date", "Tag der Unterrichtsstunde" in page)
    check("homework-state-texts", "nicht aktiv" in homework(availability="not_active", by_date=[])
          and "nicht freigegeben" in homework(availability="not_released", by_date=[])
          and "keine Hausaufgaben eingetragen" in homework(by_date=[])
          and "Keine Hausaufgabendaten" in cards("07-homework.yaml", 0, {})[0][1])
    check("homework-undated-group-and-stale-warning",
          "Ohne Datum" in homework(by_date=[{"date": None, "items": [
              {"subject": "Ethik", "homework": "Text", "date": ""}]}])
          and "zuletzt geladenen Daten" in homework(source_status={"status": "stale"}))
    check("homework-text-is-escaped", "&lt;script&gt;" in homework(by_date=[{"date": DEMO_DAY, "items": [
        {"subject": "<script>alert(1)</script>", "homework": "x", "date": DEMO_DAY}]}]))
    check("homework-truncation-is-announced", "letzten 28 Tage" in homework(truncated=True, count=140))
    check("homework-todo-card-is-local-only", any(
        card.get("type") == "todo-list" and "lokal" in card["title"]
        for card in yaml_file("07-homework.yaml")["views"][0]["cards"]))


def table_markup(content):
    return markdown.markdown(content, extensions=["tables"])


def demo_package(states):
    """Emit isolated example entities; dates follow a test HA instance's clock."""
    sensors = []
    for entity, (state, attributes) in states.items():
        name = entity.removeprefix("sensor.")
        sensor = {"name": name, "unique_id": "schulmanager_gallery_" + name,
                  "default_entity_id": entity, "state": state}
        if attributes:
            sensor["attributes"] = {}
        for key, value in attributes.items():
            if isinstance(value, list):
                rows = json.dumps(value, ensure_ascii=False)
                # All fixture dates are deliberately fixed and collectively shifted.
                # Substitution is limited to the exact fixture date literals.
                for offset in range(5):
                    date = (DEMO_TIME + timedelta(days=offset)).date().isoformat()
                    day = "now().date() - timedelta(days=now().weekday())" if entity.endswith("this_week") else "now().date()"
                    if entity.endswith("next_school_day"):
                        # Fixture is already +1; add enough to skip the weekend.
                        day += " + timedelta(days=2 if now().weekday() == 4 else 1 if now().weekday() == 5 else 0)"
                    rows = rows.replace(f'"{date}"', f'"{{{{ ({day} + timedelta(days={offset})).isoformat() }}}}"')
                # Only Jinja interpolations are processed; JSON remains a normal
                # Python-style literal for HA's native template result parser.
                sensor["attributes"][key] = rows
            else:
                sensor["attributes"][key] = value
        sensors.append(sensor)
    return "# Generated by preview/render.py from fictional, in-memory fixture states.\n" + yaml.safe_dump(
        {"template": [{"sensor": sensors}]}, sort_keys=False, allow_unicode=True, width=120
    )


def document(cards_content, index, title, subtitle):
    sections = "".join(
        f'<section><h2>{escape(heading)}</h2><div class="table-wrap">{table_markup(content)}</div></section>'
        for heading, content in cards_content
    )
    css = (GALLERY / "preview" / "style.css").read_text()
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; connect-src 'none'; form-action 'none'; base-uri 'none'; img-src 'none'">
<title>{escape(title)} – Schulmanager Demo</title><style>{css}</style></head>
<body><main><header><div class="eyebrow"><span>SCHULMANAGER ONLINE</span><span class="tag">PSEUDODATEN</span></div>
<div class="hero"><div><p class="kicker">BEISPIEL {index} / 07</p><h1>{escape(title)}</h1>
<p class="subtitle">{escape(subtitle)}</p></div><div class="date"><b>03</b><span>FEB · 2031</span></div></div>
<p class="identity">Demo-Schüler 01 <span>·</span> Fiktive Demo-Schule</p></header>
{sections}<footer>ISOLIERTE DEMO · Alle Namen, Räume und Termine sind frei erfunden.</footer></main></body></html>"""


def render(dry_run=False, html_dir=None):
    fixture, events = demo_fixture()
    checks, states = automated_checks(fixture, events)
    for key, _passed in checks:
        print(f"PASS {key}")

    package_path = GALLERY / "examples" / "00-demo-sensors.yaml"
    package = demo_package(fixture)
    if dry_run:
        assert package_path.read_text() == package, "Regenerate 00-demo-sensors.yaml"
        return
    package_path.write_text(package)

    from raster import capture
    if html_dir:
        html_dir.mkdir(parents=True, exist_ok=True)
    for filename, image, view, index, title, subtitle in BREAKDOWN:
        content = cards(filename, view, states)
        capture([(heading, table_markup(raw)) for heading, raw in content],
                index, title, subtitle, GALLERY / "screenshots" / f"{image}.png")
        if html_dir:
            (html_dir / f"{image}.html").write_text(document(content, index, title, subtitle))
        print(f"PASS isolated PNG render {image}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Run fixture checks without writing files")
    parser.add_argument("--html-dir", type=Path, help="Also export standalone static previews")
    args = parser.parse_args()
    render(args.dry_run, args.html_dir)
