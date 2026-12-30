# Sensitive modules: sick notes, class book, absences (and teacher timetables)

Three opt-in sources load **sensitive data about your child** into Home Assistant. Each has
its own option in **Configure**, and **all three are off by default**. Once switched on, the
data is in Home Assistant's history database (except the attributes listed as "not recorded"),
in Home Assistant backups, and visible to every Home Assistant user. Event data (class book)
is stored in the history database as well. Switch an option off and its entities are no
longer provided after the automatic reload (their registry entries can then be deleted); data
already in the history database stays until Home Assistant purges it (`purge_keep_days`,
10 days by default) and in backups made before.

Code: `custom_components/schulmanager_online/sensitive.py` (requests, parsing, caching) and
`sensitive_entities.py` (entities); teacher timetables in `teacher.py` / `teacher_entities.py`.

## Shared rules

| Rule | Behaviour |
| --- | --- |
| No login | These reads never log in and never renew a session. Without a valid session nothing is sent; the next refresh (which renews the session for the timetable anyway) tries again. |
| Refusal | A refused read (HTTP 401/403) marks the source of that school as skipped for **6 hours**. No login is started for it. |
| Frequency | Each source is read at most **once per hour** per school (the timetable is still polled every 15 minutes). |
| Module not offered | When the school's active-module list is known and lacks the module (`sick` for sick notes, `classbook` for class book and absences), no entities are created and the module is asked at most once every 24 hours. If that probe delivers entries, the entry is reloaded once per module and Home Assistant run and the entities appear; a refused or empty probe changes nothing. |
| Odd answers | Any unexpected shape is dropped or marks the source `api_error`; the refresh and all other sources continue. Entities without data are unavailable; a failure keeps the last valid data. |
| Own children only | Only the account's own children are requested and stored; every answer is filtered again by student ID. |
| Diagnostics | Diagnostics contain only whether each option is on. Never the notes, entries, texts, names or totals. |
| Devices | Every entity belongs to the existing student device. |

The availability of each source per school is in `coordinator.data["sensitive"]["status"]`
and in each entity's `availability` attribute (`available`, `empty`, `not_active`,
`access_denied`, `api_error`, `unknown`).

## Sick notes ("Load sick notes (sensitive)")

| Entity | Content |
| --- | --- |
| Binary sensor **Sick Today** (`sick_today`) | On while a sick note covers today (a note from a time of day counts for the whole day). Attributes: `unexcused_count`, and while on `start_date`, `end_date`, `start_time`, `excused`; `notes` (newest first, max. 50, **not recorded**); `availability`. |
| Calendar **Sick Notes** (`sick_notes`) | Every note as an all-day event over its whole period; the description names the time, whether it is excused and who reported it. |

Requests (one batched call per school):

