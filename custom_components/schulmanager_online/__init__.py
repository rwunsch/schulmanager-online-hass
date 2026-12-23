"""The Schulmanager Online integration."""
from __future__ import annotations

from collections import defaultdict
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.device_registry import (
    async_get as async_get_device_registry,
)
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .accounts import (
    async_load_school,
    async_store_school,
    async_update_school,
    login_arguments,
    login_issue_id,
)
from aioschulmanager import (
    SchulmanagerAPI,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
    failure_reason,
)
from .const import CONF_EMAIL, CONF_PASSWORD, DOMAIN
from .coordinator import SchulmanagerDataUpdateCoordinator
from .devices import async_register_devices
from .homework_store import homework_store
from .manual_refresh import async_manual_refresh
from .models import SchulmanagerConfigEntry, SchulmanagerRuntimeData, async_loaded_entries
from .student_utils import student_key
from .teacher import school_teachers

if TYPE_CHECKING:
    from homeassistant.core import ServiceCall
    from homeassistant.helpers.device_registry import DeviceEntry
    from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR, Platform.CALENDAR, Platform.TODO, Platform.BINARY_SENSOR, Platform.BUTTON,
]

# Set up from the UI only; configuration.yaml has no options for this integration.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# "<student>", or "<school>-<student>" when two schools use the same student ID.
_STUDENT_KEY = re.compile(r"[0-9]+(-[0-9]+)?")
# Recorded instead of an owner when several schools shared an ID from the start.
_SHARED_ID = "shared"
# End of the unique ID of a teacher entity ("teacher_<school>_<teacher>"), never a student.
_TEACHER_KEY = re.compile(r"teacher_-?[0-9]+_[0-9]+$")


# Keys used by the legacy sensor and calendar classes before version 3.
_LEGACY_ENTITY_KEYS = {
    "sensor": (
        "school_start",
        "school_end",
        "lesson_current",
        "lesson_next",
        "lessons_today",
        "lessons_changes_today",
        "lessons_tomorrow",
        "lessons_next_school_day",
        "lessons_this_week",
        "lessons_next_week",
        "changes_detected",
        "homework_due_today",
        "homework_due_tomorrow",
        "homework_overdue",
        "homework_upcoming",
        "exams_today",
        "exams_this_week",
        "exams_next_week",
        "exams_upcoming",
    ),
    "calendar": ("schedule", "homework", "exams"),
}



