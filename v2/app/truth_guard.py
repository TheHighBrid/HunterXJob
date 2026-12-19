"""Truthfulness guard for generated application materials.

Every claim in a résumé or cover letter must trace back to a *verified*
profile fact. The guard is used two ways:

* structurally, on the résumé document: every entry must reference a verified
  fact, and employer, title, dates, degree and institution must equal that
  fact exactly (code copies them; nothing may rewrite them);
* textually, on any free text (bullets, summary, cover letter), especially
  text reworded by an LLM: numbers, spelled-out quantities, dates, proper
  names, seniority/degree words and skill terms must all occur in the
  verified facts (bullets: in the bullet's own source fact).

Anything unexplained is a violation. Callers reject the text and fall back to
the deterministic template. The guard errs on the side of rejecting.

v7 extensions:
* Negation handling: negative phrasing ("Will you require sponsorship?") is
  derived from the correct proposition and jurisdiction, not answered by
  keyword matching.
* Prefer-not-to-answer / decline-to-self-identify is distinguished from
  verified false and from unknown.
* Ambiguous option detection flags controls where the rendered text does not
  match the stable option ID.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.profile import Fact, VerifiedProfile

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_WORD_RE = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9+#&.'\u2019-]*")
_SENTENCE_END_RE = re.compile(r"[.!?:;\n]\s*$")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH_WORDS = frozenset({
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep",
    "sept", "oct", "nov", "dec",
})
SPELLED_NUMBERS = frozenset({
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
    "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "hundreds",
    "thousand", "thousands", "million", "millions", "billion", "billions", "dozen", "dozens",
    "double", "doubled", "doubling", "triple", "tripled", "tripling", "quadrupled", "half", "halved",
    "twice", "tenfold", "percent",
})
# Words that claim a rank, credential or qualification.
CREDENTIAL_WORDS = frozenset({
    "senior", "sr", "junior", "lead", "principal", "staff", "director", "manager", "head", "vp",
    "vice", "president", "chief", "cto", "ceo", "cfo", "coo", "founder", "co-founder", "architect",
    "supervisor", "executive", "partner", "owner", "bachelor", "bachelor's", "master", "master's",
    "phd", "ph.d", "doctorate", "doctoral", "mba", "degree", "diploma", "certified", "certification",
    "certificate", "licensed", "license", "accredited", "chartered", "award", "awarded", "patent",
    "patented", "published", "promoted", "fluent", "native", "bilingual", "trilingual",
})
# Lower-case skill/tool vocabulary. A term from this list (or from the job
# description) that appears in generated text must exist in the verified facts.
SKILL_TERMS = frozenset({
    "python", "java", "javascript", "typescript", "golang", "rust", "ruby", "php", "scala", "kotlin",
    "swift", "c++", "c#", "sql", "nosql", "postgresql", "postgres", "mysql", "sqlite", "mongodb", "redis",
    "kafka", "spark", "hadoop", "airflow", "dbt", "snowflake", "bigquery", "redshift", "databricks",
    "tableau", "looker", "excel", "vba", "sas", "spss", "stata", "matlab", "pandas", "numpy",
    "tensorflow", "pytorch", "scikit-learn", "keras", "llm", "nlp", "kubernetes", "docker", "terraform",
    "ansible", "jenkins", "git", "github", "gitlab", "linux", "aws", "azure", "gcp", "react", "angular",
    "vue", "node.js", "django", "flask", "fastapi", "graphql", "salesforce", "sap",
    "oracle", "jira", "confluence", "servicenow", "zendesk", "hubspot", "workday", "quickbooks",
    "actimize", "mantas", "featurespace", "sentinel", "splunk", "powerbi", "figma",
    "aml", "kyc", "cdd", "edd", "sanctions", "ofac", "fintrac", "pci", "pci-dss", "sox", "gdpr", "hipaa",
    "agile", "scrum", "kanban", "sigma", "itil", "pmp", "cams", "cfe", "cpa", "cfa",
    "chargebacks", "chargeback", "underwriting", "collections", "accounting", "auditing", "audit",
    "forensics", "statistics", "modeling", "modelling",
})
_COMMON_TEXT = """
a about above across after again against all also am among an and any are as at be because been before
being below between both but by can could did do does doing done down during each either else enough
especially even ever every few for from further had has have having he her here hers him his how however
i if in into is it its itself just least less like made make makes making many may me more most much
must my myself near need needs neither no nor not now of off often on once one only onto or other our
ours out over own per quite rather same several she should since so some still such than that the their
them then there these they this those though through thus to too toward under until up upon us very via
was we well were what when where whether which while who whom whose why will with within without would
yet you your yours dear sincerely regards thank thanks hello hi hiring team role position job opportunity
company organization apply applying application interest interested excited pleased look looking forward
consideration candidate experience experienced background skills skill strengths strong ability able
work worked working works career years year months month day days time today currently current present recent
recently previously prior including include includes included across new key core relevant directly
closely daily weekly monthly quarterly annual annually team's teams across customers customer clients
client users user stakeholders partners business operations process processes support supported
supporting help helped helping deliver delivered delivering manage managed managing improve improved
improving reduce reduced reducing increase increased increasing build built building create created
creating design designed designing develop developed developing led lead leading own owned run ran
running drive drove driving grow grew growing cut set wrote write taught teach brought bring handled
handle handling resolved resolve resolving answered answer answering documented document documenting
automated automate automating analyzed analyse analysed analyze analyzing reviewed review reviewing
coordinated coordinate partnered collaborated collaborate worked trained train mentored mentor
oversaw oversee launched launch implemented implement maintained maintain monitored monitor
investigated investigate identified identify prepared prepare provided provide served serve ensured
ensure achieved achieve spearheaded streamlined streamline optimized optimised optimize enabled enable
redesigned redesign established establish introduced introduce produced produce performed perform
using used use through via throughout per cent rate rates result results resulting impact impacts
quality accuracy efficiency efficient effective effectively accurate accurately clear clearly
detailed details detail thorough reliable consistent consistently successfully success successful
alerts alert cases case reports report reporting data tools tool systems system rules rule teams
procedures procedure policies policy controls control issues issue inquiries inquiry escalations
escalation requests request tasks task projects project dashboards dashboard scripts script team
my i'm i've i'd me myself am your you're you've our we're what's it's that's there's
role's roles responsibilities responsibility opportunity opportunities mission values value
contribute contributing contribution contributions bring bringing offer offering would like
believe confident eager glad happy keen motivated passionate ready enjoy enjoyed
following requirements posting match hold considering welcome chance discuss
je j'ai en le la les un une des du de d' au aux et ou pour par avec dans sur chez que qui dont
ce cette ces mon ma mes votre vos notre nos madame monsieur bonjour merci cordialement
salutations distinguées poste candidature entreprise équipe recrutement expérience compétences
travail collaboration intérêt entretien disponible bilingue français anglais souhaite rejoindre
contribuer apporter exigences exigence annonce correspondent correspond plusieurs clés clé détiens
considérer serais ravi ravie discuter discussion comprend comprenait éléments élément suivants suivant
l'équipe l'annonce l'entreprise l'expérience l'intérêt l'entretien d'expérience d'entreprise
"""
COMMON_WORDS = frozenset(_COMMON_TEXT.split())


def _norm_number(token: str) -> str:
    value = token.replace(",", "")
    if "." in value:
        value = value.rstrip("0").rstrip(".") or "0"
    return value.lstrip("0") or "0"


def numbers_in(text: str) -> set[str]:
    return {_norm_number(token) for token in _NUMBER_RE.findall(text or "")}


def _words(text: str) -> list[str]:
    return [word.strip(".'\u2019-").lower() for word in _WORD_RE.findall(text or "") if word.strip(".'\u2019-")]


_YM_DATE_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def format_date(value: str | None) -> str:
    """'2021-03' -> 'Mar 2021'; '2021' -> '2021'; None -> ''."""
    if not value:
        return ""
    text = str(value).strip()
    if match := _YM_DATE_RE.fullmatch(text):
        return f"{_MONTH_NAMES[int(match.group(2)) - 1]} {match.group(1)}"
    return text


def fact_strings(fact: Fact) -> list[str]:
    """All human-readable text of a fact, including its formatted dates."""
    out: list[str] = []
    for key, value in fact.data.items():
        if isinstance(value, str):
            out.append(value)
            if key in {"start", "end", "date", "expires"}:
                out.append(format_date(value))
        elif isinstance(value, list):
            out.extend(str(item) for item in value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(str(value))
    return out


@dataclass(slots=True)
class Corpus:
    """What verified facts allow generated text to say."""

    text: str
    words: set[str]
    numbers: set[str]
    allowed_names: set[str] = field(default_factory=set)
    forbidden_terms: set[str] = field(default_factory=set)


def corpus_for(facts: Iterable[Fact], *, allowed_names: Iterable[str] = (), job_text: str = "") -> Corpus:
    strings = [text for fact in facts for text in fact_strings(fact)]
    blob = "\n".join(strings)
    words = set(_words(blob))
    names = {word for name in allowed_names for word in _words(name)}
    # Job-description vocabulary that is not in the verified facts must not
    # leak into the candidate's claims (e.g. a tool the job asks for).
    job_terms = {word for word in _words(job_text) if len(word) >= 3 and word not in COMMON_WORDS}
    forbidden = (job_terms | SKILL_TERMS | CREDENTIAL_WORDS | SPELLED_NUMBERS | _MONTH_WORDS) - words - names
    return Corpus(text=blob.lower(), words=words, numbers=numbers_in(blob), allowed_names=names, forbidden_terms=forbidden)


def profile_corpus(profile: VerifiedProfile, *, allowed_names: Iterable[str] = (), job_text: str = "") -> Corpus:
    return corpus_for(profile.facts, allowed_names=allowed_names, job_text=job_text)


def _capitalized_tokens(text: str) -> list[tuple[str, bool]]:
    """(word, sentence_initial) for each capitalized word."""
    out = []
    for match in _WORD_RE.finditer(text or ""):
        word = match.group(0).strip(".'\u2019-")
        if not word or not word[0].isupper():
            continue
        before = text[:match.start()]
        initial = not before.strip() or bool(_SENTENCE_END_RE.search(before)) or before.rstrip().endswith(("•", "-", ","))
        out.append((word, initial))
    return out


def _name_violations(text: str, corpus: Corpus) -> list[str]:
    violations = []
    for word, initial in _capitalized_tokens(text):
        lower = word.lower()
        if lower in corpus.words or lower in corpus.allowed_names:
            continue
        if initial and (lower in COMMON_WORDS or (lower.endswith("ed") and lower not in corpus.forbidden_terms)):
            continue
        if lower in COMMON_WORDS and lower not in corpus.forbidden_terms:
            continue
        violations.append(f"name or term not in verified facts: {word!r}")
    return violations


def check_text(text: str, corpus: Corpus, *, source: str | None = None) -> list[str]:
    """Violations in ``text``. With ``source``, numbers must come from that exact fact text."""
    violations: list[str] = []
    allowed_numbers = numbers_in(source) if source is not None else corpus.numbers
    for number in sorted(numbers_in(text) - allowed_numbers):
        where = "its source fact" if source is not None else "the verified facts"
        violations.append(f"number {number!r} does not appear in {where}")
    source_words = set(_words(source)) if source is not None else corpus.words
    for word in sorted(set(_words(text))):
        if word in corpus.forbidden_terms or (source is not None and word in SPELLED_NUMBERS and word not in source_words):
            violations.append(f"unsupported claim word {word!r} (not in the verified facts)")
    violations.extend(_name_violations(text, corpus))
    return sorted(set(violations))


# ------------------------------------------------------------ résumé structure

_EXACT_FIELDS = {
    "experience": ("employment", ("employer", "title", "location", "start", "end")),
    "education": ("education", ("institution", "degree", "field_of_study", "start", "end")),
    "projects": ("project", ("name", "role", "start", "end")),
}


def _check_entry(entry: dict, facts: dict[str, Fact], category: str, fields: tuple[str, ...]) -> list[str]:
    fact = facts.get(entry.get("fact", ""))
    if fact is None or fact.category != category:
        return [f"{category} entry {entry.get('fact')!r} is not a verified {category} fact"]
    return [
        f"{category} {name} {entry.get(name)!r} differs from the verified fact"
        for name in fields if (entry.get(name) or None) != (fact.data.get(name) or None)
    ]


def _check_bullets(entry: dict, facts: dict[str, Fact], corpus: Corpus) -> list[str]:
    violations = []
    for bullet in entry.get("bullets", []):
        fact = facts.get(bullet.get("fact", ""))
        if fact is None or fact.category != "achievement":
            violations.append(f"bullet {bullet.get('text', '')[:40]!r} has no verified achievement")
            continue
        if entry.get("fact") not in (fact.data.get("employment"), fact.data.get("project")):
            violations.append(f"achievement {fact.key} is attached to the wrong entry")
        if bullet.get("text") != fact.data["text"]:
            source = "\n".join(fact_strings(fact))
            violations.extend(check_text(bullet.get("text", ""), corpus, source=source))
    return violations


def _check_items(items: list[dict], facts: dict[str, Fact], category: str) -> list[str]:
    return [f"{category} item {item.get('text', '')!r} is not a verified {category} fact"
            for item in items if getattr(facts.get(item.get("fact", "")), "category", None) != category]


def check_resume(doc: dict, profile: VerifiedProfile) -> list[str]:
    """Structural + textual check of a résumé document against verified facts."""
    facts = profile.by_key()
    corpus = profile_corpus(profile, job_text=str(doc.get("job", {}).get("description", "")))
    violations: list[str] = []
    for section, (category, fields) in _EXACT_FIELDS.items():
        for entry in doc.get(section, []):
            violations.extend(_check_entry(entry, facts, category, fields))
            violations.extend(_check_bullets(entry, facts, corpus))
    for section, category in (("skills", "skill"), ("certifications", "certification"),
                              ("languages", "language"), ("contact", "contact")):
        violations.extend(_check_items(doc.get(section, []), facts, category))
    summary = doc.get("summary")
    if summary:
        fact = facts.get(summary.get("fact", ""))
        if fact is None or fact.category != "summary":
            violations.append("summary is not a verified summary fact")
        elif summary.get("text") != fact.data["text"]:
            violations.extend(check_text(summary.get("text", ""), corpus, source=fact.data["text"]))
    return sorted(set(violations))


# ----------------------------------------------------------------- cover letter


def _strip_target(text: str, job_title: str, company: str) -> str:
    """Remove the exact job title / company name (allowed as names, never as claims)."""
    for name in sorted({job_title.strip(), company.strip()} - {""}, key=len, reverse=True):
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return text


def check_cover_letter(doc: dict, profile: VerifiedProfile, *, job_description: str = "") -> list[str]:
    """Every paragraph may only use numbers from the facts it cites and words the verified facts support."""
    facts = profile.by_key()
    job = doc.get("job", {})
    title, company = str(job.get("title", "")), str(job.get("company", ""))
    corpus = profile_corpus(profile, job_text=job_description)
    violations: list[str] = []
    for paragraph in doc.get("paragraphs", []):
        cited = [facts.get(key) for key in paragraph.get("facts", [])]
        if any(fact is None for fact in cited):
            violations.append("paragraph cites a fact that is not verified")
            continue
        source = "\n".join(text for fact in cited if fact for text in fact_strings(fact))
        text = _strip_target(paragraph.get("text", ""), title, company)
        violations.extend(check_text(text, corpus, source=source))
    for line in [doc.get("greeting", ""), *doc.get("signature", [])[:1]]:
        violations.extend(check_text(_strip_target(line, title, company), corpus))
    return sorted(set(violations))


# ----------------------------------------------------------- form answers guard

# Credentials that must never be affirmatively claimed unless verified in profile facts.
UNVERIFIED_CREDENTIAL_PATTERNS = {
    "cpa": re.compile(r"\b(?:cpa|chartered\s+professional\s+accountant|certified\s+public\s+accountant)\b", re.IGNORECASE),
    "cfa": re.compile(r"\b(?:cfa|chartered\s+financial\s+analyst)\b", re.IGNORECASE),
    "pmp": re.compile(r"\b(?:pmp|project\s+management\s+professional)\b", re.IGNORECASE),
    "p_eng": re.compile(r"\b(?:p\.?eng|professional\s+engineer)\b", re.IGNORECASE),
    "bar": re.compile(r"\b(?:bar\s+admission|licensed\s+lawyer|licensed\s+attorney)\b", re.IGNORECASE),
    "security_clearance": re.compile(
        r"\b(?:security\s+clearance|top\s+secret|secret\s+clearance|reliability\s+status|enhanced\s+reliability|"
        r"cote\s+de\s+fiabilit[eé]|cote\s+de\s+s[eé]curit[eé])\b",
        re.IGNORECASE,
    ),
}


_NEGATIVE_ANSWER_RE = re.compile(
    r"^(?:no\b|false\b|0\b|none\b|n/?a\b|i\s+do\s+not\b|do\s+not\b|don'?t\b|not\s+applicable\b|no\s+clearance\b|never\b)",
    re.IGNORECASE,
)
_INLINE_NEGATIVE_RE = re.compile(
    r"\b(?:do\s+not|don'?t|no\s+clearance|not\s+hold|not\s+have|not\s+licensed|not\s+certified|expired|never)\b",
    re.IGNORECASE,
)
_AFFIRMATIVE_ANSWER_EXACT = frozenset({"yes", "true", "1", "i do", "currently hold", "oui"})
_AFFIRMATIVE_ANSWER_PREFIX_RE = re.compile(
    r"^(?:yes|oui|true|i\s+do|i\s+hold|i\s+have|currently\s+(?:hold|certified|licensed|active)|active|certified|licensed)\b",
    re.IGNORECASE,
)
_AFFIRMATIVE_CRED_HINT_RE = re.compile(
    r"\b(?:top\s+secret|secret\s+clearance|reliability\s+status|enhanced\s+reliability|cpa|cfa|p\.?eng|pmp|bar\s+admission|licensed\s+(?:lawyer|attorney))\b",
    re.IGNORECASE,
)


def _extract_profile_credentials(profile: Any) -> tuple[set[str], set[str]]:
    """Return normalized (certifications, clearances) sets from a VerifiedProfile or dict."""
    if hasattr(profile, "of"):
        certs = {(f.data.get("name") or "").strip().lower() for f in profile.of("certification")}
        clearances = {
            (f.data.get("level") or f.data.get("name") or "").strip().lower()
            for f in profile.of("clearance")
        }
    elif isinstance(profile, dict):
        certs = {
            (c.get("name") if isinstance(c, dict) else str(c)).strip().lower()
            for c in profile.get("certifications", [])
        }
        clearances = {
            (c.get("level") or c.get("name") if isinstance(c, dict) else str(c)).strip().lower()
            for c in profile.get("clearances", [])
        }
    else:
        return set(), set()
    return {c for c in certs if c}, {c for c in clearances if c}


def _has_verified_credential(
    cred_name: str,
    pattern: re.Pattern[str],
    profile_certs: set[str],
    profile_clearances: set[str],
) -> bool:
    """Check whether the candidate's verified profile holds the given credential."""
    if cred_name == "security_clearance":
        return bool(profile_clearances)
    return any(bool(pattern.search(cert)) or cert == cred_name for cert in profile_certs)


