import pytest
@pytest.fixture(scope="session", autouse=True)
def mock_bluetooth_adapters():
    yield
