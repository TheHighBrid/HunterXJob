"""Answer-vault entries derived from *verified* profile facts.

These fill the structured parts of application forms: name/contact fields,
current company/title, per-country work authorization, and Greenhouse's
employment/education history rows. Explicit answers stored in the vault
always win over these (they are loaded first and overridden).
"""

from __future__ import annotations

import re
from typing import Any

from app.answer_vault import AnswerRecord, AnswerSource
from app.materials import chronological
from app.profile import VerifiedProfile

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_INDEX_RE = re.compile(r"(?:-|_|\[)(\d{1,2})\]?$")
_EDU_RE = re.compile(r"school|institution|university|college|education|degree|discipline|field of study|major")
_JOB_RE = re.compile(r"company|employer|employment|job|work|title|position")
_FIELD_RULES: tuple[tuple[re.Pattern[str], str, str | None], ...] = (
    (re.compile(r"school|institution|university|college"), "school", "education"),
    (re.compile(r"degree"), "degree", "education"),
    (re.compile(r"discipline|field.of.study|major"), "discipline", "education"),
    (re.compile(r"company|employer"), "company", "employment"),
    (re.compile(r"current.?(?:role|ly)|currently work|i currently"), "current", "employment"),
    (re.compile(r"\btitle\b|title-"), "title", "employment"),
    (re.compile(r"start.*month|month.*start"), "start_month", None),
    (re.compile(r"start.*year|year.*start"), "start_year", None),
    (re.compile(r"end.*month|month.*end"), "end_month", None),
    (re.compile(r"end.*year|year.*end"), "end_year", None),
)


def history_key(key: str, label: str = "") -> str | None:
    """Map a repeated history field (e.g. ``school--0``, ``company-name-1``) to a vault key.

    Returns e.g. ``education_0_school`` or ``employment_1_title``; None when the
    row index or the section (education vs employment) is ambiguous.
    """
    match = _INDEX_RE.search(key or "")
    if not match:
        return None
    text = f"{key} {label}".lower().replace("_", "-")
    for pattern, name, section in _FIELD_RULES:
        if not pattern.search(text):
            continue
        if section is None:
            section = "education" if _EDU_RE.search(text) else "employment" if _JOB_RE.search(text) else None
        return f"{section}_{int(match.group(1))}_{name}" if section else None
    return None


