"""API client for Schulmanager Online."""
from __future__ import annotations

import base64
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

import aiohttp

from .const import (
    API_BASE_URL,
    CALLS_URL,
    DELETE_DEVICE_URL,
    DEVICE_LOGIN_URL,
    LOGIN_URL,
)
from .bundle import BundleVersionCache, detect_bundle_version, shared_bundle_cache
from .grades_utils import (
    build_grades_payload,
    final_grade_types,
    normalize_periods,
    periods_for_student,
    request_window,
    tendency_from_settings,
)
from .module_status import parse_active_modules
from .response_utils import extract_items

_LOGGER = logging.getLogger(__name__)

RETRYABLE_LOGIN_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
RELOGIN_MIN_TOKEN_AGE = timedelta(seconds=60)
FORBIDDEN_CONFIRMED_WINDOW = timedelta(hours=1)
# A refused availability read (get-active-modules / get-settings) is not asked again for this long.
AVAILABILITY_REFUSAL_WINDOW = timedelta(hours=24)
# Availability reads never log in: with less token lifetime than this they are skipped.
AVAILABILITY_MIN_TOKEN_LIFETIME = timedelta(minutes=5)
# After the school refused a login from this network, no login is sent for this long.
UNTRUSTED_NETWORK_BACKOFF = timedelta(minutes=60)
# A refused optional read (letters, unread counts) is not asked again for this long.
OPTIONAL_REFUSAL_WINDOW = timedelta(hours=6)
# Lists the grading-information answer always contains (the web client reads them unguarded).
GRADING_INFORMATION_LISTS = ("courses", "indiviualGrades", "gradingEvents", "finalGrades")
# UI state the web client reports with its model requests on a student's grade page.
GRADES_UI_STATE = "main.modules.grades.student"


def valid_api_status(value: Any) -> Optional[int]:
    """Return a real integer HTTP-style status (100-599), else None.

    Booleans, floats, strings and out-of-range numbers are server content that
    is never taken over.
    """
    return value if type(value) is int and 100 <= value <= 599 else None


def jwt_payload(token: str) -> Optional[Dict[str, Any]]:
    """Payload of an unverified JWT, or None when ``token`` is no plausible JWT.

    Only the structure is checked (three base64url parts, JSON object payload);
    the signature is the server's business.
    """
    parts = token.split(".")
    if len(parts) != 3 or not all(parts) or len(token) > 8192:
        return None
    try:
        raw = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")))
    except (ValueError, UnicodeError):
        return None
    return payload if isinstance(payload, dict) else None


def jwt_expiry(payload: Dict[str, Any]) -> Optional[datetime]:
    """``exp`` of a JWT payload as local time, or None when it has no usable ``exp``."""
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(exp)
    except (OverflowError, OSError, ValueError):
        return None


class SchulmanagerAPIError(Exception):
    """An API failure with a message constructed by the integration."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "cannot_connect",
        retryable: bool = False,
        api_status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.retryable = retryable
        # Numeric API status that caused the failure; None when absent or invalid.
        self.api_status = valid_api_status(api_status)


class SchulmanagerAuthError(SchulmanagerAPIError):
    """The login itself was rejected (HTTP 401/403 on /api/login).

    Only this confirmed credential rejection may start a Home Assistant reauth
    flow. A 401/403 from a single API module is a permission problem, not this.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, reason="invalid_auth", retryable=False)


class SchulmanagerTwoFactorError(SchulmanagerAuthError):
    """The password was accepted, but the account asks for a two-factor code.

    ``method`` is "email" or "totp". Every password login of an account with
    e-mail codes sends a new e-mail, so no further login is attempted on its own.
    """

    def __init__(self, method: str) -> None:
        super().__init__("Login needs a two-factor code")
        self.reason = "two_factor_required"
        self.method = method


def untrusted_network_error() -> SchulmanagerAPIError:
    """The school blocks logins from this network (HTTP 403 with ``untrustedNetwork``).

    Not a credential problem: no reauth flow, retried slowly like a connection error.
    """
    return SchulmanagerAPIError(
        "Login blocked: the school does not accept logins from this network",
        reason="untrusted_network", retryable=True, api_status=403,
    )


async def _is_untrusted_network(response: Any) -> bool:
    """True for a 403 login answer whose JSON says ``untrustedNetwork: true``."""
    if response.status != 403:
        return False
    try:
        data = await response.json()
    except (ValueError, aiohttp.ContentTypeError):
        return False
    return isinstance(data, dict) and data.get("untrustedNetwork") is True


def _device_rejected(data: Any) -> bool:
    """An explicit answer that the remembered device is invalid, revoked or unknown."""
    if not isinstance(data, dict):
        return False
    for key in ("code", "error", "message", "reason"):
        value = data.get(key)
        if not isinstance(value, str):
            continue
        text = re.sub(r"[^a-z]", "", value.lower())
        if "device" in text and any(
            word in text for word in ("invalid", "revoked", "unknown", "notfound", "expired")
        ):
            return True
    return False


def is_temporary_connection_error(error: Exception) -> bool:
    """Recognize retryable failures without inspecting exception text or causes."""
    if isinstance(error, SchulmanagerAPIError):
        return error.retryable
    if isinstance(error, (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch)):
        return False
    return isinstance(error, (TimeoutError, ConnectionError, aiohttp.ClientConnectionError))


def failure_api_status(error: Optional[Exception]) -> Optional[int]:
    """Numeric API status of a failure, or None when there is no valid one."""
    if isinstance(error, SchulmanagerAPIError):
        return valid_api_status(error.api_status)
    return None


def failure_reason(error: Exception) -> str:
    """Describe a failure using fixed categories, without inspecting its text."""
    if isinstance(error, SchulmanagerAPIError):
        return error.reason
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, aiohttp.ContentTypeError):
        return "invalid_response"
    if isinstance(error, (aiohttp.ClientError, OSError)):
        return "cannot_connect"
    if isinstance(error, ValueError):
        return "invalid_response"
    return "unexpected_error"


