"""Shared fixtures; the simulated server never touches the network."""
from unittest.mock import patch

import pytest


@pytest.fixture(scope="session", autouse=True)
def mock_bluetooth_adapters():
    yield


@pytest.fixture(autouse=True)
def bundle_version():
    """The web app's version is not part of these tests."""
    async def detect(*_):
        return "3505280ee7"

    with patch("custom_components.schulmanager_online.api.detect_bundle_version", detect):
        yield
