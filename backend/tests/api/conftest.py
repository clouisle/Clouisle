import pytest
from unittest.mock import AsyncMock, patch

from app.services.kb_image_ingestion import IMAGE_DEFAULTS


@pytest.fixture(autouse=True)
def image_settings_defaults():
    """Keep ORM-faking API tests independent of the settings database.

    Tests that exercise enabled image understanding override this explicitly.
    """
    with patch(
        "app.services.kb_image_ingestion.image_settings",
        AsyncMock(return_value=IMAGE_DEFAULTS),
    ):
        yield


@pytest.fixture
def api_key_transaction(monkeypatch):
    """Replace the ORM transaction used by API-key endpoints.

    These tests fake the ORM entirely, so opening a real transaction would need
    a database. The fixture still exercises the endpoint's commit boundaries.
    """
    from app.api.v1.endpoints import api_keys

    class _Transaction:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc_info):
            return False

    monkeypatch.setattr(api_keys, "in_transaction", _Transaction)
    return _Transaction