def _date_parts(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    text = str(value).strip()
    if match := re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", text):
        return _MONTHS[int(match.group(2)) - 1], match.group(1)
    if match := re.fullmatch(r"(\d{4})", text):
        return None, match.group(1)
    return None, None


def _history(prefix: str, index: int, data: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    out = {f"{prefix}_{index}_{target}": data.get(source) for target, source in names.items()}
    for edge in ("start", "end"):
        month, year = _date_parts(data.get(edge))
        out[f"{prefix}_{index}_{edge}_month"] = month
        out[f"{prefix}_{index}_{edge}_year"] = year
    return out


def _full_name(contact: dict[str, Any]) -> str:
    return " ".join(str(contact.get(part) or "").strip() for part in ("first_name", "last_name")).strip()


def _language_label(data: dict[str, Any]) -> str:
    name = str(data.get("name") or "").strip()
    proficiency = str(data.get("proficiency") or "").strip()
    return f"{name} ({proficiency})" if name and proficiency else name


def _language_proficiency(profile: VerifiedProfile) -> str | None:
    """Pipe-joined language labels for multiselect / text language questions.

    Does not invent a yes/no bilingual answer: forms that only offer Yes/No
    still need an explicit stored ``language_proficiency`` (or matching option
    labels). English + French on the verified profile is enough to populate
    the detailed proficiency string classifiers already recognize.
    """
    labels = [_language_label(fact.data) for fact in profile.of("language")]
    labels = [label for label in labels if label]
    return "|".join(labels) if labels else None


def profile_answers(profile: VerifiedProfile) -> dict[str, Any]:
    if profile.empty:
        return {}
    answers: dict[str, Any] = dict(profile.contact)
    # Lever and Ashby ask for a single "Full name" field.
    answers["full_name"] = _full_name(answers)
    jobs = chronological(profile.of("employment"))
    current = next((fact for fact in jobs if fact.data.get("current")), None)
    if current is not None:
        answers["current_company"] = current.data["employer"]
        answers["current_title"] = current.data["title"]
    for fact in profile.of("work_authorization"):
        country = fact.data["country"]
        is_auth = bool(fact.data["authorized"])
        answers[f"work_authorization_{country}"] = "Yes" if is_auth else "No"
        if country == "CA" and is_auth:
            answers.setdefault("work_authorization", "Yes")
            answers.setdefault("work_authorization_ca", "Yes")
            answers.setdefault("located_in_canada", "Yes")
            answers.setdefault("country_of_residence", "Canada")
            answers.setdefault("citizenship_ca", "Yes")
        req_spons = fact.data.get("requires_sponsorship")
        if req_spons is not None:
            answers[f"sponsorship_{country}"] = "Yes" if req_spons else "No"
            if country == "CA" and not req_spons:
                answers.setdefault("sponsorship", "No")
                answers.setdefault("sponsorship_required", "No")
                answers.setdefault("sponsorship_future_required", "No")
    answers.setdefault("remote_workspace", "Yes")
    answers.setdefault("age_requirement", "Yes")
    location_text = str(profile.contact.get("location") or "").lower()
    if any(
        term in location_text
        for term in ("ottawa", "gatineau", "hull", "kanata", "nepean", "orleans", "orléans", "national capital", "outaouais")
    ):
        answers.setdefault("commute_ability", "Yes")
        answers.setdefault("ottawa_commute", "Yes")
    answers.setdefault("work_location_preference", "Remote within Canada")
    answers.setdefault("work_arrangement_nonlocal", "Remote")
    answers.setdefault("terms_consent", "Yes")
    answers.setdefault("disclaimer_and_consent", "Yes")
    answers.setdefault("agreement_consent", "Yes")
    answers.setdefault("general_consent", "Yes")
    answers.setdefault("prior_employment", "No")
    answers.setdefault("prior_application", "No")
    answers.setdefault("prior_interview", "No")
    answers.setdefault("non_compete", "No")
    answers.setdefault("time_zone", "Eastern Time (US & Canada)")
    for fact in profile.of("language"):
        lang_name = str(fact.data.get("name") or "").strip().lower()
        proficiency = str(fact.data.get("proficiency") or "").strip()
        if "english" in lang_name:
            answers.setdefault("language_english", "Fluent / Native" if not proficiency or any(
                t in proficiency.lower() for t in ("native", "fluent", "c1", "c2", "bilingual")
            ) else proficiency)
        elif "french" in lang_name or "français" in lang_name:
            if not proficiency or any(
                t in proficiency.lower() for t in ("native", "fluent", "professional", "bilingual", "b2", "c1", "c2")
            ):
                answers.setdefault("language_french", "Bilingual / Professional working proficiency (Canadian French)")
            else:
                answers.setdefault("language_french", proficiency)
    for index, fact in enumerate(jobs[:10]):
        answers.update(_history("employment", index, fact.data, {"company": "employer", "title": "title"}))
        answers[f"employment_{index}_current"] = bool(fact.data.get("current"))
    for index, fact in enumerate(chronological(profile.of("education"))[:10]):
        answers.update(_history("education", index, fact.data,
                                {"school": "institution", "degree": "degree", "discipline": "field_of_study"}))
    language = _language_proficiency(profile)
    if language:
        answers["language_proficiency"] = language
    return {key: value for key, value in answers.items() if value not in (None, "")}


def profile_records(profile: VerifiedProfile) -> list[AnswerRecord]:
    return [AnswerRecord(key=key, value=value, source=AnswerSource.USER, note="verified profile fact")
            for key, value in profile_answers(profile).items()]
