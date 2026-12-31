# Quality plan: Marketplace and HACS catalog

Status on 23 December 2026.

**Home Assistant Core is closed to new integrations.** Since 1 December 2026 the
Home Assistant team no longer accepts pull requests that add a new integration to
Core; new Core integrations come only by the team's own invitation, and one cannot
apply ([announcement](https://contributors.home-assistant.io/blog/2026/12/01/new-integrations-go-to-the-marketplace/)).

The path for this integration is the **Marketplace**, built into Home Assistant
since 2026.11. It reads the same catalog as HACS, the `hacs/default` repository.
Our submission is [hacs/default#16982](https://github.com/hacs/default/pull/16982);
the requirements are in the
[catalog guide](https://contributors.home-assistant.io/marketplace/guides/catalog/).
The submission links the HACS and hassfest runs that passed before the v1.0.11
release was published, as the guide requires.

The library [`aioschulmanager`](https://pypi.org/project/aioschulmanager/) stays: it
keeps the API code and the response parsing testable on their own. The Bronze rules
below are no longer an entry ticket, but they remain a useful quality bar.

## Bronze rules, and where we stand

The rule list is taken from `script/hassfest/quality_scale.py` in
home-assistant/core (`dev`, read 23 December 2026), see the
[Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/).
Each status was checked against this repository on the same day.

| Rule | Status | Finding |
|---|---|---|
| dependency-transparency | ✅ | The integration requires `aioschulmanager` 0.2.0 from PyPI (Apache-2.0, published by a GitHub workflow with Trusted Publishing). |
| config-flow | ✅ | UI setup, with credentials, SSO and options. |
| unique-config-entry | ✅ | `async_set_unique_id` and `_abort_if_unique_id_configured` in the flow. |
| test-before-configure | ✅ | The flow logs in before creating the entry. |
| test-before-setup | ✅ | Setup raises `ConfigEntryNotReady` or `ConfigEntryAuthFailed`. |
| appropriate-polling | ✅ | 15 minutes by day, hourly 22:00-06:00; lesson times daily ([Backend_Load.md](Backend_Load.md)). |
| has-entity-name | ✅ | Used by all entity classes. |
| entity-unique-id | ✅ | Every entity sets one. |
| docs-conditions, docs-triggers | n/a | No custom conditions or triggers. |
| action-setup | ✅ | All three actions are registered in `async_setup` (`CONFIG_SCHEMA = cv.config_entry_only_config_schema`). Without a loaded entry `clear_cache`, `refresh` and `get_schedule` raise a translated `ServiceValidationError`. Tests in `tests/homeassistant/test_bronze.py`. |
| runtime-data | ✅ | Per-entry state is a typed `entry.runtime_data` (`SchulmanagerRuntimeData`, `type SchulmanagerConfigEntry = ConfigEntry[...]` in `models.py`). Three process-wide stores stay in `hass.data` under their own keys because they must outlive a failed setup or a reload: `schulmanager_online_device_refusals`, `schulmanager_online_untrusted_network`, `schulmanager_online_unlisted_modules`. |
| common-modules | ✅ | `coordinator.py` and `entity.py`: base `SchulmanagerEntity` (CoordinatorEntity, `has_entity_name`), `SchulmanagerStudentEntity` (student device, school check), and the shared unique-ID and device-link helpers. Unique IDs, entity IDs and device links of 91 entities are checked against a recording made before the change. |
| brands | ✅ for the catalog | The `brand/` folder with `icon.png` is what the catalog checks. (home-assistant/brands only applies to Core integrations.) |
| docs-* (description, installation, removal, actions) | ✅ for the catalog | README and `documentation/` in this repository. (A home-assistant.io page only applies to Core integrations.) |
| config-flow-test-coverage | partly | The config flow is tested with our own Home Assistant test harness; coverage is not measured yet. |
| entity-event-setup | not checked yet | |
