from __future__ import annotations

import hashlib
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.orm import Session

from app.models import Application, PipelineStage, SubmissionEvidence

CONFIRMATION_MARKERS = (
    "thank you for applying",
    "thanks for applying",
    "thank you for your application",
    "thank you for submitting",
    "application has been submitted",
    "application submitted",
    "successfully submitted",
    "we have received your application",
    "we've received your application",
    "we received your application",
    "your application was submitted",
    "your application has been received",
    "application received",
    "submission successful",
    "thank you for your interest",
    "thanks for your interest",
    "application confirmed",
    # French & Canadian Public Sector confirmation signals
    "merci d'avoir postulé",
    "votre candidature a été soumise",
    "candidature reçue",
    "votre demande a été soumise",
    "demande transmise avec succès",
    "nous avons bien reçu votre candidature",
    "votre demande d'emploi a été reçue",
)


_CONFIRMATION_PATH_SEGMENTS = frozenset({
    "confirmation",
    "confirmed",
    "thank-you",
    "thank_you",
    "thankyou",
    "thanks",
    "submitted",
    "application-submitted",
    "application_submitted",
    "application-success",
    "application_success",
})


def is_confirmation_url(url: str | None) -> bool:
    """Return True only when the URL path end or query explicitly indicates submission confirmation.

    Avoids false positives from company slugs or role titles containing words like
    ``success`` (e.g. ``customer-success-manager`` or ``/successfactors/jobs/101``).
    """
    if not url:
        return False
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return False
    segments = [seg.strip().lower() for seg in (parsed.path or "").split("/") if seg.strip()]
    if segments:
        last = segments[-1]
        if last in _CONFIRMATION_PATH_SEGMENTS or last == "success":
            return True
        if len(segments) >= 2 and segments[-2] in _CONFIRMATION_PATH_SEGMENTS:
            return True
    query = parse_qs(parsed.query or "", keep_blank_values=False)
    for key, values in query.items():
        k = key.strip().lower()
        vals = {v.strip().lower() for v in values}
        if k == "status" and vals & {"submitted", "confirmed", "success"}:
            return True
        if k == "submitted" and vals & {"1", "true", "yes"}:
            return True
        if k == "confirmation" and (vals - {"0", "false", "no", ""}):
            return True
    return False


def payload_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def evidence_is_sufficient(*, confirmation_text: str | None, candidate_id: str | None, final_url: str | None) -> bool:
    text = (confirmation_text or "").lower()
    if candidate_id:
        return True
    if any(marker in text for marker in CONFIRMATION_MARKERS):
        return True
    return is_confirmation_url(final_url)


def record_evidence(
    db: Session,
    application: Application,
    *,
    kind: str,
    confirmation_text: str | None = None,
    candidate_id: str | None = None,
    final_url: str | None = None,
    screenshot_path: str | None = None,
    html_snapshot_path: str | None = None,
    payload: dict[str, Any] | None = None,
    adapter_name: str | None = None,
    adapter_version: str = "2.0.0",
    update_application: bool = True,
    allow_sufficient: bool = True,
) -> SubmissionEvidence:
    # Only a submission can ever count as confirmed; dry-run and materials
    # entries are ledger records, never proof that anything was sent.
    sufficient = (
        allow_sufficient
        and kind == "submission"
        and evidence_is_sufficient(
            confirmation_text=confirmation_text,
            candidate_id=candidate_id,
            final_url=final_url,
        )
    )
    row = SubmissionEvidence(
        application_id=application.id,
        kind=kind,
        sufficient=sufficient,
        final_url=final_url,
        confirmation_text=confirmation_text,
        candidate_id=candidate_id,
        screenshot_path=screenshot_path,
        html_snapshot_path=html_snapshot_path,
        payload_hash=payload_hash(payload or {}),
        adapter_name=adapter_name or application.adapter_name,
        adapter_version=adapter_version,
    )
    db.add(row)
    if update_application:
        _update_application(application, kind, sufficient, final_url, confirmation_text, candidate_id)
        db.add(application)
    db.commit()
    db.refresh(row)
    return row


def _update_application(application: Application, kind: str, sufficient: bool, final_url: str | None,
                        confirmation_text: str | None, candidate_id: str | None) -> None:
    application.confirmation_json = json.dumps({
        "kind": kind,
        "sufficient": sufficient,
        "final_url": final_url,
        "confirmation_text": confirmation_text,
        "candidate_id": candidate_id,
    })
    if kind == "submission":
        application.stage = PipelineStage.submitted.value if sufficient else PipelineStage.submission_uncertain.value
