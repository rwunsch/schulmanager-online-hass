# Sensors and timetable attributes

This reference describes the sensor platform of version 2.0.
There are **eleven timetable sensors**, plus **four homework** and **four exam
sensors when enabled**, per student. Experimental grade averages are optional.
The coordinator polls every **15 minutes** by day and hourly from 22:00 to 06:00
(local time); there are no separate five-minute polling schedules for individual
sensors. See [Backend_Load.md](Backend_Load.md).

Entity IDs are assigned by Home Assistant and can retain older names or user
renames. Select the actual entities under **Settings → Devices & services →
Schulmanager Online**. Examples below use placeholders. Unique IDs use the
student ID, preserving entity identity across student display-name changes.

## Sensor overview

| Sensor | State / detail attributes |
| --- | --- |
| Current Lesson | Subject/room or `No current lesson`; current lesson fields |
| Next Lesson | Subject/start time or `No upcoming lessons`; next lesson fields |
| Lessons Today | Timetable row count excluding generated gaps; `lessons`, `total_lessons`, `free_hours`, `lessons_by_hour`, subjects, teachers, change count |
| Lessons Tomorrow | Same count and attributes for the next calendar day |
| Lessons Next School Day | Summary and lesson attributes for the next day with an active lesson or school event, searched up to seven days ahead |
| Changes Today | Change count and details supplied by the current timetable |
| Lessons This Week | Week summary; `lessons`, `total_lessons`, `free_hours`, `lessons_by_day`, subjects, teachers |
| Lessons Next Week | Separate lesson, event and cancellation summary; occupied-period attributes below |
| Changes Detected | Change summary; `has_changes`, `change_count`, `changes` |
| Homework Due Today / Tomorrow | Count of items **dated** today / tomorrow and their `homework` entries. The date is the lesson date, not a due date |
| Homework Overdue | `unknown`: Schulmanager sends no due date and no completion state, so nothing can be overdue. Attribute `reason` says why |
| Homework Upcoming | Items dated in the next seven days after today; count and `homework` entries |
| Homework Overview | Count of all items; `by_date` groups (newest day first, last 28 days and everything ahead, at most 100 items), `truncated`. Not stored in the recorder database |
| Grades Overall Average / Grades Average per subject | Unweighted mean of the 1–6 grades (the integration's own calculation, `average_type: unweighted`, `official_average: false`); stays the state when the school does not release averages; `average_released: false` says so |
| Grades Overview | Count of single grades of the selected period; `subjects` grouped by subject with single grades (`date`, `value`, `kind`, `block`, `type`, `weighting`), final grades and the unweighted `average`. Not stored in the recorder database |
| Exams Today / This Week / Next Week / Upcoming | Count and `exams` entries; upcoming covers the next 30 days |
| School Status | Traffic light `red`, `yellow` or `green` (enum, translated), attribute `reasons`; rule below |
| Last Fetch (account device, diagnostic) | Time of the last successful refresh; one attribute per source and `failing`; see below |

Current Lesson and Next Lesson skip generated gaps and cancellations. A day
with only cancellations is skipped when finding the next school day. Scheduled
weekend events can qualify. Daily counts still include cancellation rows, events
and repeated period rows. Generated gaps remain in the `lessons` attribute
and are counted separately in `free_hours`. The next-week occupied-period summary is deliberately
more specific than the generic daily/this-week counters. For dashboard attendance
summaries, filter by lesson type and apply the intended period de-duplication.

## School status (traffic light)

One sensor per student, on the student's device. It reads only data the other
sensors already have and sends no request. The state is the worst level that applies;
`reasons` lists every reason found, in this order:

| Reason | Level | Condition |
| --- | --- | --- |
| `exam_today` | red | An exam is dated today |
| `exam_tomorrow` | red | An exam is dated tomorrow |
| `changes_today` | red | "Changes Today" is above 0: a lesson today is substituted, changed or cancelled |
| `homework_tomorrow` | yellow | Homework is dated tomorrow (the same items as "Homework Due Tomorrow") |
| `exam_soon` | yellow | An exam is dated in 2 or 3 days |

No reason: `green`. Exams in the past, exams without a valid date and homework of
other days do not count. A module that is switched off in the options, or that never
delivered data, adds no reason, so `green` can also mean "nothing known". Overdue
homework is not part of the rule: Schulmanager has no due date, so "Homework Overdue"
is always unknown. `changes_today` stays for the whole day, also after the change is
over. Icons: `mdi:alert-circle` (red), `mdi:alert` (yellow), `mdi:check-circle` (green).

## Last fetch (diagnostic)

One sensor per entry on the account device (the one with the Refresh button). The state
is the time the last refresh ended that published data; it keeps that time and stays
available while refreshes fail. Each source is an attribute with `status` and
`last_success` (local ISO time or `null`):

| Attribute | Source |
| --- | --- |
| `schedule`, `homework`, `exams`, `grades` | The 15-minute refresh, per student (`source_status`) |
| `letters` | The letter list of each school |
| `meetings` | Booked meetings, parent talks and conferences (every two hours) |
| `learning` | Learning units, only with the option enabled |
| `school_calendar` | The school calendar (every four hours) |
| `sick_notes`, `classbook`, `absences` | Only when the opt-in source is enabled |

| `status` | Meaning |
| --- | --- |
| `ok` | The last attempt delivered an answer (also an empty one) |
| `error` | The last attempt failed (timeout, server error, invalid answer); the last data is kept |
| `refused` | The server refused the request (HTTP 401/403) |
| `not_active` | The school does not offer or release the module |
| `skipped` | Switched off, not asked yet, or no session to ask with |

With several students or schools, a source shows the first of `error`, `refused`, `ok`,
`not_active`, `skipped` that occurs, and the oldest `last_success`. `failing` lists the
sources with `error` or `refused`. The attributes hold no names, IDs or error texts. The
source attributes are not stored in the recorder database; `failing` is.

## Shared metadata and data freshness

Ordinary timetable, homework and exam sensors include `student_id`,
`student_name`, `class_name`, `data_status` and `last_error`. Available school
metadata includes `institution_id`, `institution_name`, `institution_name_short`,
`institution_city` and `institution_address`.

| `data_status` | Meaning |
| --- | --- |
| `loaded` | Data fetched successfully |
| `partial` | Timetable loaded, but a supplementary request failed; some fields use defaults or previous data |
| `stale` | An update failed and the last successful data is retained |
| `not_loaded` | No successful data is available yet; stable empty defaults are exposed |

An empty list is not proof that the school has no lessons if the data is stale
or has not loaded. Inspect `data_status` together with `last_error`.

## Module availability (`source_status`)

Every sensor has a `source_status` attribute with one entry per source. For homework and grades it contains `availability`, which separates the cases that a failing request alone cannot tell apart:

| `availability` | Meaning |
| --- | --- |
| `available` | Module active, data delivered |
| `empty` | Module active, successful answer without entries |
| `not_active` | The school's active modules do not list it **and** a request was refused; it is then not asked again for six hours. The list alone never stops a request |
| `not_released` | Grades only: the school releases no grades at all (stage `none`); no request is sent |
| `access_denied` | The request was refused (401/403) |
| `api_error` | Technical failure (timeout, server error, invalid answer); the last valid data is kept |
| `unknown` | Nothing established |

`status` is `unavailable` for `not_active` and `not_released`. The entities themselves stay available: they show the empty value and carry an `availability` attribute with the same value. The school's active modules and release settings are re-read once per hour (after five minutes when nothing could be read). These reads never log in: a refused read stays `unknown` and is not asked again for 24 hours. When a module is added or dropped after setup, the entry reloads once so its entities are created or removed. The grades entry also carries `release` (`stage` of `none`, `grades`, `final_grades`, `all` or `unknown`, and `delay_days`). See [Grades and homework](Grades_API_Documentation.md).

## Lesson list format

Schedule list sensors expose formatted rows in `lessons`. This synthetic example
uses times with seconds because those strings are retained from processed data;
consumers should accept both `HH:MM` and `HH:MM:SS` within the interval.

```json
{
  "subject": "Mathematics",
  "subject_abbreviation": "M",
  "subject_sanitized": "Mathematics",
  "time": "09:10:00-09:55:00",
  "room": "R101",
  "teacher": "EX",
  "teacher_lastname": "Teacher",
  "teacher_firstname": "Example",
  "is_substitution": false,
  "type": "regularLesson",
  "comment": "",
  "date": "2026-10-22",
  "class_hour": 2
}
```

`class_hour` may be absent/empty for unnumbered lessons. Do not force an AG onto
the default numbered-period grid. Current/next lesson attributes instead expose
individual timing fields such as `start_time` and `end_time`.

| Field / type | Meaning |
| --- | --- |
| `subject` | Subject display name from the processed timetable |
| `subject_abbreviation` | School abbreviation when supplied |
| `subject_sanitized` | Display name cleaned for speech/templates |
| `regularLesson` | Ordinary timetable lesson |
| `changedLesson` | Explicitly changed lesson |
| `is_substitution` | Substitution marker; cancellations are not classified as substitutions |
| `cancelledLesson` | Officially cancelled source lesson |
| `event` | School event; its title is also exposed as `event_title` |
| `freeHour` | Free-period row; not a calendar event |

Where available, rows also contain `original_subject`, `original_room`,
`original_teacher` and `original_comment`. This preserves the cancelled or
changed lesson's original details. It does not depend on a dashboard trying to
reconstruct the previous lesson from its displayed title.

## Next-week events and occupied periods

The next-week summary can read:

```text
6 lessons, 5 subjects; Project day (6 periods); 6 cancelled
```

Its attributes separate the underlying records from effective occupied periods:

| Attribute | Meaning |
| --- | --- |
| `total_lessons` | Effective active lesson periods excluding school events |
| `scheduled_periods` | Effective active periods including school events |
| `event_periods` | Occupied school-event periods |
| `cancelled_periods` | Distinct periods carrying cancellation entries |
| `lessons_by_day` | Active lesson periods by date, excluding school events |
| `scheduled_periods_by_day` | Active periods by date, including school events |
| `events` | Events grouped by date/title, with `periods` and `period_count` |
| `cancelled_lessons` | Detailed cancelled rows |
| `lessons` | Complete source rows, including events, cancellations and free periods |

For each period, an active event is preferred over another active lesson in the
next-week effective-period calculation. A cancelled original and a replacement
are not counted as two attended periods. Cancellation details remain available
even when the period is occupied by its replacement. For missing period numbers,
the calculation uses available times, then the source ID or a row-specific key.

```jinja
{% set events = state_attr('sensor.your_student_lessons_next_week', 'events') or [] %}
{% for event in events %}
{{ event.title }} on {{ event.date }}: {{ event.periods | join(', ') }}
{% endfor %}
```

## Field-level changes

The **Changes Detected** sensor exposes a `changes` list. Each item contains
`type`, `date`, `class_hour` and `description`; available `current`/`previous`
objects include formatted subject, room, teacher and time. Modified items also
include `field_changes` entries containing `field`, `display_name`, `previous`
and `current`.

Convenience attributes inside a change item include `subject_old`/`subject_new`,
`room_old`/`room_new` and `teacher_old`/`teacher_new` when those fields change.
The teacher-list field is renamed to `teacher` for those convenience keys.

Changes are detected by comparing refreshes, or by comparing API original values
with current values, even on first load. Explicit `cancelledLesson` and `event`
rows are not reported as generic field edits. Removed and added source lessons
can appear with `type: removed` and `type: added`.

## Optional data and dashboard helpers

Homework attributes are under `homework`; exam entries are under `exams` and
contain subject, title, date, time, period, type and available room/teacher/comment
fields. Upcoming exam entries include relative-day information and identify the
next exam. Grade sensors provide an overall mean and per-subject means for the
numeric grades of the "Noten 1 bis 6" scale (points and annotations are left out); they are experimental and created
from subjects available at setup.

Besides these sensors the integration creates calendars, a homework to-do list
per student (when homework is included), binary sensors (School Today, Holiday,
Schedule Changed and, when sick notes are included, Sick Today), sensors for
unread letters and messages, and a **Refresh** button on the account device.
See the [README](../README.md#features) for the full list.

Sensors for external-calendar additions, cleaned extra-lesson counts,
replacement school events and exams on the next school day belong to the
separately configured dashboard templates. They are not extra entities
created by installing the integration. See [dashboard extensions](Dashboard_Extensions.md)
and [homework/grade events](Integration_Events.md).

[Back to README](../README.md)