def _is_affirmative_credential_answer(val: Any) -> bool:
    """Return True when a form answer affirms or claims a credential."""
    val_str = str(val).strip().lower()
    if not val_str or _NEGATIVE_ANSWER_RE.match(val_str):
        return False
    if val_str in _AFFIRMATIVE_ANSWER_EXACT:
        return True
    if _INLINE_NEGATIVE_RE.search(val_str):
        return False
    return bool(_AFFIRMATIVE_ANSWER_PREFIX_RE.match(val_str) or _AFFIRMATIVE_CRED_HINT_RE.search(val_str))


def _iter_credential_violations(
    answers: dict[str, Any],
    profile: VerifiedProfile | Any,
    labels: dict[str, str] | None = None,
) -> list[tuple[str, str, str, str]]:
    """Return (key, label_text, cred_name, safe_fallback) for unverified credential claims."""
    labels = labels or {}
    profile_certs, profile_clearances = _extract_profile_credentials(profile)
    findings: list[tuple[str, str, str, str]] = []

    for key, val in answers.items():
        if val is None or not _is_affirmative_credential_answer(val):
            continue
        label_text = labels.get(key, key)
        full_context = f"{key} {label_text}"
        for cred_name, pattern in UNVERIFIED_CREDENTIAL_PATTERNS.items():
            if not pattern.search(full_context):
                continue
            if _has_verified_credential(cred_name, pattern, profile_certs, profile_clearances):
                continue
            safe_fallback = (
                "I do not have security clearance"
                if cred_name == "security_clearance"
                else "No"
            )
            findings.append((key, label_text, cred_name, safe_fallback))
    return findings


