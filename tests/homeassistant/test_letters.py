"""New-letter event and the get_letter action against the simulated server."""
import pytest
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import async_capture_events

from test_http import DOMAIN, add, coordinator, server  # noqa: F401  (fixture)

EVENT = "schulmanager_online_letter_new"


class Letters:
    """Letters per user: the list endpoint and the unread widget."""

    def __init__(self):
        self.listed = {901: [{"id": 1, "title": "Alt", "sentDate": "2027-01-04"}], 902: []}
        self.unread = {901: [], 902: []}

    def letters(self, uid, request):
        return [dict(letter) for letter in self.listed[uid]]

    def widget(self, uid, request):
        return [dict(letter) for letter in self.unread[uid]]


@pytest.fixture
def letters(server):
    book = Letters()
    server.handlers.update({"get-letters": book.letters, "get-unread-letters-for-widget": book.widget})
    return book


async def get_letter(hass, **data):
    return await hass.services.async_call(DOMAIN, "get_letter", data, blocking=True, return_response=True)


async def test_new_letter_fires_once_without_text_or_names(hass, server, letters):
    entry = await add(hass)
    events = async_capture_events(hass, EVENT)
    c = coordinator(hass, entry)
    await c.async_refresh()
    await hass.async_block_till_done()
    assert not events  # existing letters are only seeded

    new = {
        "id": 2, "title": "Wandertag", "sentDate": "2027-01-11", "answerDeadline": "2027-01-15",
        "attachments": [{"id": 9}],
        "studentStatuses": [{"student": {"firstname": "Anna", "lastname": "Test"}}],
    }
    letters.listed[901].append(new)
    letters.unread[901].append({**new, "text": "<p>Liebe Eltern,</p><p>bitte <b>Brotzeit</b>.</p>"})
    await c.async_refresh()
    await hass.async_block_till_done()
    assert [e.data for e in events] == [{
        "institution_id": 1, "letter_id": 2, "title": "Wandertag",
        "sent": "2027-01-11", "answer_deadline": "2027-01-15", "attachments": 1,
    }]
    await c.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1  # announced once

    answer = await get_letter(hass, letter_id="2")
    assert answer["title"] == "Wandertag"
    assert answer["text"] == "Liebe Eltern,\n\nbitte Brotzeit."
    assert answer["institution_id"] == 1
    assert "Anna" not in repr(answer)
    # Nothing in Schulmanager is opened to answer it.
    letter_calls = {r.get("endpointName") for _, r in server.calls if r.get("moduleName") == "letters"}
    assert letter_calls == {"get-letters", "get-unread-letters-for-widget"}


async def test_failed_letter_list_neither_announces_nor_reseeds(hass, server, letters):
    entry = await add(hass)
    events = async_capture_events(hass, EVENT)
    c = coordinator(hass, entry)
    server.failing.add("get-letters")
    letters.listed[901].append({"id": 3, "title": "Während des Ausfalls"})
    await c.async_refresh()
    await hass.async_block_till_done()
    server.failing.discard("get-letters")
    await c.async_refresh()
    await hass.async_block_till_done()
    # Seeded at setup, so the letter that arrived during the failure is announced now.
    assert [e.data["letter_id"] for e in events] == [3]


async def test_get_letter_for_an_unknown_letter(hass, server, letters):
    await add(hass)
    with pytest.raises(ServiceValidationError):
        await get_letter(hass, letter_id="999")
    answer = await get_letter(hass, letter_id=1)
    assert answer["title"] == "Alt" and answer["text"] is None


async def test_same_letter_id_at_two_schools(hass, server, letters):
    entry = await add(hass)
    events = async_capture_events(hass, EVENT)
    c = coordinator(hass, entry)
    letters.listed[901].append({"id": 5, "title": "Schule eins"})
    letters.listed[902].append({"id": 5, "title": "Schule zwei"})
    await c.async_refresh()
    await hass.async_block_till_done()
    assert sorted((e.data["institution_id"], e.data["title"]) for e in events) == [
        (1, "Schule eins"), (2, "Schule zwei")]
    answer = await get_letter(hass, letter_id="5", institution_id="2")
    assert answer["title"] == "Schule zwei"
    answer = await get_letter(hass, letter_id="5", config_entry_id=entry.entry_id, institution_id=1)
    assert answer["title"] == "Schule eins"


async def test_many_letters_at_once_are_not_announced(hass, server, letters):
    entry = await add(hass)
    events = async_capture_events(hass, EVENT)
    c = coordinator(hass, entry)
    letters.listed[901] += [{"id": 100 + n, "title": f"Brief {n}"} for n in range(6)]
    await c.async_refresh()
    await hass.async_block_till_done()
    assert not events
    letters.listed[901].append({"id": 200, "title": "Danach"})
    await c.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["letter_id"] for e in events] == [200]


# --- Blueprint: parent letter summary ------------------------------------------------

from homeassistant.core import SupportsResponse  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from pytest_homeassistant_custom_component.common import async_mock_service  # noqa: E402

from test_daily_summary import use_blueprint  # noqa: E402,F401  (fixture)

LETTER_EVENT = {"institution_id": 1, "letter_id": 2, "title": "Wandertag", "sent": "2027-01-11",
                "answer_deadline": "2027-01-15", "attachments": 0}


def letter_action(hass, text):
    return async_mock_service(
        hass, DOMAIN, "get_letter", supports_response=SupportsResponse.ONLY,
        response={**LETTER_EVENT, "text": text, "text_truncated": False},
    )


async def fire_letter(hass):
    hass.bus.async_fire(EVENT, LETTER_EVENT)
    await hass.async_block_till_done()


async def test_letter_summary_sends_the_ai_summary(hass, use_blueprint):
    letter_calls = letter_action(hass, "Liebe Eltern, bitte Brotzeit mitgeben.")
    ai_calls = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                                  response={"conversation_id": "x", "data": "Brotzeit mitgeben, bis 15.01."})
    calls = await use_blueprint("letter_summary.yaml", {"ai_task": "ai_task.test"})
    await fire_letter(hass)
    assert {k: str(v) for k, v in letter_calls[0].data.items()} == {"letter_id": "2", "institution_id": "1"}
    assert ai_calls[0].data["entity_id"] == "ai_task.test"
    assert "bitte Brotzeit mitgeben" in ai_calls[0].data["instructions"]
    assert "Antwortfrist: 2027-01-15" in ai_calls[0].data["instructions"]
    assert [(c.data["title"], c.data["message"]) for c in calls] == [
        ("Elternbrief: Wandertag", "Brotzeit mitgeben, bis 15.01.")]


async def test_letter_summary_without_text_sends_title_and_deadline(hass, use_blueprint):
    letter_action(hass, None)
    ai_calls = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                                  response={"data": "unused"})
    calls = await use_blueprint("letter_summary.yaml", {"ai_task": "ai_task.test"})
    await fire_letter(hass)
    assert not ai_calls
    assert [c.data["message"] for c in calls] == ["Antwort bis 2027-01-15. Bitte in Schulmanager lesen."]


async def test_letter_summary_when_the_ai_task_fails(hass, use_blueprint):
    letter_action(hass, "Text")

    async def failing(call):
        raise HomeAssistantError("provider down")

    hass.services.async_register("ai_task", "generate_data", failing, supports_response=SupportsResponse.ONLY)
    calls = await use_blueprint("letter_summary.yaml", {"ai_task": "ai_task.test"})
    await fire_letter(hass)
    assert [c.data["message"] for c in calls] == ["Antwort bis 2027-01-15. Bitte in Schulmanager lesen."]
