"""Config flow for Schulmanager Online integration."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Dict, Optional

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .accounts import AccountLogin, async_update_school, login_issue_id
from aioschulmanager import SchulmanagerTwoFactorError, failure_reason
from aioschulmanager.parsing import OPT_EXCLUDED_SUBJECTS
from .sensitive import SOURCE_OPTIONS
from .sso import SSO_TITLE, SsoFlowMixin, is_sso_entry
from .const import (
    CONF_LOOKAHEAD_WEEKS, 
    DEFAULT_LOOKAHEAD_WEEKS, 
    DOMAIN,
    OPT_SCHEDULE_HIGHLIGHT,
    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
)

_LOGGER = logging.getLogger(__name__)

CONF_CODE = "code"

# The password is typed into a hidden field; the e-mail field offers address autofill.
PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
EMAIL_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): EMAIL_SELECTOR,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)

# An empty password keeps the stored one, for example to enter a new code only.
STEP_PASSWORD_DATA_SCHEMA = vol.Schema({vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR})
STEP_CODE_DATA_SCHEMA = vol.Schema({vol.Required(CONF_CODE): str})

STEP_OPTIONS_DATA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_LOOKAHEAD_WEEKS, default=DEFAULT_LOOKAHEAD_WEEKS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=4)
        ),
        vol.Optional("include_homework", default=True): bool,
        vol.Optional("include_exams", default=True): bool,
        vol.Optional("include_letters", default=True): bool,
        vol.Optional("include_messages", default=True): bool,
        vol.Optional("include_grades", default=False): bool,
        vol.Optional(OPT_SCHEDULE_HIGHLIGHT, default=True): bool,
        vol.Optional(OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT, default=False): bool,
        # NOTE: Schedule timing configuration removed - API provides class hours
    }
)


def _error_key(err: Exception) -> str:
    """Map a failure to a config flow error."""
    reason = failure_reason(err)
    if reason in ("invalid_auth", "no_students", "timeout", "invalid_response", "untrusted_network"):
        return reason
    return "unknown" if reason == "unexpected_error" else "cannot_connect"


class SchulmanagerOnlineConfigFlow(SsoFlowMixin, config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Schulmanager Online."""

    VERSION = 3

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._data: Dict[str, Any] = {}
        self._login: Optional[AccountLogin] = None

    async def async_step_user(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Choose e-mail and password or the school account (SSO, experimental)."""
        return self.async_show_menu(step_id="user", menu_options=["credentials", "sso"])

    async def async_step_credentials(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Log in with e-mail and password."""
        errors: Dict[str, str] = {}
        if user_input is not None:
            # Case and spaces do not make another account: A@x.de and a@x.de are one.
            user_input[CONF_EMAIL] = user_input[CONF_EMAIL].strip()
            await self.async_set_unique_id(user_input[CONF_EMAIL].casefold())
            self._abort_if_unique_id_configured()
            self._data = dict(user_input)
            result = await self._async_log_in(errors)
            if result is not None:
                return result

        return self.async_show_form(
            step_id="credentials", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> FlowResult:
        """Ask for the password or code after Schulmanager rejected the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Handle the password of the existing account."""
        if is_sso_entry(self._get_reauth_entry().data):
            return await self.async_start_sso_reauth(self._get_reauth_entry())
        return await self._async_step_password(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Let the user change the password or look for new schools at any time."""
        if is_sso_entry(self._get_reconfigure_entry().data):
            return await self.async_start_sso_reauth(self._get_reconfigure_entry())
        return await self._async_step_password(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _async_step_password(
        self,
        step_id: str,
        entry: config_entries.ConfigEntry,
        user_input: Optional[Dict[str, Any]],
    ) -> FlowResult:
        errors: Dict[str, str] = {}
        if user_input is not None:
            stored = entry.data[CONF_PASSWORD]
            self._data = {
                CONF_EMAIL: entry.data[CONF_EMAIL],
                CONF_PASSWORD: user_input.get(CONF_PASSWORD) or stored,
            }
            result = await self._async_log_in(errors, entry)
            if result is not None:
                return result

        return self.async_show_form(
            step_id=step_id,
            data_schema=STEP_PASSWORD_DATA_SCHEMA,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    async def _async_log_in(
        self, errors: Dict[str, str], entry: Optional[config_entries.ConfigEntry] = None
    ) -> Optional[FlowResult]:
        """Log in to all schools; None if the form must be shown again."""
        known = entry.data if entry else {}

        def store_device(school_id: Any, device: Optional[Dict[str, Any]]) -> None:
            async_update_school(self.hass, entry, school_id, device=device)

        self._login = AccountLogin(
            async_get_clientsession(self.hass),
            self._data[CONF_EMAIL],
            self._data[CONF_PASSWORD],
            known_schools=known.get("schools"),
            # A remembered device logs in without the password, so it must not
            # be used to check a new one.
            use_known_devices=self._data[CONF_PASSWORD] == known.get(CONF_PASSWORD),
            on_device_update=store_device if entry else None,
        )
        try:
            await self._login.async_advance()
        except Exception as err:
            _LOGGER.warning("Schulmanager login failed (%s)", failure_reason(err))
            errors["base"] = _error_key(err)
            return None
        return await self._async_continue()

    async def _async_continue(self) -> FlowResult:
        """Ask for the next code, or finish."""
        assert self._login is not None
        if self._login.pending is not None:
            return self._show_code_form()
        self._data["schools"] = self._login.schools
        if self.source == config_entries.SOURCE_REAUTH:
            return await self._async_update_entry(self._get_reauth_entry(), "reauth_successful")
        if self.source == config_entries.SOURCE_RECONFIGURE:
            return await self._async_update_entry(self._get_reconfigure_entry(), "reconfigure_successful")
        return await self.async_step_options()

    def _show_code_form(self, errors: Optional[Dict[str, str]] = None) -> FlowResult:
        assert self._login is not None and self._login.pending is not None
        return self.async_show_form(
            step_id="two_factor",
            data_schema=STEP_CODE_DATA_SCHEMA,
            description_placeholders={
                "account": self._login.pending["name"] or self._data[CONF_EMAIL]
            },
            errors=errors or {},
        )

    async def async_step_two_factor(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Log in to one school account with its two-factor code."""
        assert self._login is not None
        if user_input is None:
            return self._show_code_form()
        waiting = self._login.pending
        try:
            await self._login.async_submit_code(user_input[CONF_CODE].strip())
        except SchulmanagerTwoFactorError:
            return self._show_code_form({"base": "invalid_code"})
        except Exception as err:
            _LOGGER.warning("Login with two-factor code failed (%s)", failure_reason(err))
            if waiting is not None and self._login.pending is waiting:
                return self._show_code_form({"base": _error_key(err)})
            return self.async_abort(reason=_error_key(err))
        return await self._async_continue()

    async def _async_update_entry(
        self, entry: config_entries.ConfigEntry, reason: str
    ) -> FlowResult:
        """Store password, schools and devices; entities and options stay."""
        password_changed = entry.data.get(CONF_PASSWORD) != self._data[CONF_PASSWORD]
        assert self._login is not None
        stored = {school.get("id"): school for school in entry.data.get("schools") or []}
        for school in self._data["schools"]:
            # A device can be renewed while the dialog is open: the stored one is newer.
            device = stored.pop(school["id"], {}).get("device")
            if device and school["id"] not in self._login.new_device_ids:
                school["device"] = device
        for school_id in stored:
            ir.async_delete_issue(self.hass, DOMAIN, login_issue_id(entry, school_id))
        loaded = bool(getattr(entry, "update_listeners", None))
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, **self._data})
        # A loaded entry reloads through its update listener when the password changed.
        if not (loaded and password_changed):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        await self._login.async_delete_replaced_devices()
        return self.async_abort(reason=reason)

    async def async_step_options(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Handle the options step."""
        if user_input is None:
            # Build student list with school names for multi-school accounts
            student_list = []
            for s in (self._login.students if self._login else []):
                name = f"{s.get('firstname', '')} {s.get('lastname', '')}"
                school = s.get('_institution_name')
                if school:
                    student_list.append(f"{name} ({school})")
                else:
                    student_list.append(name)
            # A teacher account lists its teachers (their own timetables).
            for teacher in getattr(self._login, "teachers", None) or []:
                student_list.append(teacher["name"])
            
            return self.async_show_form(
                step_id="options", 
                data_schema=STEP_OPTIONS_DATA_SCHEMA,
                description_placeholders={
                    "students": ", ".join(student_list)
                }
            )

        # Create the config entry
        return self.async_create_entry(
            title=SSO_TITLE if is_sso_entry(self._data) else f"Schulmanager ({self._data[CONF_EMAIL]})",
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
                    "include_messages",
                    default=current_options.get("include_messages", True)
                ): bool,
                vol.Optional(
                    "include_grades",
                    default=current_options.get("include_grades", False)
                ): bool,
                # Reads course lists and new-unit counts only; never opens a unit.
                vol.Optional(
                    "include_learning",
                    default=current_options.get("include_learning", False)
                ): bool,
                # Sensitive data about the child: each off unless switched on (sensitive.py)
                **{
                    vol.Optional(key, default=current_options.get(key, False)): bool
                    for key in SOURCE_OPTIONS.values()
                },
                vol.Optional(
                    OPT_SCHEDULE_HIGHLIGHT,
                    default=current_options.get(OPT_SCHEDULE_HIGHLIGHT, True)
                ): bool,
                vol.Optional(
                    OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT,
                    default=current_options.get(OPT_SCHEDULE_HIDE_CANCELLED_NO_HIGHLIGHT, False)
                ): bool,
                # Comma-separated subject abbreviations left out of all schedule outputs
                vol.Optional(
                    OPT_EXCLUDED_SUBJECTS,
                    description={
                        "suggested_value": current_options.get(OPT_EXCLUDED_SUBJECTS, "")
                    },
                ): str,
                # NOTE: Schedule timing configuration removed - API provides class hours
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=options_schema,
        )
