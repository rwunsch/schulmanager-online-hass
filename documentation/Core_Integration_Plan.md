# Path to an official Home Assistant integration

Status on 23 December 2026. The HACS integration stays the full version; a core
integration would start smaller and grow.

## What core requires, and where we stand

New core integrations must reach the **Bronze** tier of the
[Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/).
The rule list below is taken from `script/hassfest/quality_scale.py` in
home-assistant/core (`dev`, read 23 December 2026). Each status was checked
against this repository on the same day.

| Rule | Status | Finding |
|---|---|---|
| dependency-transparency | ✅ | `aioschulmanager` 0.1.0 is on PyPI, Apache-2.0, published by a GitHub workflow with Trusted Publishing. The integration does not use it yet (`requirements` is empty). |
| config-flow | ✅ | UI setup, with credentials, SSO and options. |
| unique-config-entry | ✅ | `async_set_unique_id` and `_abort_if_unique_id_configured` in the flow. |
| test-before-configure | ✅ | The flow logs in before creating the entry. |
| test-before-setup | ✅ | Setup raises `ConfigEntryNotReady` or `ConfigEntryAuthFailed`. |
| appropriate-polling | ✅ | 15 minutes. |
| has-entity-name | ✅ | Used by all entity classes. |
| entity-unique-id | ✅ | Every entity sets one. |
| docs-conditions, docs-triggers | n/a | No custom conditions or triggers. |
| **action-setup** | ✅ (branch `feat/bronze-rules`, not released) | All four actions are registered in `async_setup` (`CONFIG_SCHEMA = cv.config_entry_only_config_schema`). Without a loaded entry `clear_cache`, `refresh` and `get_schedule` raise a translated `ServiceValidationError`; `clear_debug` only empties the integration's own debug folder and needs no entry. Tests in `tests/homeassistant/test_bronze.py`. |
| **runtime-data** | ✅ (branch `feat/bronze-rules`, not released) | Per-entry state is a typed `entry.runtime_data` (`SchulmanagerRuntimeData`, `type SchulmanagerConfigEntry = ConfigEntry[...]` in `models.py`). Three process-wide stores stay in `hass.data` under their own keys because they must outlive a failed setup or a reload: `schulmanager_online_device_refusals`, `schulmanager_online_untrusted_network`, `schulmanager_online_unlisted_modules`. |
| **common-modules** | ✅ (branch `feat/bronze-rules`, not released) | `coordinator.py` and `entity.py`: base `SchulmanagerEntity` (CoordinatorEntity, `has_entity_name`), `SchulmanagerStudentEntity` (student device, school check), and the shared unique-ID and device-link helpers. `entity_utils.py` is gone. Unique IDs, entity IDs and device links of 91 entities are checked against a recording made before the change. |
| **config-flow-test-coverage** | ❌ | Core wants 100 % coverage of `config_flow.py` with core's own test fixtures. Our Home Assistant tests use their own harness and would be rewritten. |
| **brands** | ❌ | A core integration needs its logo in home-assistant/brands (the local `brand/` folder is for custom integrations). |
| **docs-*** (description, installation, removal, actions) | ❌ | A page in home-assistant/home-assistant.io. |
| entity-event-setup | not checked yet | |

## Further core conventions (not Bronze rules, but reviewers apply them)

- **One platform in the first pull request.** The rest follows in later PRs.
- **No API logic in the integration.** Parsing of Schulmanager responses
  (timetable, homework, exams) also belongs in `aioschulmanager`; today much of it
  is in the integration's sensor modules.
- No blueprints in the core pull request.

## Proposed order

1. `aioschulmanager` 0.2: move the response parsing for timetable, homework and
   exams into the library, with tests.
2. The HACS integration uses `aioschulmanager` (`requirements`), so both share one
   API layer, and switches to `runtime_data`, `async_setup` actions and an
   `entity.py` base class. Released as a HACS beta and tested live.
3. A core pull request with config flow and the **calendar** or **sensor** platform
   only, core-style tests at 100 % flow coverage, plus a brands PR and a docs PR.
4. Later pull requests add the other platforms.

Review in core usually takes weeks to months; codeowner is `@rwunsch`.
