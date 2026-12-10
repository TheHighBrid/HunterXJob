"""Autofill Extension API router.

Exposes verified candidate facts, master answer vault policies, and pre-submission
field evaluation to the portable browser extension and in-page autofill tool.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapter_runtime import detect_platform
from app.answer_vault import (
    ALWAYS_HIGH_SENSITIVITY,
    SENSITIVE_KEYS,
    TIER1_BOILERPLATE_KEYS,
    FieldRequest,
    ResolutionStatus,
    _canonical_key,
)
from app.db import get_db
from app.dedup import canonical_id, fingerprint, link_if_duplicate
from app.form_engine import (
    _normalize_option,
    _score_best_option,
    classify_legal_screening_key,
    is_sensitive_legal_topic,
)
from app.greenhouse_form import shared_answer_key
from app.models import AnswerPolicy, Application, Job, PipelineStage
from app.portal_mappings import match_portal_for_url
from app.profile import verified_profile
from app.question_catalog import classify_question as catalog_classify
from app.security import require_api_key
from app.truth_guard import audit_form_answers, enforce_answer_truthfulness
from app.vault_store import load_vault

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/autofill", tags=["autofill"], dependencies=[Depends(require_api_key)])
DbSession = Annotated[Session, Depends(get_db)]

_MAX_EVALUATE_FIELDS = 500
_NON_CANDIDATE_CONTEXT_RE = re.compile(
    r"\b(?:supervisor|manager|referee|reference|referrer|recruiter|emergency|spouse|partner|parent|guardian|"
    r"relative|witness|recommender|employer|company|organization|organisation|"
    r"school|university|college|institution)\b",
    re.IGNORECASE,
)
_TEXT_CONTACT_CONTROL_TYPES = frozenset({"", "text", "email", "tel", "url", "search", "textarea", "input"})
_NON_CONTACT_COMMUNICATION_RE = re.compile(
    r"\b(?:consent|agree|subscribe|newsletter|notifications?|marketing|opt[- ]?in|updates?|alerts?|prefer(?:red|ence)?)\b",
    re.IGNORECASE,
)
_SKIPPED_UPLOAD_KEYS = frozenset({
    "resume",
    "_systemfield_resume",
    "_systemfield_cover_letter",
    "resume_file",
    "cover_letter_file",
    "cv",
})
_CONSENT_FALLBACK_KEYS = frozenset({
    "terms_consent",
    "agreement_consent",
    "general_consent",
    "terms_agreement",
    "disclaimer_and_consent",
    "declaration_consent",
})
_CANDIDATE_CONTACT_KEYS = frozenset({
    "first_name",
    "firstname",
    "last_name",
    "lastname",
    "full_name",
    "fullname",
    "name",
    "email",
    "phone",
    "mobile",
    "linkedin",
    "linkedin_url",
    "github",
    "github_url",
    "website",
    "website_url",
})


class FieldDescriptorIn(BaseModel):
    id: str = ""
    name: str = ""
    label: str = ""
    control_type: str = "text"
    options: list[str] = Field(default_factory=list)


class EvaluateFormIn(BaseModel):
    url: str = ""
    platform: str = "generic"
    fields: list[FieldDescriptorIn] = Field(default_factory=list)


class EvaluatedFieldOut(BaseModel):
    field_id: str
    label: str
    control_type: str
    value: Any = None
    matched_option: str | None = None
    source: str = "unmatched"
    confidence: float = 0.0
    review_required: bool = False


class EvaluateFormOut(BaseModel):
    url: str
    platform: str
    fields_evaluated: int
    fields_matched: int
    answers: list[EvaluatedFieldOut]


class LogApplicationIn(BaseModel):
    title: str
    company: str
    url: str
    platform: str = "extension"
    location: str = ""
    fields_filled_count: int = 0
    notes: str = ""


@router.get("/bundle")
def get_autofill_bundle(db: DbSession) -> dict[str, Any]:
    """Return full verified profile, answer policies, and taxonomy in a single payload."""
    vp = verified_profile(db)
    policies = db.query(AnswerPolicy).all()

    profile_data = {
        "contact": vp.contact,
        "full_name": vp.full_name,
        "facts": [{"category": f.category, "data": f.data} for f in vp.facts],
    }

    now = datetime.now(UTC)
    ordered_policies = sorted(policies, key=lambda p: (0 if (p.scope or "global") != "global" else 1))
    vault_data: dict[str, dict[str, Any]] = {}
    for p in ordered_policies:
        if p.expires_at is not None:
            exp = p.expires_at if p.expires_at.tzinfo else p.expires_at.replace(tzinfo=UTC)
            if exp <= now:
                continue
        canon = _canonical_key(p.key)
        is_sensitive = bool(p.sensitive) or canon in SENSITIVE_KEYS or canon in ALWAYS_HIGH_SENSITIVITY
        source_low = (p.source or "").strip().lower()
        if is_sensitive and canon not in TIER1_BOILERPLATE_KEYS and source_low not in {"user", "policy"}:
            continue
        vault_data[p.key] = {
            "value": p.value,
            "scope": p.scope,
            "confidence": p.confidence,
            "sensitive": is_sensitive,
            "note": p.note,
        }

    return {
        "profile": profile_data,
        "vault": vault_data,
        "version": "1.0.0",
        "timestamp": vp.sha256,
    }


def _match_option(val: Any, options: list[str]) -> tuple[str | None, float]:
    """Match a resolved value against available multiple-choice options."""
    if val is None or not options:
        return None, 1.0
    exact = next((o for o in options if _normalize_option(o) == _normalize_option(str(val))), None)
    if exact is not None:
        return exact, 1.0
    best = _score_best_option(str(val), options)
    if best is not None:
        return best, 0.95
    return None, 0.0


@router.post("/evaluate", response_model=EvaluateFormOut)
def evaluate_form_fields(payload: EvaluateFormIn, db: DbSession) -> EvaluateFormOut:
    """Evaluate DOM fields extracted by the extension against verified profile, vault, and Truth Guard."""
    if len(payload.fields) > _MAX_EVALUATE_FIELDS:
        raise HTTPException(422, f"fields count exceeds maximum of {_MAX_EVALUATE_FIELDS}")

    raw_url = (payload.url or "").strip()
    if raw_url:
        parsed_url = urlparse(raw_url)
        if (
            parsed_url.scheme.lower() not in {"http", "https"}
            or not parsed_url.netloc
            or parsed_url.username
            or parsed_url.password
        ):
            raise HTTPException(422, "url must be a valid http(s) URL without embedded credentials")

    vp = verified_profile(db)
    portal = match_portal_for_url(raw_url) if raw_url else None
    effective_platform = payload.platform
    if (not effective_platform or effective_platform == "generic") and raw_url:
        effective_platform = portal.ats_platform if portal is not None else detect_platform(raw_url)

    scopes: list[str] = []
    if effective_platform and effective_platform != "generic":
        scopes.append(effective_platform)
    if portal is not None:
        scopes.append(f"{portal.ats_platform}:{portal.portal_key}")
        scopes.append(f"portal:{portal.portal_key}")

    vault = load_vault(db, scopes) if scopes else load_vault(db)
    contact = vp.contact or {}

    answers: list[EvaluatedFieldOut] = []
    answer_map: dict[str, Any] = {}
    label_map: dict[str, str] = {}
    field_specs: list[tuple[FieldDescriptorIn, str, str]] = []

    for idx, f in enumerate(payload.fields):
        label = (f.label or f.name or f.id or "").strip()
        probe = " ".join(part for part in (f.label, f.name, f.id) if part).strip()
        canonical_key = shared_answer_key(label) or shared_answer_key(probe)
        if not canonical_key and probe:
            cat = catalog_classify(label) or catalog_classify(probe)
            if cat:
                canonical_key = cat.get("canonical_key")
        legal_key = classify_legal_screening_key(probe)
        if legal_key and (not canonical_key or canonical_key in _CONSENT_FALLBACK_KEYS):
            canonical_key = legal_key

        low = probe.lower()
        val: Any = None
        source = "unmatched"
        conf = 0.0
        ctype_low = (f.control_type or "").strip().lower()
        is_text_contact = ctype_low in _TEXT_CONTACT_CONTROL_TYPES
        is_third_party = bool(_NON_CANDIDATE_CONTEXT_RE.search(low))
        is_comm_preference = bool(_NON_CONTACT_COMMUNICATION_RE.search(low))
        is_sensitive = bool(
            is_sensitive_legal_topic(probe)
            or legal_key
            or (canonical_key and canonical_key.strip().lower() in SENSITIVE_KEYS)
        )

        if ctype_low == "file":
            source = "file_input_skipped"
        elif is_text_contact and not is_third_party and ("first name" in low or low == "first" or f.name in {"firstName", "first_name"}):
            if contact.get("first_name"):
                val = contact["first_name"]
                source = "verified_profile:first_name"
                conf = 1.0
        elif is_text_contact and not is_third_party and ("last name" in low or low == "last" or f.name in {"lastName", "last_name"}):
            if contact.get("last_name"):
                val = contact["last_name"]
                source = "verified_profile:last_name"
                conf = 1.0
        elif is_text_contact and not is_third_party and (low in {"name", "full name", "your name"} or "full name" in low):
            if vp.full_name:
                val = vp.full_name
                source = "verified_profile:full_name"
                conf = 1.0
        elif is_text_contact and not is_third_party and not is_comm_preference and "email" in low:
            if contact.get("email"):
                val = contact["email"]
                source = "verified_profile:email"
                conf = 1.0
        elif is_text_contact and not is_third_party and not is_comm_preference and ("phone" in low or "mobile" in low):
            if contact.get("phone"):
                val = contact["phone"]
                source = "verified_profile:phone"
                conf = 1.0
        elif is_text_contact and not is_third_party and "linkedin" in low and (contact.get("linkedin_url") or contact.get("linkedin")):
            val = contact.get("linkedin_url") or contact.get("linkedin")
            source = "verified_profile:linkedin"
            conf = 1.0
        elif is_text_contact and not is_third_party and "github" in low and (contact.get("github_url") or contact.get("github")):
            val = contact.get("github_url") or contact.get("github")
            source = "verified_profile:github"
            conf = 1.0
        elif is_text_contact and not is_third_party and ("website" in low or "portfolio" in low) and (contact.get("website_url") or contact.get("website")):
            val = contact.get("website_url") or contact.get("website")
            source = "verified_profile:website"
            conf = 1.0

        if val is None and ctype_low != "file":
            for lookup_key in dict.fromkeys(k for k in (canonical_key, f.name, f.id) if k):
                norm_lookup = lookup_key.strip().lower()
                if norm_lookup in _SKIPPED_UPLOAD_KEYS:
                    continue
                if is_third_party and norm_lookup in _CANDIDATE_CONTACT_KEYS:
                    continue
                if is_sensitive and norm_lookup in _CONSENT_FALLBACK_KEYS:
                    continue
                resolved = vault.resolve(FieldRequest(key=lookup_key, sensitive=is_sensitive))
                if resolved.status == ResolutionStatus.RESOLVED:
                    val = resolved.value
                    source = f"answer_vault:{lookup_key}"
                    rec = vault.get(lookup_key)
                    conf = float(rec.confidence) if rec is not None else 1.0
                    break

        field_key = f.id or f.name or canonical_key or f"field_{idx}"
        field_specs.append((f, label, field_key))
        label_map[field_key] = label or field_key
        if val is not None:
            answer_map[field_key] = val
        answers.append(
            EvaluatedFieldOut(
                field_id=f.id or f.name,
                label=label,
                control_type=f.control_type,
                value=val,
                matched_option=None,
                source=source,
                confidence=conf,
                review_required=conf < 0.9,
            )
        )

    # Fail-closed Truth Guard audit & enforcement across all evaluated answers
    if answer_map and audit_form_answers(answer_map, vp, labels=label_map):
        sanitized, _corrections = enforce_answer_truthfulness(answer_map, vp, labels=label_map)
        for item, (_f, _lbl, fkey) in zip(answers, field_specs, strict=True):
            if fkey not in sanitized:
                item.value = None
                item.matched_option = None
                item.confidence = 0.0
                item.source = f"truth_guard:{item.source}"
                item.review_required = True
            elif sanitized[fkey] != item.value:
                item.value = sanitized[fkey]
                item.source = f"truth_guard:{item.source}"
                item.review_required = True

    matched_count = 0
    for item, (f, _lbl, _fkey) in zip(answers, field_specs, strict=True):
        if item.value is not None:
            if f.options:
                opt, opt_conf = _match_option(item.value, f.options)
                item.matched_option = opt
                if opt is None:
                    item.confidence = 0.0
                    item.review_required = True
                else:
                    item.confidence = min(item.confidence or 1.0, opt_conf)
                    item.review_required = item.review_required or (item.confidence < 0.9)
            if item.value is not None and (not f.options or item.matched_option is not None):
                matched_count += 1

    return EvaluateFormOut(
        url=raw_url,
        platform=effective_platform,
        fields_evaluated=len(payload.fields),
        fields_matched=matched_count,
        answers=answers,
    )


@router.post("/log-application")
def log_external_application(payload: LogApplicationIn, db: DbSession) -> dict[str, Any]:
    """Log an application completed through the extension into HunterXJob SQLite DB."""
    title = (payload.title or "").strip()
    company = (payload.company or "").strip()
    if not title or not company:
        raise HTTPException(422, "title and company must be non-empty")
    if payload.fields_filled_count < 0:
        raise HTTPException(422, "fields_filled_count must be non-negative")

    raw_url = (payload.url or "").strip()
    parsed = urlparse(raw_url)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
    ):
        raise HTTPException(422, "url must be a valid http(s) URL without embedded credentials")
    host = (parsed.hostname or parsed.netloc).lower()
    path = parsed.path.strip("/") or "applied"
    safe_path = re.sub(r"[^A-Za-z0-9._-]+", "_", path).strip("_") or "applied"
    normalized = f"{host}/{path}?{parsed.query}" if parsed.query else f"{host}/{path}"
    url_digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
    external_id = f"ext_{host}_{safe_path[:28]}_{url_digest}"
    cid = canonical_id("extension", host, external_id)

    # Check if job already exists
    job = db.execute(
        select(Job).where(Job.canonical_id == cid)
    ).scalar_one_or_none() or db.execute(
        select(Job).where(Job.source == "extension", Job.external_id == external_id)
    ).scalar_one_or_none()

    if not job:
        portal = match_portal_for_url(raw_url, company)
        effective_platform = payload.platform
        if (not effective_platform or effective_platform in {"generic", "extension"}) and raw_url:
            effective_platform = portal.ats_platform if portal is not None else detect_platform(raw_url)
        job = Job(
            source="extension",
            board=host,
            canonical_id=cid,
            external_id=external_id,
            title=title,
            company=company,
            location=(payload.location or "").strip(),
            url=raw_url,
            platform=effective_platform,
            stage=PipelineStage.confirmed.value,
        )
        fingerprint(job)
        db.add(job)
        db.flush()
        link_if_duplicate(db, job)

    app_row = db.execute(select(Application).where(Application.job_id == job.id)).scalar_one_or_none()
    already_logged = app_row is not None
    if not app_row:
        app_row = Application(
            job_id=job.id,
            stage=PipelineStage.confirmed.value,
            mode="extension_autofill",
            confirmation_json=json.dumps({
                "logged_by": "hunterx_extension",
                "fields_filled": payload.fields_filled_count,
                "notes": payload.notes,
            }),
        )
        db.add(app_row)

    db.commit()
    return {
        "status": "logged",
        "job_id": job.id,
        "application_id": app_row.id,
        "already_logged": already_logged,
    }
