"""Opt-in sensitive modules and teacher timetables against the simulated server (synthetic data)."""
import json
from datetime import datetime, timedelta

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.schulmanager_online.diagnostics import async_get_config_entry_diagnostics

from test_http import DOMAIN, add, coordinator, server  # noqa: F401  (fixture)
from test_sso import DEVICE, add_sso, address

SECRET = "SECRET-CLASSBOOK-TEXT"
SENSITIVE_ENDPOINTS = {
    "get-unexcused-sick-notes", "get-entry-statistics", "get-statistics",
    "get-student-absence-statistic",
}


def today():
    return dt_util.now().date()


def active(*names):
    return lambda uid, req: [{"name": n} for n in names]


def sick_notes(uid, req):
    if req.get("moduleName") != "sick":
        return None
    own = 101 if uid == 901 else 202
    t = today()
    return [
        {"id": 1, "studentId": own, "startDate": t.isoformat(), "endDate": (t + timedelta(days=1)).isoformat(),
         "startTime": "11:30:00", "handedInCertificate": None, "source": "Parent", "comment": "PRIVATE"},
        {"id": 2, "studentId": own, "startDate": (t - timedelta(days=9)).isoformat(),
         "endDate": (t - timedelta(days=8)).isoformat(), "handedInCertificate": "2026-01-01"},
        {"id": 3, "studentId": 999, "startDate": t.isoformat(), "endDate": t.isoformat()},
    ]


def unexcused(uid, req):
    own = 101 if uid == 901 else 202
    return [{"id": 1, "startDate": today().isoformat(), "endDate": today().isoformat(), "studentId": own,
             "student": {"id": own}},
            {"id": 7, "startDate": today().isoformat(), "endDate": today().isoformat(), "studentId": 999,
             "student": {"id": 999}}]


def term(uid, req):
    return {"id": 77, "start": (today() - timedelta(days=100)).isoformat(), "end": (today() + timedelta(days=200)).isoformat()}


class Classbook:
    def __init__(self):
        self.entries = [{"date": (today() - timedelta(days=3)).isoformat(), "text": SECRET,
                         "teacher": {"firstname": "Eva", "lastname": "Meier"},
                         "taughtLesson": {"subject": {"name": "Mathe", "abbreviation": "M"}}}]

    def __call__(self, uid, req):
        return [{"name": "Fehlverhalten", "entries": list(self.entries)}, {"name": "Lob", "entries": []}]


def absence_days(uid, req):
    return {"absentDays": 3, "unexcusedDays": 1}


def statistics(uid, req):
    if req["parameters"]["unexcusedOnly"]:
        return [{"subject": {"name": "Mathe"}, "absentLessons": 2, "totalLessons": 40}]
    return [{"subject": {"name": "Mathe"}, "absentLessons": 6, "totalLessons": 40},
            {"subject": {"name": "Kunst"}, "absentLessons": 0, "totalLessons": 20}]


async def enable(hass, entry, **options):
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    await hass.async_block_till_done()


def eid(hass, platform, unique_id):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)


def sensitive_calls(server):
    return [(uid, r) for uid, r in server.calls
            if r.get("endpointName") in SENSITIVE_ENDPOINTS or r.get("moduleName") == "sick"
            or "teacher" in (r.get("parameters") or {})]


def age(hass, entry, hours=2):
    manager = coordinator(hass, entry).sensitive
    for cached in manager._cache.values():
        cached["fetched"] -= timedelta(hours=hours)