# Setup retries come about every 80 s; a device refused this often is not a hiccup.
DEVICE_REFUSALS_BEFORE_REAUTH = 3
# hass.data key: {(entry ID, school ID): refused device logins in a row}. Not runtime_data:
# it must outlive the failed setups it counts, and a failed setup has no runtime data.
_DEVICE_REFUSALS = f"{DOMAIN}_device_refusals"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions once; they stay while no entry is loaded and then say so."""
    _async_register_services(hass)
    return True


def _device_refusals(hass: HomeAssistant) -> dict:
    return hass.data.setdefault(_DEVICE_REFUSALS, {})


def _count_device_refusal(hass: HomeAssistant, entry: ConfigEntry, school_id: Any) -> bool:
    """Count a refused device login; True once it is time to ask for a new sign-in."""
    refusals = _device_refusals(hass)
    key = (entry.entry_id, school_id)
    refusals[key] = refusals.get(key, 0) + 1
    if refusals[key] < DEVICE_REFUSALS_BEFORE_REAUTH:
        return False
    refusals.pop(key)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SchulmanagerConfigEntry) -> bool:
    """Set up Schulmanager Online from a config entry."""
    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]
    # Entries from before the school list only knew one school, or none by ID.
    schools = [dict(school) for school in entry.data.get("schools") or []] or [{
        "id": entry.data.get("institution_id"),
        "name": entry.data.get("institution_name") or "",
        "name_short": entry.data.get("institution_name_short") or "",
        "city": entry.data.get("institution_city", ""),
        "address": entry.data.get("institution_address", ""),
        "_legacy": True,
    }]

    # Register custom card resources
    await _register_custom_cards(hass)

    session = async_get_clientsession(hass)
    api_instances: dict[Any, SchulmanagerAPI] = {}
    all_students: list = []
    pending_school_ids: set = set()
    login_problems: dict[Any, str] = {}
    accepted_logins = 0
    # A teacher account has no children; its own timetable makes the entry usable.
    teacher_count = 0
    retry_reason: str | None = None
    failure = "no_students"

    for school in schools:
        if school.get("id") is None and not school.get("_legacy"):
            _LOGGER.warning("Skipping school without an ID")
            continue
        if school.get("needs_code"):
            # Another login would only send another e-mail. The dialog clears this.
            login_problems[school["id"]] = "two_factor"
            continue
        api = _create_api(hass, entry, session, school)
        stored_id = school.get("id")
        try:
            try:
                await api.authenticate(**login_arguments(school))
            finally:
                _remember_untrusted_network(hass, entry, stored_id, api)
            if api.get_multiple_accounts() and not api.token:
                # A second school was added to the account since the setup. Signing
                # in again discovers all schools.
                raise ConfigEntryAuthFailed("The account now has several schools")
            # Login result and roster are separate outcomes: an accepted login
            # proves the credentials even if the roster is empty.
            accepted_logins += 1
            if refusals := hass.data.get(_DEVICE_REFUSALS):
                refusals.pop((entry.entry_id, stored_id), None)
            if not school.get("id"):
                school["id"] = api.institution_id or 0
            students = await async_load_school(api, school)
            if school.get("_legacy") or stored_id != school["id"]:
                # Write the school list once, so a device or a missing code can be stored.
                async_store_school(hass, entry, stored_id, school)
        except ConfigEntryAuthFailed:
            raise
        except Exception as err:
            reason = failure = failure_reason(err)
            if reason == "device_refused" and _count_device_refusal(hass, entry, stored_id):
                # Refused again and again: ask for a new sign-in instead of retrying forever.
                raise ConfigEntryAuthFailed("Schulmanager keeps refusing the remembered device") from err
            if isinstance(err, SchulmanagerTwoFactorError):
                login_problems[school["id"]] = "two_factor"
                async_update_school(hass, entry, school["id"], needs_code=True)
            elif isinstance(err, SchulmanagerAuthError):
                login_problems[school["id"]] = "password"
            else:
                # Anything but rejected credentials is retried: an outage, a maintenance
                # page instead of JSON, an unexpected HTTP status of the login.
                if reason == "untrusted_network":
                    # Not the credentials: a repair issue explains it, retried slowly.
                    login_problems[school["id"]] = "untrusted_network"
                retry_reason = reason
                pending_school_ids.add(school["id"])
            _LOGGER.warning("Failed to set up a school (%s)", reason)
            continue
        all_students.extend(students)
        teacher_count += len(school_teachers(school["id"], api))
        api_instances[school["id"]] = api

    names = {school["id"]: school.get("name") or "Schulmanager" for school in schools}
    if not all_students and not teacher_count:
        # Ask the user before retrying: each retry would repeat the rejected login.
        # If a school accepted the password, a new password would not help.
        credential_problems = {
            school_id: problem for school_id, problem in login_problems.items()
            if problem in ("password", "two_factor")
        }
        if "two_factor" in credential_problems.values() or (
            credential_problems and not accepted_logins
        ):
            raise ConfigEntryAuthFailed("Schulmanager rejected the stored credentials")
        _async_report_login_problems(hass, entry, names, login_problems)
        if retry_reason is not None:
            raise ConfigEntryNotReady(f"Temporary Schulmanager setup failure ({retry_reason})")
        _LOGGER.error("Failed to sign in or load students (%s)", failure)
        return False
    _LOGGER.info(
        "Found %d students and %d teachers at %d schools",
        len(all_students), teacher_count, len(api_instances),
    )

    _async_update_legacy_unique_ids(hass, entry, all_students)
    all_students = _resolve_student_owners(
        hass, entry, all_students, bool(pending_school_ids)
    )

    # Create coordinator with API instances
    coordinator = SchulmanagerDataUpdateCoordinator(
        hass, api_instances, entry.options, config_entry=entry
    )
    coordinator.set_students(all_students)
    coordinator.login_problems = login_problems
    coordinator.report_login_problems = lambda problems: _async_report_login_problems(
        hass, entry, names, problems
    )
    if pending_school_ids:
        # Schools that failed temporarily are probed on later refreshes; once one
        # answers, the entry is reloaded so its students get their entities.
        by_id = {school["id"]: school for school in schools}
        coordinator.pending_school_ids = set(pending_school_ids)
        coordinator.resume_school = lambda school_id: _async_probe_school(
            hass, entry, session, by_id[school_id]
        )

    entry.runtime_data = SchulmanagerRuntimeData(
        coordinator=coordinator,
        api_instances=api_instances,
        students=all_students,
        schools=entry.data.get("schools", []),
        options=dict(entry.options),
        credentials=(email, password),
    )

    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()

    # Register before platforms so their existing identifiers resolve in this entry.
    async_register_devices(async_get_device_registry(hass), entry.entry_id, all_students)

    # Set up platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Current/next lesson and today/tomorrow follow the clock between polls.
    entry.async_on_unload(coordinator.async_start_clock())

    # Set up options update listener
    entry.async_on_unload(entry.add_update_listener(async_update_options))

    return True


def _create_api(
    hass: HomeAssistant, entry: ConfigEntry, session: Any, school: dict[str, Any]
) -> SchulmanagerAPI:
    """Create the client of a school; a renewed or revoked device is stored."""

    @callback
    def store_device(device: dict[str, Any] | None) -> None:
        async_update_school(hass, entry, school["id"], device=device)

    api = SchulmanagerAPI(
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        session,
        user_device=school.get("device"),
        on_device_update=store_device,
    )
    # A school that refused this network a moment ago is not asked again yet, also
    # not by a setup retry or a probe, which each start with a new client.
    api.untrusted_until = hass.data.get(_UNTRUSTED_NETWORK, {}).get(
        (entry.entry_id, school.get("id"))
    )
    return api


# hass.data key: {(entry ID, school ID): time until which no login is sent}.
_UNTRUSTED_NETWORK = f"{DOMAIN}_untrusted_network"


@callback
def _remember_untrusted_network(
    hass: HomeAssistant, entry: ConfigEntry, school_id: Any, api: SchulmanagerAPI
) -> None:
    if api.untrusted_until is not None:
        hass.data.setdefault(_UNTRUSTED_NETWORK, {})[(entry.entry_id, school_id)] = api.untrusted_until
    elif store := hass.data.get(_UNTRUSTED_NETWORK):
        store.pop((entry.entry_id, school_id), None)
        if not store:
            hass.data.pop(_UNTRUSTED_NETWORK)


@callback
def _async_report_login_problems(
    hass: HomeAssistant, entry: ConfigEntry, names: dict[Any, str], problems: dict[Any, str]
) -> None:
    """Tell the user which school does not work while the others do.

    A missing two-factor code can be entered in the reauthentication dialog. A
    rejected password can belong to one school only, so that school is named. A
    school that blocks logins from this network gets its own explanation; that is
    not fixable by new credentials, so no reauth flow is started for it.
    """
    if "two_factor" in problems.values():
        entry.async_start_reauth(hass)
    for school_id, name in names.items():
        if problems.get(school_id) == "two_factor":
            async_update_school(hass, entry, school_id, needs_code=True)
        issue = {
            "password": "school_login_failed",
            "untrusted_network": "school_untrusted_network",
        }.get(problems.get(school_id))
        if issue is not None:
            ir.async_create_issue(
                hass,
                DOMAIN,
                login_issue_id(entry, school_id),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=issue,
                translation_placeholders={"school": name},
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, login_issue_id(entry, school_id))


@callback
def _async_update_legacy_unique_ids(
    hass: HomeAssistant, entry: ConfigEntry, students: list
) -> None:
    """Move entities whose unique ID contains the student's name to the student ID.

    Entity IDs, history and user settings stay. The device of an entity names its
    student reliably; the name is only used for entities without such a device.
    An entity that cannot be assigned is left as it is and never blocks the setup.
    This runs on every start, so a school that was unreachable is caught up later.
    """
    registry = er.async_get(hass)
    device_registry = async_get_device_registry(hass)
    by_name: dict[tuple[str, str], set[str]] = defaultdict(set)
    for student in students:
        name = f"{student.get('firstname', '')} {student.get('lastname', '')}"
        # Sensors kept special characters such as apostrophes, calendars dropped them.
        by_name[("sensor", _legacy_name(name))].add(str(student["id"]))
        by_name[("calendar", _legacy_name(name.strip(), strip_special=True))].add(str(student["id"]))

    unresolved = 0
    for entity, prefix, suffix in _legacy_registry_entries(registry, entry.entry_id):
        if _STUDENT_KEY.fullmatch(suffix):
            continue
        device = device_registry.async_get(entity.device_id) if entity.device_id else None
        candidates = {
            identifier.removeprefix("student_")
            for domain, identifier in (device.identifiers if device else ())
            if domain == DOMAIN and _STUDENT_KEY.fullmatch(identifier.removeprefix("student_"))
        } or by_name.get((entity.domain, suffix), set())
        new_unique_id = f"{prefix}{next(iter(candidates))}" if len(candidates) == 1 else None
        if new_unique_id is None or registry.async_get_entity_id(
            entity.domain, DOMAIN, new_unique_id
        ):
            unresolved += 1
            continue
        registry.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)
    if unresolved:
        _LOGGER.warning(
            "%d entities of an older version could not be assigned to a student", unresolved
        )


def _legacy_registry_entries(
    registry: er.EntityRegistry, entry_id: str
) -> list[tuple[er.RegistryEntry, str, str]]:
    """Recognize the integration's per-student entities by their exact prefixes."""
    matches = []
    for entity in er.async_entries_for_config_entry(registry, entry_id):
        if entity.platform != DOMAIN:
            continue
        if _TEACHER_KEY.search(entity.unique_id):
            continue  # a teacher's timetable entity shares the prefixes, never a student
        for key in _LEGACY_ENTITY_KEYS.get(entity.domain, ()):
            prefix = f"schulmanager_{key}_"
            if entity.unique_id.startswith(prefix):
                matches.append((entity, prefix, entity.unique_id[len(prefix):]))
                break
    return matches


