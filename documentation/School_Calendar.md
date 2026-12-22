# School calendar, holidays and week plan

Added in 2.0.0-beta.2. This page covers the **School Calendar**, the binary
sensors **School Today**, **Holiday** and **Schedule Changed**, the **Refresh**
button, deleting homework from the to-do list, the `get_schedule` action and the
option to exclude subjects.

## Evidence

> **The calendar API is unverified against the live server.** Nothing on this
> page was tested with a real Schulmanager account. The request and the answer
> shape come from another integration's documentation and code
> ([MichelFR/ha-schulmanager-online](https://github.com/MichelFR/ha-schulmanager-online),
> `docs/api.md` and `api.py`), which describe the web client. All tests use
> synthetic answers in that shape.

| Finding | Class |
| --- | --- |
| Module `calendar`, endpoint `get-events-for-user` with `{start, end, includeHolidays: true}` | Third-party documentation, unconfirmed |
| Endpoint `get-event-categories` (`{}`) returns `[{id, name, ...}]` | Third-party documentation, unconfirmed |
| Answer `{nonRecurringEvents: [...], recurringEvents: [...]}`; event fields `id, summary, start, end, allDay, description, location, categoryId` | Third-party documentation, unconfirmed |
| Holidays have category ID `-1` (the web client adds that category itself) | Third-party documentation, unconfirmed |
| All-day events arrive as UTC midnight, their end is inclusive | Third-party documentation, unconfirmed. The real shape is **unverified**: a boundary at exactly 00:00 UTC is read as that UTC date; any other time (e.g. local midnight sent as `23:00Z`) is converted to Home Assistant's time zone and its local date is used |
| Recurrence `{frequency: Daily/Weekly/Monthly/Yearly, interval, start, end, monthday?, weekday? (0 = Sunday), weekdayInMonth?}` | Third-party documentation, unconfirmed |

## How the calendar is fetched

- At most **every four hours per school**, not with the 15-minute refresh. The
  first fetch runs in the background after setup.
- Range: 31 days back to 200 days ahead. Recurring events are expanded inside
  that range only.
- The request uses the school's **current session and never signs in**. Without
  a valid session (for example right before the token is renewed) it is skipped
  and tried again at the next interval.
- A refused request (401/403 or another module status), an HTTP error, a
  timeout or an answer in an unknown shape is **not an error** of the
  integration: it is logged at debug level and the school simply has no
  calendar data. The 15-minute refresh is never affected.
- After a failure the previous calendar data is kept for up to two days.

## Entities per student

| Entity | Meaning |
| --- | --- |
| Calendar **School Calendar** | Events and holidays of the student's school. Not created when the school's module list is known and does not name `calendar`; such a school is still asked at most once every 24 hours, and when it answers with events the entry is reloaded once and the calendar appears. Unavailable while there is no calendar data; a failed timetable refresh does not make it unavailable. All-day events get an exclusive end (one day after the API's inclusive end). Timed events are shown in Home Assistant's time zone. |
| Binary sensor **School Today** | On when today has at least one lesson that takes place (not free, not cancelled). Attributes `lessons`, `cancelled`. Uses the timetable only. |
| Binary sensor **Holiday** | On when today lies within a holiday (category `-1`) of the school calendar. Created like the school calendar. **Unavailable** without calendar data (not after a failed timetable refresh), so "no holiday" is never a guess. Attributes `holiday`, `holiday_end`, `next_holiday`, `next_holiday_start`. |
| Binary sensor **Schedule Changed** | On when a lesson today, or on a day up to and including the next school day, is changed (substitution, changed, special, room/teacher change) or cancelled. A day whose lessons are all cancelled lies before the next school day and is included. The `changes` list is **not recorded** in the history database; `count` and `cancelled` are. |
| Button **Refresh** (account device) | Same as the `refresh` action, sharing its cooldown of one manual refresh per five minutes. It refreshes the timetable and modules, not the school calendar. |

## Recurrence

Supported: `Daily`, `Weekly`, `Monthly` by day of month or by "nth weekday of
the month" (`weekday` 0 = Sunday as in JavaScript, `weekdayInMonth` 1 to 5; a
negative value counts from the end of the month, which is an assumption), and
`Yearly`, each with `interval` and an optional `end`. A monthly date that does
not exist (the 31st in a 30-day month, 29 February) is skipped. Timed series
keep their local wall-clock time across daylight-saving changes (assumption:
the web client computes in local time).

Skipped because unclear: unknown frequencies (the event is left out),
exceptions or cancelled single occurrences (no field is documented), and series
without a `start`.

## Homework to-do list: delete and completion time

- Ticking off an item stores the time; it is shown as the item's `completed`
  time (`todo.get_items` returns it).
- **Delete** hides an item permanently in Home Assistant, even though
  Schulmanager keeps listing it. Nothing is sent to the school. A deleted item is
  forgotten after a year.
- Store version 1.2. Items ticked off before this version count as completed at
  the time of the update.
- Blueprint `blueprints/automation/schulmanager_online/cleanup_homework.yaml`
  deletes, once a day, items completed more than N days ago (default 14).

## `schulmanager_online.get_schedule`

Response-only action. It returns the timetable the integration already has and
never calls Schulmanager. Optional fields: `config_entry_id`, `student_id`.

The format is the `get_schedule` contract (schema version 1) that the
[Stundenplan Suite](https://github.com/fabel-smith/stundenplan-suite)
(`schulmanager_schedule.py`) reads:

```yaml
schema_version: 1
source: schulmanager_online
students:
  - config_entry_id: "…"
    student_id: "101"
    name: Anna Test
    school: Schule 1
    role: student
    status: ok            # ok, stale (last refresh failed) or unavailable
    fetched_at: "2026-12-22T09:30:00+01:00"
    range: {start: "2026-12-21", end: "2027-01-03"}   # Monday + lookahead weeks
    periods: [{period: "1", start: "07:30", end: "08:15"}]
    days:
      - date: "2026-12-22"
        loaded: true
        lessons:
          - id: "2026-12-22-18344522"
            date: "2026-12-22"
            period: "1"
            start: "2026-12-22T07:30:00+01:00"
            end: "2026-12-22T08:15:00+01:00"
            subject: M
            subject_full: Mathematik
            subject_label: ""
            group: null
            course_id: "7621162"
            teachers: [Mu]
            rooms: ["101"]
            kind: lesson        # lesson, event (unknown for other types)
            status: scheduled   # scheduled, changed, cancelled
            changes: []         # cancellation, substitution, special, subject, teacher, room
            notes: []
            original: null      # {subject, subject_full, teachers, rooms} for changed lessons
            source_type: regularLesson
```

Free hours are left out. `course_id` is the lesson's `courseId` from the
timetable answer.

**Compatibility with the Stundenplan Suite (verified by reading its code,
version in our survey):** the suite calls the action `schulmanager.get_schedule`
of the integration with the domain `schulmanager` and checks
`source == "schulmanager"`. Both are fixed in the suite. It therefore does not
read this integration's action yet; it needs to accept the domain
`schulmanager_online` (see issue #10). A local test passed our response through
the suite's own parser (`normalize_schedule`) with only that constant changed,
without issues reported. Until then the suite's older calendar/sensor
connection is the way to use it.

## Excluding subjects

Option **Exclude subjects from the schedule** (Configure dialog): a
comma-separated list of subject abbreviations or names, case-insensitive (for
example `Ku, Mu`). The lessons are removed centrally while the timetable is
processed, so all timetable sensors, the lessons calendar, the binary sensors
and `get_schedule` leave them out; a removed lesson may then show as a free
period. A cancelled lesson without a current subject is matched by its original
subject. It does not distinguish parallel courses of the same subject.
