"""Points from the HACS default-list review: card serving, password field (synthetic data)."""
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.helpers.selector import TextSelector, TextSelectorType

from custom_components.schulmanager_online import (
    CARD_FILENAME,
    CARD_REGISTERED,
    CARD_URL_PATH,
    _register_custom_cards,
)
from custom_components.schulmanager_online.config_flow import (
    STEP_PASSWORD_DATA_SCHEMA,
    STEP_USER_DATA_SCHEMA,
)

OUR_CARD = "class SchulmanagerScheduleCard extends HTMLElement {}\n"


def www(hass) -> Path:
    folder = Path(hass.config.config_dir) / "www"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@pytest.fixture(autouse=True)
def clean_www(hass):
    """The test config folder is shared between tests: no card file before or after."""
    card = Path(hass.config.config_dir) / "www" / CARD_FILENAME
    card.unlink(missing_ok=True)
    yield
    card.unlink(missing_ok=True)


async def register(hass):
    hass.config.components.add("frontend")
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _register_custom_cards(hass)
    return hass.http.async_register_static_paths, add_js


async def test_card_is_served_from_the_integration_folder(hass, enable_custom_integrations):
    static, add_js = await register(hass)
    (config,), _ = static.call_args
    assert len(config) == 1
    assert config[0].url_path == CARD_URL_PATH == "/schulmanager_online/schulmanager-schedule-card.js"
    served = Path(config[0].path)
    assert served.parts[-3:] == ("schulmanager_online", "www", CARD_FILENAME) and served.is_file()
    url = add_js.call_args.args[1]
    assert url.startswith(f"{CARD_URL_PATH}?v=") and "/local/" not in url
    # Nothing is written to the user's www folder.
    assert not (Path(hass.config.config_dir) / "www" / CARD_FILENAME).exists()


async def test_card_is_registered_once_per_start(hass, enable_custom_integrations):
    static, _ = await register(hass)
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _register_custom_cards(hass)  # a second entry sets up
    assert static.await_count == 1
    add_js.assert_not_called()
    assert hass.data[CARD_REGISTERED] is True


async def test_old_copy_of_our_card_is_removed(hass, enable_custom_integrations):
    old = www(hass) / CARD_FILENAME
    old.write_text(OUR_CARD, encoding="utf-8")
    await register(hass)
    assert not old.exists()


async def test_users_own_file_with_the_same_name_is_kept(hass, enable_custom_integrations):
    own = www(hass) / CARD_FILENAME
    own.write_text("// my own card\n", encoding="utf-8")
    await register(hass)
    assert own.read_text(encoding="utf-8") == "// my own card\n"


async def test_without_frontend_nothing_is_registered(hass, enable_custom_integrations):
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    await _register_custom_cards(hass)
    hass.http.async_register_static_paths.assert_not_awaited()


def test_password_fields_are_hidden():
    for schema in (STEP_USER_DATA_SCHEMA, STEP_PASSWORD_DATA_SCHEMA):
        field = next(value for key, value in schema.schema.items() if str(key) == "password")
        assert isinstance(field, TextSelector)
        assert field.config["type"] == TextSelectorType.PASSWORD