async def test_everything_off_by_default(hass, server):
    entry = await add(hass)
    await coordinator(hass, entry).async_refresh()
    assert not sensitive_calls(server)
    assert "sensitive" not in coordinator(hass, entry).data and "teachers" not in coordinator(hass, entry).data
    registered = {e.unique_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    assert not any(k in u for u in registered for k in ("sick", "classbook", "absences", "teacher"))


async def test_sick_notes_only_own_children(hass, server):
    server.handlers.update({"get-active-modules": active("classbook", "sick"), "poqa": sick_notes,
                            "get-unexcused-sick-notes": unexcused})
    entry = await add(hass)
    await enable(hass, entry, include_sick_notes=True)
    poqa = [(uid, r) for uid, r in server.calls if r.get("moduleName") == "sick" and r["endpointName"] == "poqa"]
    assert sorted(uid for uid, _ in poqa) == [901, 902]
    for uid, request in poqa:
        where = request["parameters"]["action"]["parameters"][0]["where"]
        assert where["studentId"] == {"$in": [101 if uid == 901 else 202]}
        assert where["endDate"] == {"$gte": (today() - timedelta(days=30)).isoformat()}
    state = hass.states.get(eid(hass, "binary_sensor", "schulmanager_sick_today_101"))
    assert state.state == "on"
    assert state.attributes["unexcused_count"] == 1 and state.attributes["excused"] is False
    assert state.attributes["start_time"] == "11:30"
    published = json.dumps(coordinator(hass, entry).data["sensitive"], default=str)
    assert "999" not in published and "PRIVATE" not in published
    assert [n["excused"] for n in coordinator(hass, entry).data["sensitive"]["sick_notes"][101]["notes"]] == [False, True]
    calendar = eid(hass, "calendar", "schulmanager_sick_notes_101")
    events = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": calendar, "start_date_time": dt_util.now() - timedelta(days=20),
         "end_date_time": dt_util.now() + timedelta(days=5)},
        blocking=True, return_response=True,
    )
    assert len(events[calendar]["events"]) == 2


async def test_teacher_account_skips_unfiltered_unexcused_list(hass, server):
    server.teachers[901] = [{"id": 55, "firstname": "Tina", "lastname": "Lehrer", "abbreviation": "TL"}]
    server.handlers.update({"get-active-modules": active("classbook", "sick"), "poqa": sick_notes,
                            "get-unexcused-sick-notes": unexcused})
    entry = await add(hass)
    await enable(hass, entry, include_sick_notes=True)
    unexcused_calls = {uid for uid, r in server.calls if r.get("endpointName") == "get-unexcused-sick-notes"}
    assert unexcused_calls == {902}
    state = hass.states.get(eid(hass, "binary_sensor", "schulmanager_sick_today_101"))
    assert state.state == "on" and state.attributes["unexcused_count"] == 1  # from handedInCertificate


async def test_module_not_offered_is_not_requested(hass, server):
    entry = await add(hass)  # the server's active modules list only "classbook"
    await enable(hass, entry, include_sick_notes=True)
    # One probe per school (it delivers nothing), then not again within 24 hours.
    probes = len([r for _, r in server.calls if r.get("moduleName") == "sick"])
    age(hass, entry)
    await coordinator(hass, entry).async_refresh()
    assert len([r for _, r in server.calls if r.get("moduleName") == "sick"]) == probes
    assert eid(hass, "binary_sensor", "schulmanager_sick_today_101") is None
    assert coordinator(hass, entry).data["sensitive"]["status"]["sick_notes"] == {1: "not_active", 2: "not_active"}


async def test_refusal_skips_six_hours_without_login(hass, server):
    server.handlers["get-active-modules"] = active("classbook", "sick")
    server.blocked |= {"poqa", "get-unexcused-sick-notes"}
    entry = await add(hass)
    await enable(hass, entry, include_sick_notes=True)
    c = coordinator(hass, entry)
    logins, asked = len(server.logins), len(sensitive_calls(server))
    assert asked and c.last_update_success
    assert hass.states.get(eid(hass, "binary_sensor", "schulmanager_sick_today_101")).state == "unavailable"
    await c.async_refresh()
    assert len(sensitive_calls(server)) == asked and len(server.logins) == logins
    for key in c.sensitive._refused:
        c.sensitive._refused[key] -= timedelta(hours=7)
    await c.async_refresh()
    assert len(sensitive_calls(server)) > asked and len(server.logins) == logins


async def test_no_session_sends_nothing_and_never_logs_in(hass, server):
    server.handlers.update({"get-active-modules": active("classbook", "sick"), "get-current-term": term})
    entry = await add(hass)
    c = coordinator(hass, entry)
    for api in c.api_instances.values():
        # The token is still accepted by the server, but its known lifetime is over.
        api.token_expires = datetime.now() - timedelta(minutes=1)
    logins, calls = len(server.logins), len(server.calls)
    c.options = {**entry.options, "include_classbook": True, "include_sick_notes": True, "include_absences": True}
    data = {}
    await c.sensitive.async_update(data)  # optional reads alone: no session, no request, no login
    assert len(server.logins) == logins
    assert not [r for _, r in server.calls[calls:] if r.get("endpointName") != "get-active-modules"
                and r.get("endpointName") != "get-settings"]
    assert data["sensitive"]["status"]["classbook"] == {1: "unknown", 2: "unknown"}


