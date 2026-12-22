"""Todo platform for Schulmanager Online homework lists."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
from typing import Any, Dict

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SchulmanagerDataUpdateCoordinator
from .entity_utils import SchoolBoundEntityMixin
from .homework_store import homework_store, student_records
from .response_utils import homework_date, homework_subject, homework_text, items_or_empty
from .student_utils import student_key

SAVE_DELAY = 1
# A deleted item the school no longer lists is forgotten after this time.
DELETED_RETENTION = timedelta(days=365)


def _parse_time(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment and moment.tzinfo is None else moment


def _sort_key(item: Dict[str, Any]) -> tuple:
    """Sort newest lesson dates first, with undated items last."""
    day = homework_date(item)
    return (day.toordinal() if day else 0, homework_subject(item))


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one homework list per student."""
    if not config_entry.options.get("include_homework", True):
        return
    data = hass.data[DOMAIN][config_entry.entry_id]
    coordinator = data["coordinator"]
    store = homework_store(hass, config_entry.entry_id)
    completed = await store.async_load() or {}
    async_add_entities(
        HomeworkTodoList(coordinator, student, store, completed)
        for student in data["students"]
        if not coordinator.module_blocked(student_key(student), "homework")
    )


class HomeworkTodoList(
    SchoolBoundEntityMixin,
    CoordinatorEntity[SchulmanagerDataUpdateCoordinator],
    TodoListEntity,
):
    """Homework of one student. Items can be ticked off, in Home Assistant only."""

    _attr_supported_features = (
        TodoListEntityFeature.UPDATE_TODO_ITEM | TodoListEntityFeature.DELETE_TODO_ITEM
    )
    _attr_icon = "mdi:clipboard-check-multiple-outline"
    _module = "homework"

    def __init__(
        self,
        coordinator: SchulmanagerDataUpdateCoordinator,
        student: Dict[str, Any],
        store: Store[dict[str, Any]],
        completed: Dict[str, Any],
    ) -> None:
        """Initialize the list of a student."""
        super().__init__(coordinator)
        self.student_id = student_key(student)
        self.student_info = student
        self._store = store
        self._all_completed = completed  # shared by all lists of the entry
        name = f"{student.get('firstname', '')} {student.get('lastname', '')}".strip()
        self._attr_unique_id = f"schulmanager_homework_todo_{self.student_id}"
        self._attr_name = f"Homework List - {name}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(self.student_id))})
        self._update_items()

    @property
    def _records(self) -> Dict[str, Dict[str, str]]:
        """{"completed": {uid: time}, "deleted": {uid: time}} of this student."""
        return student_records(self._all_completed, self.student_id)

    def _uid(self, item: Dict[str, Any]) -> str:
        content = (self.student_id, item.get("date"), homework_subject(item), homework_text(item))
        return hashlib.sha256(repr(content).encode()).hexdigest()[:32]

    @callback
    def _update_items(self) -> None:
        student_data = self.coordinator.get_student_data(
            self.student_id, self._entity_institution_id()
        ) or {}
        items: Dict[str, TodoItem] = {}
        records = self._records
        homeworks = items_or_empty(student_data.get("homework"), "homeworks")
        for homework in sorted(
            (item for item in homeworks if isinstance(item, dict)), key=_sort_key, reverse=True
        ):
            subject, text = homework_subject(homework).strip(), homework_text(homework).strip()
            if not (subject or text):
                continue
            uid = self._uid(homework)
            if uid in records["deleted"]:
                continue
            title = ": ".join(filter(None, (subject, text)))
            day = homework_date(homework)
            if day is not None:
                title = f"[{day.isoformat()}] {title}"
            done = uid in records["completed"]
            items[uid] = TodoItem(
                uid=uid,
                summary=title[:255],
                description=text if len(title) > 255 else None,
                status=TodoItemStatus.COMPLETED if done else TodoItemStatus.NEEDS_ACTION,
                completed=_parse_time(records["completed"][uid]) if done else None,
            )
        self._attr_todo_items = list(items.values())

    @callback
    def _handle_coordinator_update(self) -> None:
        """Show the homework of the latest refresh."""
        self._update_items()
        super()._handle_coordinator_update()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Tick an item off (remembering when) or reopen it; the text comes from the school."""
        listed = {known.uid for known in self._attr_todo_items or []}
        records = self._records
        # Homework the school no longer lists does not need to be remembered.
        completed = {uid: when for uid, when in records["completed"].items() if uid in listed}
        if item.status == TodoItemStatus.COMPLETED and item.uid in listed:
            if item.uid not in completed:
                completed[item.uid] = datetime.now(UTC).isoformat()
        else:
            completed.pop(item.uid, None)
        records["completed"] = completed
        self._save()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Hide items for good; Schulmanager itself keeps listing them."""
        records = self._records
        now = datetime.now(UTC)
        listed = {known.uid for known in self._attr_todo_items or []}
        records["deleted"] = {
            uid: when for uid, when in records["deleted"].items()
            if (moment := _parse_time(when)) is None or now - moment < DELETED_RETENTION
        }
        for uid in uids:
            if uid in listed:
                records["deleted"][uid] = now.isoformat()
                records["completed"].pop(uid, None)
        # Saved at once: a deletion must survive an immediate reload.
        await self._store.async_save(self._all_completed)
        self._update_items()
        self.async_write_ha_state()

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: self._all_completed, SAVE_DELAY)
        self._update_items()
        self.async_write_ha_state()
