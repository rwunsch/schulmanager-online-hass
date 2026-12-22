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
| **action-setup** | ❌ | Actions are registered in `async_setup_entry`; core wants them in `async_setup`. |
| **runtime-data** | ❌ | State lives in `hass.data[DOMAIN]` (18 places); core wants `entry.runtime_data`. |
| **common-modules** | ⚠️ | `coordinator.py` exists; there is no `entity.py` base class (helpers sit in `entity_utils.py`). |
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
