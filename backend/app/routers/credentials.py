"""Credential management API endpoints.

Provides endpoints for managing career portal credentials stored in macOS Keychain.
Only non-secret metadata is exposed via API; secrets never leave Keychain.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app import db as db_module
from app.models import Credential
from app.services.keychain_vault import (
    create_credential_record,
    delete_credential,
    get_credential_mfa_secret,
    get_credential_password,
    list_credentials,
    update_credential_password,
    verify_credential,
)

router = APIRouter(prefix="/credentials", tags=["credentials"])


# Pydantic models
class CredentialCreate(BaseModel):
    portal_key: str = Field(..., description="Portal identifier (e.g., gc_jobs, workday:td)")
    portal_display_name: str = Field(..., description="Human-readable portal name")
    username: str = Field(..., description="Email or username for login")
    password: str = Field(..., description="Password or API key (stored in Keychain)")
    auth_type: str = Field(default="password", description="Auth type: password, api_key, oauth, sso")
    mfa_type: str | None = Field(default=None, description="MFA type: totp, sms, email, push")
    mfa_secret: str | None = Field(default=None, description="TOTP secret (stored in Keychain)")
    notes: str = Field(default="", description="Additional notes")


class CredentialUpdate(BaseModel):
    password: str | None = Field(default=None, description="New password (stored in Keychain)")
    username: str | None = Field(default=None, description="New username")
    auth_type: str | None = Field(default=None, description="New auth type")
    mfa_type: str | None = Field(default=None, description="New MFA type")
    mfa_secret: str | None = Field(default=None, description="New TOTP secret")
    notes: str | None = Field(default=None, description="New notes")
    is_active: bool | None = Field(default=None, description="Activate/deactivate credential")


class CredentialOut(BaseModel):
    id: str
    portal_key: str
    portal_display_name: str
    username: str
    auth_type: str
    is_active: bool
    last_verified_at: str | None
    verification_status: str
    mfa_type: str | None
    notes: str
    created_at: str
    updated_at: str

    class Config:
        from_attributes = True


class CredentialVerifyOut(BaseModel):
    success: bool
    message: str


class PortalOption(BaseModel):
    key: str
    display_name: str
    ats_platform: str
    requires_auth: bool
    auth_type: str
    notes: str


def get_db() -> Session:
    db = db_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


@router.get("", response_model=list[CredentialOut])
def get_credentials(portal_key: str | None = None, db: Session = Depends(get_db)):
    """List all credentials, optionally filtered by portal."""
    creds = list_credentials(db, portal_key)
    return [
        CredentialOut(
            id=c.id,
            portal_key=c.portal_key,
            portal_display_name=c.portal_display_name,
            username=c.username,
            auth_type=c.auth_type,
            is_active=c.is_active,
            last_verified_at=c.last_verified_at.isoformat() if c.last_verified_at else None,
            verification_status=c.verification_status,
            mfa_type=c.mfa_type,
            notes=c.notes,
            created_at=c.created_at.isoformat(),
            updated_at=c.updated_at.isoformat(),
        )
        for c in creds
    ]


@router.get("/portals", response_model=list[PortalOption])
def get_portal_options():
    """Get available portal options for credential enrollment."""
    from app.services.portal_mappings import ALL_PORTAL_MAPPINGS

    return [
        PortalOption(
            key=k,
            display_name=v.portal_display_name,
            ats_platform=v.ats_platform,
            requires_auth=v.requires_auth,
            auth_type=v.auth_type,
            notes=v.notes,
        )
        for k, v in ALL_PORTAL_MAPPINGS.items()
    ]


@router.post("", response_model=CredentialOut, status_code=status.HTTP_201_CREATED)
def create_credential(payload: CredentialCreate, db: Session = Depends(get_db)):
    """Create a new credential (stores secret in Keychain)."""
    try:
        credential = create_credential_record(
            db=db,
            portal_key=payload.portal_key,
            portal_display_name=payload.portal_display_name,
            username=payload.username,
            password=payload.password,
            auth_type=payload.auth_type,
            mfa_type=payload.mfa_type,
            mfa_secret=payload.mfa_secret,
            notes=payload.notes,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to store credential: {e}",
        )

    return CredentialOut(
        id=credential.id,
        portal_key=credential.portal_key,
        portal_display_name=credential.portal_display_name,
        username=credential.username,
        auth_type=credential.auth_type,
        is_active=credential.is_active,
        last_verified_at=credential.last_verified_at.isoformat() if credential.last_verified_at else None,
        verification_status=credential.verification_status,
        mfa_type=credential.mfa_type,
        notes=credential.notes,
        created_at=credential.created_at.isoformat(),
        updated_at=credential.updated_at.isoformat(),
    )


@router.get("/{credential_id}", response_model=CredentialOut)
def get_credential(credential_id: str, db: Session = Depends(get_db)):
    """Get a single credential by ID."""
    credential = db.get(Credential, credential_id)
    if not credential:
        raise HTTPException(status_code=404, detail="Credential not found")

    return CredentialOut(
        id=credential.id,
        portal_key=credential.portal_key,
        portal_display_name=credential.portal_display_name,
        username=credential.username,
        auth_type=credential.auth_type,
        is_active=credential.is_active,
        last_verified_at=credential.last_verified_at.isoformat() if credential.last_verified_at else None,
        verification_status=credential.verification_status,
        mfa_type=credential.mfa_type,
        notes=credential.notes,
        created_at=credential.created_at.isoformat(),
        updated_at=credential.updated_at.isoformat(),
    )


@router.patch("/{credential_id}", response_model=CredentialOut)
def update_credential(credential_id: str, payload: CredentialUpdate, db: Session = Depends(get_db)):
    """Update a credential (password updates go to Keychain)."""
    credential = db.get(Credential, credential_id)
    if not credential:
        raise HTTPException(status_code=404, detail="Credential not found")

    if payload.password is not None:
        if not update_credential_password(db, credential_id, payload.password):
            raise HTTPException(status_code=500, detail="Failed to update password in Keychain")

    if payload.username is not None:
        credential.username = payload.username
    if payload.auth_type is not None:
        credential.auth_type = payload.auth_type
    if payload.mfa_type is not None:
        credential.mfa_type = payload.mfa_type
    if payload.mfa_secret is not None:
        # Store new MFA secret in Keychain
        from app.services.keychain_vault import KeychainVault
        vault = KeychainVault()
        mfa_account = f"{credential.keychain_account}:mfa"
        vault.store_secret(
            account=mfa_account,
            secret=payload.mfa_secret,
            service=credential.keychain_service,
            label=f"{credential.portal_display_name} MFA secret ({credential.username})",
        )
        credential.mfa_secret_ref = mfa_account
        credential.mfa_type = payload.mfa_type or "totp"
    if payload.notes is not None:
        credential.notes = payload.notes
    if payload.is_active is not None:
        credential.is_active = payload.is_active

    db.add(credential)
    db.commit()
    db.refresh(credential)

    return CredentialOut(
        id=credential.id,
        portal_key=credential.portal_key,
        portal_display_name=credential.portal_display_name,
        username=credential.username,
        auth_type=credential.auth_type,
        is_active=credential.is_active,
        last_verified_at=credential.last_verified_at.isoformat() if credential.last_verified_at else None,
        verification_status=credential.verification_status,
        mfa_type=credential.mfa_type,
        notes=credential.notes,
        created_at=credential.created_at.isoformat(),
        updated_at=credential.updated_at.isoformat(),
    )


@router.delete("/{credential_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential_endpoint(credential_id: str, db: Session = Depends(get_db)):
    """Delete a credential (removes from Keychain and SQLite)."""
    if not delete_credential(db, credential_id):
        raise HTTPException(status_code=404, detail="Credential not found")


@router.post("/{credential_id}/verify", response_model=CredentialVerifyOut)
def verify_credential_endpoint(credential_id: str, db: Session = Depends(get_db)):
    """Verify a credential by checking Keychain accessibility."""
    success, message = verify_credential(db, credential_id)
    return CredentialVerifyOut(success=success, message=message)


@router.get("/{credential_id}/password")
def get_credential_password_endpoint(credential_id: str, db: Session = Depends(get_db)):
    """Retrieve password from Keychain (for use in automation).

    WARNING: This exposes the actual secret. Use only in trusted automation context.
    """
    credential = db.get(Credential, credential_id)
    if not credential:
        raise HTTPException(status_code=404, detail="Credential not found")

    password = get_credential_password(db, credential_id)
    if password is None:
        raise HTTPException(status_code=404, detail="Secret not found in Keychain")

    return {"password": password}


@router.get("/{credential_id}/mfa-secret")
def get_credential_mfa_secret_endpoint(credential_id: str, db: Session = Depends(get_db)):
    """Retrieve MFA secret (TOTP) from Keychain."""
    credential = db.get(Credential, credential_id)
    if not credential:
        raise HTTPException(status_code=404, detail="Credential not found")

    secret = get_credential_mfa_secret(db, credential_id)
    if secret is None:
        raise HTTPException(status_code=404, detail="MFA secret not found in Keychain")

    return {"mfa_secret": secret}