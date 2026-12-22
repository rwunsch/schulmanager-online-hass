# Homework: what the data says and how the integration uses it

This page records what is known about homework in Schulmanager Online and what the integration claims from it. Every statement carries an evidence class (see below). Nothing on this page comes from a real account's homework data: no account with homework released for parents was available. Examples are synthetic.

## Evidence classes

| Class | Meaning |
|---|---|
| **A** Vendor documentation | Official help pages of Schulmanager Online (read December 2026) |
| **B** Vendor screenshot | Official screenshot on a help page; shows the user interface, not field names |
| **C** Static web-client analysis | Read from the public JavaScript the web application serves to everybody (no login) |
| **D** Authenticated API test | Observed with a real account, status codes and counts only |
| **E** Synthetic test data | Invented fixtures of this repository's tests; they test our code, not the API |
| **F** Unconfirmed assumption | Plausible, but without evidence |

## The request

| Fact | Evidence |
|---|---|
| The homework page sends module `classbook`, endpoint `get-homework`, parameter `student: {id}` | C |
| The page reads the answer as a list, sorts it by `date` and `subject`, newest first, and groups it by `date` | C |
| Parents and students see a list headed by one day per group, with the subject and the task text below | B (screenshot of the parent view) |
| The integration sends exactly this request and accepts `data: [...]`, `data: {homeworks: [...]}` and `homeworks: [...]` | E |
| `classbook/get-homework` answered a nested `500` for one parent account whose school had not released homework | D |

```json
{"moduleName": "classbook", "endpointName": "get-homework", "parameters": {"student": {"id": 1}}}
```

## Fields

| Field | Status | Evidence |
|---|---|---|
| `date` | Confirmed field. Day of the lesson the homework was entered for, **not a due date** (see below) | C, B |
| `subject` | Confirmed field, plain text | C |
| `homework` | Confirmed field, plain text | C |
| `id` | **Not confirmed.** Not used by the web client for homework; the integration does not rely on it | F |
| `teacher` | **Not confirmed** | F |
| `completed` | **Not confirmed.** The web client shows no completion state for homework | F |
| `createdAt`, `updatedAt` | **Not confirmed** | F |
| `dueDate` | **Not confirmed.** The web client has no homework due date (the only `dueDate` fields in the client belong to invoices) | C |

Earlier versions of this page listed `id`, `teacher`, `completed`, `createdAt` and `updatedAt` as response fields with example values. Those came from an unverified description. They are not part of what the integration relies on.

## What the `date` means

* The classbook export of the web client lists homework as a column of a taught lesson: date, class hour, subject, lesson content, **homework**, comment (C).
* The setting that releases homework to parents and students is described by the client as: parents and students see, for every day, a list of the homework that was *assigned* (“für jeden Tag eine Liste der aufgegebenen Hausaufgaben”) (C).
* The web client has a teacher-side lookup `get-homework-of-day` keyed by date, lesson and substitution (C).
* The vendor's help page on homework visibility does not say what the date is (A).

So the `date` is the date of the lesson the homework was entered for. The integration therefore treats it as a **lesson date** and does not claim that something is due on that day. Whether homework is usually due at the next lesson of the subject is a school habit, not something the data says.

## What the integration does with it

| Feature | Behaviour |
|---|---|
| Homework Due Today / Due Tomorrow | Count the items dated today and tomorrow. Names and entity IDs are unchanged; attributes `date_meaning: lesson_date` and `due_date_available: false` say what the date is |
| Homework Upcoming | Items dated within the next seven days after today |
| Homework Overdue | **Unknown.** Without a due date and without a completion state nothing can be called overdue. The sensor has no value (`unknown`) and the attribute `reason` is `no_due_date_in_schulmanager_data`. Earlier versions counted every past item |
| Homework Overview (new) | All items grouped by date, newest day first, for dashboards: the last 28 days and everything ahead, at most 100 items. The list is kept out of the recorder database |
| To-do list | One list per student, newest date first. Items carry no due date. Ticking an item saves the status locally in Home Assistant across restarts without sending it to Schulmanager |
| Calendar | One event per item on its date at a fixed 18:00 display slot. The slot is a display choice, not a deadline; the description says “lesson date, no due date provided” |
| Event `schulmanager_homework_new` | Fired for new items; unchanged |

Items whose `date` is missing or malformed belong to no day. They never raise an error, are counted in `undated_count`, and appear last in the overview and the to-do list.

For automations: to be reminded in the evening of what was entered today, trigger on the count of “Homework Due Today” or on the new-homework event. Do not use “Homework Overdue”.

## Visibility, modules and errors

| Fact | Evidence |
|---|---|
| By default parents and students cannot see homework; the school enables it in the classbook settings under “Sichtbar für Schüler/Eltern” | A, B |
| The setting is `homeworkIsVisibleForStudents` of the classbook; `showHomework` and `topicsAreVisibleForStudents` are other settings (`showHomework` belongs to the teacher's column selection; neither decides release) | C |
| The integration reads `main/get-active-modules` and `get-settings` once per school and hour. A school without the active module `classbook` is not asked for homework. `homeworkIsVisibleForStudents` is reported in `source_status.homework.release` only: an account with it `false` and `showHomework` `true` was seen to receive homework, so it never blocks the request | C (request shapes), D (module list seen once) |
| For one school with the setting off, `get-homework` answered a nested `500` | D |
| Whether the server also answers `500` for other reasons is not known; a `500` alone is therefore reported as `api_error`, not as “not released” | F |

`source_status.homework.availability` says which case applies: `available`, `empty`, `not_active`, `access_denied`, `api_error` or `unknown` (homework is never `not_released`; only a refused request says it is not available). An unknown or unreadable setting never blocks the request.

## Still open

* What `get-homework` returns for an account whose school has released homework: the list length and window (whole year or recent weeks?), and whether further fields exist. Only such an account can show this.
* Whether homework may be entered for future lessons (the integration handles both).

## Related

* [Grades and homework: how the web client retrieves them](Grades_API_Documentation.md)
* [Sensors](Sensors_Documentation.md)
