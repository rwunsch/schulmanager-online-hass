# Entity registry migration in v1.3.4

The upgrade from config-entry version 1 or 2 changes the legacy unique IDs of
Schulmanager sensors and calendars in place. Home Assistant keeps the entity
IDs, registry UUIDs, device links and user settings. The migration only commits
version 3 after it confirms that the registry updates have been saved. Existing
numeric unique IDs are preserved during a resumed run.

The integration requires a roster result from every configured school before
planning changes.
Home Assistant retries a temporary connection error and keeps the entry at its
original version in the meantime. A successful login with no associated students
counts as an empty roster. If a legacy row still cannot be resolved, the entry
stays at its original version. Ambiguous names, conflicting device identifiers
and occupied target IDs also require review. The integration leaves the registry
untouched in those cases.

## Entries already marked as version 3 by an earlier release

These entries can be affected. Earlier releases could persist version 3 after
a failed school lookup, a skipped row or a collision. They could also match a
short name at the end of a longer name. A version 3 entry may therefore contain
legacy name-based IDs, duplicate entities created at subsequent setup, or a
numeric unique ID assigned to the wrong entity.

Home Assistant skips migration for entries already at the current version.
Recovery for those entries requires a separate registry review. Compare the
affected entries with a registry backup from before the original upgrade, if
available, paying particular attention to their device assignments and to which
entity IDs users reference.

## Verification

Home Assistant Core 2026.10.0 and 2026.12.2 ran locally with separate temporary
configuration directories, real config-entry and registry code, and synthetic
HTTP responses. Both versions passed the upgrades from 1 and 2, the scheduled
retry after an HTTP 503 at one of two schools, and a fresh Core start from a
saved partial migration. The checks also covered already migrated rows, a
successful empty roster, ambiguous names, a target occupied by a different
config entry, a conflicting device identifier, and preservation of user
settings on an enabled sensor and a user-disabled calendar.

The offline suite includes a failed registry-save check. A later retry
persists the registry and completes the version update without repeating
a completed entity update.