def _legacy_name(name: str, *, strip_special: bool = False) -> str:
    """Reproduce the name normalization of the old unique IDs."""
    name = name.lower().replace(" ", "_").replace("-", "_")
    if strip_special:
        name = "".join(char for char in name if char.isalnum() or char == "_")
    return name


def _resolve_student_owners(
    hass: HomeAssistant, entry: ConfigEntry, students: list, incomplete: bool = False
) -> list:
    """Give every student a key that never changes and never mixes two schools.

    The key is the student ID. If several schools use the same ID, only the school
    recorded as owner (``student_schools`` in the entry) keeps the plain ID; the
    students of other schools get "<school>-<student>". If no owner was recorded
    before, nobody gets the plain ID, because existing entities could belong to
    either student.

    While a school is unreachable, a student whose existing entities could belong
    to that school is withheld until it answers.
    """
    recorded = dict(entry.data.get("student_schools") or {})
    owners = dict(recorded)
    groups: dict[str, list] = defaultdict(list)
    for student in students:
        if student.get("_institution_id") is not None and student.get("id") is not None:
            groups[str(student["id"])].append(student)

    existing_ids: set[str] = set()
    if incomplete and any(sid not in recorded for sid in groups):
        registry = er.async_get(hass)
        existing_ids = {
            reg_entry.unique_id.rsplit("_", 1)[-1]
            for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id)
            if not _TEACHER_KEY.search(reg_entry.unique_id)
        }

    dropped: set[int] = set()
    withheld = 0
    for sid, group in groups.items():
        school_ids = {student["_institution_id"] for student in group}
        if sid not in recorded:
            if incomplete and sid in existing_ids:
                withheld += len(group)
                dropped.update(id(student) for student in group)
                continue
            owners[sid] = group[0]["_institution_id"] if len(school_ids) == 1 else _SHARED_ID
        seen: set = set()
        for student in group:
            school_id = student["_institution_id"]
            if school_id in seen:
                dropped.add(id(student))  # the same school lists the student twice
                continue
            seen.add(school_id)
            if school_id != owners[sid]:
                student["_key"] = f"{school_id}-{sid}"

    if owners != recorded:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "student_schools": owners}
        )
    if withheld:
        _LOGGER.warning(
            "%d student(s) are unavailable until all schools of the account answer", withheld
        )
    return [student for student in students if id(student) not in dropped]


