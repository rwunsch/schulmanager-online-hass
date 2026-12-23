"""Log in to every school of one Schulmanager account.

One e-mail address can have a separate account per school. Password and
two-factor login belong to that school account, so each one is logged in on its
own and one failing school does not hide the others.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from aioschulmanager import (
    SchulmanagerAPI,
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
    failure_reason,
)
from aioschulmanager.parsing import build_institution_display_info
from .teacher import school_teachers

_LOGGER = logging.getLogger(__name__)


def login_arguments(school: Dict[str, Any]) -> Dict[str, Any]:
    """Arguments of ``authenticate`` that select the account of a stored school."""
    if school.get("user_id") is not None:
        return {"user_id": school["user_id"]}
    return {"institution_id": school.get("id") or None}


def login_issue_id(entry: ConfigEntry, school_id: Any) -> str:
    """ID of the repair notice for a school that rejects the password."""
    return f"school_login_{entry.entry_id}_{school_id}"


# Fields of a stored school; runtime-only keys (such as "_legacy") are never stored.
STORED_SCHOOL_FIELDS = (
    "id", "user_id", "name", "name_short", "city", "address", "device", "needs_code",
)


def legacy_school(data: Dict[str, Any], school_id: Any = None) -> Dict[str, Any]:
    """The one school of an entry from before the school list, as a stored school.

    Its ID is the stored institution ID, else the given one; 0 when neither is known
    (login then selects no school, exactly as the legacy path did).
    """
    stored_id = data.get("institution_id")
    school = {
        "id": stored_id if stored_id is not None else (school_id or 0),
        "name": data.get("institution_name") or "",
    }
    for key, field in (("name_short", "institution_name_short"), ("city", "institution_city"),
                       ("address", "institution_address")):
        if data.get(field):
            school[key] = data[field]
    return school


@callback
def async_store_school(
    hass: HomeAssistant, entry: ConfigEntry, previous_id: Any, school: Dict[str, Any]
) -> None:
    """Store a school whose ID was only resolved by its login (legacy or ID 0).

    An entry without a school list gets one, so later changes (a remembered device,
    a missing two-factor code) can be stored like for any other entry.
    """
    stored = [dict(item) for item in entry.data.get("schools") or []]
    new = {key: school[key] for key in STORED_SCHOOL_FIELDS if school.get(key) is not None}
    for index, item in enumerate(stored):
        if item.get("id") == previous_id or (not item.get("id") and not previous_id):
            stored[index] = {**item, **new}
            break
    else:
        if stored:
            return  # another school list: nothing of this school to replace
        stored = [new]
    if stored != (entry.data.get("schools") or []):
        hass.config_entries.async_update_entry(entry, data={**entry.data, "schools": stored})


@callback
def async_update_school(
    hass: HomeAssistant, entry: ConfigEntry, school_id: Any, **values: Any
) -> None:
    """Change values of one stored school; None removes a value.

    An entry from before the school list gets one with its single school first.
    """
    schools = [dict(school) for school in entry.data.get("schools") or []]
    if not schools:
        schools = [legacy_school(entry.data, school_id)]
        if school_id is None:
            school_id = schools[0]["id"]
    for school in schools:
        if school.get("id") == school_id:
            for key, value in values.items():
                if value is None:
                    school.pop(key, None)
                else:
                    school[key] = value
    if schools != (entry.data.get("schools") or []):
        hass.config_entries.async_update_entry(entry, data={**entry.data, "schools": schools})


async def async_load_school(api: SchulmanagerAPI, school: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the students of a logged-in school, tagged with the school.

    Name and address are fetched once and cached in ``school``.
    """
    try:
        students = await api.get_students()
    except SchulmanagerAPIError as err:
        if err.reason != "no_students":
            raise
        students = []

    name = school["name"] = (
        school.get("name") or school.get("name_short") or f"School {school['id']}"
    )
    if not school.get("name_short"):
        school.update(name_short=name, city="", address="")
        try:
            info = build_institution_display_info(await api.get_institution(), name)
            school.update(info._asdict())
        except Exception as err:
            school["name_short"] = ""  # not cached: try again on the next start
            _LOGGER.warning("Could not fetch institution details (%s)", failure_reason(err))

    for student in students:
        student["_institution_id"] = school["id"]
        student["_institution_name"] = school["name"]
        student["_institution_name_short"] = school["name_short"] or school["name"]
        student["_institution_city"] = school.get("city", "")
        student["_institution_address"] = school.get("address", "")
    return students


