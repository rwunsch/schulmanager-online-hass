# Related projects

Other projects around Schulmanager Online, and some that only sound like it. Read on
2026-12-22; descriptions and licences are taken from each repository, and none of
these projects are installed with this integration.

## Home Assistant integrations for Schulmanager Online

| Project | Licence | Relation to this integration |
| --- | --- | --- |
| [tkarle/schulmanager-online-hass](https://github.com/tkarle/schulmanager-online-hass) | Apache-2.0 | Fork of this repository. Its work was merged in v2.0 (updates per school and module, original lesson values, grades, calendar fixes, dashboard gallery, tests). |
| [MrIcemanLE/Schulmanager-homeassistant](https://github.com/MrIcemanLE/Schulmanager-homeassistant) | MIT | Independent integration. It worked out the two-factor login and the login by user ID; sick notes, class book and teacher timetable here follow its request shapes (see `NOTICE`). |
| [MichelFR/ha-schulmanager-online](https://github.com/MichelFR/ha-schulmanager-online) | MIT | Independent integration. The school-account (SSO) sign-in and the absence statistics here follow its endpoints and formats (see `NOTICE`). |
| [misc-de/HA-Schulmanager](https://github.com/misc-de/HA-Schulmanager) | GPL-3.0 | Independent integration. Read for comparison only; no code was taken, because its licence is not compatible with this repository's. |
| [PlhsBeatz/schulmanager-online-hass](https://github.com/PlhsBeatz/schulmanager-online-hass) | MIT | Separate copy, last changed in August 2025. |
| [pschoudry/schulmanager](https://github.com/pschoudry/schulmanager) | none stated | Copy with this repository's description; nothing in it was new for this integration. |

## Using the data elsewhere

| Project | Licence | What it is |
| --- | --- | --- |
| [fabel-smith/stundenplan-card](https://github.com/fabel-smith/stundenplan-card) | MIT | Timetable card for Home Assistant dashboards. |
| [fabel-smith/stundenplan-suite](https://github.com/fabel-smith/stundenplan-suite) | MIT | Prepares timetables for the card. This integration offers the suite's data format through `schulmanager_online.get_schedule`; support on the suite's side is requested in [#10](https://github.com/rwunsch/schulmanager-online-hass/issues/10). |
| [Keanuddn/schulmanager-mcp](https://github.com/Keanuddn/schulmanager-mcp) | MIT | MCP server that lets AI assistants read Schulmanager Online (messages, timetable, homework, exams). Not a Home Assistant integration. |
| [simon-scherer/openhab-binding-schulmanager](https://github.com/simon-scherer/openhab-binding-schulmanager) | see repository | The same idea for openHAB instead of Home Assistant. |

## Similar name, different portal

[FabusMingAI/ha-schulmanager](https://github.com/FabusMingAI/ha-schulmanager)
(MIT, shown in HACS as **"Eltern Portal Manager Bavaria"**, domain
`eltern_portal_schulmanager`) is for the Bavarian **Eltern-Portal**, not for
Schulmanager Online. It talks to the Eltern-Portal through the `pyelternportal`
library and can also read WebUntis. Its parent letters, tasks, deadlines and
payments come from that portal, so it and this integration do not overlap and can be
installed side by side. If your school uses `eltern-portal.org`, that is the
integration to use; if it uses `login.schulmanager-online.de`, use this one.
