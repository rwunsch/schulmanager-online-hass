"""The Schulmanager Online integration."""
from __future__ import annotations

from collections import defaultdict
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers.device_registry import (
    async_get as async_get_device_registry,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.json import load_json

from .api import (
    SchulmanagerAPI,
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    failure_reason,
    is_temporary_connection_error,
)
from .const import CONF_EMAIL, CONF_PASSWORD, DOMAIN
from .coordinator import SchulmanagerDataUpdateCoordinator
from .institution_utils import build_institution_display_info
from .devices import async_register_devices

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.CALENDAR]


# Keys used by the legacy sensor and calendar classes before version 3.
_MIGRATION_ENTITY_KEYS = {
    "sensor": (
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


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Schulmanager Online from a config entry."""
    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]
    schools = entry.data.get("schools", [])
    
    # Register custom card resources
    await _register_custom_cards(hass)
    
    session = async_get_clientsession(hass)
    
    # Create API instances and collect students
    api_instances = {}
    all_students = []
    pending_school_ids: set = set()
    
    try:
        if schools:
            # Multi-school account: Create API instance per school
            _LOGGER.info("Setting up multi-school account with %d schools", len(schools))
            retry_reason: str | None = None
            auth_rejections = 0
            accepted_logins = 0

            for school in schools:
                school_id = school.get("id")
                school_name = school.get("name")
                
                if not school_id:
                    _LOGGER.warning("Skipping school without an institution ID")
                    continue
                
                try:
                    _LOGGER.info("Setting up API for a school")
                    
                    # Create API instance for this school
                    school_api = SchulmanagerAPI(email, password, session)
                    await school_api.authenticate(institution_id=school_id)
                    # Login result and roster are separate outcomes: an accepted
                    # login proves the credentials even if the roster is empty.
                    accepted_logins += 1
                    
                    # Get students from this school
                    school_students = await school_api.get_students()

                    # Institution display info was resolved once during the config
                    # flow and cached in entry.data; reuse it instead of hitting
                    # get-institution again on every Home Assistant start. Older
                    # entries created before this caching existed fall back to
                    # fetching it live.
                    institution_name_short = school.get("name_short", school_name)
                    institution_city = school.get("city", "")
                    institution_address = school.get("address", "")

                    if not school.get("name_short"):
                        try:
                            institution_data = await school_api.get_institution()
                            info = build_institution_display_info(institution_data, school_name)
                            school_name = info.name
                            institution_name_short = info.name_short
                            institution_city = info.city
                            institution_address = info.address
                        except Exception as e:
                            _LOGGER.warning("Could not fetch institution details (%s)", type(e).__name__)
                    
                    # Add institution info to each student
                    for student in school_students:
                        student["_institution_id"] = school_id
                        student["_institution_name"] = school_name
                        student["_institution_name_short"] = institution_name_short
                        student["_institution_city"] = institution_city
                        student["_institution_address"] = institution_address
                        all_students.append(student)
                    
                    # Store API instance
                    api_instances[school_id] = school_api
                    
                    _LOGGER.info("Found %d students at a school", len(school_students))
                    
                except Exception as err:
                    reason = failure_reason(err)
                    if is_temporary_connection_error(err):
                        retry_reason = reason
                        pending_school_ids.add(school_id)
                    elif isinstance(err, SchulmanagerAuthError):
                        auth_rejections += 1
                    _LOGGER.warning("Failed to set up a school (%s)", reason)

            if not all_students:
                if retry_reason is not None:
                    raise ConfigEntryNotReady(
                        f"Temporary Schulmanager setup failure ({retry_reason})"
                    )
                if auth_rejections and not accepted_logins:
                    # Every school rejected the login and none was merely
                    # unreachable: the credentials are wrong. If any school
                    # accepted them, the account is fine and reauth would not help.
                    raise ConfigEntryAuthFailed("Schulmanager rejected the stored credentials")
                _LOGGER.error("No students found across any schools for the account")
                return False
                
            _LOGGER.info("Total students found across all schools: %d", len(all_students))
            
        else:
            # Single school account (legacy support)
            _LOGGER.info("Setting up single-school account")
            institution_id = entry.data.get("institution_id")
            
            api = SchulmanagerAPI(email, password, session)
            await api.authenticate(institution_id=institution_id)
            students = await api.get_students()
            
            if not students:
                _LOGGER.error("No students found for the account")
                return False
            
            # Add institution info if available
            if api.institution_id:
                # Try to fetch institution details from API endpoint
                institution_name = f"School {api.institution_id}"  # Fallback
                institution_name_short = institution_name
                institution_city = ""
                institution_address = ""
                
                try:
                    # First check if we have it in entry data (from config flow)
                    if entry.data.get("institution_name"):
                        institution_name = entry.data["institution_name"]
                        institution_name_short = entry.data.get("institution_name_short", institution_name)
                        institution_city = entry.data.get("institution_city", "")
                        institution_address = entry.data.get("institution_address", "")
                        _LOGGER.debug("Using cached institution data")
                    else:
                        # Fetch from API using the new get-institution endpoint
                        institution_data = await api.get_institution()
                        info = build_institution_display_info(institution_data, institution_name)
                        institution_name = info.name
                        institution_name_short = info.name_short
                        institution_city = info.city
                        institution_address = info.address

                        _LOGGER.info("Retrieved institution details from API")
                except Exception as e:
                    _LOGGER.warning("Could not fetch institution details, using fallback (%s)", type(e).__name__)
                
                for student in students:
                    student["_institution_id"] = api.institution_id
                    student["_institution_name"] = institution_name
                    student["_institution_name_short"] = institution_name_short
                    student["_institution_city"] = institution_city
                    student["_institution_address"] = institution_address
                
                api_instances[api.institution_id] = api
            else:
                # No institution ID - use generic key
                _LOGGER.warning("No institution_id available for account")
                api_instances[0] = api
            
            all_students = students
            _LOGGER.info("Found %d students for the account", len(students))
        
    except (ConfigEntryNotReady, ConfigEntryAuthFailed):
        raise
    except SchulmanagerAuthError:
        raise ConfigEntryAuthFailed("Schulmanager rejected the stored credentials") from None
    except Exception as err:
        reason = failure_reason(err)
        if is_temporary_connection_error(err):
            raise ConfigEntryNotReady(f"Temporary Schulmanager setup failure ({reason})") from None
        _LOGGER.error("Failed to sign in or load students (%s)", reason)
        return False
    
    # Entities are keyed by student ID alone: only an unambiguously owned ID is served.
    incomplete = any(
        school.get("id") not in api_instances for school in schools if school.get("id")
    )
    all_students = _resolve_student_owners(hass, entry, all_students, incomplete)

    # Create coordinator with API instances
    coordinator = SchulmanagerDataUpdateCoordinator(
        hass, api_instances, entry.options, config_entry=entry
    )
    coordinator.set_students(all_students)
    if schools and pending_school_ids:
        # Schools that failed temporarily are probed on later refreshes; once one
        # answers, the entry is reloaded so its students get their entities.
        coordinator.pending_school_ids = set(pending_school_ids)
        coordinator.resume_school = lambda school_id: _async_probe_school(
            session, email, password, school_id
        )
    
    # Store coordinator, API instances, and students in hass data
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "api_instances": api_instances,
        "students": all_students,
        "schools": schools,
        # Compared by the update listener: only changed options or credentials reload.
        "options": dict(entry.options),
        "credentials": (email, password),
    }
    
    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()
    
    # Register before platforms so their existing identifiers resolve in this entry.
    async_register_devices(async_get_device_registry(hass), entry.entry_id, all_students)

    # Set up platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    
    # Set up options update listener
    entry.async_on_unload(entry.add_update_listener(async_update_options))

    # Register services once per run
    await _async_register_services(hass)
    
    return True


def _resolve_student_owners(
    hass: HomeAssistant, entry: ConfigEntry, students: list, incomplete: bool = False
) -> list:
    """Return only the students whose ID is unambiguously owned by their school.

    Entities are keyed by the student ID alone, so exactly one school may feed an
    ID. The owner is stored once in the entry (``student_schools``) and never
    overwritten. The mapping is ambiguous, and the students concerned are withheld
    (no data, their entities are unavailable, their registry entries stay), when

    * several schools deliver the same ID and no owner was recorded before,
    * an owner is recorded but only another school delivers the ID (school outage,
      reload or restart must never move an existing entity to another school), or
    * entities for the ID already exist without a recorded owner while a
      configured school is unreachable: the entities may belong to that school.

    Unique IDs, devices and entity IDs of owned students are not touched.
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
        }

    withheld: list = []
    for sid, group in groups.items():
        if sid in recorded:
            owner = recorded[sid]
            kept = False
            for student in group:
                if not kept and student["_institution_id"] == owner:
                    kept = True
                else:
                    withheld.append(student)
            continue
        schools_with_id = {student["_institution_id"] for student in group}
        if len(schools_with_id) > 1 or (incomplete and sid in existing_ids):
            withheld.extend(group)
            continue
        owners[sid] = group[0]["_institution_id"]
        withheld.extend(group[1:])   # same school listing the ID twice: keep the first only

    if owners != recorded:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "student_schools": owners}
        )
    if withheld:
        _LOGGER.warning(
            "%d student(s) withheld and shown as unavailable: the student ID is shared by "
            "several schools, or its school cannot be determined reliably",
            len(withheld),
        )
    withheld_ids = {id(student) for student in withheld}
    return [student for student in students if id(student) not in withheld_ids]


