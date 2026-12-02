"""macOS Keychain credential vault service.

Stores and retrieves secrets (passwords, API keys, MFA secrets) in macOS Keychain.
Only non-secret metadata is stored in SQLite (Credential model).
"""
from __future__ import annotations

import subprocess
import logging
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import Credential

logger = logging.getLogger(__name__)


class KeychainError(Exception):
    """Raised when Keychain operations fail."""
    pass


@dataclass
class StoredSecret:
    """Represents a secret stored in Keychain."""
    password: str
    account: str
    service: str


class KeychainVault:
    """Manages secrets in macOS Keychain using the `security` command.

    All secrets are stored with service="HunterXJob" and account set to
    a unique identifier. The SQLite Credential model stores the account
    name and service for retrieval.
    """

    SERVICE_NAME = "HunterXJob"

    def __init__(self, service_name: str = SERVICE_NAME):
        self.service_name = service_name

    def _run_security(self, args: list[str], input_data: str | None = None) -> subprocess.CompletedProcess:
        """Run the security command with proper error handling."""
        cmd = ["security"] + args
        try:
            result = subprocess.run(
                cmd,
                input=input_data.encode() if input_data else None,
                capture_output=True,
                text=False,  # We handle encoding manually for passwords
                check=False,
            )
            return result
        except FileNotFoundError:
            raise KeychainError("security command not found - not on macOS?")
        except Exception as e:
            raise KeychainError(f"Failed to run security command: {e}")

    def store_secret(
        self,
        account: str,
        secret: str,
        service: str | None = None,
        label: str | None = None,
    ) -> bool:
        """Store a secret (password, API key, etc.) in Keychain.

        Args:
            account: Unique account identifier (e.g., email, username)
            secret: The secret value to store
            service: Service name (defaults to HunterXJob)
            label: Optional human-readable label

        Returns:
            True if successful
        """
        service = service or self.service_name
        label = label or f"HunterXJob credential for {account}"

        # Delete existing entry first (upsert behavior)
        self.delete_secret(account, service)

        # Add new entry
        args = [
            "add-generic-password",
            "-a", account,
            "-s", service,
            "-l", label,
            "-w", secret,
            "-T", "",  # Allow all applications to access (for CLI tools)
        ]

        result = self._run_security(args)
        if result.returncode != 0:
            error_msg = result.stderr.decode("utf-8", errors="replace").strip()
            raise KeychainError(f"Failed to store secret in Keychain: {error_msg}")

        logger.info(f"Stored secret in Keychain: service={service}, account={account}")
        return True

    def retrieve_secret(self, account: str, service: str | None = None) -> str | None:
        """Retrieve a secret from Keychain.

        Args:
            account: Account identifier
            service: Service name (defaults to HunterXJob)

        Returns:
            The secret value, or None if not found
        """
        service = service or self.service_name

        args = [
            "find-generic-password",
            "-a", account,
            "-s", service,
            "-w",  # Output only the password
        ]

        result = self._run_security(args)
        if result.returncode != 0:
            # Not found is return code 44 (errSecItemNotFound)
            if result.returncode == 44:
                return None
            error_msg = result.stderr.decode("utf-8", errors="replace").strip()
            logger.warning(f"Keychain lookup failed: {error_msg}")
            return None

        # Password is in stdout
        secret = result.stdout.decode("utf-8", errors="replace").strip()
        return secret

    def delete_secret(self, account: str, service: str | None = None) -> bool:
        """Delete a secret from Keychain.

        Args:
            account: Account identifier
            service: Service name (defaults to HunterXJob)

        Returns:
            True if deleted, False if not found
        """
        service = service or self.service_name

        args = [
            "delete-generic-password",
            "-a", account,
            "-s", service,
        ]

        result = self._run_security(args)
        if result.returncode != 0:
            # Not found is return code 44
            if result.returncode == 44:
                return False
            error_msg = result.stderr.decode("utf-8", errors="replace").strip()
            logger.warning(f"Keychain delete failed: {error_msg}")
            return False

        logger.info(f"Deleted secret from Keychain: service={service}, account={account}")
        return True

    def list_accounts(self, service: str | None = None) -> list[str]:
        """List all account names for a service."""
        service = service or self.service_name

        args = [
            "dump-keychain",
            "-d",  # Include generic passwords
        ]

        result = self._run_security(args)
        if result.returncode != 0:
            return []

        output = result.stdout.decode("utf-8", errors="replace")
        accounts = []
        for line in output.split("\n"):
            if f'svce="{service}"' in line or f'svce={service}' in line:
                # Extract account from line
                import re
                match = re.search(r'acct="([^"]+)"', line)
                if match:
                    accounts.append(match.group(1))
        return accounts


