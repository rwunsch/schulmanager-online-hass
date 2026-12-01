# Login repair — 1.3.2

Verified on 1 December 2026.

## Cause

[Upstream issue #12](https://github.com/rwunsch/schulmanager-online-hass/issues/12)
reports loss of connectivity on 30 November. The issue has no diagnostic details;
the concrete cause below was independently confirmed in the local HA installation.
Its 1.3.1 client fails before login with `Salt request failed: HTTP 404`.
The current public web client no longer requests `/api/get-salt` or computes a
salted password hash. It posts the password to `/api/login` over HTTPS.

Public sources inspected:

- [Web app entrypoint](https://login.schulmanager-online.de/), referencing `static/main-NSUNZMN6.js`.
- [Authentication module](https://login.schulmanager-online.de/static/chunk-NSSOQ73P.js), reached through the entrypoint's imports. Its login method posts `emailOrUsername`, `password`, `mobileApp`, and optional `userId`, `twoFactorCode` and `institutionId` to `/api/login`.

The integration now sends its existing username, password, `mobileApp: false`
and optional institution ID directly to that endpoint. The obsolete salt request,
hash calculation and salt URL constant are removed. Optional user ID and
two-factor fields are omitted because this integration does not implement those
flows. Two-factor support is not added by this repair.

The existing token handling, school selection and one-retry authentication
refresh remain in place. Saved account configuration needs no migration.
Current bundle discovery also works; the outage was not a bundle-version failure.

## Validation

- All **40 offline regression tests pass**, including calendar, sensor stability,
  device registry, bundle discovery and API retry tests.
- Login regressions cover one-request direct login, school selection, JWT/token
  response variants, expiry renewal with the selected school, 401/403/429/500
  failures, missing tokens and bounded reauthentication after an API 401.
- The edited client was executed independently over SSH on the HA host using
  temporary Python dependencies under `/tmp`. It read the existing credentials
  in place; no credentials or private response bodies were exported.
- Initial login and login with the stored institution ID both succeeded. Student
  lookup succeeded, and the schedule request for 1–7 December returned **30
  lessons**. Bundle discovery was `detected` and the API confirmed that version.
- Live validation covers this existing account and its selected school. A real
  multi-school chooser and authentication faults were tested offline only.

The installed integration was not changed and HA was not restarted. This is an
isolated client check, not post-deployment acceptance. Install the updated
integration and restart HA to activate the repair in the running installation.

Historical authentication guides and standalone investigation scripts still
describe the former protocol. Use the maintained integration client and these
notes for the current login behavior.