async def _async_probe_school(session, email: str, password: str, school_id) -> bool:
    """True when the school accepts the login and lists students again."""
    api = SchulmanagerAPI(email, password, session)
    await api.authenticate(institution_id=school_id)
    return bool(await api.get_students())


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload once after changed options or credentials.

    The reauth flow only updates the stored password; this listener reloads the
    entry, as Home Assistant expects for entries with an update listener. Other
    data updates (for example the recorded school owners) do not reload.
    """
    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if (
        runtime is not None
        and runtime.get("options") == dict(entry.options)
        and runtime.get("credentials") == (entry.data.get(CONF_EMAIL), entry.data.get(CONF_PASSWORD))
    ):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
        # Unregister services if no entries left
        if not hass.data.get(DOMAIN):
            hass.services.async_remove(DOMAIN, "clear_cache")
            hass.services.async_remove(DOMAIN, "refresh")
            hass.services.async_remove(DOMAIN, "clear_debug")
    return unload_ok


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Upgrade the entry after its entity registry changes are durable."""
    if config_entry.version > 3:
        return False

    # Version 2 required no data changes. Keep the original version on failure.
    if config_entry.version < 3:
        await _async_migrate_unique_ids_to_student_id(hass, config_entry)
        hass.config_entries.async_update_entry(config_entry, version=3)
        _LOGGER.info("Schulmanager config entry migrated to version 3")

    return True


