"""Sign in with a school account (single sign-on). EXPERIMENTAL.

Schools that sign in through IServ, Office 365, ID-Broker, VIDIS or logoDIDACT
have no Schulmanager password. The user signs in in a browser; Schulmanager
then ends on an address with ``#userdevice=<url-encoded JSON>``. That device is
the same kind of remembered device a two-factor login stores, so an SSO entry
is an entry whose school has a device and no password. Renewal and revocation
of the device use the existing machinery (``on_device_update``); a revoked
device leads to reauthentication, never to a password login.

Not tested against a real SSO school. Probe endpoints, sign-in URLs and the
fragment format follow the reverse-engineered MIT project
MichelFR/ha-schulmanager-online (``api.py`` and ``docs/api.md``).

The pasted address and the device are secrets: they are never logged.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional
from urllib.parse import quote, unquote, urlencode

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .accounts import async_load_school
from aioschulmanager import (
    SchulmanagerAPI,
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    failure_reason,
)
from .const import API_BASE_URL, CALLS_URL, CONF_EMAIL, CONF_PASSWORD
from .teacher import school_teachers

_LOGGER = logging.getLogger(__name__)

CONF_AUTH_METHOD = "auth_method"
AUTH_METHOD_SSO = "sso"
CONF_SCHOOL_QUERY = "school"
CONF_SCHOOL_ID = "school_id"
CONF_SSO_URL = "url"
SSO_TITLE = "Schulmanager (SSO)"
MAX_SCHOOLS_SHOWN = 25

# The login page shows an SSO button when the matching probe returns a value.
# The probes take {institutionId} and work without a session.
SSO_PROBES: Dict[str, str] = {
    "oidc": "get-sso-provider",
    "id-broker": "get-id-broker-kc-idp-hint",
    "logodidact": "get-logodidact-school-id",
    "vidis": "get-vidis-idp-hint",
}
SSO_PROVIDER_LABELS = {"iserv": "IServ", "office365": "Office 365 / Microsoft"}
_KIND_LABELS = {
    "oidc": "{provider}",
    "id-broker": "ID-Broker ({provider})",
    "logodidact": "logoDIDACT",
    "vidis": "VIDIS ({provider})",
}

_FRAGMENT = re.compile(r"userdevice=(.+)$", re.IGNORECASE | re.DOTALL)


class InvalidSsoUrl(ValueError):
    """The pasted text carries no usable device. The message never contains it."""


def is_sso_entry(data: Mapping[str, Any]) -> bool:
    """True for an entry that must never log in with a password."""
    if data.get(CONF_AUTH_METHOD) == AUTH_METHOD_SSO:
        return True
    return not data.get(CONF_PASSWORD) and any(
        school.get("device") for school in data.get("schools") or []
    )


def _decode(value: str) -> Any:
    """JSON from url-encoded (possibly twice) or base64 text; None if neither."""
    candidate = value.strip()
    for _ in range(3):
        try:
            return json.loads(candidate)
        except ValueError:
            pass
        decoded = unquote(candidate).strip()
        if decoded == candidate:
            break
        candidate = decoded
    # Base64 is not used by the reference client; accepted defensively.
    raw = re.sub(r"\s", "", candidate)
    try:
        text = base64.b64decode(
            raw.replace("-", "+").replace("_", "/") + "=" * (-len(raw) % 4), validate=True
        ).decode("utf-8")
    except (binascii.Error, ValueError):
        return None
    for attempt in (text, unquote(text)):
        try:
            return json.loads(attempt)
        except ValueError:
            continue
    return None


def parse_user_device(text: str) -> Dict[str, Any]:
    """The device of the address the browser ends on after the SSO sign-in.

    Accepts the full address (``...#userdevice=<url-encoded JSON>``), only the
    fragment, or the JSON itself.
    """
    text = (text or "").strip()
    if not text:
        raise InvalidSsoUrl("empty")
    match = _FRAGMENT.search(text)
    if match:
        value = match.group(1)
    elif text.startswith(("{", "%7B", "%7b")):
        value = text
    else:
        raise InvalidSsoUrl("no userdevice fragment")
    device = _decode(value)
    if not isinstance(device, dict) or not device:
        raise InvalidSsoUrl("not a device object")
    return device


@dataclass(frozen=True)
class SsoMethod:
    """One sign-in option of a school."""

    kind: str
    value: str
    institution_id: int

    @property
    def label(self) -> str:
        provider = SSO_PROVIDER_LABELS.get(self.value.lower(), self.value)
        return _KIND_LABELS[self.kind].format(provider=provider)

    @property
    def url(self) -> str:
        """Browser address that starts the sign-in.

        ``mobile-app=true`` makes Schulmanager end on ``#userdevice=…`` instead
        of opening the web app (reference: MichelFR docs/api.md).
        """
        mobile = urlencode({"mobile-app": "true"})
        if self.kind == "oidc":
            return f"{API_BASE_URL}/oidc/{self.institution_id}?{mobile}"
        if self.kind == "id-broker":
            query = urlencode({"kc_idp_hint": self.value, "mobile-app": "true"})
            return f"{API_BASE_URL}/id-broker?{query}"
        if self.kind == "logodidact":
            return f"{API_BASE_URL}/logodidact-sso/{quote(self.value, safe='')}/-?{mobile}"
        query = urlencode({
            "vidis_idp_hint": self.value,
            "institution_id": self.institution_id,
            "mobile-app": "true",
        })
        return f"{API_BASE_URL}/sso/vidis?{query}"


async def _async_public_calls(
    session: aiohttp.ClientSession, requests: List[Dict[str, Any]]
) -> List[Any]:
    """Calls that need no session; one result (or None) per request."""
    version = await SchulmanagerAPI("", "", session)._ensure_bundle_version()
    async with session.post(
        CALLS_URL, json={"bundleVersion": version, "requests": requests}
    ) as response:
        if response.status != 200:
            raise SchulmanagerAPIError(
                f"Public request failed (HTTP {response.status})", reason="cannot_connect"
            )
        data = await response.json()
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise SchulmanagerAPIError("Public answer has no results", reason="invalid_response")
    out: List[Any] = []
    for index in range(len(requests)):
        item = results[index] if index < len(results) else None
        ok = isinstance(item, dict) and item.get("status") == 200
        out.append(item.get("data") if ok else None)
    return out


async def async_find_schools(session: aiohttp.ClientSession, query: str) -> List[Dict[str, Any]]:
    """Search the public school directory."""
    [found] = await _async_public_calls(session, [
        {"moduleName": None, "endpointName": "find-schools", "parameters": {"query": query}}
    ])
    if not isinstance(found, list):
        return []
    return [s for s in found if isinstance(s, dict) and s.get("id") is not None]


async def async_sso_methods(
    session: aiohttp.ClientSession, institution_id: int
) -> List[SsoMethod]:
    """The SSO options the school's login page would show."""
    kinds = list(SSO_PROBES)
    answers = await _async_public_calls(session, [
        {"moduleName": None, "endpointName": SSO_PROBES[kind],
         "parameters": {"institutionId": institution_id}}
        for kind in kinds
    ])
    return [
        SsoMethod(kind, str(value), institution_id)
        for kind, value in zip(kinds, answers)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value)
    ]