async def _async_probe_school(
    hass: HomeAssistant, entry: ConfigEntry, session: Any, school: dict[str, Any]
) -> bool:
    """True when the school accepts the login and lists students or teachers again."""
    api = _create_api(hass, entry, session, school)
    try:
        await api.authenticate(**login_arguments(school))
    finally:
        _remember_untrusted_network(hass, entry, school.get("id"), api)
    if school_teachers(school.get("id"), api):
        return True
    return bool(await api.get_students())


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove stored data and the devices remembered for two-factor logins."""
    await homework_store(hass, entry.entry_id).async_remove()
    for school in entry.data.get("schools") or []:
        ir.async_delete_issue(hass, DOMAIN, login_issue_id(entry, school.get("id")))
        if not (device := school.get("device")):
            continue
        api = SchulmanagerAPI(
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
            async_get_clientsession(hass),
            user_device=device,
        )
        try:
            # Only the device itself is used: a password login could send a new code.
            if await api.login_with_device():
                await api.delete_user_device(api.user_device)
        except Exception as err:
            _LOGGER.warning(
                "Could not remove the remembered device from Schulmanager (%s)",
                failure_reason(err),
            )


async def async_update_options(hass: HomeAssistant, entry: SchulmanagerConfigEntry) -> None:
    """Reload once after changed options or credentials.

    The reauth flow only updates the stored password; this listener reloads the
    entry, as Home Assistant expects for entries with an update listener. Other
    data updates (for example the recorded school owners) do not reload.
    """
    # Absent before the first successful setup and after an unload.
    runtime: SchulmanagerRuntimeData | None = getattr(entry, "runtime_data", None)
    if (
        runtime is not None
        and runtime.options == dict(entry.options)
        and runtime.credentials == (entry.data.get(CONF_EMAIL), entry.data.get(CONF_PASSWORD))
    ):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SchulmanagerConfigEntry, device: DeviceEntry
) -> bool:
    """Allow removing the device of a student who is no longer listed.

    The account device and devices of current students stay, and nothing is
    removed while a school of the account is unreachable.
    """
    runtime: SchulmanagerRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is None:
        return False
    coordinator = runtime.coordinator
    if coordinator.pending_school_ids:
        return False  # a school is unreachable: its students are not known now
    current = {str(key) for key in ((coordinator.data or {}).get("students") or {})}
    current |= {str(student_key(student)) for student in coordinator.get_all_students()}
    for domain, identifier in device.identifiers:
        if domain != DOMAIN:
            continue
        if identifier.startswith("service_") or identifier.removeprefix("student_") in current:
            return False
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SchulmanagerConfigEntry) -> bool:
    """Unload a config entry; Home Assistant then drops its runtime data.

    The actions stay registered (see async_setup) and report when no entry is loaded.
    """
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Accept entries of older versions.

    The stored data stayed compatible. Unique IDs of old entities are updated
    during setup, when the students are known.
    """
    if config_entry.version > 3:
        return False
    if config_entry.version < 3:
        hass.config_entries.async_update_entry(config_entry, version=3)
    return True


