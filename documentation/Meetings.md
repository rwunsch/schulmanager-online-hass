# Parent-teacher meetings and learning units

Added in 2.0.0-beta.3. Per student:

- calendar **Parent-Teacher Meetings** (German: *Elternsprechtag/Gespräche*):
  booked meetings, parent-talk appointments and upcoming conferences;
- sensor **Next Parent-Teacher Meeting** (timestamp of the next appointment, or
  `unknown` when there is none);
- sensor **New Learning Units**, only with the option **Include learning courses**
  (default off).

Code: `custom_components/schulmanager_online/meetings.py` (fetching, entities) and
`meetings_parse.py` (pure parsing).

## Evidence

What was checked live on 2026-12-22 with **one** parent account (n=1). Every
answer of that account was an empty list, so **no item field has been seen in a
real answer**.

| Finding | Class |
| --- | --- |
| `meetings/get-booked-meetings` (no parameters) answers status 200 with a list | Verified live (n=1, empty list) |
| `meetings/meeting-hour-exists` answers a boolean | Verified live (n=1); not used |
| `conferences/get-upcoming-conferences` answers status 200 with a list | Verified live (n=1, empty list) |
| `parenttalks/poqa` with `modules/parenttalks/round` `findAll`, attributes `id, start, end, inscriptionStart, inscriptionEnd, appointmentLength, label`, `where: {end: {$gte: now}}`, include `appointments` (`id, start, end, cancelled, teacherId, studentId`) answers status 200 with a list | Verified live (n=1, empty list). The query is the web client's own |
| `learning/get-learning-courses` with `{student: {id}}` | Answered 500 at the only school tried, which does not have the `learning` module. Endpoint name from the web client and from MrIcemanLE issue #14 |
| `learning/get-new-learning-units-by-course` | Endpoint name from the web client. **Parameters and answer shape unknown**; the integration sends `{student: {id}}` (inferred) |
| A booked meeting has `date`, `cancelled`, `studentId` and `teacher {firstname, lastname}` | Inferred from the web client's cancelled-meetings widget, which queries those fields. Not seen in an answer |
| Other meeting fields (time, start, end, room, slot) | **Unknown** |
| Conference fields | **Unknown** |
| Module names in `main/get-active-modules`: `meetings`, `parenttalks`, `conferences`, `learning` | `parenttalks` and `conferences` seen in a real module list; `meetings` and `learning` are the module names of the requests, not seen in a list |

## How it is fetched

- At most **every two hours per school**, apart from the 15-minute refresh; the
  first fetch runs in the background after setup. All parts of a school go in one
  request.
- The request uses the school's **current session and never signs in** (like the
  school calendar). Without a valid session it is skipped until the next interval.
- A module that the school's known module list does not name gets **no entities**
  (unknown list: requested and created). It is still asked **at most once every
  24 hours**, because the module names in the list are partly guessed (see above).
  When that probe delivers at least one appointment (or an open booking round, or
  new learning units), the entry is **reloaded once per module and Home Assistant
  run** and the entities are created. A refused or empty probe stays `not_active`.
  The meetings entities exist when at least one of `meetings`, `parenttalks`,
  `conferences` may be active.
- A **refused** part (HTTP 403, or 401/403 inside the answer) is not asked again
  for **six hours** and its data is dropped. An HTTP 401 means the session ended:
  the data stays and the parts are asked again at the next interval. Any other failure (other status, timeout) or an answer
  of the wrong type keeps the previous data of that part for up to two days.
  Nothing here can make the 15-minute refresh fail.
- The `sources` attribute of the sensor shows each part's state: `ok`, `refused`,
  `error`, `not_active`.

## Reading the answers (defensive)

Because the fields are mostly unknown, every field is optional:

- **Start/end**: `start`/`end` timestamps (also `startTime`, `begin`, `from`,
  `time` / `endTime`, `until`, `to`); a time of day is combined with `date` (or
  `day`) in Home Assistant's time zone; the same is tried inside a nested `slot`,
  `timeSlot`, `meetingHour` or `hour` object. A date without any time becomes an
  all-day event. A missing end is start + `appointmentLength` of the round (parent
  talks), 15 minutes (meetings) or 60 minutes (conferences). Timestamps without an
  offset are read in **Home Assistant's time zone**, like the schedule and exam
  times. **Unverified:** the answers seen so far carried a `Z` (UTC) or were empty.
- An item **without a usable date is skipped**; `cancelled: true` is left out.
- **Student**: `studentId` or `student.id`. Only a **conference** that names no
  student is shown for **every student of the school**. A booked meeting or a
  parent-talk appointment without a student is not shown at all: the parent-talk
  round lists the appointments of other families, too.
- **Summary**: the item's `label`/`name`/`title`/`subject`, else the teacher's name
  (meetings), the round's `label` (parent talks), or a fixed English fallback.
  Parent-talk appointments only carry a `teacherId`, so they show no teacher name.
- **Parent-talk rounds**: like the web client, a round whose `inscriptionStart`
  lies in the future is not shown. **Booking open** means a round with
  `inscriptionStart <= now <= inscriptionEnd`; the sensor's `booking_label` and
  `booking_until` come from that round (the earliest closing one).

## Sensor attributes

Next Parent-Teacher Meeting: `count` (upcoming appointments), `next_summary`,
`next_teacher`, `next_kind` (`meeting`, `parent_talk`, `conference`),
`booking_open`, `booking_label`, `booking_until`; not recorded: `meetings` (the
upcoming list) and `sources`.

New Learning Units: state = sum of new units; `course_count`; not recorded:
`courses` (`[{course, count}]`, courses without new units left out).

## Learning: nothing is marked as seen

The integration only reads `get-learning-courses` and
`get-new-learning-units-by-course`. It **never** requests `get-learning-unit`,
`get-course-units`, `learning-due-tasks` or anything else that opens a unit. It is
an open question (MrIcemanLE issue #14) whether opening a unit marks it as seen;
by never opening one, the integration cannot change what the student sees as new.

Accepted answer shapes for the new units (the real one is unknown): a map
`course ID -> list of units or number`, a list of course entries with a unit list or
a count, or a flat list of units that name their course (`courseId` or
`course.id`). Anything else counts as an odd answer (previous data kept).

## Open questions

- Real field names of booked meetings and conferences (time, room).
- Parameters and answer of `get-new-learning-units-by-course`.
- Whether conferences are per student or general.
- Whether `meetings` and `learning` appear under these names in the module list.