def _migration_registry_entries(
    registry: er.EntityRegistry, entry_id: str
) -> list[tuple[er.RegistryEntry, str, str]]:
    """Recognize the historical ID formats by their exact, domain-specific prefixes."""
    matches = []
    for entity in er.async_entries_for_config_entry(registry, entry_id):
        if entity.platform != DOMAIN:
            continue
        for key in _MIGRATION_ENTITY_KEYS.get(entity.domain, ()):
            prefix = f"schulmanager_{key}_"
            if entity.unique_id.startswith(prefix):
                matches.append((entity, prefix, entity.unique_id[len(prefix):]))
                break
    return matches


def _is_student_id(value: str) -> bool:
    """Recognize the numeric student IDs used by the integration."""
    return value.isascii() and value.isdecimal()


async def _async_get_migration_students(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> list[tuple[str, str, str, str]]:
    """Collect all rosters before resolving names shared across schools."""
    email = config_entry.data.get(CONF_EMAIL)
    password = config_entry.data.get(CONF_PASSWORD)
    if not email or not password:
        raise ConfigEntryError("Schulmanager registry migration requires credentials")

    schools = config_entry.data.get("schools") or []
    if any(not school.get("id") for school in schools):
        raise ConfigEntryError("Schulmanager registry migration requires all school IDs")

    school_ids = [school["id"] for school in schools] or [
        config_entry.data.get("institution_id")
    ]
    session = async_get_clientsession(hass)
    students = []
    for school_id in dict.fromkeys(school_ids):
        api = SchulmanagerAPI(email, password, session)
        try:
            await api.authenticate(institution_id=school_id)
            if api.get_multiple_accounts():
                raise ConfigEntryError("Schulmanager registry migration requires school selection")
            try:
                roster = await api.get_students()
            except SchulmanagerAPIError as err:
                if err.reason != "no_students":
                    raise
                # A successful login with no associated students has an empty roster.
                continue
        except ConfigEntryError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            if is_temporary_connection_error(err):
                raise ConfigEntryNotReady(
                    f"Schulmanager registry migration could not load a school ({reason})"
                ) from None
            raise ConfigEntryError(
                f"Schulmanager registry migration could not load a school ({reason})"
            ) from None

        for student in roster:
            student_id = str(student.get("id"))
            first, last = student.get("firstname", ""), student.get("lastname", "")
            if not (_is_student_id(student_id) and isinstance(first, str) and isinstance(last, str)):
                raise ConfigEntryError("Schulmanager registry migration received invalid student data")
            students.append((str(school_id), student_id, first, last))

    return students


def _migration_name(name: str) -> str:
    """Reproduce the name normalization used in versions 1 and 2."""
    name = name.lower().replace(" ", "_").replace("-", "_")
    return "".join(char for char in name if char.isalnum() or char == "_")


async def _async_migrate_unique_ids_to_student_id(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> None:
    """Plan all in-place updates before applying any of them."""
    registry = er.async_get(hass)
    entries = _migration_registry_entries(registry, config_entry.entry_id)
    if not entries:
        return

    candidates: dict[tuple[str, str], set[str]] = defaultdict(set)
    identities: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    if any(not _is_student_id(suffix) for _, _, suffix in entries):
        students = await _async_get_migration_students(hass, config_entry)
        for school_id, student_id, first, last in students:
            name = f"{first} {last}"
            candidates[("sensor", _migration_name(name))].add(student_id)
            candidates[("calendar", _migration_name(name.strip()))].add(student_id)
            identities[student_id].add((school_id, first, last))
        # The registry may have changed while awaiting the rosters.
        entries = _migration_registry_entries(registry, config_entry.entry_id)

    device_registry = async_get_device_registry(hass)
    updates: dict[str, str] = {}
    targets: set[tuple[str, str]] = set()
    expected: dict[str, str] = {}
    for entity, prefix, suffix in entries:
        if _is_student_id(suffix):
            expected[entity.id] = entity.unique_id
            continue

        student_ids = candidates.get((entity.domain, suffix), set())
        if len(student_ids) != 1:
            raise ConfigEntryError(
                "Schulmanager registry migration found an unresolved or ambiguous student name"
            )
        student_id = next(iter(student_ids))
        if len(identities[student_id]) != 1:
            raise ConfigEntryError("Schulmanager registry migration found a shared student ID")

        device = device_registry.async_get(entity.device_id) if entity.device_id else None
        if device and any(
            domain == DOMAIN
            and _is_student_id(identifier.removeprefix("student_"))
            and identifier.removeprefix("student_") != student_id
            for domain, identifier in device.identifiers
        ):
            raise ConfigEntryError("Schulmanager registry migration found a conflicting student device")

        new_unique_id = prefix + student_id
        target = (entity.domain, new_unique_id)
        if target in targets or registry.async_get_entity_id(entity.domain, DOMAIN, new_unique_id):
            raise ConfigEntryError("Schulmanager registry migration found an occupied target unique ID")
        targets.add(target)
        updates[entity.entity_id] = new_unique_id
        expected[entity.id] = new_unique_id

    try:
        for entity_id, new_unique_id in updates.items():
            registry.async_update_entity(entity_id, new_unique_id=new_unique_id)
        if expected:
            await _async_save_migration_registry(hass, registry, expected)
    except Exception as err:
        raise ConfigEntryNotReady(
            f"Schulmanager registry migration could not write entity updates ({type(err).__name__})"
        ) from None


async def _async_save_migration_registry(
    hass: HomeAssistant, registry: er.EntityRegistry, expected: dict[str, str]
) -> None:
    """Save registry changes before the separately stored config entry."""
    # Core's public registry update schedules a delayed save. Use its atomic
    # store and serializer so a restart cannot persist version 3 first.
    store = registry._store
    await store.async_save(registry._data_to_save())
    # Store.async_save logs write failures without propagating them.
    saved = await hass.async_add_executor_job(load_json, store.path)
    persisted = {entity["id"]: entity["unique_id"] for entity in saved["data"]["entities"]}
    if any(persisted.get(entity_id) != unique_id for entity_id, unique_id in expected.items()):
        raise RuntimeError("Schulmanager entity registry changes were not persisted")


async def _register_custom_cards(hass: HomeAssistant) -> None:
    """Register custom Lovelace cards."""
    try:
        from pathlib import Path
        
        # Get the www directory path
        www_path = Path(__file__).parent / "www"
        card_file = www_path / "schulmanager-schedule-card.js"
        
        if not card_file.exists():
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
            with open(card_file, 'r', encoding='utf-8') as src:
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
            with open(target_file, 'r', encoding='utf-8') as f:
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


async def _async_register_services(hass: HomeAssistant) -> None:
    """Register Schulmanager Online services (idempotent)."""
    if hass.services.has_service(DOMAIN, "clear_cache"):
        return

    async def _svc_clear_cache(call):
        for entry_id, data in hass.data.get(DOMAIN, {}).items():
            api_instances = data.get("api_instances", {})

            for school_api in api_instances.values():
                try:
                    school_api.token = None
                    school_api.token_expires = None
                except Exception:
                    pass

    async def _svc_refresh(call):
        # Simple cooldown via per-entry attribute on coordinator
        from datetime import datetime, timedelta
        now = datetime.now()
        for entry_id, data in hass.data.get(DOMAIN, {}).items():
            coord = data.get("coordinator")
            if not coord:
                continue
            last = getattr(coord, "_last_manual_refresh", None)
            if last and (now - last).total_seconds() < 300:
                continue  # 5 minutes cooldown
            try:
                await coord.async_request_refresh()
                setattr(coord, "_last_manual_refresh", now)
            except Exception:
                _LOGGER.debug("Manual refresh failed")

    async def _svc_clear_debug(call):
        from pathlib import Path
        try:
            debug_dir = hass.config.path("custom_components", "schulmanager_online", "debug")
            p = Path(debug_dir)
            if p.exists():
                for child in p.glob("*"):
                    try:
                        if child.is_file():
                            child.unlink()
                    except Exception:
                        pass
        except Exception:
            _LOGGER.debug("Clear debug failed")

    hass.services.async_register(DOMAIN, "clear_cache", _svc_clear_cache)
    hass.services.async_register(DOMAIN, "refresh", _svc_refresh)
    hass.services.async_register(DOMAIN, "clear_debug", _svc_clear_debug)
