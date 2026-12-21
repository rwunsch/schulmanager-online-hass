# Collecting debug information

For a public issue, include the integration version, Home Assistant version,
and the steps that reproduce the problem. For sign-in issues, describe the
stage that fails and any HTTP status or error category. For update issues,
include the affected feature and whether updates still work for other features.

## Download integration diagnostics

Open **Settings → Devices & services → Schulmanager Online** and select
**Download diagnostics** from the integration entry menu. The integration's
`data` section contains configuration version, validated feature settings,
school and student counts, login and bundle discovery flags, and coordinator
status. Home Assistant adds its own system and integration metadata.

Review the export and its filename locally before sharing. Copy only the
technical fields needed for the issue. Omit account addresses, credentials or
tokens, names, school and student IDs, and school content such as schedules,
homework, grades and letters.

## Collect relevant log lines

Enable debug logging for the Schulmanager Online integration, reproduce the
problem once, and disable debug logging again. In **Settings → System → Logs**,
look for the relevant login, connection or update message. Share only a short,
reviewed excerpt. Home Assistant and older integration versions may log entry
titles or other identifying context.

Keep full logs, console transcripts, API responses, internal configuration
files and old debug dumps local. Use synthetic values in a reproduction.

## Test login before setup

The [manual login helper](Multi_School_Debug_Script_Guide.md) can report the login
result or the number of available schools. Share the result fields after review.
