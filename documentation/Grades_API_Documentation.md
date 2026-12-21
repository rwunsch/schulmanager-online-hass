# Grades and homework: how the web client retrieves them

This page records what the public Schulmanager web application does for grades and homework, and how the integration follows it. It is based on the JavaScript the web application serves to everybody (the same files that supply the `bundleVersion`) and on the model catalogue the application loads before login (`POST /api/models`). It contains no account data and no response from a real account.

Everything below was read statically from that code. Nothing here was verified against a logged-in account; the open questions at the end say what that would take.

## Grades

### There is no `get-grades`

The web client contains no `get-grades` endpoint. The integration used `grades/get-grades` with `student: {id}` up to version 1.4.3. That call does not exist in the web client, so the module answering with a nested `404` is consistent with an unknown endpoint. A `404` alone does not say whether the account may see grades.

### The call the web client sends

The student grade page (`main.modules.grades.student`, open to parents and students) requests:

```json
{
  "moduleName": "grades",
  "endpointName": "get-grading-information-for-student",
  "parameters": {
    "studentId": 1,
    "termId": 2,
    "start": "YYYY-MM-DD",
    "end": "YYYY-MM-DD",
    "gradingPeriodType": "entireYear"
  }
}
```

The numbers above are placeholders. All values come from the school's own data, in these steps (the integration sends independent steps in one HTTP request):

| Step | Request | Used for |
|---|---|---|
| 1 | `main/get-current-term` (no parameters) | `termId` |
| 2a | `grades/get-grading-periods-for-term` with `termId` | all grading periods of the term (`type`, `start`, `end`, `gradeLevel`, `branchId`) |
| 2b | model request `main/student` `findByPk(studentId, {attributes: [gradeLevel, branchId]})` through `grades/poqa` | the student's grade level and branch |
| 2c | model request `main/subject` `findAll` through `grades/poqa` | subject names and abbreviations |
| 2d | `main/get-grading-system-settings-of-term` with `termId` | tendency value of the "Noten 1 bis 6" scale |
| 3 | `grades/get-grading-information-for-student` | the grades |

Model requests carry `uiState: "main.modules.grades.student"`, as the web client reports it from that page.

### Which term and period

* **Term:** the school's current term, not a configured year.
* **Periods of the student:** all periods of the term filtered by the student's grade level and branch, first an exact match, then grade level only, then branch only, then periods naming neither.
* **Period type:** `entireYear` when the student's periods contain it; otherwise the period that contains today and ends first; with none containing today, the one that ends first.
* **`start` / `end`:** earliest start and latest end of the student's periods of that type.
* **Grades kept:** only grades dated within the period that was selected. The request covers every period of the chosen type, like the web client's, but a grade of another period of that type (for example the first half year while the second one is selected) is not returned.
* **No period for the student:** type `undefinedPeriod` with a window from one year before to one year after today.

The web client lets users pick another period through a `periodType` query parameter. The integration uses the default selection only. A student's periods and the term are read on every refresh, so a new school year or period needs no change.

### Answer and sensors

The answer contains `courses`, `students`, `indiviualGrades` (sic), `gradingEvents` and `finalGrades`. Subject names are not part of it. Grades use the format `<grading system>~<value>[~<annotation>]`:

* System `0` is "Noten 1 bis 6" (`2`, `2.5`, `2+`, `-2`). The web client reads a plus as the value minus the school's tendency value and a minus as plus the tendency value. Without a settings row for the term it uses a tendency value of 0.
* System `1` is "Notenpunkte 0 bis 15". These are points, never grades 1–6.
* An annotation without a value (for example `0~~DE-ST-NB`) is not a grade.

The integration keeps entity IDs, attribute names and options and fills the existing `grades` list from this answer:

* `grades`: individual grades and grades from grading events (tests, exams) in the selected period, for this student only. A malformed row (a list or object where an ID or date belongs, a missing value) is skipped on its own and never discards the valid rows around it; a row whose course or subject cannot be resolved keeps its grade without a subject. Each entry has `subject` (`name`, `abbreviation`), `value` (as the web client shows it), `numeric_value`, `grading_system`, `annotation`, `date`, `weighting`, `topic`, `kind` and `course_id`.
* `final_grades`: final grades of the relevant period types. They are not part of any average, as in the web client.
* `grading_period_type`: the type that was requested.

The overall and per-subject sensors average only grades of system `0` with a numeric value: an unweighted mean, as before. The web client weights grades and grading blocks according to course settings. The integration passes `weighting` on as delivered but does not apply or invent weights, so its averages can differ from the school's. Points and annotations are left out.

The web client shows averages to parents only when the school enables `finalGradesAreVisibleForParents`. The integration does not read that setting; what the server returns for the account decides.

### Menu item and visibility

For parents the web client shows the menu item "Noten" only if the settings `gradesAreVisibleForParents` or `finalGradesAreVisibleForParents` of the grades module are true. A missing menu item therefore means that the school has released neither for parents, or that the settings could not be read. It does not tell what the API answers for that account, and it does not tell whether the school offers grades to others. The integration does not turn grades off for it.

## Homework

### The web client's call

The homework page (`main.modules.classbook.homework`) sends:

