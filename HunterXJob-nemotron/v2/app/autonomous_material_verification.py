"""Deterministic material claims verification and Truth Guard inspector.

Ensures every claim, achievement bullet, skill, and statement in generated materials
(résumés, cover letters) maps 100% to verified candidate facts and passes Truth Guard
structural and textual checks. Computes deterministic SHA-256 digests and guards
against path traversal or hallucinated/drifted claims.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.materials import JobContext, build_cover_letter, build_resume
from app.models import Job
from app.profile import VerifiedProfile, verified_profile
from app.truth_guard import check_cover_letter, check_resume

AUTONOMOUS_MATERIAL_POLICY_VERSION = "hunterx-material-verification-v1"
MIN_AUTONOMOUS_CLAIM_CONFIDENCE = 0.90


def _default_artifact_dir() -> str:
    return get_settings().artifact_dir


def _resolve_job_dir(job_id: str, artifact_dir: str | Path | None = None) -> Path:
    if not job_id or "/" in job_id or "\\" in job_id or ".." in job_id or "\x00" in job_id:
        raise ValueError("Invalid job_id")
    base_dir = Path(artifact_dir if artifact_dir is not None else _default_artifact_dir()).resolve()
    raw_dir = base_dir / f"job_{job_id}"
    if raw_dir.is_symlink():
        raise ValueError("Invalid job_id")
    out_dir = raw_dir.resolve()
    if not out_dir.is_relative_to(base_dir) or out_dir == base_dir:
        raise ValueError("Invalid job_id")
    return out_dir


def text_sha256(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def canonical_json_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_resume_artifact(job_id: str, artifact_dir: str | Path | None = None) -> dict[str, Any]:
    out_dir = _resolve_job_dir(job_id, artifact_dir)
    pdf_path = out_dir / "tailored_resume.pdf"
    if not pdf_path.is_symlink() and pdf_path.is_file() and pdf_path.resolve().is_relative_to(out_dir):
        stat = pdf_path.stat()
        return {
            "status": "verified",
            "exists": True,
            "filename": pdf_path.name,
            "path": str(pdf_path),
            "size_bytes": stat.st_size,
            "sha256": file_sha256(pdf_path),
        }
    return {
        "status": "not_generated",
        "exists": False,
        "filename": "tailored_resume.pdf",
        "path": str(pdf_path),
        "size_bytes": 0,
        "sha256": None,
    }


def verify_job_materials_claims(
    db: Session,
    job: Job,
    profile: VerifiedProfile | None = None,
    artifact_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Inspects all claims generated for this job and validates against candidate truth facts."""
    if profile is None:
        profile = verified_profile(db)

    job_ctx = JobContext(
        title=job.title or "",
        company=job.company or "",
        location=job.location or "",
        description=job.description or "",
    )

    resume_doc = build_resume(profile, job_ctx)
    cover_letter_doc = build_cover_letter(profile, job_ctx, resume_doc)

    verified_claims: list[dict[str, Any]] = []
    unsupported_claims: list[dict[str, Any]] = []

    facts_by_key = {fact.key: fact for fact in profile.facts}
    target = f"the {job.title or ''} position" + (f" at {job.company}" if job.company else "")
    allowed_boilerplate = {
        f"I am applying for {target}.",
        f"Thank you for considering my application. I would welcome the chance to discuss {target}.",
    }

    for p_idx, para in enumerate(cover_letter_doc.get("paragraphs", [])):
        para_text = para.get("text", "")
        fact_keys = para.get("facts", [])
        if not fact_keys:
            if para_text.strip() in allowed_boilerplate:
                verified_claims.append({
                    "source": "cover_letter",
                    "section": f"Paragraph {p_idx + 1}",
                    "text": para_text,
                    "fact_key": "common:courtesy_closing",
                    "fact_quote": "Standard polite applicant communication",
                    "confidence": 1.0,
                    "status": "verified",
                })
            else:
                unsupported_claims.append({
                    "source": "cover_letter",
                    "section": f"Paragraph {p_idx + 1}",
                    "text": para_text,
                    "fact_key": "",
                    "reason": "Cover letter paragraph has no verified fact keys",
                })
            continue

        for fk in fact_keys:
            if fk in facts_by_key:
                fact = facts_by_key[fk]
                quote = fact.data.get("text") or fact.data.get("name") or str(fact.data)
                verified_claims.append({
                    "source": "cover_letter",
                    "section": f"Paragraph {p_idx + 1}",
                    "text": para_text,
                    "fact_key": fk,
                    "fact_quote": quote,
                    "confidence": 1.0,
                    "status": "verified",
                })
            else:
                unsupported_claims.append({
                    "source": "cover_letter",
                    "section": f"Paragraph {p_idx + 1}",
                    "text": para_text,
                    "fact_key": fk,
                    "reason": f"Fact key '{fk}' not found in candidate verified profile",
                })

    for entry in resume_doc.get("experience", []):
        emp = entry.get("employer", "")
        role = entry.get("title", "")
        for bullet in entry.get("bullets", []):
            fk = bullet.get("fact", "")
            b_text = bullet.get("text", "")
            if fk in facts_by_key:
                fact = facts_by_key[fk]
                verified_claims.append({
                    "source": "resume",
                    "section": f"{role} at {emp}",
                    "text": b_text,
                    "fact_key": fk,
                    "fact_quote": fact.data.get("text", ""),
                    "confidence": 1.0,
                    "status": "verified",
                })
            else:
                unsupported_claims.append({
                    "source": "resume",
                    "section": f"{role} at {emp}",
                    "text": b_text,
                    "fact_key": fk,
                    "reason": f"Fact key '{fk}' missing from verified profile",
                })

    for violation in check_resume(resume_doc, profile):
        unsupported_claims.append({
            "source": "resume",
            "section": "truth_guard",
            "text": "",
            "fact_key": "truth_guard",
            "reason": violation,
        })

    for violation in check_cover_letter(cover_letter_doc, profile, job_description=job_ctx.text):
        unsupported_claims.append({
            "source": "cover_letter",
            "section": "truth_guard",
            "text": "",
            "fact_key": "truth_guard",
            "reason": violation,
        })

    resume_artifact = inspect_resume_artifact(job.id, artifact_dir)

    all_verified = len(unsupported_claims) == 0 and len(verified_claims) > 0
    verification_status = "verified" if all_verified else ("needs_review" if unsupported_claims else "unverified")

    material_payload = {
        "job_id": job.id,
        "company": job.company,
        "title": job.title,
        "resume": resume_doc,
        "cover_letter": cover_letter_doc,
    }

    return {
        "job_id": job.id,
        "company": job.company,
        "title": job.title,
        "status": verification_status,
        "truth_grounded": all_verified,
        "claims_total": len(verified_claims) + len(unsupported_claims),
        "verified_count": len(verified_claims),
        "unsupported_count": len(unsupported_claims),
        "verified_claims": verified_claims,
        "unsupported_claims": unsupported_claims,
        "resume_artifact": resume_artifact,
        "material_hash": canonical_json_sha256(material_payload),
        "policy_version": AUTONOMOUS_MATERIAL_POLICY_VERSION,
        "profile_facts_grounding_rate": 1.0 if not unsupported_claims else (
            len(verified_claims) / (len(verified_claims) + len(unsupported_claims))
        ),
    }