1. `sick/poqa` with model `modules/sick/sick-note`, action `findAll`, where
   `studentId $in [own children]` and `endDate >= today − 30 days`. Never an unfiltered list.
   **INFERRED** (shape taken from MrIcemanLE's integration, not observed live).
2. `sick/get-unexcused-sick-notes` without parameters. **VERIFIED** 2026-12-22 on one parent
   account: status 200, a list of items with `id`, `startDate`, `endDate`, `studentId`,
   `student`. It takes no student filter, so it is **not sent for an account that also has
   teachers** (it might list other children); then `excused` comes from
   `handedInCertificate` (INFERRED).

`unexcused_count` counts the own children's items of request 2; `excused` of a note is
"not in that list". That the list means "not yet excused" is **INFERRED** from its name. The
parents' comment of a note is never taken over.

## Class book ("Load class book entries (sensitive)")

| Entity | Content |
| --- | --- |
| Sensor **Class Book Entries** (`classbook_entries`) | Number of entries in the current school year. Attributes: `by_type`, `latest_date`, `entries` (max. 50, **not recorded**), `availability`. |
| Calendar **Class Book** (`classbook`) | Every entry as an all-day event: "type · subject", the text and the teacher in the description. |
| Event `schulmanager_online_classbook_new` | Fired once per new entry with `student_id`, `entry_id` (a hash; the portal has no entry IDs), `date`, `type` and `subject`. **No child's name, no teacher and no entry text**: the event is stored in the recorder (see below). Text and teacher are on the Class Book calendar. Only after a successful first fetch of that child, which only seeds (like the homework and grade events). The seen set lives in memory: after a restart the first fetch seeds again. |

Requests: `main/get-current-term` (as the grade view; cached hourly), then per child
`classbook/get-entry-statistics` with `{"student": {"id"}, "termId"}`. Answer shape: a list of
entry types `{name, entries: [{date, text, teacher, taughtLesson: {subject}}]}`. **INFERRED**
(MrIcemanLE). The portal has no entry IDs: an entry that a teacher edits counts as new.

### Events are recorded

Home Assistant's recorder stores every event in its `events` table, so an event
payload ends up in the history database and in backups. The class book event
therefore carries no names and no text. Since 2.0.0 the grade and homework events
carry no names or grade values either; `schulmanager_homework_new` still carries
the homework text, see [Homework and grade events](Integration_Events.md). To keep any of them out of the
database, exclude the event types in `configuration.yaml`:

```yaml
recorder:
  exclude:
    event_types:
      - schulmanager_online_classbook_new
      - schulmanager_grade_new
      - schulmanager_homework_new
```

Automations still receive excluded events; only storing them is skipped.

## Absences ("Load absence statistics (sensitive)")

Sensor **Absences** (`absences`): state = days absent in the current school year; when the
school gives no day totals but lesson statistics, the state is the number of absent lessons
instead, and `state_counts` says which (`days` or `lessons`). Once day totals were delivered
(since Home Assistant started), a refresh without them leaves the state unknown rather than
switching to lessons. Seen live on 2026-12-30: one
school answered the lesson statistics without day totals. Attributes:
`absent_days`, `excused_days`, `unexcused_days`, `absent_lessons`, `excused_lessons`,
`unexcused_lessons`, `total_lessons`, `state_counts`, `by_subject` (**not recorded**), `availability`.
Excused = absent − unexcused, only when both are known; a part that is not answered stays
`null`.

Requests per child (from the term start of `main/get-current-term` to today):
`classbook/get-student-absence-statistic` (`absentDays`, `unexcusedDays`) and twice
`classbook/get-statistics` (`type: sum-all`, `by: subject`, `unexcusedOnly` false/true; rows with
`absentLessons`, `totalLessons`; lessons are the sum of the rows, as the web client does).
**INFERRED** from MichelFR's integration, not observed live. If none of the three answers is
usable the source is skipped (`api_error` or `access_denied`) and the sensor is unavailable.

## Teacher accounts (UNTESTED)

No option: it is the account's own data. When the login answer's `user` has
`associatedTeachers`, each teacher gets a device (model "Teacher") under the account device
with:

- Calendar **Lessons** (the teacher's own timetable with substitutions, cancellations marked ❌,
  substitutions 🔁),
- Sensors **Current Lesson** and **Next Lesson** (follow the clock between polls).

Request: `schedules/get-actual-lessons` with `{"teacher": {id, firstname, lastname,
abbreviation}}` and the timetable range, on every refresh, with the same no-login/refusal rules.
**UNTESTED**: no teacher account was available; the request shape is taken from MrIcemanLE's
integration. Parent accounts have no `associatedTeachers`: nothing is requested and nothing
changes for them.

**Teacher-only accounts (UNTESTED against a real teacher account):** an account with
`associatedTeachers` but no child can be set up, by e-mail/password and by school account
(SSO). The entry then has only the teacher devices; nothing per child is requested, and
parent-teacher meetings are not read (they are shown per child). An account with neither
children nor teachers is still refused with "no students". Only the simulated server has
been used; it is not known whether a real teacher login answer has exactly this shape.

## Tests

`tests/homeassistant/test_sensitive.py` runs Home Assistant against the simulated server
(synthetic data): default off without requests, the `$in` filter and dropped foreign
notes, no unexcused list for teacher accounts, not-offered module, refusal skipped for 6 h
without login, no request without session, odd shapes, hourly fetch and the new-entry
event, absence totals and skip, diagnostics without contents, the teacher device and
timetable, an unchanged parent account, teacher-only setup by password and by SSO (entities,
refresh, reload, no per-child requests) and the refusal of an account with neither.