```json
{"moduleName": "classbook", "endpointName": "get-homework", "parameters": {"student": {"id": 1}}}
```

and reads the answer as a list of items with `date`, `subject` and `homework`, all plain text. This matches the integration's request and its reading of the answer; no difference was found. The integration also accepts `{homeworks: [...]}` and `homeworks: [...]`.

### Menu item and visibility

The menu item "Hausaufgaben" for parents and students is shown when the classbook setting `homeworkIsVisibleForStudents` is true. The setting is read from the settings map the web client loads with `get-settings`, per module and with a global fallback. Two limits follow:

* The web client reads it while a module is active. Whether a parent account can read the classbook value outside the classbook module was not established.
* The setting hides the menu entry. It was not established that the server refuses `get-homework` when it is off, or what it answers then (an empty list, a `403`, a `404` or an error).

So a nested `500` from `classbook/get-homework` is a server-side module error. It does not show that homework is not released, that the request is wrong or that the account lacks access. The integration reports it as `module_error` with `last_api_status: 500`, keeps the last valid homework, and keeps asking on every refresh.

## Observed with one parent account (read-only, status numbers only)

One parent account of a school that offers neither grades nor homework to parents was checked through the web client's own session. Only status codes, list lengths and true/false values were noted.

| Observation | Result |
|---|---|
| Menu | No "Noten", no "Hausaufgaben" |
| Settings (`get-settings`, grades module) | `gradesAreVisibleForParents` and `finalGradesAreVisibleForParents` are `false` |
| Settings (classbook module) | `homeworkIsVisibleForStudents` is `false`, `showHomework` is `true` |
| `get-settings` called as module `grades` and as `classbook` | Identical answer (status 200) |
| `grades/get-grades` (old integration call) | nested `404` |
| `get-current-term` as module `main` and as `grades` | status 200, same object |
| `get-grading-periods-for-term`, `get-grading-system-settings-of-term` | status 200, both empty lists (the school defined no grading periods) |
| Model requests `main/student` `findByPk` and `main/subject` `findAll` through `poqa` with the web client's `uiState` | status 200 (one grade level and branch, a subject list) |
| `main/get-active-modules` | 22 active modules; `classbook`, `exams`, `schedules` are active, **`grades` is not** |
| `grades/get-grading-information-for-student` | nested `403` |
| `classbook/get-homework` with the student's ID | nested `500` (also without parameters) |
| `classbook/get-topics` (lesson contents, same parameters) | nested `500`; `topicsAreVisibleForStudents` is `false` as well |

What follows:

* The grades module is not among the school's active modules, so the grade endpoint answers `403`. This is a module the school has not booked (the web client also checks `get-active-modules` for its menu), not a parent release setting alone and not a request error or login problem. The integration reports it as `access_denied` with `last_api_status: 403`. For such a school the release settings only matter once the module is booked.
* The request sequence of the integration is accepted by the server up to the grade call: module `main` for the term and the settings, and the model requests with their model names and `uiState`.
* A school without grading periods leads to the `undefinedPeriod` window, which the integration covers.
* The classbook module is active, and both `get-homework` and `get-topics` answer `500` with the web client's exact parameters while their visibility settings (`homeworkIsVisibleForStudents`, `topicsAreVisibleForStudents`) are both `false`. Another project reports the same `500` from `get-homework` instead of an empty list for schools that do not use homework. That makes a refusal by the server for a hidden view likely. It is still one account with both settings off and no account with them on to compare, and the server gives no reason, so the integration keeps reporting `module_error` with its status and does not infer a release state.

## Still open

* What `classbook/get-homework` and the grade call answer for an account whose school has booked and released them. Only such an account can show that the sequence returns real grades and homework.
* Whether a school with `gradesAreVisibleForParents` off but `finalGradesAreVisibleForParents` on returns only final grades. The integration handles both lists independently.

## Smallest read-only acceptance test with a real account

Use an account whose school has booked the grades module and released it for parents (the web client shows "Noten"). Nothing is changed and no raw data needs to leave the machine.

1. Install this version, enable "Include grades" and let one refresh run.
2. Open the integration's diagnostics (or the `source_status` attribute of a grade sensor) and read only the entry for `grades`: `status`, `last_error` and `last_api_status`.
3. Expected: `status: ok`, an empty `last_error` and no `last_api_status`. A grade sensor then has a value (or a valid empty list if the school has entered no grades yet).
4. If `status` is not `ok`, note only `last_error` and `last_api_status` (for example `403` for a module the school has not booked or released) and report those numbers.

Optionally compare the number of grades in the "Noten" view of the web client with `total_numeric_grades` of the overall average sensor. The two can differ: only "Noten 1 bis 6" counts there, not points, annotations or final grades.

## Remarks on third-party descriptions

Several community projects and notes describe `grades/get-grades`. This endpoint does not exist in the current web client and answers `404` (checked in the web client and with a logged-in account), so descriptions of it are unreliable. `403` meaning "module not booked or role not allowed" and `500` for a hidden classbook view are consistent with the observations above; `500` as a plain parameter error is not, because the web client's own parameters produce it. A note that `schedules/*` is blocked for parents does not match this integration, which reads the timetable through it.