class SchulmanagerAPI:
    """API client for Schulmanager Online."""

    def __init__(
        self,
        email: str,
        password: str,
        session: aiohttp.ClientSession,
        *,
        user_device: Optional[Dict[str, Any]] = None,
        on_device_update: Optional[Callable[[Optional[Dict[str, Any]]], None]] = None,
    ):
        """Initialize the API client.

        ``user_device`` is the device remembered after a two-factor login. The
        server may renew or revoke it; ``on_device_update`` gets every change.
        """
        self.email = email
        self.password = password
        self.session = session
        self.token: Optional[str] = None
        self.token_expires: Optional[datetime] = None
        self.user_data: Dict[str, Any] = {}
        # bundleVersion: shared by all clients of this HTTP session (one per HA instance).
        self._bundle: BundleVersionCache = shared_bundle_cache(session)
        # Successful logins (password or remembered device) and token renewals of this client.
        self.login_count = 0
        self.token_renewals = 0
        # Multi-school support
        self.institution_id: Optional[int] = None
        self.user_id: Optional[int] = None
        self.multiple_accounts: Optional[List[Dict[str, Any]]] = None
        # Two-factor support
        self.user_device = user_device
        self._on_device_update = on_device_update
        self.two_factor_required = False
        # Set once the login was rejected: no further login is attempted with the
        # same credentials. A new instance (after reauth/reload) starts clean.
        self._auth_rejected = False
        # A re-login answers a rejected call only when it can change the outcome.
        # Nested 403 (permission) is futile right after a login or for a request
        # whose 403 already survived a fresh login. Nested 401 is never futile.
        self._token_issued: Optional[datetime] = None
        self._forbidden_confirmed: Dict[Any, datetime] = {}
        # login_count of the login an HTTP-level 401/403 survived (see _http_relogin_is_futile).
        self._http_refused_login: Optional[int] = None
        # Availability parts ("active_modules", "settings") refused with 401/403, and when.
        self._availability_refused: Dict[str, datetime] = {}
        # Set while the school blocks logins from this network; cleared by a login.
        self.untrusted_network = False
        # Until then no login is sent: the cached refusal is raised instead.
        self.untrusted_until: Optional[datetime] = None
        # Optional reads (letters, unread counts) refused with 403, and when.
        self._optional_refused: Dict[str, datetime] = {}

    @staticmethod
    def _http_reason(status: int) -> str:
        """HTTP 4xx (except timeout/rate limit) is a request problem, not an outage."""
        if 400 <= status < 500 and status not in (408, 429):
            return "request_error"
        return "cannot_connect"

    @staticmethod
    def _request_key(request: Any) -> Any:
        if isinstance(request, dict):
            return (request.get("moduleName"), request.get("endpointName"))
        return None

    @staticmethod
    def _nested_rejections(data: Any, requests: List[Dict[str, Any]]) -> list:
        """(request key, status) for nested 401/403 results, aligned by position."""
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            return []
        return [
            (SchulmanagerAPI._request_key(requests[i]) if i < len(requests) else None, item.get("status"))
            for i, item in enumerate(results)
            if isinstance(item, dict) and item.get("status") in (401, 403)
        ]

    def _http_relogin_is_futile(self) -> bool:
        """An HTTP 401/403 that survived a fresh login gets no other one for a while.

        At most one re-login per token: once the refusal came back right after a
        re-login, logging in again is futile until that token is
        RELOGIN_MIN_TOKEN_AGE old.
        """
        return (
            self._http_refused_login is not None
            and self._http_refused_login == self.login_count
            and self._token_issued is not None
            and datetime.now() - self._token_issued < RELOGIN_MIN_TOKEN_AGE
        )

    def _relogin_is_futile(self, rejections: list) -> bool:
        if not rejections or any(code != 403 for _, code in rejections):
            return False
        now = datetime.now()
        if self._token_issued and now - self._token_issued < RELOGIN_MIN_TOKEN_AGE:
            return True
        return all(
            key is not None
            and key in self._forbidden_confirmed
            and now - self._forbidden_confirmed[key] < FORBIDDEN_CONFIRMED_WINDOW
            for key, _ in rejections
        )

    @property
    def auth_rejected(self) -> bool:
        """True after the server confirmed that these credentials are rejected."""
        return self._auth_rejected

    async def authenticate(
        self,
        *,
        institution_id: Optional[int] = None,
        user_id: Optional[int] = None,
        two_factor_code: Optional[str] = None,
    ) -> None:
        """Authenticate via HTTPS login, selecting a school when required.

        The ids in ``multipleAccounts`` are user ids, so a school of such an
        account is selected with ``user_id``.

        The current web client sends the password directly to /api/login.
        The former /api/get-salt endpoint has been removed (HTTP 404).
        After a confirmed rejection no further login request is sent.
        """
        if self._auth_rejected:
            raise SchulmanagerAuthError("Login skipped, credentials were rejected")
        if self.untrusted_blocked:
            # The school refused this network a moment ago; asking again cannot help.
            self.untrusted_network = True
            raise untrusted_network_error()
        try:
            if two_factor_code is None and self.user_device and await self._login_with_device(
                institution_id=institution_id, user_id=user_id
            ):
                return
            if not self.password:
                # Single sign-on entry: only its device can log in. A revoked device
                # needs a new sign-in (reauth); a password login is never sent.
                raise SchulmanagerAuthError("No password: sign in with the school account again")
            await self._login(
                institution_id=institution_id,
                user_id=user_id,
                two_factor_code=two_factor_code,
            )
        except SchulmanagerTwoFactorError:
            self._auth_rejected = True
            self.two_factor_required = True
            self.token = None
            self.token_expires = None
            _LOGGER.warning("Schulmanager asks for a two-factor code")
            raise
        except SchulmanagerAuthError:
            self._auth_rejected = True
            self.token = None
            self.token_expires = None
            _LOGGER.error("Schulmanager login was rejected (invalid_auth)")
            raise
        except SchulmanagerAPIError as err:
            if err.reason == "untrusted_network":
                self.untrusted_network = True
                self.untrusted_until = datetime.now() + UNTRUSTED_NETWORK_BACKOFF
                self.token = None
                self.token_expires = None
            _LOGGER.error("%s", err)
            raise
        except Exception as err:
            reason = failure_reason(err)
            message = f"Schulmanager login failed ({reason})"
            _LOGGER.error("%s", message)
            raise SchulmanagerAPIError(
                message, reason=reason, retryable=is_temporary_connection_error(err)
            ) from None

    @property
    def untrusted_blocked(self) -> bool:
        """True while a recent untrusted-network refusal suppresses new logins."""
        return self.untrusted_until is not None and datetime.now() < self.untrusted_until

    async def _reauthenticate(self) -> None:
        """Log in again as the same school account."""
        await self.authenticate(
            institution_id=None if self.user_id is not None else self.institution_id,
            user_id=self.user_id,
        )

    async def login_with_device(self) -> bool:
        """Log in with the remembered device only; never falls back to the password."""
        return bool(self.user_device) and await self._login_with_device(
            institution_id=None, user_id=None
        )

    async def _login_with_device(
        self, *, institution_id: Optional[int], user_id: Optional[int]
    ) -> bool:
        """Log in with the remembered device; False if it was revoked."""
        payload = {"device": self.user_device, "reason": "detected-logged-out"}
        async with self.session.post(DEVICE_LOGIN_URL, json=payload) as response:
            if await _is_untrusted_network(response):
                # The device is fine; the network is blocked. Keep the device.
                raise untrusted_network_error()
            if 400 <= response.status < 500 and response.status not in RETRYABLE_LOGIN_STATUSES:
                # Only 401 or an explicit answer says the device is gone. Any other 4xx
                # is treated as temporary: the device may be the only credential (SSO).
                try:
                    body = await response.json()
                except (ValueError, aiohttp.ContentTypeError):
                    body = None
                if response.status == 401 or _device_rejected(body):
                    _LOGGER.warning("Schulmanager no longer accepts the remembered device")
                    self._set_user_device(None)
                    return False
                raise SchulmanagerAPIError(
                    f"Device login failed (HTTP {response.status})",
                    reason="device_refused", retryable=True,
                )
            if response.status != 200:
                raise SchulmanagerAPIError(
                    f"Device login failed (HTTP {response.status})",
                    retryable=response.status in RETRYABLE_LOGIN_STATUSES,
                )
            data = await response.json()
        if not isinstance(data, dict) or not data.get("jwt"):
            raise SchulmanagerAPIError(
                "Device login response contained no token", reason="invalid_response"
            )
        self._apply_login(data, institution_id=institution_id, user_id=user_id)
        return True

    def _set_user_device(self, device: Optional[Dict[str, Any]]) -> None:
        if device != self.user_device:
            self.user_device = device
            if self._on_device_update is not None:
                self._on_device_update(device)

    async def delete_user_device(self, device: Dict[str, Any]) -> None:
        """Remove a remembered device from the Schulmanager account."""
        headers = {"Authorization": f"Bearer {self.token}"}
        async with self.session.post(
            DELETE_DEVICE_URL, json={"device": device}, headers=headers
        ) as response:
            if response.status != 200:
                raise SchulmanagerAPIError(
                    f"Removing the device failed (HTTP {response.status})"
                )

    async def _login(
        self,
        *,
        institution_id: Optional[int] = None,
        user_id: Optional[int] = None,
        two_factor_code: Optional[str] = None,
    ) -> None:
        """Use the current web app login payload without obsolete salt/hash fields."""
        payload = {
            "emailOrUsername": self.email,
            "password": self.password,
            "mobileApp": False,
            "institutionId": institution_id,
        }
        if user_id is not None:
            payload["userId"] = user_id
        if two_factor_code is not None:
            # Only a mobile app login returns a device to remember. Without a code
            # it would add another device to the account on every login.
            payload["twoFactorCode"] = two_factor_code
            payload["mobileApp"] = True

        async with self.session.post(LOGIN_URL, json=payload) as response:
            if await _is_untrusted_network(response):
                raise untrusted_network_error()
            if response.status in (401, 403):
                raise SchulmanagerAuthError(f"Login failed (HTTP {response.status})")
            if response.status != 200:
                reason = "cannot_connect"
                raise SchulmanagerAPIError(
                    f"Login failed (HTTP {response.status})",
                    reason=reason,
                    retryable=response.status in RETRYABLE_LOGIN_STATUSES,
                )
            
            data = await response.json()
            if not isinstance(data, dict):
                raise SchulmanagerAPIError("Login response is not an object", reason="invalid_response")
            # Handle multi-school accounts first
            if isinstance(data, dict) and "multipleAccounts" in data:
                accounts = data.get("multipleAccounts") or []
                if isinstance(accounts, list) and accounts:
                    self.multiple_accounts = accounts  # [{ id, label }, ...]
                    self.token = None
                    self.user_data = {}
                    _LOGGER.info("Multi-school account detected with %d schools", len(accounts))
                    return
            
            if data.get("requireTwoFactorEmailCode"):
                raise SchulmanagerTwoFactorError("email")
            if data.get("requireTOTP"):
                raise SchulmanagerTwoFactorError("totp")

            if not (data.get("jwt") or data.get("token")):
                raise SchulmanagerAPIError("Login response contained no token or schools", reason="invalid_response")
            
            self._apply_login(data, institution_id=institution_id, user_id=user_id)

    def _apply_login(
        self, data: Dict[str, Any], *, institution_id: Optional[int], user_id: Optional[int]
    ) -> None:
        """Store token, school and user data of a successful login."""
        self.token = data.get("jwt") or data.get("token")
        user = data.get("user")
        self.user_data = user if isinstance(user, dict) else {}
        self._token_issued = datetime.now()
        # The JWT's own expiry when it has one (as for a renewed token), else one hour.
        payload = jwt_payload(self.token) if isinstance(self.token, str) else None
        expires = jwt_expiry(payload) if payload is not None else None
        self.token_expires = (
            expires if expires is not None and expires > self._token_issued
            else self._token_issued + timedelta(hours=1)
        )
        self.login_count += 1
        self.user_id = user_id
        self.two_factor_required = False
        self.untrusted_network = False
        self.untrusted_until = None

        if institution_id is not None:
            self.institution_id = institution_id
        else:
            try:
                self.institution_id = int(self.user_data["institutionId"])
            except (KeyError, TypeError, ValueError):
                self.institution_id = None

        if isinstance(data.get("userDevice"), dict):
            self._set_user_device(data["userDevice"])
        _LOGGER.debug("Login successful")

    def get_multiple_accounts(self) -> Optional[List[Dict[str, Any]]]:
        """Return multipleAccounts list if the account has multiple schools."""
        return self.multiple_accounts

    async def _ensure_authenticated(self) -> None:
        """Ensure we have a valid token."""
        if not self.token or not self.token_expires:
            await self._reauthenticate()
            return
        
        # Check if token is about to expire (refresh 5 minutes early)
        if datetime.now() >= (self.token_expires - timedelta(minutes=5)):
            _LOGGER.debug("Token expiring soon, refreshing...")
            await self._reauthenticate()

    async def _detect_bundle_version(self) -> str:
        """Discover from the public app; raise on failure, never return a fallback."""
        return await detect_bundle_version(self.session, API_BASE_URL + "/")

    @property
    def bundle_version(self) -> Optional[str]:
        return self._bundle.version

    @bundle_version.setter
    def bundle_version(self, value: Optional[str]) -> None:
        self._bundle.version = value

    @property
    def bundle_version_source(self) -> str:
        return self._bundle.source

    @property
    def last_successful_bundle_version(self) -> Optional[str]:
        return self._bundle.last_successful

    @last_successful_bundle_version.setter
    def last_successful_bundle_version(self, value: Optional[str]) -> None:
        self._bundle.last_successful = value

    async def _ensure_bundle_version(self) -> str:
        """The shared bundleVersion: discovered once, again only after a rejection.

        Discovery failure falls back to the last API-confirmed version, then the
        previous detected value, then the historical emergency value; the source
        field distinguishes them. See ``BundleVersionCache``.
        """
        return await self._bundle.get(self._detect_bundle_version)

    def adopt_renewed_token(self, response: Any, sent_token: Optional[str] = None) -> None:
        """Take over a token the server renewed in ``x-new-bearer-token``.

        ``sent_token`` is the token the request was sent with. When the client holds
        another token by now (a login while the request was under way), the late
        renewal belongs to the old session and is ignored.

        Only a plausible JWT whose payload is a JSON object is accepted; its ``exp``
        sets the expiry, otherwise one hour from now (as after a login). The token
        itself is never logged. Not verified against the live server: without the
        header nothing changes.
        """
        headers = getattr(response, "headers", None)
        try:
            token = headers.get("x-new-bearer-token") if headers is not None else None
        except Exception:  # noqa: BLE001 - an odd header container is no renewal
            return
        if not isinstance(token, str) or token == self.token or not self.token:
            return
        if sent_token is not None and sent_token != self.token:
            return
        payload = jwt_payload(token)
        if payload is None:
            _LOGGER.debug("Ignoring a renewed token that is not a JWT")
            return
        expires = jwt_expiry(payload)
        now = datetime.now()
        if expires is not None and expires <= now:
            return
        self.token = token
        self.token_expires = expires or now + timedelta(hours=1)
        self.token_renewals += 1
        _LOGGER.debug("Server renewed the session token")

    @staticmethod
    def _response_statuses(data: Any) -> list:
        """Read only envelope status fields, never recurse through private API data."""
        if not isinstance(data, dict):
            return []
        return [item.get("status") for key in ("results", "responses")
                if isinstance(data.get(key), list)
                for item in data[key] if isinstance(item, dict)]

    @staticmethod
    def _version_conflict(data: Any) -> bool:
        """Accept an explicit bundle-version rejection, not an arbitrary 4xx."""
        if not isinstance(data, dict):
            return False
        envelopes = [data] + [item for key in ("results", "responses")
                              if isinstance(data.get(key), list)
                              for item in data[key] if isinstance(item, dict)]
        for envelope in envelopes:
            for key in ("code", "error", "message"):
                value = envelope.get(key)
                if not isinstance(value, str):
                    continue
                text = re.sub(r"[^a-z]", "", value.lower())
                if "bundleversion" in text and any(
                    word in text for word in ("invalid", "mismatch", "outdated", "expired", "unsupported")
                ):
                    return True
        return False

    async def _make_api_call(
        self,
        requests: List[Dict[str, Any]],
        *,
        relogin: bool = True,
        ensure_session: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Call once, then retry at most once for auth or explicit version rejection.

        HTTP and nested 401/403 share one retry budget. Logs contain status/counts
        only: no authorization headers, student objects or server response bodies.

        With ``relogin=False`` (optional reads such as module availability) a 401/403
        never leads to a login: an HTTP-level refusal raises ``access_denied`` and
        nested refusals are returned for the caller to classify per result. A login
        can need a two-factor code, so it must never be spent on an optional read.

        ``ensure_session`` (default: same as ``relogin``) renews an expired or missing
        session before the call, the same login every refresh needs anyway.
        """
        if relogin if ensure_session is None else ensure_session:
            await self._ensure_authenticated()
        relogged = False
        for attempt in range(2):
            version = await self._ensure_bundle_version()
            payload = {"bundleVersion": version, "requests": requests}
            sent_token = self.token
            headers = {"Authorization": f"Bearer {sent_token}"}
            async with self.session.post(CALLS_URL, json=payload, headers=headers) as response:
                status = response.status
                if status < 400:
                    self.adopt_renewed_token(response, sent_token)
                try:
                    data = await response.json()
                except (ValueError, aiohttp.ContentTypeError):
                    if status not in (401, 403):
                        raise SchulmanagerAPIError(
                            f"API response is not JSON (HTTP {status})",
                            reason=self._http_reason(status),
                            api_status=status if status != 200 else None,
                        ) from None
                    data = {}
            statuses = self._response_statuses(data)
            auth_rejected = status in (401, 403) or any(code in (401, 403) for code in statuses)
            version_rejected = self._version_conflict(data)
            # Arbitrary values in nested status fields may be server content.
            safe_statuses = [code for code in statuses if type(code) is int and 100 <= code <= 599]
            _LOGGER.debug("API response HTTP %s, nested HTTP statuses %s", status, safe_statuses)
            # A rejected HTTP request always gets one fresh login. A rejection that
            # only appears inside a 200 answer is a module permission; re-logging in
            # for it is skipped right after a login and while one is confirmed.
            rejections = self._nested_rejections(data, requests)
            needs_login = relogin and auth_rejected and not (
                (status == 200 and self._relogin_is_futile(rejections))
                or (status in (401, 403) and self._http_relogin_is_futile())
            )
            # A retry for a rejected version only helps with a different version; discovery
            # runs again only when due (see BundleVersionCache).
            new_version = False
            if version_rejected:
                self._bundle.invalidate(version)
                new_version = await self._ensure_bundle_version() != version
            if (needs_login or new_version) and attempt == 0:
                _LOGGER.warning(
                    "API rejected %s; refreshing and retrying once",
                    "authentication" if needs_login else "bundleVersion",
                )
                if needs_login:
                    self.token = None
                    self.token_expires = None
                    await self._reauthenticate()
                    relogged = True
                continue
            if not relogin and status == 200 and auth_rejected and not version_rejected:
                # Nested refusals of an optional read: each result is classified by the caller.
                if not isinstance(data, dict):
                    raise SchulmanagerAPIError("API response is not an object")
                return data
            if status != 200 or auth_rejected or version_rejected:
                # Login worked a moment ago, so a remaining 401/403 is a module or
                # school permission problem, never a reason to ask for new credentials.
                if status in (401, 403) and relogged:
                    # The HTTP refusal survived the fresh login: no more logins for it a while.
                    self._http_refused_login = self.login_count
                if auth_rejected and status == 200 and attempt == 1:
                    # Nested 403 survived a fresh login: skip further re-logins for a while.
                    for key, code in rejections:
                        if key is not None and code == 403:
                            self._forbidden_confirmed[key] = datetime.now()
                # Use both envelopes for diagnostics, as with auth detection above.
                nested_codes = {code for code in safe_statuses if code in (401, 403)}
                if not relogin and status == 401:
                    # The session is gone, not the module: an optional read is tried
                    # again at its next interval and keeps its data meanwhile.
                    reason = "no_session"
                elif auth_rejected:
                    reason = "access_denied"
                else:
                    reason = self._http_reason(status)
                raise SchulmanagerAPIError(
                    f"API request rejected (HTTP {status}, nested HTTP statuses {safe_statuses})",
                    reason=reason,
                    api_status=(
                        status if status != 200
                        else nested_codes.pop() if len(nested_codes) == 1 else None
                    ),
                )
            if not isinstance(data, dict):
                raise SchulmanagerAPIError("API response is not an object")
            if statuses and all(code == 200 for code in statuses):
                self._bundle.confirm(version)
            return data
        raise SchulmanagerAPIError("API retry budget exhausted")

    @staticmethod
    def _result_item(response: Any, index: int, label: str) -> Dict[str, Any]:
        """Return one result envelope whose own status is 200, else a typed, content-free error.

        The status of this module's own result decides, whatever the outer HTTP
        answer was; an invalid or missing one is not taken over.
        """
        results = response.get("results") if isinstance(response, dict) else None
        if not isinstance(results, list) or len(results) <= index:
            raise SchulmanagerAPIError(f"{label}: result missing", reason="missing_result")
        item = results[index]
        if not isinstance(item, dict):
            raise SchulmanagerAPIError(f"{label}: invalid result", reason="invalid_response")
        status = item.get("status")
        valid = valid_api_status(status)
        safe = valid if valid is not None else "invalid"
        if status in (401, 403):
            raise SchulmanagerAPIError(
                f"{label}: access denied (HTTP {safe})", reason="access_denied", api_status=valid
            )
        if status != 200:
            raise SchulmanagerAPIError(
                f"{label}: module status {safe}", reason="module_error", api_status=valid
            )
        return item

    @classmethod
    def _unwrap_result(cls, response: Any, index: int, label: str, *keys: str) -> Dict[str, Any]:
        """Return one validated result envelope or raise a typed, content-free error.

        Separates a failed module (non-200 status), a missing result and an
        invalid payload from a valid empty answer (status 200 with an empty
        list), which callers must treat as the new, authoritative content.
        """
        item = cls._result_item(response, index, label)
        # Known shapes: data as list, data as {key: list}, or the list under a top-level key.
        if not any(extract_items(item, key) is not None for key in (keys or (None,))):
            raise SchulmanagerAPIError(f"{label}: invalid payload", reason="invalid_response")
        return item

    @classmethod
    def _result_data(cls, response: Any, index: int, label: str, kind: type) -> Any:
        """The ``data`` of a successful result, which must be of the given type."""
        data = cls._result_item(response, index, label).get("data")
        # Model requests ("poqa") may wrap their answer in a second status/data envelope.
        if isinstance(data, dict) and "data" in data and type(data.get("status")) is int:
            if data["status"] != 200:
                raise SchulmanagerAPIError(
                    f"{label}: module status {valid_api_status(data['status']) or 'invalid'}",
                    reason="module_error", api_status=data["status"],
                )
            data = data["data"]
        if not isinstance(data, kind):
            raise SchulmanagerAPIError(f"{label}: invalid payload", reason="invalid_response")
        return data

    async def get_students(self) -> List[Dict[str, Any]]:
        """Get list of students (children) from user data."""
        await self._ensure_authenticated()
        
        try:
            # Extract students from user data (from login response)
            students = []
            
            # Check for associated parents (parent account)
            associated_parents = self.user_data.get("associatedParents", [])
            for parent in associated_parents:
                student = parent.get("student")
                if student:
                    students.append(student)
            
            # Check for associated student (student account)
            associated_student = self.user_data.get("associatedStudent")
            if associated_student:
                students.append(associated_student)
            
            # If no students found in user data, the account might not have student access
            if not students:
                raise SchulmanagerAPIError("No students found for this account", reason="no_students")
            
            _LOGGER.debug("Found %d students", len(students))
            return students
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get students ({reason})", reason=reason
            ) from None

    async def get_institution(self) -> Dict[str, Any]:
        """Get institution/school details including name, address, etc.
        
        Returns a dict with institution information:
        {
            "id": 10001,
            "name": "Muster-Gesamtschule Musterstadt",
            "street": "Musterstraße 1",
            "zipcode": "12345",
            "city": "Musterstadt",
            "website": "www.example.com",
            "email": "sekretariat@example.com",
            "phone": "...",
            "fax": "...",
            "region": "DE-NW",
            "schoolTypes": ["Gesamtschule"],
            "timeZone": "Europe/Berlin"
        }
        """
        await self._ensure_authenticated()
        
        try:
            _LOGGER.debug("Fetching institution details...")
            
            # Use the main/get-institution endpoint (most reliable)
            result = await self._make_api_call([{
                "moduleName": "main",
                "endpointName": "get-institution",
                "parameters": {}
            }])
            
            results = result.get("results", [])
            if not results:
                raise SchulmanagerAPIError("No results returned from get-institution endpoint")
            
            first_result = results[0]
            if not isinstance(first_result, dict):
                raise SchulmanagerAPIError("Institution API response has an invalid result format")
            
            # Check for successful status
            status = first_result.get("status", 0)
            if status != 200:
                raise SchulmanagerAPIError("Institution API returned an unsuccessful status")
            
            institution_data = first_result.get("data", {})
            if not institution_data:
                raise SchulmanagerAPIError("No institution data in response")
            
            _LOGGER.debug("Retrieved institution details")
            
            return institution_data
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get institution details ({reason})", reason=reason
            ) from None

    async def get_schedule(
        self, 
        student_id: int, 
        start_date: date,
        end_date: date
    ) -> Dict[str, Any]:
        """Get schedule for a student."""
        
        # Get full student object (required for schedule API)
        students = await self.get_students()
        student = None
        for s in students:
            if s.get("id") == student_id:
                student = s
                break
        
        if not student:
            raise SchulmanagerAPIError("Requested student was not found", reason="request_error")
        
        requests = [
            {
                "moduleName": "schedules",
                "endpointName": "get-actual-lessons",
                "parameters": {
                    "student": student,  # Use full student object instead of just ID
                    "start": start_date.isoformat(),
                    "end": end_date.isoformat(),
                    "startDate": start_date.isoformat(),
                    "endDate": end_date.isoformat()
                }
            }
        ]
        
        try:
            
            response = await self._make_api_call(requests)
            schedule_data = self._unwrap_result(response, 0, "schedule", "lessons")

            lessons = extract_items(schedule_data, "lessons") or []
            
            _LOGGER.info("Found %d lessons", len(lessons))
            
            # Return data in the format expected by the coordinator
            return {"lessons": lessons}
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get schedule ({reason})", reason=reason
            ) from None

    async def get_homework(self, student_id: int) -> Dict[str, Any]:
        """Get homework for a student using the classbook module."""
        requests = [
            {
                "moduleName": "classbook",
                "endpointName": "get-homework",
                "parameters": {"student": {"id": student_id}}
            }
        ]
        
        try:
            response = await self._make_api_call(requests)
            homework_data = self._unwrap_result(response, 0, "homework", "homeworks")
            homeworks = homework_data.get("homeworks", homework_data.get("data", []))
            
            _LOGGER.debug("Found %d homework assignments", len(homeworks))
            
            return homework_data
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get homework ({reason})", reason=reason
            ) from None

    async def get_homework_legacy(self, student_id: int) -> Dict[str, Any]:
        """Get homework using legacy method (fallback)."""
        requests = [
            {
                "method": "homeworks/get-homeworks",
                "data": {"studentId": student_id}
            }
        ]
        
        try:
            response = await self._make_api_call(requests)
            responses = response.get("results", [])
            
            if not responses:
                raise SchulmanagerAPIError("No homework response")
            
            return responses[0]
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get homework (legacy) ({reason})", reason=reason
            ) from None

    async def get_grades(self, student_id: int, today: Optional[date] = None) -> Dict[str, Any]:
        """Get a student's grades the way the web client's grade view does.

        The web client has no ``get-grades`` call. It asks for the school's
        current term and its grading periods, picks the period for the student
        by grade level and branch, and then requests
        ``grades/get-grading-information-for-student`` for that term and period.
        Subject names and the student's grade level and branch come from model
        requests of the same web client. Every step must answer with status 200;
        any failure keeps the caller's last valid grades.
        """
        today = today or datetime.now().date()
        try:
            response = await self._make_api_call([
                {"moduleName": "main", "endpointName": "get-current-term"},
            ])
            term = self._result_data(response, 0, "grades: term", dict)
            term_id = term.get("id")
            if type(term_id) is not int:
                raise SchulmanagerAPIError("grades: term without id", reason="invalid_response")

            response = await self._make_api_call([
                {"moduleName": "grades", "endpointName": "get-grading-periods-for-term",
                 "parameters": {"termId": term_id}},
                self._model_request(
                    "main/student", "findByPk",
                    [student_id, {"attributes": ["gradeLevel", "branchId"]}],
                ),
                self._model_request(
                    "main/subject", "findAll",
                    [{"attributes": ["id", "name", "abbreviation", "orderIndex", "officialKey"]}],
                ),
                {"moduleName": "main", "endpointName": "get-grading-system-settings-of-term",
                 "parameters": {"termId": term_id}},
            ])
            periods = normalize_periods(self._result_data(response, 0, "grades: periods", list))
            student = self._result_data(response, 1, "grades: student", dict)
            subjects = self._result_data(response, 2, "grades: subjects", list)
            settings = self._result_data(response, 3, "grades: scale settings", list)

            student_periods = periods_for_student(
                periods, student.get("gradeLevel"), student.get("branchId")
            )
            period_type, start, end, span = request_window(student_periods, today)

            response = await self._make_api_call([{
                "moduleName": "grades",
                "endpointName": "get-grading-information-for-student",
                "parameters": {
                    "studentId": student_id,
                    "termId": term_id,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "gradingPeriodType": period_type,
                },
            }])
            info = self._result_data(response, 0, "grades", dict)
            if not all(isinstance(info.get(key), list) for key in GRADING_INFORMATION_LISTS):
                raise SchulmanagerAPIError("grades: invalid payload", reason="invalid_response")

            grades_data = build_grades_payload(
                info,
                student_id=student_id,
                subjects=subjects,
                period_type=period_type,
                span=span,
                final_types=final_grade_types(student_periods, period_type),
                tendency=tendency_from_settings(settings),
            )
            _LOGGER.debug("Found %d grades", len(grades_data["grades"]))
            return grades_data

        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get grades ({reason})", reason=reason
            ) from None

    async def get_module_availability(self) -> Dict[str, Any]:
        """The school's active modules and release settings, as the web client loads them.

        One batched call with two independent results, so a refused settings result
        never hides the module list:

        * ``main/get-active-modules`` -> ``active_modules`` (frozenset of names, or None)
        * ``main/get-settings`` -> ``settings`` (``{module: {setting: value}}``, or None).
          The module name it is sent under is not significant for the answer
          (observed identical for ``grades`` and ``classbook``). Only when ``main``
          fails for another reason than a refusal is ``classbook`` asked once.

        These reads are optional and never log in: a refusal (401/403) leaves the part
        unknown and is remembered for ``AVAILABILITY_REFUSAL_WINDOW``, during which the
        part is not asked again; without a valid session nothing is sent. Each part is
        None when it could not be read, and ``errors`` names the failure category per
        part. Never raises: unknown availability must not stop the refresh.
        """
        result: Dict[str, Any] = {"active_modules": None, "settings": None, "errors": {}}
        now = datetime.now()
        parts = {
            "active_modules": {"moduleName": "main", "endpointName": "get-active-modules"},
            "settings": {"moduleName": "main", "endpointName": "get-settings"},
        }
        for part in list(parts):
            refused = self._availability_refused.get(part)
            if refused is not None and now - refused < AVAILABILITY_REFUSAL_WINDOW:
                result["errors"][part] = "access_denied"
                del parts[part]
        if not parts:
            return result
        if not self.token or not self.token_expires or (
            self.token_expires - now < AVAILABILITY_MIN_TOKEN_LIFETIME
        ):
            for part in parts:
                result["errors"][part] = "no_session"
            return result

        names = list(parts)
        try:
            response = await self._make_api_call(list(parts.values()), relogin=False)
        except Exception as err:  # noqa: BLE001 - classified, never raised
            reason = failure_reason(err)
            for part in names:
                result["errors"][part] = reason
                if reason == "access_denied":
                    self._availability_refused[part] = now
            return result

        for index, part in enumerate(names):
            try:
                if part == "active_modules":
                    modules = parse_active_modules(self._result_data(response, index, "modules", list))
                    if modules is None:
                        raise SchulmanagerAPIError("modules: invalid payload", reason="invalid_response")
                    result["active_modules"] = modules
                else:
                    result["settings"] = self._result_data(response, index, "settings", dict)
                self._availability_refused.pop(part, None)
            except Exception as err:  # noqa: BLE001 - classified, never raised
                result["errors"][part] = failure_reason(err)
                if failure_reason(err) == "access_denied":
                    self._availability_refused[part] = now

        if result["errors"].get("settings") not in (None, "access_denied"):
            # main did not answer for another reason: the classbook variant once, no login.
            try:
                response = await self._make_api_call(
                    [{"moduleName": "classbook", "endpointName": "get-settings"}], relogin=False
                )
                result["settings"] = self._result_data(response, 0, "settings", dict)
                result["errors"].pop("settings", None)
            except Exception as err:  # noqa: BLE001 - classified, never raised
                result["errors"]["settings"] = failure_reason(err)
                if failure_reason(err) == "access_denied":
                    self._availability_refused["settings"] = now
        return result

    @staticmethod
    def _model_request(model: str, action: str, parameters: List[Any]) -> Dict[str, Any]:
        """A model query ("poqa") exactly as the web client sends it from the grade view."""
        return {
            "moduleName": "grades",
            "endpointName": "poqa",
            "parameters": {
                "action": {"model": model, "action": action, "parameters": parameters},
                "uiState": GRADES_UI_STATE,
            },
        }

    async def get_exams(self, student_id: int, start_date: date, end_date: date) -> Dict[str, Any]:
        """Get exams/tests for a student in a date range."""
        requests = [
            {
                "moduleName": "exams",
                "endpointName": "get-exams",
                "parameters": {
                    "student": {"id": student_id},
                    "start": start_date.isoformat(),
                    "end": end_date.isoformat()
                }
            }
        ]
        
        try:
            response = await self._make_api_call(requests)
            exams_data = self._unwrap_result(response, 0, "exams", "exams")
            exams = exams_data.get("exams", exams_data.get("data", []))
            
            _LOGGER.debug("Found %d exams", len(exams))
            
            return exams_data
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get exams ({reason})", reason=reason
            ) from None

    async def get_letters(self) -> Dict[str, Any]:
        """Get letters (Elternbriefe) for the user."""
        requests = [
            {
                "moduleName": None,
                "endpointName": "user-can-get-notifications"
            },
            {
                "moduleName": "letters",
                "endpointName": "get-letters"
            }
        ]
        
        self._raise_if_optional_refused("letters")
        try:
            response = await self._make_api_call(requests, relogin=False, ensure_session=True)
            # The second response is the letters; the first only probes notifications.
            letters_data = self._optional_result(
                "letters", lambda: self._unwrap_result(response, 1, "letters")
            )
            
            _LOGGER.debug("Found %d letters", len(letters_data.get("data", [])))
            
            return letters_data
            
        except SchulmanagerAPIError as err:
            self._remember_optional_refusal("letters", err)
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get letters ({reason})", reason=reason
            ) from None

    async def get_unread_letters(self) -> List[Dict[str, Any]]:
        """Letters the school marks as unread; reading the list does not open them."""
        return await self._optional_read(
            "unread_letters",
            {"moduleName": "letters", "endpointName": "get-unread-letters-for-widget"},
            "unread letters", list,
        )

    async def get_unread_message_count(self) -> int:
        """Number of unread messenger messages; no message content is requested."""
        return await self._optional_read(
            "unread_messages",
            {"moduleName": "messenger", "endpointName": "count-new-messages"},
            "unread messages", int,
        )

    # Optional reads: modules a school may not have booked (messenger, letters). A
    # refusal never leads to a new login, and a 403 is not asked again for
    # OPTIONAL_REFUSAL_WINDOW; meanwhile the remembered refusal is raised unchanged.

    def _raise_if_optional_refused(self, part: str) -> None:
        refused = self._optional_refused.get(part)
        if refused is not None and datetime.now() - refused < OPTIONAL_REFUSAL_WINDOW:
            raise SchulmanagerAPIError(
                f"{part}: refused earlier, not asked again yet",
                reason="access_denied", api_status=403,
            )

    def _remember_optional_refusal(self, part: str, err: Exception) -> None:
        if failure_reason(err) == "access_denied" and failure_api_status(err) == 403:
            self._optional_refused[part] = datetime.now()

    def _optional_result(self, part: str, read: Callable[[], Any]) -> Any:
        value = read()
        self._optional_refused.pop(part, None)
        return value

    async def _optional_read(self, part: str, request: Dict[str, Any], label: str, kind: type) -> Any:
        self._raise_if_optional_refused(part)
        try:
            response = await self._make_api_call([request], relogin=False, ensure_session=True)
            return self._optional_result(
                part, lambda: self._result_data(response, 0, label, kind)
            )
        except SchulmanagerAPIError as err:
            self._remember_optional_refusal(part, err)
            raise

    async def get_letter_details(self, letter_id: int, student_id: int) -> Dict[str, Any]:
        """Get detailed information for a specific letter including attachments."""
        requests = [
            {
                "moduleName": "letters",
                "endpointName": "poqa",
                "parameters": {
                    "action": {
                        "model": "modules/letters/letter",
                        "action": "findByPk",
                        "parameters": [
                            letter_id,
                            {
                                "include": [
                                    {
                                        "association": "attachments",
                                        "required": False,
                                        "attributes": ["id", "filename", "file", "contentType", "inline", "letterId"]
                                    },
                                    {
                                        "association": "studentStatuses",
                                        "required": True,
                                        "where": {"studentId": {"$in": [student_id]}},
                                        "include": [{"association": "student", "required": True}]
                                    }
                                ]
                            }
                        ]
                    },
                    "uiState": "main.modules.letters.view.details"
                }
            },
            {
                "moduleName": "letters",
                "endpointName": "get-translation-languages"
            }
        ]
        
        try:
            response = await self._make_api_call(requests)
            results = response.get("results", [])
            
            if not results:
                raise SchulmanagerAPIError("No letter details response")
            
            letter_data = results[0]
            
            if letter_data.get("status") != 200:
                raise SchulmanagerAPIError("Letter details API returned an unsuccessful status")
            
            _LOGGER.debug("Retrieved letter details")
            
            return letter_data
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get letter details ({reason})", reason=reason
            ) from None

    async def get_class_hours(self) -> List[Dict[str, Any]]:
        """Get class hours configuration."""
        requests = [
            {
                "moduleName": "schedules",
                "endpointName": "get-class-hours",
                "parameters": {}
            }
        ]
        
        try:
            response = await self._make_api_call(requests)
            class_hours_data = self._unwrap_result(response, 0, "class hours")
            class_hours = class_hours_data.get("data", [])
            _LOGGER.debug("Retrieved %d class hours", len(class_hours))
            
            return class_hours
            
        except SchulmanagerAPIError:
            raise
        except Exception as err:
            reason = failure_reason(err)
            raise SchulmanagerAPIError(
                f"Failed to get class hours ({reason})", reason=reason
            ) from None

    async def refresh_token(self) -> None:
        """Refresh the authentication token."""
        await self.authenticate(institution_id=self.institution_id)