class AccountLogin:
    """Discover the schools of an account step by step.

    ``async_advance`` stops at a school that asks for a two-factor code and
    continues after ``async_submit_code``. Schools are handled one after the
    other, so an e-mail code is only requested when the user can enter it.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        *,
        known_schools: Optional[List[Dict[str, Any]]] = None,
        use_known_devices: bool = False,
        on_device_update: Optional[Callable[[Any, Optional[Dict[str, Any]]], None]] = None,
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._known = list(known_schools or [])
        self._use_known_devices = use_known_devices
        self._queue: Optional[List[Dict[str, Any]]] = None
        self._errors: List[Exception] = []
        self._on_device_update = on_device_update
        self._unidentified: Optional[Exception] = None
        self._replaced_devices: List[tuple[SchulmanagerAPI, Dict[str, Any]]] = []
        # Schools with a device from a code entered in this dialog
        self.new_device_ids: set = set()
        self.schools: List[Dict[str, Any]] = []
        self.students: List[Dict[str, Any]] = []
        # Teachers of the login answers: a teacher account needs no children.
        self.teachers: List[Dict[str, Any]] = []
        # The account waiting for a code: {"user_id", "name", "method"}
        self.pending: Optional[Dict[str, Any]] = None

    def _known_school(
        self, user_id: Optional[int], institution_id: Optional[int] = None
    ) -> Dict[str, Any]:
        for school in self._known:
            if user_id is not None and school.get("user_id") == user_id:
                return school
        for school in self._known:
            if school.get("user_id") is None and (
                user_id is None or (institution_id is not None and school.get("id") == institution_id)
            ):
                return school
        return {}

    def _api(self, user_id: Optional[int], *, with_device: bool = True) -> SchulmanagerAPI:
        known = self._known_school(user_id) if with_device and self._use_known_devices else {}

        def store_device(device: Optional[Dict[str, Any]]) -> None:
            # At once: the dialog may be closed before the other schools are done.
            if known and self._on_device_update is not None:
                self._on_device_update(known["id"], device)

        return SchulmanagerAPI(
            self._email, self._password, self._session,
            user_device=known.get("device"), on_device_update=store_device,
        )

    async def async_advance(self) -> None:
        """Log in to the remaining schools until done or a code is needed."""
        if self._queue is None:
            # Only a password login tells whether schools were added to the account.
            api = self._api(None, with_device=False)
            try:
                await api.authenticate()
            except SchulmanagerTwoFactorError as err:
                self._queue = []
                api = self._api(None)
                if not await self._async_device_works(api):
                    self.pending = {"user_id": None, "name": "", "method": err.method}
                    return
            accounts = api.get_multiple_accounts()
            if not accounts:
                self._queue = []
                await self._async_collect(api, None, "")
            else:
                self._queue = [
                    {"user_id": account["id"], "name": account.get("label") or ""}
                    for account in accounts
                    if isinstance(account, dict) and account.get("id")
                ]

        while self._queue:
            account = self._queue.pop(0)
            api = self._api(account["user_id"])
            try:
                await api.authenticate(user_id=account["user_id"])
                await self._async_collect(api, account["user_id"], account["name"])
            except SchulmanagerTwoFactorError as err:
                self.pending = {**account, "method": err.method}
                return
            except Exception as err:
                self._keep_failed_school(api, account, err)

        if self._unidentified is not None:
            stored = {school["id"] for school in self.schools}
            if any(
                school.get("user_id") is None and school.get("id") not in stored
                for school in self._known
            ):
                # The failed account may be this stored school. Saving it under
                # another ID would create new entities, so change nothing.
                raise self._unidentified

        if not self.students and not self.teachers:
            for error in self._errors:
                if isinstance(error, SchulmanagerAuthError):
                    raise error
            if self._errors:
                raise self._errors[0]
            raise SchulmanagerAPIError("No students found for this account", reason="no_students")

    @staticmethod
    async def _async_device_works(api: SchulmanagerAPI) -> bool:
        try:
            return await api.login_with_device()
        except Exception as err:
            _LOGGER.debug("Login with the remembered device failed (%s)", failure_reason(err))
            return False

    async def async_delete_replaced_devices(self) -> None:
        """Remove replaced devices from the account, after the new ones are stored."""
        for api, device in self._replaced_devices:
            try:
                await api.delete_user_device(device)
            except Exception as err:
                _LOGGER.debug("Could not remove a replaced device (%s)", failure_reason(err))
        self._replaced_devices.clear()

    async def async_submit_code(self, code: str) -> None:
        """Log in to the waiting school with a code and continue.

        Raises SchulmanagerTwoFactorError if the code was not accepted.
        """
        account = self.pending
        assert account is not None
        api = self._api(account["user_id"], with_device=False)
        try:
            await api.authenticate(user_id=account["user_id"], two_factor_code=code)
        except SchulmanagerAuthError as err:
            # The password was accepted a moment ago, so only the code can be wrong.
            raise SchulmanagerTwoFactorError(account["method"]) from err
        self.pending = None
        old_device = self._known_school(account["user_id"], api.institution_id).get("device")
        if old_device and api.user_device and old_device != api.user_device:
            self._replaced_devices.append((api, old_device))
        try:
            await self._async_collect(api, account["user_id"], account["name"])
        except Exception as err:
            self._keep_failed_school(api, account, err)
        if api.user_device and self.schools:
            self.new_device_ids.add(self.schools[-1]["id"])
        await self.async_advance()

    def _keep_failed_school(
        self, api: SchulmanagerAPI, account: Dict[str, Any], err: Exception
    ) -> None:
        """Keep the school: setup tries it again and names it to the user."""
        _LOGGER.warning("Could not load a school (%s)", failure_reason(err))
        self._errors.append(err)
        user_id = account["user_id"]
        known = self._known_school(user_id, api.institution_id)
        if not known and api.institution_id is None:
            self._unidentified = err
        school = {
            "id": self._school_id(known, api.institution_id, user_id),
            "name": known.get("name") or account["name"] or "Schulmanager",
        }
        if user_id is not None:
            school["user_id"] = user_id
        # A remembered device may still work although the password does not.
        if device := api.user_device or known.get("device"):
            school["device"] = device
        self.schools.append(school)

    def _school_id(
        self, known: Dict[str, Any], institution_id: Optional[int], user_id: Optional[int]
    ) -> Any:
        """A stored school keeps its ID; entities and data owners refer to it."""
        taken = {school["id"] for school in self.schools}
        for candidate in (known.get("id"), institution_id):
            if candidate is not None and candidate not in taken:
                return candidate
        return user_id if user_id is not None else 0

    async def _async_collect(
        self, api: SchulmanagerAPI, user_id: Optional[int], name: str
    ) -> None:
        known = self._known_school(user_id, api.institution_id)
        school: Dict[str, Any] = {
            "id": self._school_id(known, api.institution_id, user_id),
            "name": name,
        }
        if user_id is not None:
            school["user_id"] = user_id
        if api.user_device:
            school["device"] = api.user_device
        students = await async_load_school(api, school)
        teachers = school_teachers(school["id"], api)
        if students or teachers or known:
            self.schools.append(school)
            self.students.extend(students)
            self.teachers.extend(teachers)
