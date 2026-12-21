"""Log in to every school of one Schulmanager account.

One e-mail address can have a separate account per school. Password and
two-factor login belong to that school account, so each one is logged in on its
own and one failing school does not hide the others.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import aiohttp

from .api import (
    SchulmanagerAPI,
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
    failure_reason,
)
from .institution_utils import build_institution_display_info

_LOGGER = logging.getLogger(__name__)


def login_arguments(school: Dict[str, Any]) -> Dict[str, Any]:
    """Arguments of ``authenticate`` that select the account of a stored school."""
    if school.get("user_id") is not None:
        return {"user_id": school["user_id"]}
    return {"institution_id": school.get("id")}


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
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._known = list(known_schools or [])
        self._use_known_devices = use_known_devices
        self._queue: Optional[List[Dict[str, Any]]] = None
        self._errors: List[Exception] = []
        self.schools: List[Dict[str, Any]] = []
        self.students: List[Dict[str, Any]] = []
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
        device = None
        if with_device and self._use_known_devices:
            device = self._known_school(user_id).get("device")
        return SchulmanagerAPI(self._email, self._password, self._session, user_device=device)

    async def async_advance(self) -> None:
        """Log in to the remaining schools until done or a code is needed."""
        if self._queue is None:
            api = self._api(None)
            try:
                await api.authenticate()
            except SchulmanagerTwoFactorError as err:
                self._queue = []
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

        if not self.students:
            for err in self._errors:
                if isinstance(err, SchulmanagerAuthError):
                    raise err
            if self._errors:
                raise self._errors[0]
            raise SchulmanagerAPIError("No students found for this account", reason="no_students")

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
            try:
                await api.delete_user_device(old_device)
            except Exception as err:
                _LOGGER.debug("Could not remove the previous device (%s)", failure_reason(err))
        try:
            await self._async_collect(api, account["user_id"], account["name"])
        except Exception as err:
            self._keep_failed_school(api, account, err)
        await self.async_advance()

    def _keep_failed_school(
        self, api: SchulmanagerAPI, account: Dict[str, Any], err: Exception
    ) -> None:
        """Keep the school: setup tries it again and names it to the user."""
        _LOGGER.warning("Could not load a school (%s)", failure_reason(err))
        self._errors.append(err)
        user_id = account["user_id"]
        known = self._known_school(user_id, api.institution_id)
        school = {
            "id": self._school_id(known, api.institution_id, user_id),
            "name": known.get("name") or account["name"] or "Schulmanager",
        }
        if user_id is not None:
            school["user_id"] = user_id
        if api.user_device:
            school["device"] = api.user_device
        self.schools.append(school)

    def _school_id(
        self, known: Dict[str, Any], institution_id: Optional[int], user_id: Optional[int]
    ) -> Any:
        """A stored school keeps its ID; entities and data owners refer to it."""
        taken = {school["id"] for school in self.schools}
        for candidate in (known.get("id"), institution_id):
            if candidate and candidate not in taken:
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
        if students or known:
            self.schools.append(school)
            self.students.extend(students)
