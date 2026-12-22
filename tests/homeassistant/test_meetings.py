"""Parent-teacher meetings and learning units against the simulated server (synthetic data)."""
from datetime import timedelta

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from test_http import add, coordinator, server  # noqa: F401  fixture

DOMAIN = "schulmanager_online"
MEETING_MODULES = [{"name": n} for n in ("classbook", "meetings", "parenttalks", "conferences")]


def iso(moment):
    return moment.astimezone(dt_util.UTC).isoformat().replace("+00:00", "Z")


def entity_id(hass, platform, unique_id):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)


def meetings(hass, entry):
    return hass.data[DOMAIN][entry.entry_id]["meetings"]


def answers(now):
    soon, later = now + timedelta(days=3), now + timedelta(days=10)
    return {
        ("meetings", "get-booked-meetings"): [
            {"id": 1, "date": soon.date().isoformat(), "startTime": "16:30", "studentId": 101,
             "teacher": {"firstname": "Eva", "lastname": "Lehrer"}},
            {"id": 2, "start": iso(now + timedelta(days=1)), "studentId": 101, "cancelled": True},
        ],
        ("parenttalks", "poqa"): [{
            "id": 1, "label": "Elternsprechtag", "appointmentLength": 10,
            "inscriptionStart": iso(now - timedelta(days=5)), "inscriptionEnd": iso(now + timedelta(days=2)),
            "start": iso(later), "end": iso(later + timedelta(hours=4)),
            "appointments": [
                {"id": 11, "start": iso(later), "studentId": 101, "cancelled": False},
                {"id": 12, "start": iso(later + timedelta(minutes=10)), "studentId": 202, "cancelled": False},
                {"id": 13, "start": iso(now + timedelta(days=2)), "studentId": 202, "cancelled": True},
            ],
        }],
        ("conferences", "get-upcoming-conferences"): [
            {"id": 7, "name": "Schulkonferenz", "start": iso(now + timedelta(days=20))},
            {"id": 8, "title": "no date"},
        ],
    }


async def test_no_meeting_entities_when_the_school_lacks_the_modules(hass, server):
    entry = await add(hass)
    assert entity_id(hass, "calendar", "schulmanager_parent_teacher_meetings_101") is None
    assert entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_101") is None
    # Not in the known module list: asked once per school as a probe, which delivered nothing.
    probed = [s[0] for s in server.seen if s[0] in ("meetings", "parenttalks", "conferences", "learning")]
    assert sorted(probed) == ["conferences", "conferences", "meetings", "meetings", "parenttalks", "parenttalks"]
    assert meetings(hass, entry).source_states(1) == {
        "meetings": "not_active", "parenttalks": "not_active", "conferences": "not_active"}


