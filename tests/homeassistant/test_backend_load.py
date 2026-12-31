"""How many requests the integration sends to Schulmanager in a day.

Simulates 24 hours (from 06:00, so one night is included) on the coordinator's own
schedule against the test server, for one school with one child, and counts the
requests (one entry of an ``/api/calls`` body) and the HTTP POSTs. The ceilings guard against a change that quietly multiplies the
load; documentation/Backend_Load.md explains the numbers. Run with ``-s`` to print
them.

Logins are not counted here: the simulated token has no expiry, so the client
assumes one hour, which says nothing about real tokens.
"""
from collections import Counter
from datetime import timedelta
import json

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.schulmanager_online.coordinator import refresh_interval
from test_http import add, server  # noqa: F401  (fixture)
from test_sensitive import Classbook, absence_days, active, enable, sick_notes, statistics, term, unexcused

SCHOOL = 901  # the simulated server has two schools; the numbers are for one
ALL_ON = dict(include_homework=True, include_exams=True, include_letters=True, include_messages=True,
              include_grades=True, include_classbook=True, include_absences=True, include_sick_notes=True)
# scenario -> (options, ceiling for requests per day, ceiling for HTTP POSTs per day), one school
SCENARIOS = {
    "defaults": ({}, 530, 190),
    "all_on_without_grades": ({**ALL_ON, "include_grades": False}, 715, 295),
    "all_on": (ALL_ON, 1110, 375),
}


def _uid(call):
    headers = call[3] or {}
    token = headers.get("Authorization", "")
    return int(token.removeprefix("Bearer tok")) if token.startswith("Bearer tok") else None


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_requests_per_day(hass, server, aioclient_mock, freezer, scenario):  # noqa: F811
    options, max_requests, max_posts = SCENARIOS[scenario]
    server.handlers.update({"get-active-modules": active("classbook", "sick"), "poqa": sick_notes,
                            "get-unexcused-sick-notes": unexcused, "get-current-term": term,
                            "get-student-absence-statistic": absence_days, "get-statistics": statistics,
                            "get-entry-statistics": Classbook(), "get-letters": lambda uid, req: []})
    # A fixed start (a school day, 06:00 local time) so the day always holds one night.
    freezer.move_to(dt_util.as_utc(dt_util.parse_datetime("2027-01-11T06:00:00").replace(tzinfo=dt_util.get_default_time_zone())))
    entry = await add(hass)
    if options:
        await enable(hass, entry, **options)
    await hass.async_block_till_done()
    start_requests = len(server.calls)
    start_posts = len(aioclient_mock.mock_calls)

    per_refresh = []
    end = dt_util.utcnow() + timedelta(hours=24)
    while dt_util.utcnow() < end:  # the coordinator's own schedule, minute by minute
        before = sum(1 for uid, _ in server.calls if uid == SCHOOL)
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        # The refresh runs as a background task: wait for it, so it ends in this minute.
        await hass.async_block_till_done(wait_background_tasks=True)
        if (sent := sum(1 for uid, _ in server.calls if uid == SCHOOL) - before):
            per_refresh.append(sent)

    requests = [req for uid, req in server.calls[start_requests:] if uid == SCHOOL]
    posts = [call for call in aioclient_mock.mock_calls[start_posts:]
             if str(call[1]).endswith("/api/calls") and _uid(call) == SCHOOL]
    endpoints = Counter(req.get("endpointName") for req in requests)
    print("BACKEND_LOAD " + json.dumps({
        "scenario": scenario, "requests_per_day": len(requests), "posts_per_day": len(posts),
        "requests_per_refresh": dict(sorted(Counter(per_refresh).items())),
        "per_endpoint": dict(endpoints.most_common())}))

    assert len(requests) <= max_requests
    assert len(posts) <= max_posts
    assert max(per_refresh) <= 40  # no refresh sends a burst
    assert len(per_refresh) <= 75  # 64 by day (06:00-22:00) and 8 at night


@pytest.mark.parametrize(
    ("local", "minutes"),
    [("12:00", 15), ("21:59", 15), ("22:00", 60), ("02:30", 60), ("05:30", 30), ("05:50", 15), ("06:00", 15)],
)
def test_refresh_interval_by_day_and_night(local, minutes):
    now = dt_util.parse_datetime(f"2027-01-11T{local}:00").replace(tzinfo=dt_util.get_default_time_zone())
    assert refresh_interval(now) == timedelta(minutes=minutes)