async def test_odd_shapes_never_break_the_refresh(hass, server):
    server.handlers.update({
        "get-active-modules": active("classbook", "sick"),
        "poqa": lambda uid, req: {"odd": True} if req.get("moduleName") == "sick" else None,
        "get-unexcused-sick-notes": lambda uid, req: "odd",
        "get-current-term": lambda uid, req: {"id": "x"},
        "get-entry-statistics": lambda uid, req: 5,
    })
    entry = await add(hass)
    await enable(hass, entry, include_sick_notes=True, include_classbook=True, include_absences=True)
    c = coordinator(hass, entry)
    await c.async_refresh()
    assert c.last_update_success and c.data["students"][101]["schedule"]
    status = c.data["sensitive"]["status"]
    assert status["sick_notes"][1] == "api_error" and status["classbook"][1] == "api_error"
    for platform, unique_id in (("binary_sensor", "schulmanager_sick_today_101"),
                                ("sensor", "schulmanager_classbook_entries_101"),
                                ("sensor", "schulmanager_absences_101")):
        assert hass.states.get(eid(hass, platform, unique_id)).state == "unavailable"


async def test_classbook_hourly_counter_calendar_and_new_event(hass, server):
    book = Classbook()
    server.handlers.update({"get-current-term": term, "get-entry-statistics": book})
    entry = await add(hass)
    events = async_capture_events(hass, "schulmanager_online_classbook_new")
    await enable(hass, entry, include_classbook=True)
    c = coordinator(hass, entry)
    asked = [r for _, r in server.calls if r.get("endpointName") == "get-entry-statistics"]
    assert {r["parameters"]["termId"] for r in asked} == {77}
    assert {r["parameters"]["student"]["id"] for r in asked} == {101, 202}
    counter = hass.states.get(eid(hass, "sensor", "schulmanager_classbook_entries_101"))
    assert counter.state == "1" and counter.attributes["by_type"] == {"Fehlverhalten": 1}
    assert not events  # the first successful fetch only seeds

    book.entries.append({"date": today().isoformat(), "text": "Neu", "teacher": {"abbreviation": "XY"}})
    await c.async_refresh()  # within the hour: not asked again
    assert len([r for _, r in server.calls if r.get("endpointName") == "get-entry-statistics"]) == len(asked)
    age(hass, entry)
    await c.async_refresh()
    await hass.async_block_till_done()
    assert sorted(e.data["student_id"] for e in events) == [101, 202]
    # The recorder keeps events: no names and no entry text in them.
    assert set(events[0].data) == {"student_id", "entry_id", "date", "type", "subject"}
    assert events[0].data["date"] == today().isoformat()
    assert hass.states.get(eid(hass, "sensor", "schulmanager_classbook_entries_101")).state == "2"
    calendar = eid(hass, "calendar", "schulmanager_classbook_101")
    found = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": calendar, "start_date_time": dt_util.now() - timedelta(days=10),
         "end_date_time": dt_util.now() + timedelta(days=1)},
        blocking=True, return_response=True,
    )
    assert {e["summary"] for e in found[calendar]["events"]} == {"Fehlverhalten · Mathe", "Fehlverhalten"}


async def test_absences_totals_and_graceful_skip(hass, server):
    server.handlers.update({"get-current-term": term, "get-student-absence-statistic": absence_days,
                            "get-statistics": statistics})
    entry = await add(hass)
    await enable(hass, entry, include_absences=True)
    request = next(r for _, r in server.calls if r.get("endpointName") == "get-student-absence-statistic")
    assert request["parameters"]["start"] == (today() - timedelta(days=100)).isoformat()
    state = hass.states.get(eid(hass, "sensor", "schulmanager_absences_101"))
    assert float(state.state) == 3
    assert state.attributes["state_counts"] == "days"
    assert {k: state.attributes[k] for k in ("excused_days", "unexcused_days", "absent_lessons",
                                              "excused_lessons", "unexcused_lessons", "total_lessons")} == {
        "excused_days": 2, "unexcused_days": 1, "absent_lessons": 6, "excused_lessons": 4,
        "unexcused_lessons": 2, "total_lessons": 60}
    assert [row["subject"] for row in state.attributes["by_subject"]] == ["Mathe"]


