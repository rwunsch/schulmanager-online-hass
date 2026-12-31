# Changelog

## 2.2.1 (2026-12-31)

### Fixed

- **Parent-teacher meetings were dropped when the Schulmanager session expired.** A 401 (in the HTTP response or in a single result) now keeps the last meetings and the next refresh asks again; only a 403 counts as a refusal that pauses the request for six hours and drops its data. Thanks to @tkarle (#29).

## 2.2.0 (2026-12-31)

### Changed

- **Less load on Schulmanager.** With the default options one school now gets about 480 requests in about 170 HTTP calls a day, instead of about 820 in 700 (see [Load on the Schulmanager backend](documentation/Backend_Load.md)):
  - From 22:00 to 06:00 (local time) the integration refreshes hourly instead of every 15 minutes. Something that arrives at night appears up to an hour later.
  - Lesson times are fetched once a day instead of every 15 minutes, and a notification request whose answer was never used is no longer sent.
  - The requests of a refresh go to Schulmanager together, in about two HTTP calls per school instead of seven. Each still succeeds or fails on its own.
- Requires aioschulmanager 0.3.0.

## 2.1.0 (2026-12-30)

### Added

- **New parent letters are announced.** With *Include letters/messages* on, each new letter fires `schulmanager_online_letter_new` once, with the school, letter ID, title (as the school wrote it), sent date, reply deadline and number of attachments, but no letter text and no student fields (Home Assistant stores events). Existing letters, letters that arrive while Home Assistant is stopped and more than five from one school at once are not announced. See [New parent letters](README.md#new-parent-letters).
- **Action `schulmanager_online.get_letter`** (response only): one letter the integration already has, with its text as plain text while the letter is unread, if Schulmanager delivers it. It does not contact Schulmanager, and the letter stays unread there. Automation traces keep its answer.
- **Blueprint "Parent letter summary"**: an AI Task of your choice summarises each new letter (what to do and by when first) and the summary goes to your phone. The letter's text goes to that AI Task's provider. Without a text, or when the AI Task fails, the message has the title and the reply deadline.

### Fixed

- **Absences showed "unknown" when the school gives no day totals.** Seen live: a school answered the lesson statistics but no day totals. The state is now the number of absent lessons for such a school, and the new attribute `state_counts` says whether it counts days or lessons. A school that delivered day totals once keeps counting days; a refresh without them leaves the state unknown, so one statistic never mixes days and lessons.
- The option description of the class book said its event carries the entry text; it does not, and now says so.

## 2.0.1 (2026-12-29)

No changes to the integration itself.

### Changed

- **HACS installs the integration from `schulmanager_online.zip`.** Each release now carries this file, built by a workflow from the integration folder. HACS downloads it instead of the single files (`zip_release` in `hacs.json`), and GitHub counts the downloads, so HACS can show how often it was installed. For a manual installation, unpack the ZIP into `<config>/custom_components/schulmanager_online`.

## 2.0.0 (2026-12-29)

The first full release of version 2.0. It contains all changes of 2.0.0-beta.1 to 2.0.0-beta.7 below; there are no code changes since beta.7.

Highlights: two-factor login, several schools under one e-mail address, school-account (single sign-on) login (experimental), homework to-do lists, sensors for unread letters and messages, school calendar with holidays, opt-in sick notes, class book and absences, the API client in the separate library aioschulmanager, and the changes from the review for the HACS default list (beta.7).

**Breaking changes since 1.x:** the `schulmanager_homework_new` and `schulmanager_grade_new` events no longer carry `student_name`, and the grade event no longer carries `grade` (beta.7); the `clear_debug` action is gone (beta.7); the timetable card is served from `/schulmanager_online/schulmanager-schedule-card.js` instead of `/local/` (beta.7); "Homework Overdue" reports `unknown`, because Schulmanager has no due date or completed state, and the homework `date` is the lesson date (beta.2); friendly names are shorter, while existing entity IDs stay the same (beta.2). Read the beta sections below before updating from 1.x.

## 2.0.0-beta.7 (2026-12-29)

Changes from the review for the HACS default list. Requires aioschulmanager 0.2.1 (adds its `NOTICE`, no code changes).

### Changed

- **The timetable card is served from the integration's own folder** (`/schulmanager_online/schulmanager-schedule-card.js`) instead of being copied to `<config>/www` and loaded from `/local/`. Nothing is written to your configuration folder any more. The old copy is deleted once, and only if it is this card. If you added `/local/schulmanager-schedule-card.js` as a dashboard resource by hand, remove it.
- **The card shows your real timetable.** It reads the configured sensor and finds the student's **This week** sensor through the entity registry instead of guessing entity IDs, which did not match the integration's entities. The card picker suggests a **This week** sensor.
- **Hidden input for secrets:** the password (setup, reauthentication, reconfigure) and the pasted single sign-on address are typed into hidden fields.
- **One account per e-mail address, whatever the case:** `A@x.de` and `a@x.de` are the same account; existing entries are keyed in lower case on the next start.
- **Less personal data in the history database:** the student's name, class and school details are no longer recorded with every sensor and calendar state (they stay visible as attributes and on the device).

### Removed

- **Breaking: `student_name` is no longer in the `schulmanager_homework_new` and `schulmanager_grade_new` events, and `grade` is no longer in `schulmanager_grade_new`.** Home Assistant stores events in its history database. Use `student_id` to tell students apart and the grade sensors for the value; see [the events guide](documentation/Integration_Events.md).
- **The `clear_debug` action.** The integration has not written debug files for a long time, so the action had nothing to do.

### Fixed

- A calendar error no longer puts the error text into the entity's attributes, only its type.
- Sign-in method names from the server are shown as plain text in the single sign-on dialog.

### Documentation

- README: installation starts with the HACS search; the card section describes the served card; a new section lists the servers the integration contacts.
- `NOTICE` credits MrIcemanLE/Schulmanager-homeassistant for `todo.py`, the schedule export, the homework and grade events, the actions, the calendar highlighting and the Sick Today sensor, and MichelFR/ha-schulmanager-online for the school calendar. The README no longer says the code was written separately.
- The troubleshooting guide is rewritten for the current version; the sensor reference lists all platforms; the old configuration guide is marked as history; examples use the entity IDs a new installation creates.
- `strings.json` has the two calendar highlight option labels that the translations already had.

## 2.0.0-beta.6 (2026-12-23)

### Changed

- **Home Assistant core conventions (Integration Quality Scale, Bronze):** per-entry state is kept in a typed `entry.runtime_data` instead of `hass.data`; the actions are registered once when the integration loads (`async_setup`) instead of with the first entry; entities share a base class in the new `entity.py` (it replaces `entity_utils.py`). Unique IDs, entity IDs, names and device links are unchanged, checked by a test against all 91 entities of a recorded setup. See the [quality plan](documentation/Quality_Plan.md).
- **The actions stay available while no entry is loaded.** `clear_cache`, `refresh` and `get_schedule` then report "No Schulmanager entry is loaded." instead of being missing (before, they disappeared when the last entry was unloaded). `clear_debug` works without an entry. With entries loaded, the actions do what they did before; they now act only on entries that are loaded, not on an entry whose setup failed.

## 2.0.0-beta.5 (2026-12-23)

### Changed

- **The API client and the parsers now come from the library [`aioschulmanager`](https://pypi.org/project/aioschulmanager/) 0.2.0** (a requirement in `manifest.json`, installed by Home Assistant). The integration's own copies are removed: the client, `bundleVersion` discovery, grades, period times and free hours, lesson processing and change detection, the timetable, homework and exam sensor views, the school calendar parser, the meeting parsers and the school display name. Behaviour is unchanged; the integration passes Home Assistant's local date and time to the functions that depend on it. See the [quality plan](documentation/Quality_Plan.md).

## 2.0.0-beta.4 (2026-12-22)

### Added

- **Blueprint "Morning summary"**: one message per student at a set time on chosen weekdays with school hours, number of lessons, changed and cancelled lessons, exams, homework dated today and open items of the homework list, in symbols and subject names only. Optionally only on school days and only when something is due. [Automation examples](documentation/Automation_Examples.md#-blueprints).
- **Blueprint "Schedule change alert"**: a message when a lesson of today or the next school day is changed or cancelled (the "Schedule changed" sensor turns on or its count grows), one line per change with kind, day, period and subject; held back until the end of quiet hours. A restart sends nothing.
- **Sensor "School status"** per student: a traffic light (`red`, `yellow`, `green`, translated) with the `reasons` as keys. Red: an exam today or tomorrow, or a lesson changed today; yellow: homework dated tomorrow or an exam in 2–3 days. Rule: [Sensors](documentation/Sensors_Documentation.md#school-status-traffic-light).
- **Diagnostic sensor "Last fetch"** on the account device: the time of the last successful refresh, and per source (schedule, homework, exams, grades, letters, meetings, school calendar and the enabled opt-in sources) its status (`ok`, `error`, `refused`, `not_active`, `skipped`) and last success, plus `failing`. No new requests and no personal data.

## 2.0.0-beta.3 (2026-12-22)

### Added

- **Diagnostics per school** (without IDs or names): the school's active module names, what its release settings say (homework flag, grade stage and delay), counts of source status and `availability` per source over its students, where the `bundleVersion` came from, and the number of logins and token renewals since start.
- **Token renewal without a password login.** When an `/api/calls` answer carries a new session token in the `x-new-bearer-token` header (as described by another Schulmanager integration), it replaces the current one; its expiry is read from the token (`exp`, unverified), otherwise one hour. The token is never logged. **Not verified against the live server:** if the header never comes, nothing changes.
- Code checks in CI: a new `lint` job runs ruff (`E`, `F`, `W`, `I`, `B`, `UP`, line length 120) and a lenient mypy on `custom_components`. Configuration and the reasons for each ignored rule are in `pyproject.toml`.

### Changed

- **The `bundleVersion` is discovered once per Home Assistant start** and shared by all schools and entries, instead of once per school and hour. It is discovered again only after the server rejects it, and at most once an hour, because the public entry page is rate limited. The fallbacks are unchanged (last version the server accepted, previous detection, built-in value); while one is in use, discovery is tried again at most once an hour.
- **Grades are no longer skipped only because the school's active-module list does not name them**, the same rule as for homework: they are requested anyway and become `not_active` only when the request is refused, and are then skipped for six hours. Grades a school releases to nobody (stage `none`) are still not requested.
- A client without a password never sends a password login; it reports the login as rejected instead.
- The first setup step is a menu; the e-mail/password form is now the step `credentials`.

### Fixed

- A duplicate `except` branch, an unused variable and unused imports; `get_schedule` and `get_exams` had invalid date annotations.
- A server that keeps answering HTTP 401/403 no longer causes one password or device login per request: one new login per token, then none for a minute.
- A maintenance page, an unexpected HTTP status or another non-credential failure at login no longer stops the setup for good; the setup is retried. Only rejected credentials start reauthentication.
- A remembered device (the only credential of a school-account entry) is no longer deleted on any refused device login, only on HTTP 401 or an explicit "invalid device" answer; other refusals are retried, and after three in a row Home Assistant asks for a new sign-in instead of retrying forever.
- An ended session (HTTP 401) on an optional read (meetings, sick notes, class book, absences, teacher timetable, module list) no longer counts as a refusal that hides the data for six hours; it is asked again at the next interval. The session lifetime is now taken from the login token's `exp`.
- A failed `bundleVersion` discovery is tried again after an hour instead of only after a rejection; a request timeout during discovery no longer counts as an attempt.
- Sick notes, class book, absences, meetings, parent talks, conferences, learning units and the school calendar are no longer silently dropped when the school's module list lacks their (partly guessed) name: such a module is asked once a day, and when it delivers entries the entry reloads once and its entities appear.
- The event `schulmanager_online_classbook_new` no longer carries the child's name, the teacher or the entry text, because events are stored in the recorder; it now has an `entry_id`. How to exclude events from the recorder: [Sensitive modules](documentation/Sensitive_Modules.md).
- Parent-talk appointments and booked meetings without a student are no longer shown for every child; only conferences without a student are.
- Meeting timestamps without a time zone are read in Home Assistant's time zone, like schedule and exam times, instead of UTC (unverified, see [Meetings](documentation/Meetings.md)).
- Teacher timetable entities no longer cause an "older version" warning at every start, and can no longer hold back a student whose ID equals the teacher's.
- The "clear debug" service and the card registration no longer touch the file system in the event loop.
- A late token renewal for an old session can no longer overwrite a newer login.
- A school that was unreachable at setup is probed with a growing gap (15 minutes, doubling up to 6 hours) instead of a full login at every refresh.
- **Parent-Teacher Meetings** calendar and **Next Parent-Teacher Meeting** sensor per student: booked meetings (`meetings`), parent-talk appointments (`parenttalks` rounds, cancelled ones left out) and upcoming conferences (`conferences`; one without a student is shown for every student of the school). The sensor's state is the start of the next appointment; attributes `count`, `booking_open` with `booking_label` and `booking_until` (a parent-talk round whose booking window is open), the upcoming list (not recorded) and per-part `sources`. Fetched at most every two hours per school with the existing session, never with a login; a refused part is skipped for six hours, an odd answer keeps the previous data. Entities exist only when the school's module list names one of the modules (or the list is unknown). The requests are verified live, but only with empty answers: the item fields are partly **inferred**, see [Meetings](documentation/Meetings.md).
- Option **Include learning courses** (default off): sensor **New Learning Units** per student with the count per course (not recorded). Only `get-learning-courses` and `get-new-learning-units-by-course` are read; a learning unit is never opened, so nothing is marked as seen. The new-units request and answer are **not verified**.
- **Opt-in sensitive modules, each off by default** ([Sensitive modules](documentation/Sensitive_Modules.md)). Their option descriptions state that they load sensitive data about the child into Home Assistant (history database, backups). All of them are read at most once per hour per school, never log in, are skipped for six hours after a refusal, survive odd answers without breaking the refresh, and are never part of diagnostics:
  - **Sick notes**: binary sensor *Sick Today* (attribute `unexcused_count`) and calendar *Sick Notes*. Only the account's own children are requested (`studentId $in [...]`, notes ending in the last 30 days); `sick/get-unexcused-sick-notes` was verified on a live parent account and is not sent for accounts that also have teachers.
  - **Class book entries**: calendar *Class Book*, sensor *Class Book Entries* (current school year) and the event `schulmanager_online_classbook_new`, fired only after a successful first fetch has seeded the known entries.
  - **Absence statistics**: sensor *Absences* with days and lessons, excused and unexcused, when the school answers; skipped otherwise.
- **Teacher accounts (untested)**: when the login lists `associatedTeachers`, the teacher's own timetable with substitutions as a calendar and current/next lesson sensors on a teacher device. Parent accounts are unchanged.
- **Teacher-only accounts can be set up (untested against a real teacher account).** An account whose login lists `associatedTeachers` but no child is no longer refused with "no students", by e-mail/password or by school account (SSO). Setup loads, the teacher device with its timetable appears, and nothing per child is requested (no schedules, homework or meetings for children). An account with neither children nor teachers is still refused with "no students".
- **Sign in with a school account (single sign-on) — EXPERIMENTAL, untested against real SSO schools.** For schools that use IServ, Office 365/Microsoft, ID-Broker, VIDIS or logoDIDACT instead of a Schulmanager password. Setup now starts with a choice between e-mail/password and school account. The school search shows the school's direct sign-in links; after signing in in the browser, paste the full address (with `#userdevice=`). The device in it is stored like a two-factor device and renewed the same way; no password is stored. A revoked device leads to reauthentication asking for a new address, never to a password login. Reconfigure works the same way. See [SSO login](documentation/SSO_Login.md). Probe endpoints and address format follow MichelFR/ha-schulmanager-online (MIT, see NOTICE).

## 2.0.0-beta.2

### Breaking changes

- **Homework "Overdue" has no value anymore.** It counted every past homework item as overdue, with no completion state to tell done from open. Schulmanager delivers neither a due date nor a completed status for homework, so nothing can be called overdue: the sensor now reports `unknown` and the attribute `reason` says why. Automations that trigger on it never fire. Use "Homework Due Today" or the new-homework event instead. See [Homework](documentation/Homework_API_Documentation.md).
- **The homework `date` is the lesson date, not a due date.** The web client lists homework by the day of the lesson it was entered for. "Due Today", "Due Tomorrow" and "Upcoming" keep their names and entity IDs and count items by that date; their attributes gain `date_meaning: lesson_date` and `due_date_available: false`. The homework calendar event no longer says "Due" and its 18:00 slot is documented as a display slot.
- **Friendly names are shorter; entity IDs of existing installations do not change.** Entities now use Home Assistant's entity naming: the student's device is called "First Last" and each entity has a short, translated name (English and German, other languages fall back to English), e.g. "Anna Test School Start" instead of "School Start - Anna Test", and the calendars "Lessons", "Homework", "Exams". Entity IDs already in the registry are kept, so automations and dashboards keep working. New installations get short IDs such as `sensor.anna_test_school_start` (Home Assistant may put the device's area in front). Device names lose the "Schulmanager - " prefix unless you renamed the device yourself.

### Changed

- **Averages are labelled and stay visible.** The grade averages are the integration's own unweighted calculation and say so (`average_type: unweighted`, `official_average: false`). The web client shows averages to parents only when final grades are released; when a school releases single grades without final grades the integration keeps its computed average as the state and sets `average_released: false` instead of hiding it.
- Homework is no longer skipped when the classbook setting `homeworkIsVisibleForStudents` is false: a real account has that flag false and still receives homework. The flag is reported in `source_status.homework.release` only; homework is unavailable only when a request is actually refused.
- A module the school does not offer or release keeps its entities available with the empty value and an `availability` attribute (homework and grades behave the same). Homework and grade entities are always created; only a refused request (HTTP 403) without any data leaves them out, and when that changes after setup the entry reloads once.
- Large list attributes of the schedule, homework and exam sensors (lesson lists, homework and exam lists, `source_status`) are kept out of the recorder database; counts and other small attributes are still recorded.

### Added

- Tell apart a module that the school has not booked, one it has not released for parents and students, a refused request, a technical error and an empty answer. The school's active modules (`main/get-active-modules`) and release settings (`get-settings`) are read once per school and hour; `source_status` of homework and grades gains `availability` (`available`, `empty`, `not_active`, `not_released`, `access_denied`, `api_error`, `unknown`) and, for grades, `release` with the stage (`none`, `grades`, `final_grades`, `all`) and the delay in days. Grades missing from a readable module list, and grades whose school releases none at all, are not requested; homework is still requested when the list does not name `classbook` and is `not_active` only after a refusal (then skipped for six hours); unknown or unreadable settings never block a request. Multiple schools are handled independently.
- New sensors **Homework Overview** (all homework grouped by date) and **Grades Overview** (grades grouped by subject, with grading block, weighting, final grades and the labelled average). Their long lists are kept out of the recorder database. Existing entities are unchanged.
- Grades name their grading block and grade type when the answer lists them and pass weightings on unchanged.
- Current and next lesson, lessons today/tomorrow, school start/end and the week sensors follow the clock: they are recomputed from cached data every minute and right after midnight, without extra server requests. The server is still polled every 15 minutes.
- A school that only accepts logins from trusted networks (HTTP 403 with `untrustedNetwork`) is reported as such: setup shows a dedicated error, a running entry gets a repair issue that explains it, no reauthentication is started, the remembered two-factor device is kept, and the login is retried slowly like after a connection error.
- **School calendar** per student with the events and holidays of the school (`calendar` module, including recurring events), fetched at most every four hours per school with the existing session. A refused request or an unknown answer never triggers a login or breaks the refresh; the calendar is then unavailable. The request and answer shape are **not verified** against the live server. See [School calendar](documentation/School_Calendar.md).
- Binary sensors per student: **School Today**, **Holiday** (from the school calendar; unavailable without calendar data) and **Schedule Changed** (changes and cancellations today and up to the next school day; the list is kept out of the recorder).
- **Refresh** button on the account device, sharing the five-minute limit of the `refresh` action.
- Devices of students who are no longer on the account can be deleted.
- Homework to-do list: items can be **deleted** (hidden for good in Home Assistant, Schulmanager keeps them) and remember **when** they were ticked off (`completed`). Items ticked off before this version count as completed at the time of the update. New blueprint `cleanup_homework.yaml` deletes items completed more than N days ago.
- Action **`schulmanager_online.get_schedule`** (response only) returns the structured week plan in the format of the Stundenplan Suite's `get_schedule` contract (schema version 1), without contacting Schulmanager. Lessons now carry their `course_id`.
- Option **Exclude subjects from the schedule** (comma-separated abbreviations or names), applied to all timetable outputs.
- Dashboard gallery: example 06 (grades by subject) and 07 (homework by date, with an optional local checklist), with empty, unavailable, not-active and not-released states, built from fictional data only.

### Fixed

- Reading a school's active modules and settings could trigger a new login every hour when the school refused these reads, and a login can need a two-factor code. These reads now never log in, are sent in one request, are not retried under `classbook` after a refusal, and a refusal is remembered for 24 hours. A read that delivered nothing is retried after five minutes instead of an hour.
- The grades overview no longer fails when the grades list is missing while final grades are present, and builds its averages in one pass.
- A school that refuses logins from this network (`untrustedNetwork`) caused about three logins per refresh and one per setup retry. After such a refusal no login is sent for 60 minutes (also across setup retries and probes); letters and unread counts of that school are skipped like during an outage.
- Calendar entities rebuilt every lesson event on each minute tick (about 60 ms per tick with two students). Events are now built once per data update and only filtered per call.
- An unbooked messenger or letters module was asked on every refresh and forced a new login after each refusal. Letters and unread counts never log in again after a refusal, and a 403 is not asked again for six hours.
- All-day school events with a boundary other than exactly 00:00 UTC got the wrong day; such times now use the local date in Home Assistant's time zone.
- Homework, exam and lesson-calendar dates used the process clock or a fixed Europe/Berlin zone; they now use Home Assistant's time zone throughout.
- Homework entities were not created (or were left orphaned) when the school's module list did not name `classbook`. The module list is logged once at debug level.
- Entries from before the school list could not store a missing two-factor code or a remembered device, so every restart sent another password login. They now get a school list on first setup.
- The school calendar and holiday sensor are no longer created for a school whose module list lacks `calendar`, and stay available with their cached data when a timetable refresh fails.
- Recurring school events that started long before the shown range hit the 1000-occurrence cap before reaching it; daily and weekly series now skip ahead and the cap counts only occurrences in the range.
- After a reload whose first homework or grades fetch failed, the next successful fetch fired `schulmanager_homework_new` / `schulmanager_grade_new` for every existing item. A source is now only compared after a successful fetch has seeded it.
- The homework to-do list was empty for the usual answer shape (`data: [...]`); it now reads every supported shape, sorts newest first, carries no due date, and no longer fails on subject objects. Items with a missing or malformed date no longer raise errors in the homework sensors.

### Documentation

- Homework and grades documentation now state an evidence class for each finding (vendor documentation, vendor screenshot, static web-client analysis, authenticated test, synthetic data, unconfirmed). The earlier list of homework response fields (`id`, `teacher`, `completed`, `createdAt`, `updatedAt`) is marked as unconfirmed. The grades page records the four release stages and how the web client calculates averages (weighted by grading block and grade; displayed truncated). The integration does not apply that calculation.

## 2.0.0-beta.1

This version merges [tkarle's fork](https://github.com/tkarle/schulmanager-online-hass) (v1.4.4) and continues from there. It needs Home Assistant 2026.10 or newer. Existing entities, history and settings are kept when you update from v1.0.x or from the fork.

- **Two-factor login.** Setup asks for the code and remembers Home Assistant as a device. If the device is no longer accepted, Home Assistant asks for a new code. (Tested with a simulated server only.)
- **Several schools under one e-mail address.** The login now uses the right account of each school. One failing school no longer stops the others: Home Assistant names it, and adds it when it answers again. (Tested with a simulated server only.)
- **Reconfigure** also finds schools that were added to the account. The password can stay empty to keep the saved one.
- Updating no longer stops at names with an apostrophe, children with the same name, or entities of a child that left the school.
- Students with the same ID at two schools are both supported.
- New homework to-do list per student, and sensors for unread letters and messages.
- Lesson times that a school set for single weekdays are used.
- Entities of a module that never delivered data are unavailable instead of showing 0. Modules the school did not enable get no entities.
- From v1.0.10: sensors for school start and end.

The entries below are the releases of that fork.

## 1.4.4

- Fetch grades the way the Schulmanager web client does. The integration called `grades/get-grades`, which the web client does not have, so grades never loaded. It now asks for the school's current term and grading periods, selects the period for the student by grade level and branch, and requests the grading information for that student. Individual grades, grades from tests and exams, and final grades are mapped to their courses and subjects. Only grades within the selected period are kept, and a malformed course, grade or test row is skipped on its own instead of discarding the valid grades. (#20)
- Keep the grade sensors as they are: entity IDs, attribute names and options are unchanged, and averages stay simple and unweighted. Only the grading system "Noten 1 bis 6" enters them, with the school's tendency setting; points, annotations such as "n. b." and final grades do not. (#20)
- In a test with one parent account at a school where the grades module was inactive, the grades request returned a nested `403`. The integration reports this as `access_denied` with `last_api_status: 403` in `source_status`, and the other sources keep refreshing. A nested `500` from the homework request is reported as a module error. See [Grades and homework](documentation/Grades_API_Documentation.md). (#20)

## 1.4.3

- Label the homework option “Include homework” (“Hausaufgaben einbeziehen” in German) in both setup and options. The switch controls the homework fetch for sensors and the calendar. Existing settings carry over. (#18)
- Report a valid numeric API error code as `last_api_status` when a source fails and clear it after recovery. A module error can report its own code even when the enclosing request returns HTTP 200. Modules continue to refresh according to the configured options. (#18)
- Include aggregate API status counts per source in Home Assistant diagnostics. The counts contain only source names, numeric codes and totals. (#18)

## 1.4.2

- Show one timetable calendar event when a substitution covers a cancellation. Preserve unrelated cancellations, parallel courses, recurring lessons and unnumbered activities. (#15)
- Generate free hours only for empty periods between active numbered timetable entries, using the student's school grid. Keep gaps visible in timetable details and exclude them from daily counts and current or upcoming lessons. Skip days with only cancellations when finding the next school day and include scheduled weekend events. (#16)

## 1.4.1

- Use each school's own class-hour grid for lesson times in the schedule and calendar from the first refresh on. If the grid request fails, the last valid grid of the same school is kept. Explicit times from the API are preserved. (#11)
- Show “Briefe/Nachrichten einbeziehen” in the German setup dialog, and translate the reauthentication dialog and its success message into nine more languages. (#12)
- Declare the manifest category “Productivity & information” and update CI to `actions/checkout@v7` and `actions/setup-python@v6`. (#10)

## 1.4.0

- Replace the modified `LICENSE` text with the unchanged official Apache License 2.0 text, as the file's own title and appendix already declare, and add a `NOTICE` file with the original copyright line. GitHub and HACS can now identify the license.
- Ask for new credentials through Home Assistant's reauthentication flow when Schulmanager rejects the login (HTTP 401/403), during setup and while running. One flow is started per account, logins pause until the password is corrected, and the entry reloads once afterwards. Entry ID, entities, devices, options and school selection stay unchanged. Network errors and HTTP 503 keep the existing setup retry. A permission error of a single module or school is treated as a partial failure and does not start reauthentication.
- Update each school, student and API module independently. A failed source keeps its last valid data and its last success time and is marked stale, while valid updates of other sources stay visible. A valid empty answer replaces the previous content, whereas failed, missing and invalid answers no longer overwrite it. Sensors gain an additive `source_status` attribute; existing attributes are unchanged.
- Keep last valid data separate per school and student, so the same numeric student ID at two schools never shares cached data. Accept the known nested response shapes of homework, grades and exams. A school that rejects the login during later checks is no longer probed again.
- Show only data of the school that unambiguously owns a student ID. The owner school of each ID is stored once in the config entry. If several schools deliver the same ID without a recorded owner, if only another school delivers an ID after a school outage or reload, or if existing entities of an ID could belong to an unreachable school, the affected students are withheld and their entities are unavailable; entity IDs, devices and registry entries are kept. Supporting both students with the same ID is planned as a separate migration. Homework, class hours and the schedule are independent sources: an HTTP request error or a failed schedule no longer blocks them. Homework lists in all supported response shapes (`data: [...]`, `data: {homeworks: [...]}`, `homeworks: [...]`) reach sensors, calendars and events through one shared extraction. Homework items are read with documented plain-text fields as well as subject and task objects, so sensors, the homework calendar and the `schulmanager_homework_new` event show the same content.
- Avoid repeated logins for permission errors of a single module. A school that was temporarily unreachable during setup is retried during operation, and the entry reloads once when it answers again.

## 1.3.4

- Keep personal data and school content out of the integration's diagnostic export. Limit integration logs and the manual login helper to technical status information.
- Let Home Assistant retry setup after temporary connection failures when no configured school can load. Thanks to [macgeneral for the original proposal in #6](https://github.com/tkarle/schulmanager-online-hass/pull/6).
- Render external schedule text literally in the bundled card. Show an empty state or an entity status instead of sample lessons, and keep lessons from available sources visible.
- Resume interrupted entity registry upgrades from config-entry versions 1 and 2. Preserve entity IDs, device links and user settings, and record version 3 after confirming the registry write. Name conflicts and occupied unique IDs require review. See the [migration notes](documentation/Registry_Migration_v1.3.4.md) for entries previously marked as version 3.
- On first installation, Home Assistant can return HTTP 404 for the [bundled card](documentation/Custom_Card_Documentation.md#first-installation) if its configuration directory had no `www` folder at startup. Restart Home Assistant after the integration creates the folder, then reload the dashboard.

## 1.3.3

- Add a [dashboard gallery](documentation/dashboard-gallery/) with five copyable Home Assistant YAML examples and six previews generated exclusively from fictional data.
- Include calculated status badges, a complete Monday–Friday timetable grid, day and week views, and optional local calendar overrides.
- Provide a synthetic demo sensor package and an offline preview renderer. The examples are configured separately and do not install dashboard cards automatically.
- Documentation release: the integration behavior and minimum Home Assistant version are unchanged.

## 1.3.2

- Restore authentication after Schulmanager removed `/api/get-salt` (HTTP 404). Match the current web application's direct HTTPS `/api/login` request and remove the obsolete salt/hash step.
- Preserve school selection, existing credentials and the bounded authentication-refresh retry. No account reconfiguration is required.
- Add regressions for direct login, school selection, token renewal, login failures and reauthentication after an API rejection.

## 1.3.1

- Register student devices with `via_device_id` and config-entry-scoped identifier lookups. Preserve existing IDs, aliases and user metadata; do not automatically delete or merge ambiguous legacy devices.
- Discover `bundleVersion` in the current public web app's imported JavaScript chunks, including a unique same-file variable binding. Resolve URLs against redirect/base/resource URLs, retain stable order and bound resource count, depth, size and time.
- Distinguish detected values, previous detections, last API-confirmed values and the emergency fallback. Cache discovery for one hour and discovery failures for five minutes.
- Share a single retry budget across HTTP/nested 401/403 and explicit bundle-version rejections. Remove sensitive request/response debug output from the affected path.
- Add offline public-source fixtures and registry, discovery, cache, authentication and retry regressions; retain all calendar/AG and sensor regressions.
- Require HA 2026.10.0 in HACS metadata, remove the unsupported manifest `homeassistant` field and rely on HA's own aiohttp dependency.

## 1.3.0

- Document existing additional-lesson, manual period hiding, and school-event replacement workflows, including calendar description keys, period ranges, day/week views and helper-sensor requirements.
- Distinguish the integration, bundled experimental card, and separately configured extended dashboard. Installing this release does not install the private dashboard or its helper configuration.
- Expand the README's coverage of AG times, cancellations, highlighting controls, original values, field-level changes, data freshness and homework/grade events.
- Correct the cancellation option description: the default keeps cancellations visible when highlighting is off; enabling the hide option removes cancellation-only groups.
- Refresh sensor/card references and the documentation index against the current implementation, using synthetic examples only.
- Retain all 1.2.2 calendar fixes and previous integration extensions. This is a documentation and version update; Python and JavaScript behavior is unchanged.

## 1.2.2

- Keep calendar lessons when `subject` is null or empty by falling back to `subject_name`, then `Lesson`.
- Keep lessons without a class-hour number, including AGs, at their actual start/end times and omit the unavailable class-hour description.
- Add offline calendar regression tests for subject fallbacks, unnumbered lessons, API class times, substitutions, cancellations, highlighting, range filtering, and replacement/cancellation de-duplication. Fixtures contain synthetic data only.

## 1.2.1

- Rewrite the README to document the implemented sensors, events and cancellations, calendars, options, bundled schedule card, services, and dashboard examples.
- Fix the lookahead option so the configured 1–4 week range is used for schedule requests.

## 1.2.0

- Include school events such as Franziskustag in schedule sensors, with event titles and occupied class periods exposed as attributes.
- Count cancelled lessons and replacement events by occupied period so they do not inflate the active lesson count.
- Preserve raw cancellation and event entries for detailed schedule views.
- Keep cancelled lessons and school events out of the detected lesson-change list, and do not classify cancellations as substitutions.

## 1.1.3

- Fix config entry migration crashing on startup (`AttributeError: version cannot be changed directly, use async_update_entry instead`) on recent Home Assistant Core versions (confirmed on 2026.9.2). The 1.1.2 migration to version 3 (unique_id fix) set `config_entry.version` directly instead of going through `hass.config_entries.async_update_entry(...)`.

## 1.1.2

- Fix multi-school accounts never getting HA devices created (`UnboundLocalError` in `async_setup_entry`, silently swallowed).
- Fix the `get_grades` request to use the current `moduleName`/`endpointName` API format instead of the legacy `method`/`data` shape that the backend appears to have dropped (unverified against a live account - grades is opt-in).
- Remove a dead, shadowed duplicate of `get_class_hours` in `api.py`.
- Remove a dead, unreachable duplicate of `async_unload_entry` in `__init__.py`.
- Fix `diagnostics.py` reading a config-entry key (`api`) that was never stored, which made the service/multi-school diagnostics sections always empty.
- Make `unique_id` for per-student sensors and calendars derive from the stable `student_id` instead of the display name, avoiding collisions between same-named students and orphaned entities on name changes. Includes a one-time migration (config entry version 3) that rewrites existing entities' `unique_id` in place so history and customizations are preserved.
- Use Home Assistant's configured time zone (`dt_util.now()`) instead of the host's local time for "today"/"current lesson" calculations in the coordinator.
- Cache the institution-wide class-hours (period-to-time) grid once per refresh cycle instead of re-fetching it per student.
- Cache resolved institution display info (name/city/address) in the config entry so `async_setup_entry` doesn't re-authenticate and re-fetch it on every Home Assistant start.
- De-duplicate the institution-name/address-building logic and the per-student API-instance lookup into shared helpers (`institution_utils.py`, `student_utils.py`).
- Use `.get(...)` defensively when reading primary-teacher fields to avoid a possible `KeyError`.

## 1.0.10

- Retry schedule requests once when Schulmanager returns authentication or nested API status 401/403.
- Refresh the authentication and bundle-version cache before retrying rejected requests.
- Handle lessons without start times or class-hour numbers during sorting (Issue #9).

## 1.0.9

- Keep Schulmanager sensor list and dictionary attributes stable when API data is missing, unavailable, or partially malformed.
- Reuse the last successful student data during temporary schedule, homework, grade, or exam API failures.
- Add explicit data status metadata for loaded, partial, stale, and not-yet-loaded student data.
- Add tests covering normal data, empty API responses, timeouts, authentication failures, partial fields, and last-successful-data fallback.
