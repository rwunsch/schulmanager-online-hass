# Homework, grade and parent-letter events

The coordinator fires two Home Assistant events after successful data refreshes.
Create your own automations to turn them into phone notifications, announcements
or dashboard updates. These are event-bus messages, separate from calendar entries.

## Event payloads

| Event | Fields |
| --- | --- |
| `schulmanager_homework_new` | `student_id`, `subject`, `homework`, `date` |
| `schulmanager_grade_new` | `student_id`, `subject` |
| `schulmanager_online_letter_new` | `institution_id`, `letter_id`, `title`, `sent`, `answer_deadline`, `attachments` (number) |

The letter event carries no letter text and no student fields; the title is passed on
as the school wrote it. For the text, call the response-only action
`schulmanager_online.get_letter` with the event's `letter_id` (and `institution_id`);
its answer adds `text` (plain text, or `null` when Schulmanager delivered none, for
example after the letter was read in the app) and `text_truncated`. The answer is not
written to the history database; the traces of an automation that uses it keep it.
Nothing opens the letter in Schulmanager, so it stays unread there. Letters are
compared per school, only after a successful fetch of that school's letter list; the
first one only seeds, and more than five new letters from one school at once are
marked seen without events (an incomplete earlier list).

Home Assistant stores every event in its history database. Since 2.0.0 the events
therefore carry no student name and no grade value: use `student_id` to tell the
students apart, and the grade sensors for the grade itself.

Values depend on the data returned by the school's API. Homework `subject` and
`homework` fields are forwarded from the source item; templates should accommodate
the source's value shape. Grade subjects are resolved from the subject name or
long name, with a fallback label.

The first successful refresh records the existing items without firing events.
Later refreshes emit an event when an item has a previously unseen key:

- Homework: student, date, subject and homework/description text.
- Grade: student, subject identity, value and date/entry date.

An edit that changes that key can therefore appear as a new item. Known keys are
held in memory and are re-seeded after the integration restarts. The integration
polls every 15 minutes by day and hourly from 22:00 to 06:00; these are
refresh-driven notifications, not server push.
Enable homework/grade fetching in the integration options for the corresponding
data to be available. Grade fetching is experimental and off by default.

## Notify about new homework

Replace the placeholder notification action with your device's actual action.
To notify for one student only, add a condition on `trigger.event.data.student_id`
(the student ID is the `student_id` attribute of that student's sensors).

```yaml
alias: School - new homework
triggers:
  - trigger: event
    event_type: schulmanager_homework_new
actions:
  - action: notify.mobile_app_phone
    data:
      title: "New homework"
      message: >-
        {{ trigger.event.data.subject }} —
        {{ trigger.event.data.homework }}
        ({{ trigger.event.data.date }})
mode: queued
```

## Notify about a new grade

```yaml
alias: School - new grade
triggers:
  - trigger: event
    event_type: schulmanager_grade_new
actions:
  - action: notify.mobile_app_phone
    data:
      title: "New grade"
      message: >-
        New grade in {{ trigger.event.data.subject }}. Open the Grades overview
        sensor to see it.
mode: queued
```

## Timetable changes

There is no dedicated timetable-change bus event in the current implementation.
Use the **Changes Detected** sensor's `changes` attribute for room, subject,
teacher and other field edits. Explicit school cancellations and events remain
in timetable lesson attributes. See the [sensor reference](Sensors_Documentation.md).

[Back to README](../README.md)

## Summarise a new parent letter

The blueprint [`letter_summary.yaml`](../blueprints/automation/schulmanager_online/letter_summary.yaml)
does this with an AI Task of your choice. By hand:

```yaml
alias: Summarise new parent letters
triggers:
  - trigger: event
    event_type: schulmanager_online_letter_new
actions:
  - action: schulmanager_online.get_letter
    data:
      letter_id: "{{ trigger.event.data.letter_id }}"
      institution_id: "{{ trigger.event.data.institution_id }}"
    response_variable: letter
  - action: ai_task.generate_data
    data:
      task_name: Parent letter
      entity_id: ai_task.your_ai_task
      instructions: |-
        Summarise this school letter in at most five short sentences: first what
        parents must do and by when, then the rest.

        {{ letter.title }}
        {{ letter.text }}
    response_variable: summary
  - action: notify.mobile_app_phone
    data:
      title: "Letter: {{ letter.title }}"
      message: "{{ summary.data }}"
mode: queued
```

The letter's text goes to the AI Task's provider; use a local one if it must not leave
your home.