def school_label(school: Mapping[str, Any]) -> str:
    place = " ".join(str(school.get(k) or "") for k in ("zipcode", "city")).strip()
    name = str(school.get("name") or school.get("id"))
    return f"{name} ({place})" if place else name


def links_markdown(methods: List[SsoMethod]) -> str:
    """The sign-in links for the dialog, or the generic start page."""
    if not methods:
        return f"- [{API_BASE_URL}]({API_BASE_URL})"
    return "\n".join(f"- [{_markdown_text(method.label)}]({method.url})" for method in methods)


def _markdown_text(text: str) -> str:
    """A label from the server as plain text in a Markdown link (no nested links)."""
    return re.sub(r"([\\`*_\[\]()<>#!|])", r"\\\1", text)


@dataclass
class SsoLogin:
    """Result of an SSO login; shaped like AccountLogin for the options step."""

    api: SchulmanagerAPI
    schools: List[Dict[str, Any]]
    students: List[Dict[str, Any]]
    teachers: List[Dict[str, Any]] = field(default_factory=list)
    pending: None = None
    new_device_ids: set = field(default_factory=set)

    @property
    def unique_id(self) -> str:
        user_id = self.api.user_data.get("id")
        if user_id is not None:
            return f"sso_{user_id}"
        students = sorted(str(s.get("id")) for s in self.students)
        return f"sso_{self.schools[0]['id']}_{'_'.join(students)}"

    async def async_delete_replaced_devices(self) -> None:
        """Interface of AccountLogin; an SSO login replaces no device itself."""


