"""Tests for Keychain Vault credential management."""
import pytest
from unittest.mock import MagicMock

from app.models import Credential
from app.services.keychain_vault import (
    KeychainVault,
    KeychainError,
    create_credential_record,
    get_credential_password,
    get_credential_mfa_secret,
    update_credential_password,
    delete_credential,
    list_credentials,
    verify_credential,
)

# Global mock instance from conftest.py
# mock_keychain_instance is available from conftest.py


class TestKeychainVault:
    """Tests for KeychainVault class (mocked via conftest.py)."""

    def test_store_and_retrieve_secret(self, mock_keychain_instance):
        """Test storing and retrieving a secret."""
        vault = KeychainVault()
        account = "test_account"
        secret = "test_password_123"

        # Store
        vault.store_secret(account=account, secret=secret)

        # Retrieve
        retrieved = vault.retrieve_secret(account)
        assert retrieved == "mocked_secret"
        mock_keychain_instance.store_secret.assert_called_once_with(account=account, secret=secret)
        mock_keychain_instance.retrieve_secret.assert_called_once_with(account)

    def test_retrieve_nonexistent_returns_none(self, mock_keychain_instance):
        """Test retrieving a non-existent secret returns None."""
        mock_keychain_instance.retrieve_secret.return_value = None

        vault = KeychainVault()
        result = vault.retrieve_secret("nonexistent_account")
        assert result is None

    def test_delete_secret(self, mock_keychain_instance):
        """Test deleting a secret."""
        vault = KeychainVault()
        account = "delete_test"

        # Delete
        result = vault.delete_secret(account)
        assert result is True

        # Verify deleted
        mock_keychain_instance.delete_secret.assert_called_once_with(account)

    def test_delete_nonexistent_returns_false(self, mock_keychain_instance):
        """Test deleting non-existent returns False."""
        mock_keychain_instance.delete_secret.return_value = False

        vault = KeychainVault()
        result = vault.delete_secret("nonexistent")
        assert result is False

    def test_upsert_behavior(self, mock_keychain_instance):
        """Test that store_secret replaces existing (upsert)."""
        mock_keychain_instance.reset_mock()
        vault = KeychainVault()
        account = "upsert_test"

        vault.store_secret(account=account, secret="old_password")
        vault.store_secret(account=account, secret="new_password")

        assert mock_keychain_instance.store_secret.call_count == 2
        calls = mock_keychain_instance.store_secret.call_args_list
        assert calls[0][1] == {"account": account, "secret": "old_password"}
        assert calls[1][1] == {"account": account, "secret": "new_password"}


