"""Config flow for Schulmanager Online integration."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Dict, Optional

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import SchulmanagerAPI, SchulmanagerAPIError, failure_reason
from .institution_utils import build_institution_display_info
from .const import (
    CONF_LOOKAHEAD_WEEKS, 
    DEFAULT_LOOKAHEAD_WEEKS, 
    DOMAIN,
    OPT_SCHEDULE_HIGHLIGHT,
    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): str,
    }
)

STEP_REAUTH_DATA_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})

STEP_OPTIONS_DATA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_LOOKAHEAD_WEEKS, default=DEFAULT_LOOKAHEAD_WEEKS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=4)
        ),
        vol.Optional("include_homework", default=True): bool,
        vol.Optional("include_exams", default=True): bool,
        vol.Optional("include_letters", default=True): bool,
        vol.Optional("include_grades", default=False): bool,
        vol.Optional(OPT_SCHEDULE_HIGHLIGHT, default=True): bool,
        vol.Optional(OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT, default=False): bool,
        # NOTE: Schedule timing configuration removed - API provides class hours
    }
)


async def validate_input(hass: HomeAssistant, data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the user input allows us to connect."""
    session = async_get_clientsession(hass)
    api = SchulmanagerAPI(data[CONF_EMAIL], data[CONF_PASSWORD], session)
    
    try:
        # Test authentication
        await api.authenticate()
        
        # Check if this is a multi-school account
        multiple_accounts = api.get_multiple_accounts()
        if multiple_accounts:
            # Multi-school account detected - collect students from ALL schools
            _LOGGER.info("Multi-school account detected with %d schools", len(multiple_accounts))
            
            all_students = []
            schools = []
            
            # Iterate over all schools and collect students
            for school in multiple_accounts:
                school_id = school.get("id")
                school_name = school.get("label", f"School {school_id}")
                
                if not school_id:
                    _LOGGER.warning("Skipping school without an institution ID")
                    continue
                
                try:
                    _LOGGER.info("Collecting students from a school")
                    
                    # Create new API instance for this school
                    school_api = SchulmanagerAPI(data[CONF_EMAIL], data[CONF_PASSWORD], session)
                    await school_api.authenticate(institution_id=school_id)
                    
                    # Get students from this school
                    school_students = await school_api.get_students()
                    
                    _LOGGER.info("Found %d students at a school", len(school_students))
                    
                    # Fetch detailed institution info for this school
                    institution_name_short = school_name
                    institution_city = ""
                    institution_address = ""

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

                    # Store school info (cached so async_setup_entry doesn't need to
                    # re-authenticate and re-fetch institution details on every start)
                    schools.append({
                        "id": school_id,
                        "name": school_name,
                        "name_short": institution_name_short,
                        "city": institution_city,
                        "address": institution_address,
                    })
                    
                except Exception as e:
                    _LOGGER.error("Failed to get students from a school (%s)", type(e).__name__)
                    # Continue with other schools even if one fails
                    continue
            
            if not all_students:
                raise SchulmanagerAPIError(
                    "No students found across any schools for this account", reason="no_students"
                )
            
            _LOGGER.info("Total students collected from all schools: %d", len(all_students))
            
            return {
                "title": "Schulmanager",
                "students": all_students,
                "schools": schools,
                "multi_school": True,
            }
        
        # Single school account - get students to validate
        students = await api.get_students()
        
        if not students:
            raise SchulmanagerAPIError("No students found for this account", reason="no_students")
        
        # For single-school accounts, fetch institution details from API
        institution_name = f"School {api.institution_id}"  # Fallback
        institution_name_short = institution_name
        institution_city = ""
        institution_address = ""
        
        if api.institution_id:
            try:
                # Fetch full institution details using the get-institution endpoint
                institution_data = await api.get_institution()
                info = build_institution_display_info(institution_data, institution_name)
                institution_name = info.name
                institution_name_short = info.name_short
                institution_city = info.city
                institution_address = info.address

                _LOGGER.info("Retrieved institution details")
            except Exception as e:
                _LOGGER.warning("Could not fetch institution details, using fallback (%s)", type(e).__name__)

            # Add institution info to each student
            for student in students:
                student["_institution_id"] = api.institution_id
                student["_institution_name"] = institution_name
                student["_institution_name_short"] = institution_name_short
                student["_institution_city"] = institution_city
                student["_institution_address"] = institution_address

        return {
            "title": "Schulmanager",
            "students": students,
            # Cached so async_setup_entry doesn't need to re-authenticate and
            # re-fetch institution details on every Home Assistant start.
            "schools": [{
                "id": api.institution_id,
                "name": institution_name,
                "name_short": institution_name_short,
                "city": institution_city,
                "address": institution_address,
            }] if api.institution_id else [],
            "multi_school": False,
        }
        
    except SchulmanagerAPIError:
        raise
    except Exception as err:
        reason = failure_reason(err)
        raise SchulmanagerAPIError(
            f"Schulmanager setup failed ({reason})", reason=reason
        ) from None


