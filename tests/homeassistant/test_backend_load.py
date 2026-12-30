"""How many requests the integration sends to Schulmanager in a day.

Simulates 24 hours of 15-minute refreshes against the test server, for one school
with one child, and counts the requests (one entry of an ``/api/calls`` body) and
the HTTP POSTs. The ceilings guard against a change that quietly multiplies the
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

from test_http import add, server  # noqa: F401  (fixture)
from test_sensitive import Classbook, absence_days, active, enable, sick_notes, statistics, term, unexcused

SCHOOL = 901  # the simulated server has two schools; the numbers are for one
ALL_ON = dict(include_homework=True, include_exams=True, include_letters=True, include_messages=True,
              include_grades=True, include_classbook=True, include_absences=True, include_sick_notes=True)
# scenario -> (options, ceiling for requests per day, ceiling for HTTP POSTs per day), one school
SCENARIOS = {
    "defaults": ({}, 900, 770),
    "all_on_without_grades": ({**ALL_ON, "include_grades": False}, 1100, 900),
    "all_on": (ALL_ON, 1600, 1080),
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
    entry = await add(hass)
    if options:
        await enable(hass, entry, **options)
    await hass.async_block_till_done()
    start_requests = len(server.calls)
    start_posts = len(aioclient_mock.mock_calls)

    per_refresh = []
    for _ in range(96):  # 24 hours
        before = sum(1 for uid, _ in server.calls if uid == SCHOOL)
        freezer.tick(timedelta(minutes=15))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        per_refresh.append(sum(1 for uid, _ in server.calls if uid == SCHOOL) - before)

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