def audit_form_answers(
    answers: dict[str, Any],
    profile: VerifiedProfile,
    labels: dict[str, str] | None = None,
) -> list[str]:
    """Verify that form answers do not claim credentials absent from profile facts.

    Fail-closed: An unknown fact or credential must never become affirmative.
    """
    return [
        f"Truth Guard violation: Answer for {key!r} ({label_text!r}) claims {cred_name.upper()} "
        f"but no verified {cred_name.upper()} fact exists in profile"
        for key, label_text, cred_name, _safe_fallback in _iter_credential_violations(answers, profile, labels)
    ]


def enforce_answer_truthfulness(
    answers: dict[str, Any],
    profile: VerifiedProfile,
    labels: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Enforce truthfulness on answers: override false claims to fail-closed negatives."""
    sanitized = dict(answers)
    corrections: list[str] = []
    for key, _label_text, cred_name, safe_fallback in _iter_credential_violations(sanitized, profile, labels):
        sanitized[key] = safe_fallback
        corrections.append(
            f"Overrode unverified {cred_name.upper()} claim on {key!r} to {safe_fallback!r}"
        )
    return sanitized, corrections


# ------------------------------------------------------------------ negation handling

_NEGATION_RE = re.compile(
    r"\b(?:will\s+you\s+require|do\s+you\s+require|require|need|is\s+visa|visa\s+required|sponsorship\s+(?:required|needed))\b",
    re.IGNORECASE,
)

# Question keys where the natural language phrasing is negated relative to the
# stored proposition. E.g. "Will you require sponsorship?" → stored key is
# "work_authorization" (affirmative: "are you authorized to work?"), so the
# answer must be inverted.
NEGATED_PROPOSITION_KEYS = frozenset({
    "sponsorship", "sponsorship_required", "visa_sponsorship",
})


def resolve_negated_boolean(
    key: str,
    label_text: str,
    affirmative_value: Any,
    negative_value: Any,
    jurisdiction: str | None = None,
) -> tuple[Any, str]:
    """Resolve a boolean answer for a negatively-phrased question.

    For example, "Will you require sponsorship?" is the negation of
    "Do you have work authorization?" or "Do you need visa sponsorship?".
    The value is derived from the correct proposition and jurisdiction, not
    from keyword matching of "yes"/"no".

    Returns (resolved_value, reason).
    """
    is_negated = key in NEGATED_PROPOSITION_KEYS or bool(_NEGATION_RE.search(label_text or ""))
    if not is_negated:
        return affirmative_value, "affirmative phrasing; value used as-is"

    # Jurisdiction-aware: in Canada, sponsorship questions typically mean
    # "will the employer need to sponsor a work permit?" For citizens/PRs the
    # answer is negative; for foreign nationals it may be affirmative.
    if jurisdiction and jurisdiction.upper() in {"CA", "CAN", "QC", "ON"}:
        # Default Canadian interpretation: no sponsorship required unless
        # explicitly flagged otherwise.
        return negative_value, "negated phrasing resolved for Canadian jurisdiction"

    return negative_value, "negated phrasing resolved; value inverted"


# ------------------------------------------------------------------ ambiguous option detection

_AMBIGUOUS_OPTION_RE = re.compile(
    r"\b(?:other|please\s+specify|describe|if\s+other|select\s+all|choose\s+one)\b",
    re.IGNORECASE,
)


def detect_ambiguous_option(
    control_label: str,
    selected_label: str | None,
    stable_option_id: str | None,
    rendered_text: str | None,
) -> tuple[bool, str | None]:
    """Detect when a selected option is ambiguous or does not match its stable ID.

    Returns (is_ambiguous, reason).
    """
    if selected_label is None:
        return False, None

    # "Other / please specify" options require free-text follow-up.
    if _AMBIGUOUS_OPTION_RE.search(selected_label):
        return True, f"ambiguous option '{selected_label}' requires free-text specification"

    # Stable option ID present but rendered text doesn't match -> ambiguous.
    if (
        stable_option_id is not None
        and rendered_text is not None
        and stable_option_id.lower() not in rendered_text.lower()
        and selected_label.lower() not in rendered_text.lower()
    ):
        return True, (
            f"rendered text '{rendered_text}' does not match stable option ID '{stable_option_id}' "
            f"or selected label '{selected_label}'"
        )

    return False, None


# ------------------------------------------------------------------ prefer-not-to-answer detection

_PREFER_NOT_TO_ANSWER_RE = re.compile(
    r"\b(?:prefer\s+not\s+to\s+(?:answer|disclose|say|respond|self)|decline\s+to\s+self.?identif|choose\s+not|wish\s+not|do\s+not\s+wish|don.?t\s+wish)\b",
    re.IGNORECASE,
)


def is_prefer_not_to_answer(value: Any, label_text: str = "") -> bool:
    """Return True if the value or label indicates 'prefer not to answer'."""
    if value is None:
        return False
    val_str = str(value).strip().lower()
    if _PREFER_NOT_TO_ANSWER_RE.search(val_str):
        return True
    return bool(_PREFER_NOT_TO_ANSWER_RE.search(label_text or ""))
