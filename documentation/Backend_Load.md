# Load on the Schulmanager backend

How many requests one installation sends to Schulmanager Online, how that was
measured, and what is not known. Measured on 2026-12-30 with version 2.1.0.

## How it was measured

`tests/homeassistant/test_backend_load.py` simulates 24 hours (96 refreshes, one
every 15 minutes) against the test server, for one school with one child, and
counts:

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

| Options | Requests a day | HTTP POSTs a day | Requests per refresh |
| --- | --- | --- | --- |
| Defaults | about 820 | about 700 | 8, and 10 once an hour |
| All on except grades | about 985 | about 790 | 8, and 17 once an hour |
| All on, grades too | about 1470 | about 985 | 13, and 22 once an hour |

The counts differ by a few between runs, because the meetings and school-calendar
refreshes (every 2 and 4 hours) fall into different refreshes.

With the defaults that is on average one request every 105 seconds, and one HTTP
POST every 2 minutes. Each additional school of the same account adds the same
again (the simulated server has two schools, and both get the same requests). A
second child at the same school was not measured.

Every 15 minutes (defaults): timetable (`get-actual-lessons`, current week and
the lookahead weeks in one request), lesson times (`get-class-hours`),
homework, exams, letters, unread letters, new-message count, and
`user-can-get-notifications`.

Less often:

| What | Interval | Where |
| --- | --- | --- |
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
real number is higher, by an unknown factor). 17 × 700 POSTs is about 12 000 POSTs
a day, on average one every 7 seconds across all of them. Even 500 installations
would be about 4 POSTs a second. Assumption, not measured: that is small next to
the traffic of the Schulmanager app and web client, which serve whole schools.

The more realistic risk is per account, not overload: a server may limit or flag
an account that polls around the clock. No such limit is documented, and no
refusal for it (HTTP 429) has been seen, but that only says it has not happened.

## Not known

- **Logins.** The real token's lifetime decides how often the integration logs in
  again. The client renews tokens the server hands back in `x-new-bearer-token`;
  how often a real installation still logs in has not been counted. The simulated
  token has no expiry, so the test does not count logins.
- **Rate limits** of the real server, and what each request costs it.
- Whether the official app polls more or less often.

## Ways to lower the load, if needed

Not done; each would need its own change and tests.

1. **Send a refresh's requests in one POST.** The API takes a list of requests per
   POST (the integration already sends some together). Today most requests go in
   their own POST:
   about 7 POSTs per refresh would become 1 or 2. The number of requests stays.
2. **Ask for rarely changing data less often.** Lesson times (`get-class-hours`)
   and `user-can-get-notifications` are asked every 15 minutes; once a day would
   save about 190 requests a day (about a quarter with the defaults).
3. **Poll less at night and in the holidays**, for example hourly between 22:00 and
   06:00: about a quarter fewer requests. Homework or letters sent at night would
   then arrive up to an hour later.
