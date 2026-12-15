"""One definition of the list shapes Schulmanager answers use.

The API client validates answers and every consumer (coordinator events,
sensors, calendars) extracts items with the same function, so an answer that
is accepted as valid is also shown. Supported shapes, in this order:
``data: [...]``, ``data: {key: [...]}`` and ``key: [...]`` on the top level.
"""
from __future__ import annotations

from typing import Any, List, Optional


def extract_items(payload: Any, key: Optional[str] = None) -> Optional[List[Any]]:
    """Return the item list of an answer, or None when it holds no list at all.

    An empty list is a valid answer and is returned as an empty list.
    """
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if isinstance(data, list):
        return data
    if key is not None:
        if isinstance(data, dict) and isinstance(data.get(key), list):
            return data[key]
        if isinstance(payload.get(key), list):
            return payload[key]
    return None


def items_or_empty(payload: Any, key: Optional[str] = None) -> List[Any]:
    """extract_items for consumers that treat anything unusable as no items."""
    items = extract_items(payload, key)
    return items if items is not None else []