async def test_absences_without_day_totals_count_lessons(hass, server):
    # Seen live: a school that answers the lesson statistics but no day totals.
    server.handlers.update({"get-current-term": term, "get-statistics": statistics})
    server.failing.add("get-student-absence-statistic")
    entry = await add(hass)
    await enable(hass, entry, include_absences=True)
    state = hass.states.get(eid(hass, "sensor", "schulmanager_absences_101"))
    assert float(state.state) == 6
    assert state.attributes["state_counts"] == "lessons"
    assert state.attributes["absent_days"] is None and state.attributes["absent_lessons"] == 6


async def test_absences_keep_counting_days_after_a_failed_day_total(hass, server):
    server.handlers.update({"get-current-term": term, "get-student-absence-statistic": absence_days,
                            "get-statistics": statistics})
    entry = await add(hass)
    await enable(hass, entry, include_absences=True)
    sensor = eid(hass, "sensor", "schulmanager_absences_101")
    assert float(hass.states.get(sensor).state) == 3
    server.failing.add("get-student-absence-statistic")
    age(hass, entry)
    await coordinator(hass, entry).async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(sensor)
    assert state.state == "unknown"  # never switches to lessons in the same statistic
    assert state.attributes["state_counts"] is None and state.attributes["absent_lessons"] == 6


async def test_absences_unanswered_endpoints_are_skipped(hass, server):
    server.handlers["get-current-term"] = term
    server.blocked |= {"get-student-absence-statistic", "get-statistics"}
    entry = await add(hass)
    await enable(hass, entry, include_absences=True)
    c = coordinator(hass, entry)
    assert c.last_update_success
    assert c.data["sensitive"]["status"]["absences"] == {1: "access_denied", 2: "access_denied"}
    assert hass.states.get(eid(hass, "sensor", "schulmanager_absences_101")).state == "unavailable"


async def test_diagnostics_never_contain_sensitive_content(hass, server):
    server.handlers.update({"get-active-modules": active("classbook", "sick"), "poqa": sick_notes,
                            "get-unexcused-sick-notes": unexcused, "get-current-term": term,
                            "get-entry-statistics": Classbook(), "get-student-absence-statistic": absence_days,
                            "get-statistics": statistics})
    entry = await add(hass)
    await enable(hass, entry, include_sick_notes=True, include_classbook=True, include_absences=True)
    assert SECRET in json.dumps(coordinator(hass, entry).data["sensitive"], default=str)
    diagnostics = json.dumps(await async_get_config_entry_diagnostics(hass, entry), default=str)
    for word in (SECRET, "Eva", "Meier", "Mathe", "startDate", "start_date", "absent"):
        assert word not in diagnostics
    assert json.loads(diagnostics)["entry"]["options"]["include_classbook"] is True


async def test_teacher_timetable_on_own_device(hass, server):
    server.teachers[901] = [{"id": 55, "firstname": "Tina", "lastname": "Lehrer", "abbreviation": "TL", "email": "x"}]

    def lessons(uid, req):
        if "teacher" not in req["parameters"]:
            return None
        return [{"date": today().isoformat(), "classHour": {"id": 1, "number": "1"}, "type": "regularLesson",
                 "actualLesson": {"subject": {"name": "Physik", "abbreviation": "Ph"}, "room": {"name": "P1"},
                                  "teachers": []}},
                {"date": (today() + timedelta(days=1)).isoformat(), "classHour": {"id": 1, "number": "1"},
                 "type": "cancelledLesson", "actualLesson": {"subject": {"name": "Physik"}, "teachers": []}}]

    server.handlers["get-actual-lessons"] = lessons
    entry = await add(hass)
    teacher_calls = [(uid, r) for uid, r in server.calls if "teacher" in (r.get("parameters") or {})]
    assert {uid for uid, _ in teacher_calls} == {901}
    assert teacher_calls[0][1]["parameters"]["teacher"] == {"id": 55, "firstname": "Tina", "lastname": "Lehrer",
                                                             "abbreviation": "TL"}
    key = "teacher_1_55"
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, key), entry.entry_id)
    assert device is not None and device.model == "Teacher" and device.name == "Tina Lehrer"
    calendar = eid(hass, "calendar", f"schulmanager_schedule_{key}")
    found = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": calendar, "start_date_time": dt_util.start_of_local_day(),
         "end_date_time": dt_util.start_of_local_day() + timedelta(days=2)},
        blocking=True, return_response=True,
    )
    assert [e["summary"] for e in found[calendar]["events"]] == ["Physik", "❌ Physik"]
    for sensor in ("lesson_current", "lesson_next"):
        assert hass.states.get(eid(hass, "sensor", f"schulmanager_{sensor}_{key}")) is not None
    # The student schedules are unchanged by the teacher.
    assert coordinator(hass, entry).data["students"][101]["schedule"][0]["subject"] == "Mathe"