async def _register_custom_cards(hass: HomeAssistant) -> None:
    """Register custom Lovelace cards."""
    try:
        from pathlib import Path
        
        # Get the www directory path
        www_path = Path(__file__).parent / "www"
        card_file = www_path / "schulmanager-schedule-card.js"
        
        if not await hass.async_add_executor_job(card_file.exists):
            _LOGGER.warning("Card file not found: %s", card_file)
            return
        
        # Use the correct Home Assistant method
        # Copy the card to the www directory for access
        ha_www_dir = Path(hass.config.config_dir) / "www"
        
        # Create www directory if it doesn't exist
        def ensure_www_dir():
            ha_www_dir.mkdir(parents=True, exist_ok=True)
        
        await hass.async_add_executor_job(ensure_www_dir)
        
        target_file = ha_www_dir / "schulmanager-schedule-card.js"
        
        # Copy file content asynchronously
        def copy_card():
            with open(card_file, encoding='utf-8') as src:
                content = src.read()
            with open(target_file, 'w', encoding='utf-8') as dst:
                dst.write(content)
            _LOGGER.debug("Card file size: %d bytes", len(content))
            return len(content)
        
        file_size = await hass.async_add_executor_job(copy_card)
        _LOGGER.info("✅ Copied card to: %s (%d bytes)", target_file, file_size)
        
        # Verify file exists
        def verify_card():
            exists = target_file.exists()
            size = target_file.stat().st_size if exists else 0
            return exists, size
        
        exists, size = await hass.async_add_executor_job(verify_card)
        _LOGGER.info("Card verification - Exists: %s, Size: %d bytes", exists, size)
        
        if not exists or size == 0:
            _LOGGER.error("❌ Card file copy failed or empty!")
            return
        
        # Register with frontend
        from homeassistant.components.frontend import add_extra_js_url
        card_url = "/local/schulmanager-schedule-card.js"
        add_extra_js_url(hass, card_url)
        _LOGGER.info("✅ Added JS URL to frontend: %s", card_url)
        
        # Check if card content is valid JavaScript
        def check_js_content():
            with open(target_file, encoding='utf-8') as f:
                content = f.read()
            has_custom_element = 'customElements.define' in content
            has_class_def = 'class SchulmanagerScheduleCard' in content
            return has_custom_element, has_class_def, len(content)
        
        has_element, has_class, content_len = await hass.async_add_executor_job(check_js_content)
        _LOGGER.info("JS Content check - CustomElement: %s, Class: %s, Length: %d", 
                    has_element, has_class, content_len)
        
        _LOGGER.info("🎨 Custom card registration completed successfully")
        
    except Exception as e:
        _LOGGER.error("Failed to register custom cards (%s)", type(e).__name__)


