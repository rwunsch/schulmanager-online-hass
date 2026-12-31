# Schulmanager Online for Home Assistant

[![Latest release](https://img.shields.io/github/v/release/rwunsch/schulmanager-online-hass)](https://github.com/rwunsch/schulmanager-online-hass/releases)
[![HACS](https://img.shields.io/badge/HACS-Integration-orange.svg)](https://hacs.xyz/)
[![License](https://img.shields.io/github/license/rwunsch/schulmanager-online-hass)](LICENSE)

A custom Home Assistant integration for [Schulmanager Online](https://login.schulmanager-online.de/). It provides timetable, change, homework and exam sensors, calendars, and a bundled Lovelace timetable card. You can connect several accounts in one Home Assistant instance and monitor students from multiple schools.

The extended school dashboard also supports **additional lessons (Zusatzunterricht), hiding individual periods, and replacing lessons with school events through a separate calendar**. These features use separately configured HA templates and dashboard cards. They are documented in the [dashboard extensions guide](documentation/Dashboard_Extensions.md); installing the integration alone does not install that dashboard.

New in v2.0: **two-factor login**, a working login for **several schools** under one e-mail address, homework lists you can tick off, and sensors for unread letters and messages. See the [changelog](CHANGELOG.md).

Home Assistant **2026.10.0 or newer** is required for entry-scoped device registry APIs. Existing device/entity identifiers and calendar behavior are retained. See the [maintenance notes](documentation/Maintenance_2026-10.md) for bundle discovery, fallback policy and migration details.

## Timetable card

For a ready-made week view, the [Stundenplan Card](https://github.com/fabel-smith/stundenplan-card) by @fabel-smith works with Home Assistant timetables, and its [Stundenplan Suite](https://github.com/fabel-smith/stundenplan-suite) prepares them for the card. This integration offers the suite's data format through the action `schulmanager_online.get_schedule`; support for it on the suite's side is requested in [#10](https://github.com/rwunsch/schulmanager-online-hass/issues/10). Both are separate projects and are not installed with this integration.

## Related projects

Other Home Assistant integrations for Schulmanager Online, tools that use its data, and projects that only sound similar are listed in [Related projects](documentation/Related_Projects.md). Note: the HACS entry **"Eltern Portal Manager Bavaria"** ([FabusMingAI/ha-schulmanager](https://github.com/FabusMingAI/ha-schulmanager)) is for the Bavarian Eltern-Portal, not for Schulmanager Online.

## Dashboard gallery

[![Schulmanager timetable with a room change, cancellation and exam — synthetic data](documentation/dashboard-gallery/screenshots/02-tagesplan.png)](documentation/dashboard-gallery/README.md)

[Open the dashboard gallery](documentation/dashboard-gallery/README.md) for five copyable Home Assistant examples: a quick overview, day/week lists, local calendar rules, calculated badges, and a complete Monday–Friday timetable grid. The preview images use **entirely fictional data** and show the rendered templates in an offline demo.

## Feature map

| Feature | Provided by | Details |
| --- | --- | --- |
| Multiple accounts and schools | Integration | Add one integration entry per email address. A single login can also cover several schools. |
| Two-factor login | Integration | Enter the code once; Home Assistant is then remembered as a device |
| School account sign-in (SSO) | Integration | **Experimental, untested with real SSO schools.** IServ, Office 365, ID-Broker, VIDIS, logoDIDACT: sign in in the browser, paste the address. See [SSO login](documentation/SSO_Login.md) |
| Localized setup and reauthentication | Integration | 11 languages. Newer texts, such as the two-factor step, are available in German and English only |
| Eleven timetable sensors per student | Integration | School start/end, current/next lesson, today, tomorrow, next school day, both weeks, changes today, detected changes |
| AGs and lessons without a period number | Integration | Actual start/end times are retained in calendar events |
| Substitutions and original values | Integration | Subject, room, teacher and comment before/after values where supplied by the API |
| Cancellations and school events | Integration | Explicit lesson types, calendar cancellation controls, next-week event and occupied-period totals |
| Additional lessons from a personal calendar | Extended dashboard | Extra entries with time, period, room, teacher and optional icon |
| Manually hide or replace periods | Extended dashboard | Calendar description rules such as `Action: hide` or `Action: replace` |
| Day/week plans, exam badges, end-of-school summaries | Extended dashboard | Combines timetable attributes, exams and calendar additions |
| New homework and grade notifications | Integration + your automations | `schulmanager_homework_new` and `schulmanager_grade_new` events |
| School calendar and holidays | Integration | Events and holidays of the school as a calendar, a Holiday binary sensor; fetched every four hours (API unverified, see [School calendar](documentation/School_Calendar.md)) |
| Parent-teacher meetings, learning units | Integration | Calendar and next-meeting sensor for booked meetings, parent talks and conferences; opt-in count of new learning units (never opens a unit). Item fields partly inferred, see [Meetings](documentation/Meetings.md) |
| School today, schedule changed | Integration | Binary sensors per student |
| Sick notes, class book, absences (opt-in, sensitive) | Integration | Each off by default; see [Sensitive modules](documentation/Sensitive_Modules.md) |
| Teacher timetable (untested) | Integration | A teacher account's own lessons as a calendar and current/next lesson sensors; accounts with teachers but no children can be set up too |
| Week plan for other cards | Integration | `schulmanager_online.get_schedule` returns the structured timetable (format of the Stundenplan Suite's `get_schedule` contract) |
| Independent updates and cached data | Integration | A failed source keeps its last successful data while the other sources continue updating. See `source_status` for details. |

The dashboard extensions are separate from the bundled experimental `schulmanager-schedule-card`. Their installation-specific dashboard YAML and helper sensors are not shipped as an automatically installed add-on. The guide explains the requirements and the calendar format used by the existing extension.

## Features

### Timetable sensors

Each student gets sensors for:

- Current lesson and next lesson
- Lessons today, tomorrow, and on the next school day
- Lessons this week and next week
- Changes today and detected timetable changes

Schedule sensors include structured `lessons` attributes with date, period, time, subject, room, teacher, lesson type, and substitution details where the API provides them. Subject names are also exposed as `subject_sanitized` for templates and voice announcements. Timetable, homework, exams and grades refresh independently. When a source fails, its last successful data stays available, and other sources can still update. The `source_status` attribute shows each source's status and last successful refresh; a failed source also shows the numeric API status as `last_api_status` when the API reported a valid one. The `data_status` and `last_error` attributes summarize the overall state.

Changed lessons can retain `original_subject`, `original_room`, `original_teacher` and `original_comment`. The **Changes Detected** sensor exposes field-level before/after values, including `subject_old`/`subject_new`, `room_old`/`room_new` and `teacher_old`/`teacher_new` when those fields changed. API-provided original values can be used on the first refresh, without needing a previous poll. See the [current sensor reference](documentation/Sensors_Documentation.md).

Free periods are represented as `type: freeHour` in timetable attributes and are omitted from calendar entries. The extended dashboard distinguishes internal free periods from empty cells before and after school. Raw sensor row counts can include free periods and cancellation rows; use the documented attributes and lesson types for attendance summaries.

The **Lessons Next Week** sensor reports active lessons, school events, and cancelled periods separately. If a school event replaces cancelled lessons, the event and cancellation entries remain available in the `lessons` attribute, while counts are de-duplicated by date and period. For example:

```text
6 lessons, 5 subjects; Franziskustag (6 periods); 6 cancelled
```

Its attributes include `total_lessons`, `scheduled_periods`, `event_periods`, `cancelled_periods`, `lessons_by_day`, `scheduled_periods_by_day`, `events`, `cancelled_lessons`, and the complete `lessons` list. Event lesson rows use `type: event` and expose the event name as `subject` and `event_title`. Cancelled rows use `type: cancelledLesson` and preserve original subject, room, and teacher values when available.

### Homework, exams, and grades

- Optional homework sensors: items dated today, items dated tomorrow, items dated in the next seven days, and an overview grouped by date. Schulmanager sends the date of the lesson a homework was entered for, but no due date and no completed status, so the overdue sensor has no value. See [Homework](documentation/Homework_API_Documentation.md).
- Optional exam sensors: today, this week, next week, and the next 30 days.
- Optional experimental grade sensors: an overall average and one average per subject, and an overview grouped by subject. The averages are the integration's own **unweighted** calculation, not Schulmanager's official average, and are withheld when the school does not release averages to parents. See [Grades](documentation/Grades_API_Documentation.md).
- Modules the school has not booked, or has not released for parents and students, are not requested; `source_status` says which case applies.
- A homework to-do list per student. Items you tick off are remembered in Home Assistant only, with the time they were ticked off; nothing is sent to the school. Deleting an item hides it for good, even though Schulmanager still lists it. The blueprint [`cleanup_homework.yaml`](blueprints/automation/schulmanager_online/cleanup_homework.yaml) deletes items daily that were completed more than N days ago (default 14): import it under **Settings → Automations & scenes → Blueprints → Import blueprint** with the file's GitHub URL.
- Sensors for the number of unread letters and messages per school, and the event `schulmanager_online_letter_new` for each new parent letter (see [New parent letters](#new-parent-letters)).
- A schedule calendar is created for each student. Homework and exam calendars can be enabled in the integration options.

### School calendar, holidays and binary sensors

Each student also gets a **School Calendar** with the events and holidays of the school (Schulmanager's calendar module), and the binary sensors **School Today** (a lesson takes place today), **Holiday** (today is within a holiday of the school calendar; unavailable without calendar data) and **Schedule Changed** (a change or cancellation today or up to the next school day, listed in the `changes` attribute, which is not recorded). The account device has a **Refresh** button with the same five-minute limit as the `refresh` action. The calendar is fetched at most every four hours per school with the existing session; a refusal never triggers a login and only makes the calendar unavailable. The calendar request and answer are **not verified against the live server** yet. Details: [School calendar, holidays and week plan](documentation/School_Calendar.md).

A device of a student who is no longer on the account can be deleted from the device page.

Per student, **School Status** is a traffic light (red: exam today or tomorrow, or a lesson changed today; yellow: homework dated tomorrow or an exam within three days; green otherwise) with the `reasons` as an attribute. The account device has a diagnostic **Last Fetch** sensor: the time of the last successful refresh and the state of every source (`ok`, `error`, `refused`, `not_active`, `skipped`). Rules: [Sensors](documentation/Sensors_Documentation.md#school-status-traffic-light).

### Sick notes, class book and absences (opt-in, sensitive)

Three separate options, **all off by default**, load sensitive data about your child: **sick notes** (binary sensor *Sick Today* with `unexcused_count`, calendar *Sick Notes*), **class book entries** (calendar *Class Book*, a counter for the school year and the event `schulmanager_online_classbook_new`) and **absence statistics** (sensor *Absences* with days and lessons, excused and unexcused). Once on, the data is in Home Assistant's history database and backups and visible to every Home Assistant user. They are read at most hourly, never log in, are skipped for six hours after a refusal and never appear in diagnostics. A teacher account additionally gets its own timetable on a teacher device (**untested**). Details, request shapes and what is verified: [Sensitive modules](documentation/Sensitive_Modules.md).

### Timetable calendars, AGs, and cancellations

The timetable sensors and lesson calendars use each school's own class-hour grid from the first refresh. If a school's grid request fails, its last successful grid is used. Missing times fall back to built-in estimates when neither source provides a matching time. Explicit start and end times from Schulmanager are kept, including those for unnumbered AGs and special lessons. A missing or empty subject falls back to `subject_name`, then `Lesson`.

Calendar entries include subject, period when present, room, teachers, lesson type and comment when available. With highlighting enabled, substitutions use `🔄` and cancellations use `❌ … (Cancelled)`. With highlighting disabled, substitutions use a plain title and visible cancellations use `X … (Cancelled)`.

| Highlight schedule changes | Hide cancellations when highlight is off | Calendar result |
| --- | --- | --- |
| On | Either | Highlighted substitutions and visible cancellations |
| Off | Off (default) | Plain substitution titles; cancellations remain visible |
| Off | On | Plain substitution titles; cancellation-only groups are hidden |

When the source entries share a day and period, an active replacement takes precedence over the cancelled original. Repeated cancellation entries in that group produce one event. This calendar grouping does not remove the detailed source rows from timetable sensor attributes.

The integration's timetable calendar is generated from Schulmanager data. To add a personal lesson, hide a period, or replace several periods in the extended dashboard, use a **separate writable calendar** as described below. Those local display rules do not edit the school's timetable or the integration's generated calendar.

### Additional lessons and manual calendar rules

The extended dashboard reads a separate calendar through template sensors with an `events` attribute. A timed entry with a title adds a lesson; its description can specify:

```text
Class Hour: 8
Room: R101
Teacher: Example Teacher
Icon: mdi:human-male-board
```

Use `Action: hide` with `Class Hour: 3-4` to hide those periods on the entry's date. Use `Action: replace` with a title such as `Project day` and `Class Hour: 1-5` to show a school event in place of those lessons. The supported German keys include `Aktion`, `Stunde`, `Raum`, `Lehrer` and `Symbol`.

The [dashboard extensions guide](documentation/Dashboard_Extensions.md) includes complete add/hide/replace examples, refresh behavior, helper sensor requirements, day/week views and the limits of these local overrides.

### Lovelace timetable card

The integration bundles `schulmanager-schedule-card`, with weekly matrix, weekly list, daily list, and compact views. Home Assistant serves it from the integration's own folder and loads it when the integration starts; nothing is written to your configuration folder. Point the card at a student's **This week** sensor. The card is experimental. It shows an empty state or an entity status when timetable data is unavailable, never sample data. Use the extended dashboard for external-calendar `Action` rules. See the [bundled card reference](documentation/Custom_Card_Documentation.md).

The examples below use placeholder entity IDs. Select the actual IDs created for your student under **Settings → Devices & services → Schulmanager Online**.

## Installation

### HACS

1. In HACS, search for **Schulmanager Online**.
2. Download it and restart Home Assistant.
3. Open **Settings → Devices & services → Add integration**, search for **Schulmanager Online**, and sign in.

If the search finds nothing, the integration is not in the HACS default list yet. Add it as a custom repository instead: in HACS, open **⋮ → Custom repositories**, add `https://github.com/rwunsch/schulmanager-online-hass` with the type **Integration**, then continue with step 2.

### Manual

Download `schulmanager_online.zip` from a [release](https://github.com/rwunsch/schulmanager-online-hass/releases) and unpack it into `<config>/custom_components/schulmanager_online` (the ZIP holds the folder's contents), then restart Home Assistant and add the integration from **Settings → Devices & services**.

## Setup and options

Sign in with the email address and password for your Schulmanager Online account. To connect another account with a different email address, use **Add integration** again; the same address in other upper or lower case counts as the same account. If one login already gives you access to several schools, setup discovers the schools and their students in a single entry.

If your account uses two-factor login, setup asks for the code from the e-mail or your authenticator app, one school at a time. You normally need it only once.

**School account (single sign-on, experimental).** If your school signs you in with IServ, Office 365, ID-Broker, VIDIS or logoDIDACT and you have no Schulmanager password, choose **School account / single sign-on (experimental)** when adding the integration. Search your school, open its sign-in link in a browser, sign in, then copy the full address from the address bar (it contains `#userdevice=`) and paste it. No password is stored; when the sign-in expires, Home Assistant asks for a new address. This is **untested against real single sign-on schools**; see [SSO login](documentation/SSO_Login.md).

To change the password, enter a new code or add a new school later, open the integration and choose **Reconfigure**. Entities and history are kept. See [troubleshooting](documentation/Troubleshooting_Guide.md#one-school-is-missing) if one school is missing.

The setup, options and reauthentication dialogs are available in Danish, Dutch, English, French, German, Italian, Polish, Portuguese, Russian, Spanish and Swedish. The German setup labels the letters and messages option **Briefe/Nachrichten einbeziehen**.

In the integration's **Configure** dialog, you can set:

| Option | Description | Default |
| --- | --- | --- |
| Weeks to look ahead | Timetable range, from 1 to 4 weeks | 2 |
| Include homework | Create homework sensors, calendar and to-do list | On |
| Include exams/tests | Create exam sensors and calendar | On |
| Include letters/messages | Fetch letters, count unread ones and announce new letters | On |
| Include unread messages | Count unread messages; their content is not read | On |
| Include grades | Fetch grades and create average sensors | Off |
| Highlight schedule changes | Use emoji markers for substitutions and cancellations in the timetable calendar | On |
| Hide cancellations when highlight is off | Hide cancellation-only calendar entries while highlighting is disabled | Off |
| Exclude subjects from the schedule | Comma-separated subject abbreviations or names (e.g. `Ku, Mu`) left out of all timetable sensors, calendars and `get_schedule` | Empty |
| Load sick notes / class book entries / absence statistics (sensitive) | Sensitive data about your child, see [Sensitive modules](documentation/Sensitive_Modules.md) | Off |

The integration polls Schulmanager Online every 15 minutes by day and hourly from 22:00 to 06:00 (local time). With the default options that is about 480 requests in about 170 HTTP calls a day for one school; see [Load on the Schulmanager backend](documentation/Backend_Load.md). Timetable sensor calculations use Home Assistant's configured local time zone.

### Which servers it contacts

The integration talks to `login.schulmanager-online.de`. To learn the current version of the Schulmanager web app, which the API expects, it also downloads that web app's public JavaScript files from the addresses the Schulmanager login page names (these can be on a content delivery network). These downloads carry no login, cookie or personal data. Nothing is sent anywhere else.

## Dashboard examples

### Schedule summary

```yaml
type: entities
title: School
entities:
  - entity: sensor.your_student_current_lesson
    name: Current lesson
  - entity: sensor.your_student_next_lesson
    name: Next lesson
  - entity: sensor.your_student_lessons_today
    name: Lessons today
  - entity: sensor.your_student_changes_today
    name: Changes today
```

### Next-week event and cancellation details

```yaml
type: entities
title: Next week
entities:
  - entity: sensor.your_student_lessons_next_week
    name: Lessons, events, and cancellations
    secondary_info: last-changed
```

To build a grid or a custom card, use the sensor's `lessons` attribute. Each row contains a `date`, `class_hour`, `time`, `type`, and display fields. Event rows contain `event_title`; cancelled lessons retain `original_subject`, `original_room`, and `original_teacher` where available. The separate `events` attribute groups an event by title and date and lists its periods.

For example, a template can show the event periods without counting the cancelled originals again:

```jinja
{% set events = state_attr('sensor.your_student_lessons_next_week', 'events') or [] %}
{% for event in events %}
{{ event.title }} on {{ event.date }}: periods {{ event.periods | join(', ') }}
{% endfor %}
```

### Calendar

```yaml
type: calendar
initial_view: listWeek
entities:
  - calendar.your_student_lessons
  - calendar.your_student_homework
  - calendar.your_student_exams
```

Homework and exam calendar entities only exist when their options are enabled.

## Blueprints

Ready-made automations; import with the button or under **Settings → Automations & scenes → Blueprints → Import blueprint**:

- **Morning summary** ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frwunsch%2Fschulmanager-online-hass%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fschulmanager_online%2Fmorning_summary.yaml)): one message at a set time on chosen weekdays with school hours, lessons, changes, exams, homework dated today and open to-do items; optionally only on school days or only when something is due.
- **Schedule change alert** ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frwunsch%2Fschulmanager-online-hass%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fschulmanager_online%2Fschedule_change_alert.yaml)): a message when a lesson of today or the next school day changes or is cancelled, held back during quiet hours.
- **Parent letter summary** ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frwunsch%2Fschulmanager-online-hass%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fschulmanager_online%2Fletter_summary.yaml)): when a new parent letter arrives, an AI Task of your choice summarises it (what to do and by when first) and the summary is sent as a message. The letter's text goes to that AI Task's provider; choose a local one if it must not leave your home. Without a text, or if the AI Task fails, the message has the title and the reply deadline.
- **Clean up homework** ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frwunsch%2Fschulmanager-online-hass%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fschulmanager_online%2Fcleanup_homework.yaml)): deletes ticked-off homework after N days.

Details: [Automation examples](documentation/Automation_Examples.md#-blueprints).

## Automation example

Notify when the state of the next-week summary changes:

```yaml
alias: School schedule update
triggers:
  - trigger: state
    entity_id: sensor.your_student_lessons_next_week
actions:
  - action: notify.mobile_app_phone
    data:
      title: School timetable update
      message: >-
        {{ states('sensor.your_student_lessons_next_week') }}
mode: single
```

For detailed changes, read the `changes` attribute from the **Changes Detected** sensor. Each item includes a date, period, change type, previous and current lesson data, and a description. Explicit cancellations and school events are represented in the timetable rather than being reported as field edits.

### New homework and grade events

The integration also fires `schulmanager_homework_new` and `schulmanager_grade_new` on Home Assistant's event bus. Both include `student_id` and `subject`; homework events add `homework` and `date`. They carry no student name and no grade value, because Home Assistant stores events in its history database; read the grade from the grade sensors. Grade fetching must be enabled for grade events.

The first successful load seeds the known items without notifying about existing homework or grades. Later refreshes emit events for newly seen keys. This tracking is held in memory and starts again after the integration restarts. The events do not create notifications by themselves. See [event payloads and notification examples](documentation/Integration_Events.md).

### New parent letters

With **Include letters/messages** on, each new parent letter fires `schulmanager_online_letter_new` once, with `institution_id`, `letter_id`, `title`, `sent`, `answer_deadline` and the number of `attachments`. The event carries no letter text and no student fields, because Home Assistant stores events; the title is passed on as the school wrote it. The response-only action `schulmanager_online.get_letter` returns the letter with its `text` (plain text, while the letter is unread, if Schulmanager delivers one), for automations that need it. Its answer is not written to the history database, but the traces of an automation that uses it keep it. Neither opens the letter in Schulmanager: it stays unread there. Letters that already exist, or that arrive while Home Assistant is stopped, are not announced, and neither are more than five from one school at once (that points to an incomplete earlier list). The blueprint **Parent letter summary** has an AI Task summarise each new letter and sends the summary to a phone (see [Blueprints](#blueprints)).

## Services

The integration provides these `schulmanager_online` services:

- `refresh`: request an immediate data refresh; limited to once every five minutes.
- `clear_cache`: clear cached authentication tokens so the next update authenticates again.
- `get_letter`: response-only; returns one parent letter the integration already has (title, dates, number of attachments and plain `text` while the letter is unread), by the `letter_id` of the `schulmanager_online_letter_new` event, optionally with its `institution_id`. It does not contact Schulmanager and does not mark the letter as read.
- `get_schedule`: response-only; returns the structured week plan the integration already has (lessons per day with times, period, subject, course, teachers, rooms, status and changes), optionally for one `config_entry_id` or `student_id`. It does not contact Schulmanager. The format follows the `get_schedule` contract of the [Stundenplan Suite](https://github.com/fabel-smith/stundenplan-suite); the suite currently calls this action only under the domain `schulmanager`, see [School calendar](documentation/School_Calendar.md#schulmanager_onlineget_schedule).

## Troubleshooting

1. Confirm the integration is loaded under **Settings → Devices & services** and that its student device has entities.
2. Check **Developer tools → States** for each sensor's `data_status` and `last_error` attributes. Use `source_status` to see which data source failed and when it last updated.
3. Use the `schulmanager_online.refresh` service to request an update.
4. If Schulmanager rejects the saved password, Home Assistant shows **Needs attention** on the affected account. Choose **Reconfigure** and enter the current password. The integration reloads the account and keeps its devices, entities and options. [Reauthentication troubleshooting](documentation/Troubleshooting_Guide.md#home-assistant-asks-to-re-authenticate)
5. For detailed logs, add this to `configuration.yaml` and restart Home Assistant:

   ```yaml
   logger:
     logs:
       custom_components.schulmanager_online: debug
   ```

Share only reviewed technical excerpts when opening an issue. See [Collecting debug information](documentation/Debug_Information_Collection.md).

## Development and support

- [Issues](https://github.com/rwunsch/schulmanager-online-hass/issues)
- [Releases](https://github.com/rwunsch/schulmanager-online-hass/releases)
- [Changelog](CHANGELOG.md)
- [Sensor attribute reference](documentation/Sensors_Documentation.md)
- [Additional lessons, manual cancellations, and dashboard extensions](documentation/Dashboard_Extensions.md)
- [Homework and grade events](documentation/Integration_Events.md)
- [Documentation index](documentation/README.md)
- [API troubleshooting](documentation/Schedule_API_Troubleshooting.md)

This project is not affiliated with Schulmanager Online. Licensed under the [Apache License 2.0](LICENSE); see [NOTICE](NOTICE) for attribution.

### Release process

1. Prepare the version in the integration manifest and the matching section in `CHANGELOG.md` in a pull request.
2. After merging, confirm that HACS, Hassfest and the offline tests pass on the release commit on `main`. Create and push the tag `vX.Y.Z` at that exact commit.
3. Publish the GitHub release with the title **Schulmanager Online vX.Y.Z** and the notes from the matching changelog section at the tagged commit. With GitHub CLI, use `gh release create vX.Y.Z --verify-tag --title "Schulmanager Online vX.Y.Z" --notes-file release-notes.md`.
4. The workflow **Attach the integration ZIP to the release** then adds `schulmanager_online.zip`, which HACS installs (`zip_release` in `hacs.json`). It stops if the manifest version does not match the tag. Check that the file is on the release; to add it to an existing release, run the workflow by hand with the tag.

## Authors and acknowledgements

- **Robert Wunsch ([@rwunsch](https://github.com/rwunsch))** — the original integration.
- **[@tkarle](https://github.com/tkarle)** — the fork merged in v2.0: independent updates per school and module, original lesson values, grades, calendar fixes, dashboard gallery, tests and much of the documentation.
- **[@cpetry](https://github.com/cpetry)** — asynchronous-operation and logging improvements, additional checks, and the correction to the tomorrow lesson count.
- **[MrIcemanLE/Schulmanager-homeassistant](https://github.com/MrIcemanLE/Schulmanager-homeassistant)** — an independent integration that worked out the two-factor login and the login by user ID. Several parts here follow its code: the schedule export, the homework and grade events, the actions, the calendar highlighting, the sick-note and class-book requests, the teacher timetable, the parent-letter fields and the to-do lists (MIT, see `NOTICE`).
- **[MichelFR/ha-schulmanager-online](https://github.com/MichelFR/ha-schulmanager-online)** — an independent integration whose endpoints and formats the school-account sign-in, the absence statistics and the school calendar follow (MIT, see `NOTICE`).

Thank you to everyone who contributes code, reports issues, tests changes or improves the documentation. The complete history is on the [contributors page](https://github.com/rwunsch/schulmanager-online-hass/graphs/contributors) and in the Git history.
