# Bundled timetable card

The integration includes `custom:schulmanager-schedule-card` in
`custom_components/schulmanager_online/www/schulmanager-schedule-card.js`.
Home Assistant serves the file from the integration's own folder and loads it in
the frontend; nothing is written to your configuration folder. This card
is experimental and separate from the extended school dashboard built using
`custom:button-card` and HA helper templates.

For additional lessons, manual period hiding/replacement, school-event helpers
and the extended day/week plans, use the [dashboard extensions guide](Dashboard_Extensions.md).
Those features are not implemented by this bundled card.

## Installation

Nothing to install: when the integration starts, Home Assistant serves the card
at `/schulmanager_online/schulmanager-schedule-card.js` and loads it in every
dashboard. Versions before 2.0.0 copied the card to `<config>/www` and loaded it
from `/local/`; version 2.0.0 deletes that old copy (only if it is this card).
If you added `/local/schulmanager-schedule-card.js` as a dashboard resource by
hand, remove that resource.

## Views and configuration

| `view` | Display |
| --- | --- |
| `weekly_matrix` | Week as a grid of days and periods; default |
| `weekly_list` | Weekly lesson list |
| `daily_list` | Today's lessons |
| `compact` | Compact lesson display |

The card requires an `entity` and supports `title`, `view` and a `column_size`
override. Choose the student's **This week** sensor; the card picker suggests
it. The entity ID below is only a placeholder:

```yaml
type: custom:schulmanager-schedule-card
entity: sensor.schulmanager_your_student_this_week
view: weekly_matrix
title: School timetable
```

The source also declares defaults for options such as `show_header`,
`show_breaks`, `highlight_current`, `highlight_changes`, `color_scheme`,
`time_format`, `language` and `max_days`, but the current renderer does not read
those configuration fields. They should not be advertised as working controls.
Source-defined display styles and substitution markers still exist independently
of those unused settings.

## Where the lessons come from

The card reads the `lessons` attribute of the configured entity (the **This
week** sensor has the whole week). If you configure another sensor of the same
student, the card finds that student's **This week** sensor through Home
Assistant's entity registry (same device, same integration), so renamed entity
IDs still work. It never guesses entity IDs and never shows sample data.

Without lessons it shows "No lessons available"; if the configured entity is
missing or unavailable, it says so.

For a dependable display with current entities, standard HA calendar/entities
cards can consume the integration directly. The separate extended dashboard
uses explicit sensor attributes and separately configured calendar helpers.

For copyable examples based on explicit entity IDs and standard HA cards, see
the [dashboard gallery](dashboard-gallery/README.md).

[Back to README](../README.md)
