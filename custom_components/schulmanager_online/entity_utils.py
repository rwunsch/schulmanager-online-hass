"""Entity helpers shared by all platforms."""
from __future__ import annotations

from typing import Any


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