def create_credential_record(
    db: Session,
    portal_key: str,
    portal_display_name: str,
    username: str,
    password: str,
    auth_type: str = "password",
    mfa_type: str | None = None,
    mfa_secret: str | None = None,
    notes: str = "",
) -> Credential:
    """Create a credential record in SQLite and store secret in Keychain.

    Args:
        db: Database session
        portal_key: Portal identifier (e.g., "gc_jobs", "workday:td")
        portal_display_name: Human-readable portal name
        username: Email or username
        password: Password or API key (will be stored in Keychain)
        auth_type: Type of authentication
        mfa_type: MFA type if applicable
        mfa_secret: TOTP secret if applicable (stored in Keychain)
        notes: Additional notes

    Returns:
        Created Credential object
    """
    vault = KeychainVault()

    # Generate unique account name for Keychain
    keychain_account = f"{portal_key}:{username}"
    keychain_service = "HunterXJob"

    # Store main secret in Keychain
    vault.store_secret(
        account=keychain_account,
        secret=password,
        service=keychain_service,
        label=f"{portal_display_name} ({username})",
    )

    # Store MFA secret in Keychain if provided
    mfa_secret_ref = None
    if mfa_secret:
        mfa_account = f"{keychain_account}:mfa"
        vault.store_secret(
            account=mfa_account,
            secret=mfa_secret,
            service=keychain_service,
            label=f"{portal_display_name} MFA secret ({username})",
        )
        mfa_secret_ref = mfa_account

    # Create SQLite record (no secrets stored here)
    credential = Credential(
        portal_key=portal_key,
        portal_display_name=portal_display_name,
        username=username,
        keychain_account=keychain_account,
        keychain_service=keychain_service,
        auth_type=auth_type,
        mfa_type=mfa_type,
        mfa_secret_ref=mfa_secret_ref,
        notes=notes,
        verification_status="unverified",
    )

    db.add(credential)
    db.commit()
    db.refresh(credential)

    logger.info(f"Created credential record for {portal_display_name} ({portal_key})")
    return credential


def get_credential_password(db: Session, credential_id: str) -> str | None:
    """Retrieve password for a credential from Keychain."""
    credential = db.get(Credential, credential_id)
    if not credential:
        return None

    vault = KeychainVault()
    return vault.retrieve_secret(credential.keychain_account, credential.keychain_service)


def get_credential_mfa_secret(db: Session, credential_id: str) -> str | None:
    """Retrieve MFA secret (TOTP) for a credential from Keychain."""
    credential = db.get(Credential, credential_id)
    if not credential or not credential.mfa_secret_ref:
        return None

    vault = KeychainVault()
    return vault.retrieve_secret(credential.mfa_secret_ref, credential.keychain_service)


def update_credential_password(db: Session, credential_id: str, new_password: str) -> bool:
    """Update password for a credential in Keychain."""
    credential = db.get(Credential, credential_id)
    if not credential:
        return False

    vault = KeychainVault()
    try:
        vault.store_secret(
            account=credential.keychain_account,
            secret=new_password,
            service=credential.keychain_service,
        )
        credential.updated_at = __import__('datetime').datetime.utcnow()
        db.add(credential)
        db.commit()
        return True
    except KeychainError:
        return False


def delete_credential(db: Session, credential_id: str) -> bool:
    """Delete credential from both Keychain and SQLite."""
    credential = db.get(Credential, credential_id)
    if not credential:
        return False

    vault = KeychainVault()

    # Delete main secret
    vault.delete_secret(credential.keychain_account, credential.keychain_service)

    # Delete MFA secret if exists
    if credential.mfa_secret_ref:
        vault.delete_secret(credential.mfa_secret_ref, credential.keychain_service)

    # Delete SQLite record
    db.delete(credential)
    db.commit()

    logger.info(f"Deleted credential for {credential.portal_display_name} ({credential.portal_key})")
    return True


def list_credentials(db: Session, portal_key: str | None = None) -> list[Credential]:
    """List credentials, optionally filtered by portal."""
    from sqlalchemy import select

    stmt = select(Credential).where(Credential.is_active.is_(True))
    if portal_key:
        stmt = stmt.where(Credential.portal_key == portal_key)
    stmt = stmt.order_by(Credential.portal_display_name)

    return db.execute(stmt).scalars().all()


def verify_credential(db: Session, credential_id: str) -> tuple[bool, str]:
    """Verify a credential by attempting to use it.

    This is a placeholder - actual verification would attempt login
    to the portal. For now, just checks Keychain accessibility.

    Returns:
        (success, message)
    """
    credential = db.get(Credential, credential_id)
    if not credential:
        return False, "Credential not found"

    vault = KeychainVault()
    password = vault.retrieve_secret(credential.keychain_account, credential.keychain_service)

    if password is None:
        credential.verification_status = "failed"
        db.add(credential)
        db.commit()
        return False, "Secret not found in Keychain"

    credential.verification_status = "verified"
    credential.last_verified_at = __import__('datetime').datetime.utcnow()
    db.add(credential)
    db.commit()

    return True, "Credential verified (Keychain accessible)"