async def test_parent_account_unchanged(hass, server):
    entry = await add(hass)
    assert not [r for _, r in server.calls if "teacher" in (r.get("parameters") or {})]
    assert not [d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id) if d.model == "Teacher"]
    assert per_student_calls(server)  # the helper below sees a parent's per-child requests


# --- teacher-only accounts (no children on the account) --------------------

TEACHER = {"id": 55, "firstname": "Tina", "lastname": "Lehrer", "abbreviation": "TL"}


def teacher_only(server):
    server.users, server.students[901], server.teachers[901] = (901,), None, [dict(TEACHER)]


def per_student_calls(server):
    """Requests with a student as a key anywhere: student, studentId, nested filters."""
    def keys(value):
        if isinstance(value, dict):
            return set(value) | {k for v in value.values() for k in keys(v)}
        if isinstance(value, list):
            return {k for v in value for k in keys(v)}
        return set()
    return [r for _, r in server.calls if {k for k in keys(r) if k.lower().startswith("student")}]


def meeting_calls(server):
    return [r for _, r in server.calls if r.get("moduleName") in ("meetings", "parenttalks", "conferences")]


def assert_teacher_entities(hass, entry, server):
    assert entry.state is ConfigEntryState.LOADED
    data = coordinator(hass, entry).data
    assert data["students"] == {} and "teacher_1_55" in data["teachers"]
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "teacher_1_55"), entry.entry_id)
    assert device is not None and device.model == "Teacher"
    assert hass.states.get(eid(hass, "calendar", "schulmanager_schedule_teacher_1_55")) is not None
    for sensor in ("lesson_current", "lesson_next"):
        assert hass.states.get(eid(hass, "sensor", f"schulmanager_{sensor}_teacher_1_55")) is not None
    assert [r["parameters"]["teacher"]["id"] for _, r in server.calls if "teacher" in (r.get("parameters") or {})]
    assert not per_student_calls(server) and not meeting_calls(server)


async def test_teacher_only_account_via_password(hass, server):
    teacher_only(server)
    entry = await add(hass)
    assert entry.data["schools"][0]["id"] == 1
    assert_teacher_entities(hass, entry, server)
    # Later refreshes read the timetable again (no stale-data short cut without children).
    teacher_reads = len([r for _, r in server.calls if "teacher" in (r.get("parameters") or {})])
    await coordinator(hass, entry).async_refresh()
    assert len([r for _, r in server.calls if "teacher" in (r.get("parameters") or {})]) > teacher_reads
    assert coordinator(hass, entry).last_update_success
    # A restart sets the entry up again from the stored data.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_teacher_entities(hass, entry, server)


async def test_teacher_only_account_via_sso(hass, server):
    teacher_only(server)
    entry = await add_sso(hass, server)
    assert_teacher_entities(hass, entry, server)
    assert not any(b.get("password") for b in server.logins)


async def test_account_without_children_or_teachers_is_refused(hass, server):
    server.users, server.students[901] = (901,), None
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "credentials"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"email": "a@example.com", "password": "old"})
    assert result["step_id"] == "credentials" and result["errors"] == {"base": "no_students"}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_account_without_children_or_teachers_is_refused_via_sso(hass, server):
    server.users, server.students[901] = (901,), None
    server.devices[DEVICE["id"]] = 901
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "sso"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"school": "schule"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"school_id": "1"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"url": address(DEVICE)})
    assert result["step_id"] == "sso_url" and result["errors"] == {"base": "no_students"}
    assert not hass.config_entries.async_entries(DOMAIN)