async def async_sso_login(
    session: aiohttp.ClientSession,
    device: Dict[str, Any],
    known_school: Optional[Mapping[str, Any]] = None,
) -> SsoLogin:
    """Log in with the device only and discover the school, its students and teachers.

    The client has no password, so it can never send a password login.
    """
    api = SchulmanagerAPI("", "", session, user_device=device)
    if not await api.login_with_device():
        raise SchulmanagerAuthError("Schulmanager did not accept the sign-in")
    known = dict(known_school or {})
    school: Dict[str, Any] = {"id": api.institution_id or known.get("id") or 0}
    if known and known.get("id") == school["id"]:
        school.update({k: v for k, v in known.items() if k != "device"})
    students = await async_load_school(api, school)
    teachers = school_teachers(school["id"], api)
    if not students and not teachers:
        raise SchulmanagerAPIError("No students found for this account", reason="no_students")
    school["device"] = api.user_device
    return SsoLogin(api, [school], students, teachers)


def _error_key(err: Exception) -> str:
    reason = failure_reason(err)
    if reason in ("invalid_auth", "no_students", "timeout", "invalid_response", "untrusted_network"):
        return reason
    return "unknown" if reason == "unexpected_error" else "cannot_connect"


STEP_SSO_SCHEMA = vol.Schema({vol.Optional(CONF_SCHOOL_QUERY): str})
# The pasted address signs in without a password: typed into a hidden field.
STEP_SSO_URL_SCHEMA = vol.Schema({
    vol.Required(CONF_SSO_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
})


if TYPE_CHECKING:
    _FlowBase = config_entries.ConfigFlow
else:
    _FlowBase = object


class SsoFlowMixin(_FlowBase):
    """Config flow steps for SSO; mixed into the integration's config flow.

    New entry: ``sso`` (optional school search) → ``sso_school`` → ``sso_url``.
    Reauth and reconfigure of an SSO entry go straight to ``sso_url``.
    """

    _sso_schools: List[Dict[str, Any]]
    _sso_methods: List[SsoMethod]
    _sso_entry: Optional[config_entries.ConfigEntry] = None

    if TYPE_CHECKING:
        async def async_step_options(self, user_input: Optional[Dict[str, Any]] = None) -> Any: ...

    async def async_step_sso(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        """Explain the browser sign-in; optionally find the school's sign-in links."""
        errors: Dict[str, str] = {}
        self._sso_methods = []
        if user_input is not None:
            query = (user_input.get(CONF_SCHOOL_QUERY) or "").strip()
            if not query:
                return await self.async_step_sso_url()
            try:
                self._sso_schools = (
                    await async_find_schools(async_get_clientsession(self.hass), query)
                )[:MAX_SCHOOLS_SHOWN]
            except Exception as err:
                _LOGGER.warning("School search failed (%s)", failure_reason(err))
                errors["base"] = "cannot_connect"
            else:
                if self._sso_schools:
                    return await self.async_step_sso_school()
                errors["base"] = "no_schools_found"
        return self.async_show_form(
            step_id="sso", data_schema=STEP_SSO_SCHEMA, errors=errors,
            description_placeholders={"start_url": API_BASE_URL},
        )

    async def async_step_sso_school(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Pick the school; its sign-in links are shown on the next step."""
        if user_input is not None:
            await self._async_load_sso_methods(int(user_input[CONF_SCHOOL_ID]))
            return await self.async_step_sso_url()
        options = {str(school["id"]): school_label(school) for school in self._sso_schools}
        return self.async_show_form(
            step_id="sso_school",
            data_schema=vol.Schema({vol.Required(CONF_SCHOOL_ID): vol.In(options)}),
        )

    async def _async_load_sso_methods(self, institution_id: Any) -> None:
        try:
            self._sso_methods = await async_sso_methods(
                async_get_clientsession(self.hass), int(institution_id)
            )
        except Exception as err:
            _LOGGER.warning("Could not read the school's sign-in options (%s)", failure_reason(err))
            self._sso_methods = []

    async def async_start_sso_reauth(self, entry: config_entries.ConfigEntry) -> FlowResult:
        """Reauth/reconfigure of an SSO entry: ask for a new address, never a password."""
        self._sso_entry = entry
        schools = entry.data.get("schools") or []
        if schools and schools[0].get("id"):
            await self._async_load_sso_methods(schools[0]["id"])
        else:
            self._sso_methods = []
        return await self.async_step_sso_url()

    async def async_step_sso_url(
        self, user_input: Optional[Dict[str, Any]] = None
    ) -> FlowResult:
        """Take the address the browser ended on and sign in with its device."""
        errors: Dict[str, str] = {}
        methods = getattr(self, "_sso_methods", [])
        if user_input is not None:
            try:
                device = parse_user_device(user_input.get(CONF_SSO_URL, ""))
            except InvalidSsoUrl:
                errors["base"] = "invalid_sso_url"
            else:
                result = await self._async_sso_finish(device, errors)
                if result is not None:
                    return result
        return self.async_show_form(
            step_id="sso_url",
            data_schema=STEP_SSO_URL_SCHEMA,
            errors=errors,
            description_placeholders={
                "links": links_markdown(methods),
                "start_url": API_BASE_URL,
            },
        )

    async def _async_sso_finish(
        self, device: Dict[str, Any], errors: Dict[str, str]
    ) -> Optional[FlowResult]:
        entry = self._sso_entry
        known = (entry.data.get("schools") or [None])[0] if entry else None
        try:
            login = await async_sso_login(async_get_clientsession(self.hass), device, known)
        except Exception as err:
            _LOGGER.warning("SSO sign-in failed (%s)", failure_reason(err))
            errors["base"] = _error_key(err)
            return None
        data = {
            CONF_EMAIL: "",
            CONF_PASSWORD: "",
            CONF_AUTH_METHOD: AUTH_METHOD_SSO,
            "schools": login.schools,
        }
        if entry is not None:
            if entry.unique_id and entry.unique_id != login.unique_id:
                return self.async_abort(reason="sso_account_mismatch")
            old_device = (known or {}).get("device")
            self.hass.config_entries.async_update_entry(entry, data={**entry.data, **data})
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            if old_device and old_device != login.api.user_device:
                try:
                    await login.api.delete_user_device(old_device)
                except Exception as err:
                    _LOGGER.debug("Could not remove the replaced device (%s)", failure_reason(err))
            reason = (
                "reauth_successful"
                if self.source == config_entries.SOURCE_REAUTH
                else "reconfigure_successful"
            )
            return self.async_abort(reason=reason)
        await self.async_set_unique_id(login.unique_id)
        self._abort_if_unique_id_configured()
        self._data = data
        self._login = login
        return await self.async_step_options()