@callback
def _async_register_services(hass: HomeAssistant) -> None:
    """Register the integration's actions (idempotent).

    Called from async_setup, so the actions exist without any entry. Each one works on
    all loaded entries and raises ServiceValidationError when none is loaded.
    """
    if hass.services.has_service(DOMAIN, "clear_cache"):
        return

    async def _svc_clear_cache(call: ServiceCall) -> None:
        for entry in async_loaded_entries(hass):
            for school_api in entry.runtime_data.api_instances.values():
                try:
                    school_api.token = None
                    school_api.token_expires = None
                except Exception:
                    pass

    async def _svc_refresh(call: ServiceCall) -> None:
        # At most once per 5 minutes per entry (shared with the Refresh button)
        for entry in async_loaded_entries(hass):
            await async_manual_refresh(entry.runtime_data.coordinator)

    def _clear_debug_files() -> None:
        """Runs in the executor: file system calls block."""
        from pathlib import Path
        p = Path(hass.config.path("custom_components", "schulmanager_online", "debug"))
        if p.exists():
            for child in p.glob("*"):
                try:
                    if child.is_file():
                        child.unlink()
                except Exception:
                    pass

    async def _svc_clear_debug(call: ServiceCall) -> None:
        # Works on the integration's own debug folder, so it needs no loaded entry.
        try:
            await hass.async_add_executor_job(_clear_debug_files)
        except Exception:
            _LOGGER.debug("Clear debug failed")

    hass.services.async_register(DOMAIN, "clear_cache", _svc_clear_cache)
    hass.services.async_register(DOMAIN, "refresh", _svc_refresh)
    hass.services.async_register(DOMAIN, "clear_debug", _svc_clear_debug)

    # Imported here: __init__ stays importable without the platform modules' imports
    # (the offline tests load it with a minimal set of Home Assistant stubs).
    from .schedule_export import async_register_get_schedule

    async_register_get_schedule(hass)
