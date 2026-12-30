"""Parent letters (Elternbriefe): the new-letter event and the get_letter action.

A letter that appears in a school's letter list fires ``schulmanager_online_letter_new``
once. Home Assistant keeps events in its history database, so the event carries only
the letter's ID, title (as the school wrote it), dates and number of attachments: no
text and no student fields. An automation that wants the text, for example to have
it summarised, asks the response-only action ``schulmanager_online.get_letter``. Its
answer is not written to the history database; the traces of an automation that
uses it do keep it, like any response variable.

The text comes from the unread-letters widget: once a letter was read in the app,
the action returns no text for it.

Both read letters the integration already has. Nothing here opens a letter in
Schulmanager, so a letter stays unread there until someone reads it in the app.
"""
from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import re
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse

EVENT_LETTER_NEW = "schulmanager_online_letter_new"
SERVICE_GET_LETTER = "get_letter"
# Longest text the action returns; a longer letter is cut and marked as cut.
MAX_TEXT_LENGTH = 20000
# More new letters than this from one school in one refresh are not announced.
MAX_NEW_LETTERS_PER_REFRESH = 5

_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table"}


class _TextExtractor(HTMLParser):
    """Collects the text of an HTML fragment, with line breaks at block elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(self._skip - 1, 0)
        elif tag in _BLOCK_TAGS and tag != "li":  # the next item starts its own line
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def plain_text(value: Any) -> Optional[str]:
    """The readable text of a letter body (HTML or plain); None when there is none."""
    if not isinstance(value, str) or not value.strip():
        return None
    extractor = _TextExtractor()
    try:
        extractor.feed(value)
        extractor.close()
        text = "".join(extractor.parts)
    except Exception:  # noqa: BLE001 - malformed markup: fall back to the raw text
        text = unescape(value)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text or None


def _first(letter: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = letter.get(key)
        if value not in (None, ""):
            return value
    return None


def letter_key(school_id: Any, letter: Any) -> Optional[str]:
    """Identity of a letter across refreshes; None for an entry without an ID."""
    if not isinstance(letter, dict):
        return None
    letter_id = letter.get("id")
    if letter_id in (None, ""):
        return None
    return f"{school_id}_{letter_id}"


def letter_event_data(school_id: Any, letter: Dict[str, Any]) -> Dict[str, Any]:
    """The event fields of a letter: no text and no names (the recorder keeps events)."""
    attachments = letter.get("attachments")
    return {
        "institution_id": school_id,
        "letter_id": letter.get("id"),
        "title": _first(letter, "title", "subject") or "",
        "sent": _first(letter, "sentDate", "sentAt", "date"),
        "answer_deadline": _first(letter, "answerDeadline", "deadline"),
        "attachments": len(attachments) if isinstance(attachments, list) else 0,
    }


def letter_details(school_id: Any, entries: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """The action's answer for one letter, merged from all entries known for it.

    The letter list and the unread-letters widget can carry different fields of
    the same letter; the first entry with a text gives the text.
    """
    merged: Dict[str, Any] = {}
    for entry in entries:
        for key, value in entry.items():
            if merged.get(key) in (None, "", []) and value not in (None, "", []):
                merged[key] = value
    details = letter_event_data(school_id, merged)
    text = plain_text(_first(merged, "text", "body", "content"))
    truncated = text is not None and len(text) > MAX_TEXT_LENGTH
    details["text"] = text[:MAX_TEXT_LENGTH] if truncated and text is not None else text
    details["text_truncated"] = truncated
    return details


def async_register_get_letter(hass: HomeAssistant) -> None:
    """Register the response-only action (once; from async_setup, also without an entry).

    Home Assistant is imported here, not at module level: the pure functions above
    are also used by the offline tests, which run without Home Assistant.
    """
    import voluptuous as vol

    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers import config_validation as cv

    from .const import DOMAIN

    if hass.services.has_service(DOMAIN, SERVICE_GET_LETTER):
        return

    schema = vol.Schema({
        vol.Required("letter_id"): vol.Any(cv.positive_int, cv.string),
        vol.Optional("institution_id"): vol.Any(cv.positive_int, cv.string),
        vol.Optional("config_entry_id"): cv.string,
    })

    async def get_letter(call: ServiceCall) -> ServiceResponse:
        wanted = str(call.data["letter_id"])
        institution_id = call.data.get("institution_id")
        entry_id = call.data.get("config_entry_id")
        entries = [
            entry for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
            and (entry_id is None or entry.entry_id == entry_id)
        ]
        if entry_id is not None and not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="config_entry_not_loaded",
                translation_placeholders={"entry_id": entry_id},
            )
        if not entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_loaded_entry")
        for entry in entries:
            coordinator = entry.runtime_data.coordinator
            for school_id, found in coordinator.letter_entries(wanted, institution_id).items():
                return letter_details(school_id, found)
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="letter_not_found",
            translation_placeholders={"letter_id": wanted},
        )

    hass.services.async_register(
        DOMAIN, SERVICE_GET_LETTER, get_letter,
        schema=schema, supports_response=SupportsResponse.ONLY,
    )
