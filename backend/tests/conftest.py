"""Pytest configuration for backend tests."""
import pytest
from unittest.mock import patch, MagicMock

from app import db as db_module

# Apply KeychainVault mock before any test modules are imported
# This prevents actual macOS security command calls during testing
_patcher = patch("app.services.keychain_vault.KeychainVault")
_mock_vault_class = _patcher.start()
_mock_instance = MagicMock()
_mock_vault_class.return_value = _mock_instance
_mock_instance.retrieve_secret.return_value = "mocked_secret"
_mock_instance.store_secret.return_value = True
_mock_instance.delete_secret.return_value = True


@pytest.fixture
def mock_keychain_instance():
    """Provide access to the mocked KeychainVault instance."""
    return _mock_instance


@pytest.fixture
def db_session():
    """Provide a database session for tests."""
    db_module.init_db()
    db = db_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def pytest_unconfigure(config):
    """Stop the patcher when pytest finishes."""
    _patcher.stop()