async def validate_credentials(hass: HomeAssistant, email: str, password: str) -> None:
    """Check only that the login accepts these credentials (no roster, no schools)."""
    api = SchulmanagerAPI(email, password, async_get_clientsession(hass))
    # Multi-school accounts answer with a school list instead of a token; that
    # still proves the credentials are accepted.
    await api.authenticate()


class SchulmanagerOnlineConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Schulmanager Online."""

    VERSION = 3

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._data: Dict[str, Any] = {}
        self._students: list = []
        self._schools: list[Dict[str, Any]] = []

    async def async_step_user(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Handle the initial step."""
        if user_input is None:
            return self.async_show_form(
                step_id="user", data_schema=STEP_USER_DATA_SCHEMA
            )

        errors = {}

        try:
            info = await validate_input(self.hass, user_input)
        except Exception as err:
            reason = failure_reason(err)
            _LOGGER.error("Schulmanager configuration failed (%s)", reason)
            errors["base"] = "unknown" if reason == "unexpected_error" else reason
        else:
            # Store data for next step
            self._data = user_input
            self._students = info.get("students", [])
            self._schools = info.get("schools", [])
            
            # Store schools data in config entry data
            if self._schools:
                self._data["schools"] = self._schools
                _LOGGER.info("Storing %d school(s) in config entry", len(self._schools))
            
            # Log multi-school info
            if info.get("multi_school", False):
                _LOGGER.info("Multi-school account setup completed with %d students from %d schools", 
                            len(self._students), len(self._schools))

            # Set unique ID based on email
            await self.async_set_unique_id(user_input[CONF_EMAIL])
            self._abort_if_unique_id_configured()
            
            # Show options step
            return await self.async_step_options()
        
        # If there were errors, show the form again
        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> FlowResult:
        """Start a reauth flow after Schulmanager rejected the stored credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Ask for a new password of the same account and update the entry."""
        entry = self._get_reauth_entry()
        errors: Dict[str, str] = {}

        if user_input is not None:
            try:
                await validate_credentials(
                    self.hass, entry.data[CONF_EMAIL], user_input[CONF_PASSWORD]
                )
            except Exception as err:
                reason = failure_reason(err)
                _LOGGER.error("Schulmanager reauthentication failed (%s)", reason)
                errors["base"] = "unknown" if reason == "unexpected_error" else reason
            else:
                # Only the password changes: entry ID, unique ID, schools and
                # options stay as they are, so entities and devices are kept.
                updates = {CONF_PASSWORD: user_input[CONF_PASSWORD]}
                if not getattr(entry, "update_listeners", None):
                    # Setup failed, so no update listener is registered: reload here.
                    return self.async_update_reload_and_abort(entry, data_updates=updates)
                # A loaded entry has an update listener that reloads it once when the
                # credentials changed. Only an unchanged password needs an own reload.
                changed = entry.data.get(CONF_PASSWORD) != updates[CONF_PASSWORD]
                result = self.async_update_and_abort(entry, data_updates=updates)
                if not changed:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return result

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_DATA_SCHEMA,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    async def async_step_options(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Handle the options step."""
        if user_input is None:
            # Build student list with school names for multi-school accounts
            student_list = []
            for s in self._students:
                name = f"{s.get('firstname', '')} {s.get('lastname', '')}"
                school = s.get('_institution_name')
                if school:
                    student_list.append(f"{name} ({school})")
                else:
                    student_list.append(name)
            
            return self.async_show_form(
                step_id="options", 
                data_schema=STEP_OPTIONS_DATA_SCHEMA,
                description_placeholders={
                    "students": ", ".join(student_list)
                }
            )

        # Create the config entry
        return self.async_create_entry(
            title="Schulmanager",
            data=self._data,
            options=user_input,
        )

    @staticmethod
    @config_entries.callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> SchulmanagerOnlineOptionsFlow:
        """Create the options flow."""
        return SchulmanagerOnlineOptionsFlow(config_entry)


class SchulmanagerOnlineOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for Schulmanager Online."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow."""
        # Store entry internally; do not set self.config_entry (deprecated)
        self._entry = config_entry

    async def async_step_init(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        # Get current options
        current_options = self._entry.options
        
        options_schema = vol.Schema(
            {
                vol.Optional(
                    CONF_LOOKAHEAD_WEEKS,
                    default=current_options.get(CONF_LOOKAHEAD_WEEKS, DEFAULT_LOOKAHEAD_WEEKS)
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
                vol.Optional(
                    "include_homework",
                    default=current_options.get("include_homework", True)
                ): bool,
                vol.Optional(
                    "include_exams",
                    default=current_options.get("include_exams", True)
                ): bool,
                vol.Optional(
                    "include_letters",
                    default=current_options.get("include_letters", True)
                ): bool,
                vol.Optional(
                    "include_grades",
                    default=current_options.get("include_grades", False)
                ): bool,
                vol.Optional(
                    OPT_SCHEDULE_HIGHLIGHT,
                    default=current_options.get(OPT_SCHEDULE_HIGHLIGHT, True)
                ): bool,
                vol.Optional(
                    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
                    default=current_options.get(OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT, False)
                ): bool,
                # NOTE: Schedule timing configuration removed - API provides class hours
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=options_schema,
        )
