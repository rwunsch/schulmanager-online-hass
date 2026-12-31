# Troubleshooting

## Sign-in

### Setup says the e-mail address or password is wrong

1. Sign in with the same address and password at
   <https://login.schulmanager-online.de/> in a browser. If that fails too,
   reset the password there.
2. If your account uses two-factor login, setup asks for the code from the
   e-mail or your authenticator app, one school at a time.
3. If your school signs you in with IServ, Office 365 or similar and you have
   no Schulmanager password, use **School account / single sign-on** instead.

### Home Assistant asks to re-authenticate

Schulmanager rejected the stored password (HTTP 401/403 at login). Home Assistant shows
"Needs attention" on the integration. Choose **Reconfigure**, enter the current password for the
shown account and confirm. The integration keeps its entities, devices, options and school
selection and reloads once. While the password is rejected, no further automatic logins are
attempted. Network errors and HTTP 503 do not start this dialog; Home Assistant retries instead.

### One school is missing

If one school of the account rejects the login, the other schools keep working.

- **Wrong password at one school:** Home Assistant names the school under **Settings → System → Repairs**. Each school account can have its own password. Set the same password for all schools of the account, then open the integration and choose **Reconfigure**.
- **Two-factor code needed:** Home Assistant asks you to sign in again. Leave the password empty and enter the code.
- **School not reachable:** the integration tries again with every update and adds the school when it answers.
- **New school added to the account:** open the integration and choose **Reconfigure**. You can leave the password empty.

### Same student ID at two schools

Students are normally identified by their student ID. If two schools use the same ID, their entities also contain the school's ID, so the data never mixes. Entities that already exist stay with the school they belonged to.

### Several schools

If sign-in fails in Home Assistant and the website asks you to select a school,
use the [manual login helper](Multi_School_Debug_Script_Guide.md) to check whether
the service reports multiple schools. Reproduce the setup issue with integration
debug logging enabled and note whether it fails during sign-in, school discovery
or loading students. Use the [support guide](Debug_Information_Collection.md)
to share a reviewed result and relevant log lines.

## Data

### Sensors are unavailable or empty

- The integration fetches the timetable every 15 minutes (hourly from 22:00 to
  06:00); homework, exams and
  other modules have their own, longer intervals. After setup, wait for the
  first fetch or press the account's **Refresh** button (at most once every
  five minutes).
- The account device's **Last fetch** sensor lists the sources that failed in
  its `failing` attribute, and **School status** says why the school's modules
  are not available.
- A module the school does not use or has not released (for example homework
  or grades) stays empty; the sensor's attributes say so.
- During holidays the timetable sensors are empty or `unknown` by design.

## Timetable card

The integration serves the card at
`/schulmanager_online/schulmanager-schedule-card.js` and loads it itself; there
is no resource to add. If the card is missing:

1. Reload the browser page (clear the cache if needed).
2. Remove any resource you added by hand for `/local/...` or `/hacsfiles/...`.
3. Point the card at the student's **This week** sensor (placeholder ID):
   ```yaml
   type: custom:schulmanager-schedule-card
   entity: sensor.anna_lessons_this_week
   view: weekly_matrix
   ```

See the [card reference](Custom_Card_Documentation.md).

## Debug logs

```yaml
# configuration.yaml
logger:
  default: warning
  logs:
    custom_components.schulmanager_online: debug
    aioschulmanager: debug
```

The logs never contain passwords, codes or tokens.

## Reporting a problem

Download the diagnostics of the entry (**Settings → Devices & services →
Schulmanager Online → ⋮ → Download diagnostics**). They contain no names,
e-mail addresses or IDs. Open an issue at
<https://github.com/rwunsch/schulmanager-online-hass/issues> with the
diagnostics and the debug log lines around the error; remove anything personal
from the log first. See [collecting debug information](Debug_Information_Collection.md).

[Back to README](../README.md)