async def test_calendar_and_next_meeting_per_student(hass, server):
    now = dt_util.now()
    server.modules = MEETING_MODULES
    server.answers.update(answers(now))
    await add(hass)
    logins = len(server.logins)

    anna = hass.states.get(entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_101"))
    ben = hass.states.get(entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_202"))
    zone = dt_util.get_default_time_zone()
    first = dt_util.parse_datetime(f"{(now + timedelta(days=3)).date().isoformat()}T16:30:00").replace(tzinfo=zone)
    assert dt_util.parse_datetime(anna.state) == first
    # Anna: booked meeting, her parent-talk appointment, the general conference.
    assert anna.attributes["count"] == 3
    assert anna.attributes["next_teacher"] == "Eva Lehrer"
    assert anna.attributes["booking_open"] is True
    assert anna.attributes["booking_label"] == "Elternsprechtag"
    assert anna.attributes["booking_until"]
    assert [m["kind"] for m in anna.attributes["meetings"]] == ["meeting", "parent_talk", "conference"]
    # Ben: his own appointment (the cancelled one is left out) and the conference.
    assert ben.attributes["count"] == 2
    assert [m["summary"] for m in ben.attributes["meetings"]] == ["Elternsprechtag", "Schulkonferenz"]

    calendar_id = entity_id(hass, "calendar", "schulmanager_parent_teacher_meetings_101")
    result = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": calendar_id, "start_date_time": now, "end_date_time": now + timedelta(days=30)},
        blocking=True, return_response=True,
    )
    summaries = [e["summary"] for e in result[calendar_id]["events"]]
    assert summaries == ["Eva Lehrer", "Elternsprechtag", "Schulkonferenz"]
    assert hass.states.get(calendar_id).attributes["message"] == "Eva Lehrer"

    # Exactly the web client's parent-talk query; no login was spent on these reads.
    poqa = next(p for m, n, p in server.seen if m == "parenttalks")
    query = poqa["action"]["parameters"][0]
    assert poqa["action"]["model"] == "modules/parenttalks/round" and poqa["action"]["action"] == "findAll"
    assert query["include"][0]["attributes"] == ["id", "start", "end", "cancelled", "teacherId", "studentId"]
    assert query["where"]["end"]["$gte"].endswith("Z")
    assert len(server.logins) == logins


async def test_refused_part_is_skipped_for_six_hours(hass, server):
    server.modules = MEETING_MODULES
    server.answers.update(answers(dt_util.now()))
    server.blocked = {"get-booked-meetings"}
    entry = await add(hass)
    data = meetings(hass, entry)
    assert data.source_states(1)["meetings"] == "refused"
    assert data.source_states(1)["parenttalks"] == "ok"
    anna = hass.states.get(entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_101"))
    assert anna.attributes["count"] == 2  # the rest still arrives

    server.seen.clear(); server.blocked = set()
    await data.async_refresh(force=True)
    names = [n for _, n, _ in server.seen]
    assert "get-booked-meetings" not in names and "get-upcoming-conferences" in names
    assert data.source_states(1)["meetings"] == "refused"
    # The main refresh is unaffected.
    await coordinator(hass, entry).async_refresh()
    assert coordinator(hass, entry).last_update_success


async def test_nested_401_keeps_meetings_and_allows_the_next_refresh(hass, server):
    now = dt_util.now()
    server.modules = MEETING_MODULES
    server.answers.update(answers(now))
    entry = await add(hass)
    data = meetings(hass, entry)
    before = data.appointments(1, 101)
    assert before and len(before) == 3
    logins = len(server.logins)

    # The simulated server returns HTTP 200 with a 401 for each result of school 1.
    server.expired.add(901)
    await data.async_refresh(force=True)

    assert data.appointments(1, 101) == before
    assert data.source_states(1)["meetings"] == "error"
    assert data.source_states(2)["meetings"] == "ok"
    assert len(server.logins) == logins

    server.expired.remove(901)
    server.calls.clear()
    server.answers[("meetings", "get-booked-meetings")] = []
    await data.async_refresh(force=True)

    assert any(uid == 901 and request["endpointName"] == "get-booked-meetings" for uid, request in server.calls)
    assert data.source_states(1)["meetings"] == "ok"
    assert data.appointments(1, 101) == before[1:]
    assert len(server.logins) == logins


async def test_odd_answer_keeps_previous_data_and_never_breaks(hass, server):
    server.modules = MEETING_MODULES
    server.answers.update(answers(dt_util.now()))
    entry = await add(hass)
    data = meetings(hass, entry)
    sensor_id = entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_101")
    before = hass.states.get(sensor_id).state

    server.answers[("meetings", "get-booked-meetings")] = {"unexpected": True}
    server.failing = {"get-upcoming-conferences"}
    await data.async_refresh(force=True)
    await hass.async_block_till_done()
    assert data.source_states(1)["meetings"] == "error"
    assert data.source_states(1)["conferences"] == "error"
    state = hass.states.get(sensor_id)
    assert state.state == before and state.attributes["count"] == 3
    await coordinator(hass, entry).async_refresh()
    assert coordinator(hass, entry).last_update_success


async def test_learning_is_opt_in_and_never_opens_a_unit(hass, server):
    server.modules = [{"name": "classbook"}, {"name": "learning"}]
    server.answers[("learning", "get-learning-courses")] = [{"id": 5, "name": "Biologie"}, {"id": 6, "name": "Chemie"}]
    server.answers[("learning", "get-new-learning-units-by-course")] = {"5": [{"id": 1}, {"id": 2}], "6": []}
    entry = await add(hass)
    assert entity_id(hass, "sensor", "schulmanager_new_learning_units_101") is None
    assert not [s for s in server.seen if s[0] == "learning"]

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    keys = {str(k): k for k in flow["data_schema"].schema}
    assert keys["include_learning"].default() is False
    await hass.config_entries.options.async_configure(flow["flow_id"], {"include_learning": True})
    await hass.async_block_till_done()

    state = hass.states.get(entity_id(hass, "sensor", "schulmanager_new_learning_units_101"))
    assert state.state == "2"
    assert state.attributes["courses"] == [{"course": "Biologie", "count": 2}]
    learning = [(n, p) for m, n, p in server.seen if m == "learning"]
    assert {n for n, _ in learning} == {"get-learning-courses", "get-new-learning-units-by-course"}
    assert {p["student"]["id"] for _, p in learning} == {101, 202}
    # No meetings modules at this school: no meeting entities.
    assert entity_id(hass, "sensor", "schulmanager_next_parent_teacher_meeting_101") is None