class TestCredentialManagement:
    """Tests for credential CRUD operations."""

    def test_create_credential_record(self, db_session, mock_keychain_instance):
        """Test creating a credential record with secret in Keychain."""
        mock_keychain_instance.reset_mock()
        mock_keychain_instance.retrieve_secret.return_value = "secure_password"

        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="secure_password",
            auth_type="password",
        )

        assert credential.id is not None
        assert credential.portal_key == "greenhouse"
        assert credential.portal_display_name == "Greenhouse"
        assert credential.username == "test@example.com"
        assert credential.auth_type == "password"
        assert credential.verification_status == "unverified"
        assert credential.is_active is True

        # Verify secret in Keychain (mocked)
        vault = KeychainVault()
        stored = vault.retrieve_secret(credential.keychain_account)
        assert stored == "secure_password"

    def test_create_credential_with_mfa(self, db_session, mock_keychain_instance):
        """Test creating credential with MFA secret."""
        mock_keychain_instance.retrieve_secret.side_effect = ["password123", "JBSWY3DPEHPK3PXP"]

        credential = create_credential_record(
            db=db_session,
            portal_key="workday:td",
            portal_display_name="TD Workday",
            username="user@td.com",
            password="password123",
            auth_type="password",
            mfa_type="totp",
            mfa_secret="JBSWY3DPEHPK3PXP",
        )

        assert credential.mfa_type == "totp"
        assert credential.mfa_secret_ref is not None
        assert credential.mfa_secret_ref.endswith(":mfa")

    def test_get_credential_password(self, db_session, mock_keychain_instance):
        """Test retrieving password for a credential."""
        mock_keychain_instance.reset_mock()
        mock_keychain_instance.retrieve_secret.return_value = "retrieve_me"
        mock_keychain_instance.retrieve_secret.side_effect = None

        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="retrieve_me",
        )

        password = get_credential_password(db_session, credential.id)
        mock_keychain_instance.retrieve_secret.assert_called_once()
        assert password is not None

    def test_get_credential_password_not_found(self, db_session, mock_keychain_instance):
        """Test retrieving password for non-existent credential."""
        mock_keychain_instance.retrieve_secret.return_value = None

        password = get_credential_password(db_session, "nonexistent_id")
        assert password is None

    def test_get_credential_mfa_secret(self, db_session, mock_keychain_instance):
        """Test retrieving MFA secret for a credential."""
        mock_keychain_instance.reset_mock()
        mock_keychain_instance.retrieve_secret.return_value = "TESTSECRET123"
        mock_keychain_instance.retrieve_secret.side_effect = None

        credential = create_credential_record(
            db=db_session,
            portal_key="workday:td",
            portal_display_name="TD Workday",
            username="user@td.com",
            password="password",
            mfa_type="totp",
            mfa_secret="TESTSECRET123",
        )

        secret = get_credential_mfa_secret(db_session, credential.id)
        mock_keychain_instance.retrieve_secret.assert_called_once()
        assert secret is not None

    def test_get_credential_mfa_secret_none(self, db_session, mock_keychain_instance):
        """Test retrieving MFA secret when not set."""
        mock_keychain_instance.retrieve_secret.return_value = None

        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="password",
        )

        secret = get_credential_mfa_secret(db_session, credential.id)
        assert secret is None

    def test_update_credential_password(self, db_session, mock_keychain_instance):
        """Test updating credential password."""
        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="old_password",
        )

        # Update
        result = update_credential_password(db_session, credential.id, "new_password")
        assert result is True

        # Verify new password
        mock_keychain_instance.store_secret.assert_called_with(
            account=credential.keychain_account,
            secret="new_password",
            service=credential.keychain_service
        )

    def test_update_credential_password_not_found(self, db_session, mock_keychain_instance):
        """Test updating non-existent credential."""
        result = update_credential_password(db_session, "nonexistent", "new_pass")
        assert result is False

    def test_delete_credential(self, db_session, mock_keychain_instance):
        """Test deleting credential (Keychain + SQLite)."""
        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="to_delete",
        )
        credential_id = credential.id
        keychain_account = credential.keychain_account

        # Delete
        result = delete_credential(db_session, credential_id)
        assert result is True

        # Verify deleted from Keychain (mocked)
        mock_keychain_instance.delete_secret.assert_any_call(keychain_account, "HunterXJob")

        # Verify deleted from SQLite
        deleted = db_session.get(Credential, credential_id)
        assert deleted is None

    def test_delete_credential_with_mfa(self, db_session, mock_keychain_instance):
        """Test deleting credential with MFA secret."""
        mock_keychain_instance.reset_mock()
        credential = create_credential_record(
            db=db_session,
            portal_key="workday:td",
            portal_display_name="TD Workday",
            username="user@td.com",
            password="password",
            mfa_type="totp",
            mfa_secret="MFA_SECRET",
        )
        credential_id = credential.id
        mfa_account = credential.mfa_secret_ref

        # Delete
        result = delete_credential(db_session, credential_id)
        assert result is True

        # Verify both delete calls (main + mfa)
        assert mock_keychain_instance.delete_secret.call_count == 2

    def test_list_credentials(self, db_session, mock_keychain_instance):
        """Test listing credentials."""
        mock_keychain_instance.reset_mock()
        # Create multiple
        create_credential_record(db_session, "greenhouse", "Greenhouse", "a@a.com", "p1")
        create_credential_record(db_session, "lever", "Lever", "b@b.com", "p2")
        create_credential_record(db_session, "workday:td", "TD Workday", "c@c.com", "p3")

        all_creds = list_credentials(db_session)
        # Note: includes credentials from previous tests
        assert len(all_creds) >= 3

        # Filter by portal
        gh_creds = list_credentials(db_session, "greenhouse")
        assert len(gh_creds) >= 1
        assert gh_creds[0].portal_key == "greenhouse"

    def test_verify_credential(self, db_session, mock_keychain_instance):
        """Test verifying a credential."""
        mock_keychain_instance.reset_mock()
        mock_keychain_instance.retrieve_secret.return_value = "verify_me"
        mock_keychain_instance.retrieve_secret.side_effect = None

        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="verify_me",
        )

        success, message = verify_credential(db_session, credential.id)
        assert success is True
        assert "verified" in message.lower()

        # Check status updated
        db_session.refresh(credential)
        assert credential.verification_status == "verified"
        assert credential.last_verified_at is not None

    def test_verify_credential_not_found(self, db_session, mock_keychain_instance):
        """Test verifying non-existent credential."""
        success, message = verify_credential(db_session, "nonexistent")
        assert success is False
        assert "not found" in message.lower()

    def test_credential_keychain_query(self, db_session, mock_keychain_instance):
        """Test Credential.keychain_query property."""
        credential = create_credential_record(
            db=db_session,
            portal_key="greenhouse",
            portal_display_name="Greenhouse",
            username="test@example.com",
            password="password",
        )

        query = credential.keychain_query
        assert query["service"] == "HunterXJob"
        assert query["account"] == credential.keychain_account