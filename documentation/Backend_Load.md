# Load on the Schulmanager backend

How many requests one installation sends to Schulmanager Online, how that was
measured, and what is not known. First measured on 2026-12-30 with version 2.1.0;
version 2.2.0 lowered the load (2026-12-31).

## How it was measured

`tests/homeassistant/test_backend_load.py` simulates 24 hours from 06:00 (so one
night is included) on the coordinator's own schedule against the test server, for
one school with one child, and counts:

- **requests**: one entry in the `requests` list of a `POST /api/calls` body, i.e.
  one endpoint the server has to answer;
- **HTTP POSTs** to `/api/calls` (several requests can share one POST).

The first load after setup is left out (about 30 requests per school). The test
fails if a change raises the numbers above its ceilings, so the figures below stay
true or the test has to be changed on purpose. Run it with
`pytest -s tests/homeassistant/test_backend_load.py` to print them.

This is a simulation: it counts what the integration asks for, not what the real
server does with it. n = 1 simulated day per scenario.

## Result: one school, one child, one day

| Options | Requests a day (2.1.0 → 2.2.0) | HTTP POSTs a day (2.1.0 → 2.2.0) |
| --- | --- | --- |
| Defaults | about 820 → about 480 | about 700 → about 170 |
| All on except grades | about 985 → about 650 | about 790 → about 265 |
| All on, grades too | about 1470 → about 1010 | about 985 → about 340 |

With the defaults that is now on average one request every 3 minutes, in about
2 POSTs per refresh. The counts differ by a few between runs, because the hourly
and two-hourly sources fall into different refreshes.

Each additional school of the same account adds the same again (the simulated
server has two schools, and both get the same requests). A second child at the same
school was not measured.

## What 2.2.0 changed

1. **Fewer refreshes at night.** From 22:00 to 06:00 local time the integration
   refreshes hourly instead of every 15 minutes; the last night refresh is timed so
   the first day refresh comes at 06:00, or at most 15 minutes after it. 72
   refreshes a day instead of 96.
   (`coordinator.py`, `refresh_interval`; `const.py`, `NIGHT_*`.)
2. **Rarely changing data once a day.** Lesson times (`get-class-hours`) are fetched
   once per school and day, and again after a restart (`CLASS_HOURS_TTL`). The
   `user-can-get-notifications` request that aioschulmanager sent with every letter
   fetch is gone (aioschulmanager 0.3.0); its answer was never used.
3. **One POST per round.** The requests of a refresh start together, and
   aioschulmanager 0.3.0 (`batched()`) sends those of one school in one POST: the
   timetable, letters, unread letters and message count first, then homework and
   exams (they wait for the timetable, so a connection outage does not queue more
   timeouts). Each request still succeeds or fails on its own. A POST the server
   refuses as a whole with 403 or another 4xx (except 401, 408 and 429) is sent
   again one request at a time; a server error, timeout or rate limit is not, so an
   outage never leads to more POSTs. Students of the same school share one read of
   the lesson times and of the module list.
   Only one login runs at a time, so a session that expired during a round leads
   to one login, not one per request.

Every 15 minutes by day (defaults): timetable (`get-actual-lessons`, current week
and the lookahead weeks in one request), homework, exams, letters, unread letters
and the new-message count.

Less often:

| What | Interval | Where |
| --- | --- | --- |
| Lesson times | once a day | `const.py`, `CLASS_HOURS_TTL` |
| Active modules and school settings | 1 hour | `coordinator.py`, `MODULE_STATUS_TTL` |
| Class book, absences, sick notes | 1 hour | `sensitive.py`, `FETCH_INTERVAL` |
| Parent-teacher meetings | 2 hours | `meetings.py`, `REFRESH_INTERVAL` |
| School calendar | 4 hours | `school_calendar.py`, `REFRESH_INTERVAL` |
| Manual refresh action | at most once per 5 minutes | `manual_refresh.py`, `COOLDOWN_SECONDS` |

After a refusal (403 or a module the school does not offer) the class book,
absences, sick notes and meetings wait 6 hours before asking again; a school that
no longer lists the account is probed once a day.

## All installations together

The Home Assistant analytics listed 17 installations of this integration's
versions on 2026-12-30 (only installations that send analytics are counted, so the
real number is higher, by an unknown factor). With 2.2.0, 17 × 170 POSTs is about
2 900 POSTs a day. Even 500 installations would be about one POST a second.
Assumption, not measured: that is small next to the traffic of the Schulmanager app
and web client, which serve whole schools.

The more realistic risk is per account, not overload: a server may limit or flag
an account that polls around the clock. No such limit is documented, and no
refusal for it (HTTP 429) has been seen, but that only says it has not happened.

## Not known

- **Logins.** The real token's lifetime decides how often the integration logs in
  again. The client renews tokens the server hands back in `x-new-bearer-token`;
  how often a real installation still logs in has not been counted. The simulated
  token has no expiry, so the test does not count logins.
- **Rate limits** of the real server, and what each request costs it.
- Whether the real server treats a shared POST exactly like separate ones. The web
  client sends shared POSTs, and aioschulmanager falls back to single requests when
  a shared POST is refused, but this was not observed live before the release.
- Whether the official app polls more or less often.
