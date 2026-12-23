"""Base entity, device links and unique IDs shared by all platforms."""
from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SchulmanagerDataUpdateCoordinator


def entity_unique_id(key: str, owner: Any) -> str:
    """``schulmanager_<key>_<owner>``, the unique ID of the integration's entities.

    The owner is the student key, a teacher key or an entry ID. Never change the
    format: Home Assistant keys an entity's history, name and area by it, and
    ``__init__.py`` recognizes the per-student IDs by these prefixes.
    """
    return f"schulmanager_{key}_{owner}"


def device_link(identifier: Any) -> DeviceInfo:
    """Link to a device registered elsewhere; its name and model are set only there.

    Students are registered in ``devices.py``, teachers in ``teacher_entities.py``.
    """
    return DeviceInfo(identifiers={(DOMAIN, str(identifier))})


def account_device_info(entry_id: str) -> DeviceInfo:
    """The account's service device (registered in ``devices.py``)."""
    return device_link(f"service_{entry_id}")


class SchulmanagerEntity(CoordinatorEntity[SchulmanagerDataUpdateCoordinator]):
    """Base of every entity fed by the coordinator.

    Names are short and translated; Home Assistant puts the device name in front.
    """

    _attr_has_entity_name = True


class SchoolBoundEntityMixin:
    """Entity whose data may only come from the school it was created for.

    Entities are keyed by the student ID. When the coordinator cannot tie that ID
    to the entity's school (or publishes data of another school), the entity is
    unavailable instead of showing someone else's data. The same applies while
    the module of the entity never delivered data: "0 exams" would be a guess.
    A module the school is known not to offer or release is no such guess: the
    entity stays available with the empty value and an ``availability`` attribute.
    """

    _module: str | None = None
    # Provided by the entity classes this is mixed into (CoordinatorEntity and the entity).
    coordinator: Any
    student_id: Any

    def _entity_institution_id(self) -> Any:
        institution_id = getattr(self, "institution_id", None)
        if institution_id is None:
            institution_id = (getattr(self, "student_info", None) or {}).get("_institution_id")
        return institution_id

    @property
    def available(self) -> bool:
        parent = super().available  # type: ignore[misc]  # the entity base class defines it
        if self._module and not self.coordinator.module_loaded(self.student_id, self._module):
            return False
        return bool(parent) and self.coordinator.student_school_matches(
            self.student_id, self._entity_institution_id()
        )


class SchulmanagerStudentEntity(SchoolBoundEntityMixin, SchulmanagerEntity):
    """Entity of one student, on the student's device; never shows another school's data."""

    student_id: Any

    @property
    def device_info(self) -> DeviceInfo:
        """Link to the student's device; its name is set in devices.py only."""
        return device_link(self.student_id)
