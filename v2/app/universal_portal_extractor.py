"""Track A WP-A2: universal portal extractor for Agora and arbitrary company portals.

Extracts read-only job postings from schema.org ``JobPosting`` JSON-LD with an
OpenGraph/semantic HTML fallback, and models semantic HTML form controls with
accessible labels, EN/FR locale, options, and validation constraints.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

import httpx

from app.form_engine import (
    AUTH_PATTERNS,
    LEGAL_PATTERNS,
    SENSITIVE_PATTERNS,
    ControlType,
    FormControl,
    detect_handoff,
    is_sensitive_legal_topic,
)
from app.greenhouse_form import FormFetchError, RealForm
from app.prior_employment import tag_prior_employer
from app.redirect_validator import (
    RedirectOriginError,
    extract_public_https_host,
    host_matches_domain,
    safe_https_get,
    validate_public_https_url,
)

MAX_PAGE_BYTES = 4_000_000
USER_AGENT = "Mozilla/5.0 (compatible; HunterXJob/2; read-only portal extraction)"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,79}$")
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_GENERIC_NAME_RE = re.compile(r"^(?:field|input|question|q|ctl|control)[_-]?\d+$", re.IGNORECASE)
_FRENCH_HINTS_RE = re.compile(
    r"\b(?:pr[eé]nom|nom|courriel|t[eé]l[eé]phone|curriculum|lettre|province|"
    r"ville|soumettre|candidature|emploi|poste|langue|comp[eé]tence|exp[eé]rience)\b",
    re.IGNORECASE,
)

AGORA_DOMAINS = ("agora.com", "agora.ca", "agora.io", "agoracareers.com")


@dataclass(slots=True)
class PortalPosting:
    external_id: str
    title: str
    company: str
    location: str
    url: str
    description: str
    remote: bool = False
    apply_url: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------ text / URL helpers


def _clean_html(value: str) -> str:
    text = html_lib.unescape(value or "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:p|li|h\d|div)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _safe_url(candidate: Any, fallback: str = "") -> str:
    for raw in (str(candidate or "").strip(), fallback):
        if not raw:
            continue
        try:
            validate_public_https_url(raw)
            return raw
        except RedirectOriginError:
            continue
    return ""


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")
    return slug or "field"


def _numeric(value: str) -> Any:
    raw = (value or "").strip()
    if not raw:
        return raw
    try:
        return int(raw)
    except ValueError:
        try:
            return float(raw)
        except ValueError:
            return raw


# ------------------------------------------------------------------ JSON-LD / OpenGraph


class _ScriptCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._buf: list[str] | None = None
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "script":
            ad = {k.lower(): (v or "") for k, v in attrs}
            if "ld+json" in ad.get("type", "").lower():
                self._buf = []
        elif tag.lower() in ("form", "input") and self._buf is not None:
            # Malformed script without close; ignore nested HTML tags.
            return

    def handle_data(self, data: str) -> None:
        if self._buf is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._buf is not None:
            self.scripts.append("".join(self._buf))
            self._buf = None


def _iter_jobposting_dicts(node: Any, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 8:
        return []
    found: list[dict[str, Any]] = []
    if isinstance(node, list):
        for item in node:
            found.extend(_iter_jobposting_dicts(item, depth + 1))
        return found
    if not isinstance(node, dict):
        return found
    node_type = node.get("@type")
    types = node_type if isinstance(node_type, list) else [node_type]
    if any(str(t).lower() == "jobposting" for t in types if t):
        found.append(node)
        return found
    if "@graph" in node:
        found.extend(_iter_jobposting_dicts(node["@graph"], depth + 1))
    for key in ("itemListElement", "item", "mainEntity"):
        if key in node:
            found.extend(_iter_jobposting_dicts(node[key], depth + 1))
    return found


def _extract_org_name(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("legalName") or "").strip()
    return str(value or "").strip()


def _extract_location(value: Any) -> str:
    locations = value if isinstance(value, list) else [value]
    parts: list[str] = []
    for loc in locations:
        if isinstance(loc, dict):
            address = loc.get("address") if isinstance(loc.get("address"), dict) else loc
            locality = str(address.get("addressLocality") or "").strip()
            region = str(address.get("addressRegion") or "").strip()
            country_raw = address.get("addressCountry")
            country = (
                str(country_raw.get("name") or "").strip()
                if isinstance(country_raw, dict)
                else str(country_raw or "").strip()
            )
            joined = ", ".join(p for p in (locality, region, country) if p)
            if joined:
                parts.append(joined)
            elif loc.get("name"):
                parts.append(str(loc.get("name")).strip())
        elif loc:
            parts.append(str(loc).strip())
    unique: list[str] = []
    for part in parts:
        if part and part not in unique:
            unique.append(part)
    return "; ".join(unique)


def _identifier_value(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("value") or value.get("@id") or "").strip()
    return str(value or "").strip()


def extract_jsonld_job_postings(html: str) -> list[dict[str, Any]]:
    """Return normalized schema.org JobPosting dicts found in JSON-LD scripts."""
    collector = _ScriptCollector()
    try:
        collector.feed(html or "")
        collector.close()
    except Exception:  # noqa: BLE001
        return []
    postings: list[dict[str, Any]] = []
    for raw_script in collector.scripts:
        text = raw_script.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            continue
        for node in _iter_jobposting_dicts(payload):
            title = str(node.get("title") or node.get("name") or "").strip()
            if not title:
                continue
            location = _extract_location(node.get("jobLocation"))
            if not location:
                location = _extract_location(node.get("applicantLocationRequirements"))
            description = _clean_html(str(node.get("description") or ""))
            job_location_type = str(node.get("jobLocationType") or "").lower()
            remote = bool(
                "telecommute" in job_location_type
                or "remote" in job_location_type
                or "remote" in location.lower()
            )
            employment = node.get("employmentType")
            if isinstance(employment, list):
                employment_type = ", ".join(str(item) for item in employment if item)
            else:
                employment_type = str(employment or "")
            identifier = _identifier_value(node.get("identifier"))
            url = str(node.get("url") or node.get("@id") or "").strip()
            postings.append(
                {
                    "title": title,
                    "company": _extract_org_name(node.get("hiringOrganization")),
                    "location": location,
                    "description": description,
                    "url": url,
                    "identifier": identifier,
                    "remote": remote,
                    "date_posted": str(node.get("datePosted") or ""),
                    "employment_type": employment_type,
                }
            )
    return postings


class _MetadataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title_parts: list[str] = []
        self.h1_parts: list[str] = []
        self._in_title = False
        self._h1_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta":
            key = (ad.get("property") or ad.get("name") or "").strip().lower()
            content = ad.get("content", "").strip()
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif t == "title":
            self._in_title = True
        elif t == "h1":
            self._h1_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "h1" and self._h1_depth > 0:
            self._h1_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._h1_depth > 0:
            self.h1_parts.append(data)


def extract_opengraph(html: str) -> dict[str, str]:
    """Extract normalized OpenGraph/meta fields from a portal page."""
    parser = _MetadataParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        return {}
    meta = parser.meta
    title_text = " ".join("".join(parser.title_parts).split())
    h1_text = " ".join("".join(parser.h1_parts).split())
    result: dict[str, str] = {}
    title = meta.get("og:title") or meta.get("twitter:title") or title_text
    description = meta.get("og:description") or meta.get("description") or meta.get("twitter:description")
    if title:
        result["title"] = title
    if description:
        result["description"] = description
    for key in ("url", "site_name", "locale", "type", "image"):
        value = meta.get(f"og:{key}")
        if value:
            result[key] = value
    if h1_text:
        result["h1"] = h1_text
    return result


def extract_portal_postings(
    html: str,
    *,
    base_url: str = "",
    source: str = "generic",
    default_company: str = "",
    default_title: str = "",
) -> list[PortalPosting]:
    """Normalize JSON-LD JobPostings (or OpenGraph fallback) into PortalPosting objects."""
    og = extract_opengraph(html)
    safe_base = _safe_url(base_url)
    locale = og.get("locale", "")
    jsonld = extract_jsonld_job_postings(html)
    postings: list[PortalPosting] = []
    if jsonld:
        for item in jsonld:
            url = _safe_url(item.get("url"), safe_base)
            if not url:
                continue
            identifier = item.get("identifier") or ""
            external_id = identifier or _external_id_from_url(url, item.get("title") or "")
            postings.append(
                PortalPosting(
                    external_id=external_id,
                    title=item["title"],
                    company=item.get("company") or default_company or og.get("site_name", ""),
                    location=item.get("location", ""),
                    url=url,
                    apply_url=url,
                    description=item.get("description", ""),
                    remote=bool(item.get("remote")),
                    metadata={
                        "source": source,
                        "date_posted": item.get("date_posted", ""),
                        "employment_type": item.get("employment_type", ""),
                        "locale": locale,
                    },
                )
            )
        return postings

    title = og.get("title") or default_title
    if not title:
        return []
    url = _safe_url(og.get("url"), safe_base)
    if not url:
        return []
    company = og.get("site_name") or default_company
    description = og.get("description", "")
    location = ""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html or "", flags=re.IGNORECASE | re.DOTALL)
    # Keep location empty unless structured markup provides it; avoid guessing PII/location.
    if not description and m:
        description = _clean_html(m.group(1))
    return [
        PortalPosting(
            external_id=_external_id_from_url(url, title),
            title=title,
            company=company,
            location=location,
            url=url,
            apply_url=url,
            description=description,
            remote="remote" in title.lower(),
            metadata={"source": source, "locale": locale},
        )
    ]


class _ExternalAnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, Any]] = []
        self._active: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in ("a", "button"):
            ad = {k.lower(): (v or "") for k, v in attrs}
            self._active.append({"attrs": ad, "text": []})

    def handle_data(self, data: str) -> None:
        for item in self._active:
            item["text"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("a", "button") and self._active:
            self.items.append(self._active.pop())

    def finish(self) -> None:
        while self._active:
            self.items.append(self._active.pop())


_EXTERNAL_TEXT_MARKERS = (
    "apply on company site",
    "apply on company website",
    "apply on employer site",
    "apply on the company site",
    "apply externally",
    "continue to company site",
)
_EXTERNAL_URL_ATTRS = ("data-external-url", "data-apply-url", "data-href", "href")


def find_external_apply_url(
    html: str,
    *,
    own_domains: tuple[str, ...],
) -> tuple[bool, str, str]:
    """Return ``(found, safe_url, platform)`` for an off-site/ATS apply control.

    Unsafe or internal URLs are reported as ``found=True, safe_url=""`` so the
    caller can fail closed with an external redirect handoff.
    """
    parser = _ExternalAnchorParser()
    try:
        parser.feed(html or "")
        parser.close()
        parser.finish()
    except Exception:  # noqa: BLE001
        return False, "", ""
    for item in parser.items:
        attrs = item["attrs"]
        text = " ".join("".join(item["text"]).split()).lower()
        marked_attr = False
        for key, value in attrs.items():
            val = str(value or "").strip().lower()
            if val in ("false", "0", "off", "no"):
                continue
            if "external" in key or "external" in val or val == "apply_external":
                marked_attr = True
                break
        marked_text = any(marker in text for marker in _EXTERNAL_TEXT_MARKERS)
        if not (marked_attr or marked_text):
            continue
        candidate = ""
        for attr in _EXTERNAL_URL_ATTRS:
            value = (attrs.get(attr) or "").strip()
            if value:
                candidate = value
                break
        if not candidate:
            return True, "", ""
        try:
            validate_public_https_url(candidate)
        except RedirectOriginError:
            return True, "", ""
        try:
            host = (urlparse(candidate).hostname or "").lower().rstrip(".")
        except ValueError:
            return True, "", ""
        if any(host_matches_domain(host, domain) for domain in own_domains):
            # A marker on an internal link still signals an off-site journey
            # when the link is explicitly flagged as external.
            if marked_attr and any("external" in key for key in attrs):
                return True, "", ""
            continue
        from app.adapter_runtime import detect_platform

        return True, candidate, detect_platform(candidate)
    return False, "", ""


def extract_company_from_html(html: str, extra_patterns: tuple[str, ...] = ()) -> str:
    """Best-effort company name from page metadata / common job header markup."""
    for pattern in extra_patterns:
        match = re.search(pattern, html or "", flags=re.IGNORECASE | re.DOTALL)
        if match:
            text = _clean_html(match.group(1))
            if text:
                return text
    og = extract_opengraph(html)
    if og.get("site_name"):
        return og["site_name"]
    postings = extract_jsonld_job_postings(html)
    if postings and postings[0].get("company"):
        return str(postings[0]["company"])
    return ""


def _external_id_from_url(url: str, title: str) -> str:
    path_parts = [p for p in urlparse(url).path.split("/") if p]
    if path_parts:
        candidate = path_parts[-1]
        if _SAFE_ID_RE.match(candidate):
            return candidate
    return hashlib.sha256(f"{url}:{title}".encode()).hexdigest()[:16]


# ------------------------------------------------------------------ semantic HTML controls


def _detect_locale(doc_lang: str, text: str) -> str:
    lang = (doc_lang or "").strip().lower()
    if lang.startswith("fr"):
        return "fr"
    if lang.startswith("en"):
        return "en"
    if _FRENCH_HINTS_RE.search(text or "") or re.search(r"[àâçéèêëîïôûùüÿœ]", (text or "").lower()):
        return "fr"
    return "en"


def _map_field_key(text: str, ctype: ControlType) -> str:
    hay = (text or "").lower()
    if not hay:
        return ""
    if ("cover" in hay and "letter" in hay) or "lettre" in hay or "motivation" in hay or "presentation" in hay:
        return "cover_letter"
    if (
        ctype is ControlType.FILE
        or "resume" in hay
        or "curriculum" in hay
        or re.search(r"\bcv\b", hay)
    ):
        return "resume"
    if "full_name" in hay or "full name" in hay or "nom complet" in hay or "nom_complet" in hay:
        return "full_name"
    if (
        ("first" in hay and "name" in hay)
        or "firstname" in hay
        or "given" in hay
        or "prenom" in hay
        or "prénom" in hay
    ):
        return "first_name"
    if (
        ("last" in hay and "name" in hay)
        or "lastname" in hay
        or "surname" in hay
        or "family_name" in hay
        or "nom de famille" in hay
        or re.search(r"\bnom\b", hay)
    ):
        return "last_name"
    if "email" in hay or "courriel" in hay or re.search(r"\bmail\b", hay):
        return "email"
    if (
        "phone" in hay
        or "telephone" in hay
        or "téléphone" in hay
        or "mobile" in hay
        or "cellulaire" in hay
    ):
        return "phone"
    if (
        "work_authorized" in hay
        or "work authorized" in hay
        or "authorized to work" in hay
        or "legally authorized" in hay
        or "autorise" in hay
        or "autorisé" in hay
    ):
        return "work_authorized"
    if "sponsorship" in hay or "visa" in hay:
        return "require_sponsorship"
    if "linkedin" in hay:
        return "linkedin"
    if "website" in hay or "portfolio" in hay or "site web" in hay:
        return "website"
    if "postal" in hay or "zip" in hay or "code postal" in hay:
        return "postal_code"
    if "province" in hay or "state" in hay or "region" in hay or "région" in hay:
        return "province"
    if "city" in hay or "ville" in hay:
        return "city"
    if "country" in hay or "pays" in hay:
        return "country"
    if "salary" in hay or "salaire" in hay:
        if "desired" in hay or "souhait" in hay:
            return "desired_salary"
        return "salary"
    if ("preferred" in hay or "prefere" in hay or "préféré" in hay) and (
        "location" in hay or "emplacement" in hay or "lieu" in hay
    ):
        return "preferred_location"
    if "location" in hay or "emplacement" in hay or "lieu" in hay:
        return "location"
    if re.search(r"\baddress\b|\badresse\b", hay):
        return "address"
    return ""


def _canonical_key(name: str, label: str, ctype: ControlType) -> str:
    clean_name = (name or "").strip()
    mapped = _map_field_key(clean_name, ctype)
    if mapped:
        return mapped
    if clean_name and not _GENERIC_NAME_RE.match(clean_name):
        slug = _slug(clean_name)
        if slug and slug != "field":
            return slug
    mapped_label = _map_field_key(label, ctype)
    if mapped_label:
        return mapped_label
    return _slug(label or clean_name)


class _SemanticFormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.raw: list[dict[str, Any]] = []
        self.labels_for: dict[str, str] = {}
        self.id_text: dict[str, str] = {}
        self.doc_lang = ""
        self._all_text: list[str] = []
        self._open_labels: list[dict[str, Any]] = []
        self._open_ids: list[tuple[str, list[str]]] = []
        self._tag_stack: list[tuple[str, str | None]] = []
        self._fieldsets: list[dict[str, Any]] = []
        self._select: dict[str, Any] | None = None
        self._option: dict[str, Any] | None = None
        self._in_script = False

    def _register_control(self, raw: dict[str, Any]) -> None:
        self.raw.append(raw)
        for label in self._open_labels:
            label["controls"].append(raw)
        if self._fieldsets:
            raw["fieldset_ref"] = self._fieldsets[-1]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if t == "html":
            self.doc_lang = ad.get("lang", "")
        self._tag_stack.append((t, ad.get("id") or None))
        if ad.get("id"):
            self._open_ids.append((ad["id"], []))
        if t == "script":
            self._in_script = True
            return
        if t == "label":
            self._open_labels.append({"for": ad.get("for", ""), "text": [], "controls": []})
            return
        if t == "fieldset":
            self._fieldsets.append({"legend": [], "collect": False})
            return
        if t == "legend" and self._fieldsets:
            self._fieldsets[-1]["collect"] = True
            return
        if t == "select":
            raw = {"tag": "select", "attrs": ad, "options": []}
            self._register_control(raw)
            self._select = raw
            return
        if t == "option" and self._select is not None:
            self._option = {
                "text": [],
                "value": ad.get("value"),
                "selected": "selected" in ad,
            }
            return
        if t in ("input", "textarea"):
            input_type = (ad.get("type") or ("textarea" if t == "textarea" else "text")).lower()
            if t == "input" and input_type in {"submit", "button", "reset", "image", "hidden"}:
                return
            raw = {"tag": t, "attrs": ad, "options": []}
            self._register_control(raw)
            return

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script":
            self._in_script = False
        elif t == "label" and self._open_labels:
            label = self._open_labels.pop()
            text = " ".join("".join(label["text"]).split())
            target = label.get("for") or ""
            if target and text:
                existing = self.labels_for.get(target, "")
                self.labels_for[target] = f"{existing} {text}".strip() if existing else text
            for raw in label["controls"]:
                if not raw.get("wrapped_label"):
                    raw["wrapped_label"] = text
        elif t == "legend" and self._fieldsets:
            self._fieldsets[-1]["collect"] = False
        elif t == "fieldset" and self._fieldsets:
            self._fieldsets.pop()
        elif t == "option" and self._option is not None and self._select is not None:
            text = " ".join("".join(self._option["text"]).split())
            raw_value = self._option.get("value")
            value = raw_value if raw_value not in (None, "") else text
            display = text or value
            if not (text.endswith("...") or text.endswith("…")):
                self._select["options"].append((display, value))
            self._option = None
        elif t == "select":
            self._select = None
        # pop tag/id stacks
        while self._open_ids and self._tag_stack and self._tag_stack[-1][0] == t:
            self._tag_stack.pop()
            if self._tag_stack and self._tag_stack[-1][0] != t:
                pass
            break
        if self._tag_stack and self._tag_stack[-1][0] == t:
            _tag, ident = self._tag_stack.pop()
            if ident:
                self._close_id(ident)
        else:
            # Best effort unwind to matching tag.
            for idx in range(len(self._tag_stack) - 1, -1, -1):
                if self._tag_stack[idx][0] == t:
                    for _tag, ident in self._tag_stack[idx:]:
                        if ident:
                            self._close_id(ident)
                    del self._tag_stack[idx:]
                    break

    def _close_id(self, ident: str) -> None:
        for idx in range(len(self._open_ids) - 1, -1, -1):
            open_id, parts = self._open_ids[idx]
            if open_id == ident:
                text = " ".join("".join(parts).split())
                if text:
                    prior = self.id_text.get(ident, "")
                    self.id_text[ident] = f"{prior} {text}".strip() if prior else text
                self._open_ids.pop(idx)
                return

    def handle_data(self, data: str) -> None:
        if self._in_script:
            return
        text = " ".join(data.split())
        if not text:
            return
        self._all_text.append(text)
        if self._open_labels:
            self._open_labels[-1]["text"].append(text)
        if self._fieldsets and self._fieldsets[-1]["collect"]:
            self._fieldsets[-1]["legend"].append(text)
        if self._select is not None and self._option is not None:
            self._option["text"].append(text)
        for _ident, parts in self._open_ids:
            parts.append(text)


def _control_type(tag: str, ad: dict[str, str]) -> ControlType:
    role = (ad.get("role") or "").lower()
    if tag == "select":
        return ControlType.MULTISELECT if "multiple" in ad else ControlType.SELECT
    if tag == "textarea":
        return ControlType.TEXTAREA
    if role in {"combobox", "autocomplete"}:
        return ControlType.AUTOCOMPLETE
    itype = (ad.get("type") or "text").lower()
    return {
        "email": ControlType.EMAIL,
        "tel": ControlType.TEL,
        "number": ControlType.NUMBER,
        "date": ControlType.DATE,
        "file": ControlType.FILE,
        "checkbox": ControlType.CHECKBOX,
        "radio": ControlType.RADIO,
        "password": ControlType.PASSWORD,
        "text": ControlType.TEXT,
        "search": ControlType.TEXT,
        "url": ControlType.TEXT,
    }.get(itype, ControlType.TEXT)


def _constraints(ad: dict[str, str], required: bool) -> dict[str, Any]:
    constraints: dict[str, Any] = {}
    if required:
        constraints["required"] = True
    for attr, key in (
        ("minlength", "min_length"),
        ("maxlength", "max_length"),
        ("min", "min"),
        ("max", "max"),
        ("step", "step"),
    ):
        if ad.get(attr) not in (None, ""):
            constraints[key] = _numeric(ad[attr])
    if ad.get("pattern"):
        constraints["pattern"] = ad["pattern"]
    if ad.get("accept"):
        constraints["accept"] = ad["accept"]
    if "multiple" in ad:
        constraints["multiple"] = True
    return constraints


def _is_sensitive(label: str, key: str) -> bool:
    blob = f"{label} {key}".lower()
    return (
        any(pattern in blob for pattern in SENSITIVE_PATTERNS)
        or any(pattern in blob for pattern in AUTH_PATTERNS)
        or is_sensitive_legal_topic(blob)
    )


def _resolve_label(parser: _SemanticFormParser, raw: dict[str, Any], name: str) -> str:
    ad = raw["attrs"]
    aria = (ad.get("aria-label") or "").strip()
    if aria:
        return aria
    labelledby = (ad.get("aria-labelledby") or "").strip()
    if labelledby:
        parts = [parser.id_text.get(ident, "") for ident in labelledby.split() if ident]
        joined = " ".join(part for part in parts if part).strip()
        if joined:
            return joined
    wrapped = (raw.get("wrapped_label") or "").strip()
    if wrapped:
        return wrapped
    ident = ad.get("id") or ""
    if ident and parser.labels_for.get(ident):
        return parser.labels_for[ident].strip()
    placeholder = (ad.get("placeholder") or "").strip()
    if placeholder:
        return placeholder
    return name or ident or "Field"


def _build_controls(parser: _SemanticFormParser) -> tuple[list[FormControl], str]:
    doc_locale = _detect_locale(parser.doc_lang, " ".join(parser._all_text))
    controls: list[FormControl] = []
    used_keys: set[str] = set()
    radio_groups: dict[str, FormControl] = {}

    for raw in parser.raw:
        tag = raw["tag"]
        ad = raw["attrs"]
        name = (ad.get("name") or ad.get("id") or "").strip()
        if not name:
            continue
        input_type = (ad.get("type") or ("textarea" if tag == "textarea" else "text")).lower()
        ctype = _control_type(tag, ad)
        label = _resolve_label(parser, raw, name)
        required = ("required" in ad and str(ad.get("required", "")).lower() not in {"false", "0"}) or (
            ad.get("aria-required", "").lower() == "true"
        )
        locale_attr = (ad.get("lang") or "").strip()
        locale = _detect_locale(locale_attr, label) if locale_attr else doc_locale
        options: list[str] = []
        option_values: dict[str, str] = {}
        if tag == "select":
            for opt_label, opt_value in raw.get("options", []):
                if opt_label not in options:
                    options.append(opt_label)
                option_values[str(opt_label)] = str(opt_value)
        elif ctype is ControlType.RADIO:
            options = [label]
            option_values[label] = (ad.get("value") or label).strip()
        constraints = _constraints(ad, required)
        key = _canonical_key(name, label, ctype)
        blob = f"{label} {name} {ad.get('placeholder', '')}".lower()
        sensitive = _is_sensitive(label, key)
        legal = any(pattern in blob for pattern in LEGAL_PATTERNS)
        section = "authorization" if any(pattern in blob for pattern in AUTH_PATTERNS) else (
            "legal" if legal else "application"
        )

        if input_type == "radio" and name:
            existing = radio_groups.get(name)
            if existing is not None:
                option_label = label
                if option_label not in existing.options:
                    existing.options.append(option_label)
                existing.option_values[option_label] = (ad.get("value") or option_label).strip()
                existing.option_ids[option_label] = (ad.get("value") or option_label).strip()
                if required:
                    existing.required = True
                    existing.constraints["required"] = True
                if existing.accessible_label in ("", name) and raw.get("fieldset_ref"):
                    legend = " ".join("".join(raw["fieldset_ref"].get("legend", [])).split())
                    if legend:
                        existing.label = legend
                        existing.accessible_label = legend
                continue
            fieldset_legend = ""
            if raw.get("fieldset_ref"):
                fieldset_legend = " ".join("".join(raw["fieldset_ref"].get("legend", [])).split())
            group_label = fieldset_legend or name
            group_key = _canonical_key(name, group_label, ctype)
            if group_key in used_keys:
                suffix = 2
                while f"{group_key}_{suffix}" in used_keys:
                    suffix += 1
                group_key = f"{group_key}_{suffix}"
            used_keys.add(group_key)
            control = FormControl(
                key=group_key,
                label=group_label,
                control_type=ControlType.RADIO,
                required=required,
                options=[label],
                option_values={label: (ad.get("value") or label).strip()},
                option_ids={label: (ad.get("value") or label).strip()},
                name=name,
                input_type="radio",
                evidence=[f"tag={tag}", f"name={name}", f"id={ad.get('id', '')}", "group=radio"],
                confidence=0.9,
                sensitive=sensitive,
                legal=legal,
                section=section,
                vault_keys=[group_key],
                accessible_label=group_label,
                locale=locale,
                constraints=constraints,
            )
            radio_groups[name] = control
            controls.append(control)
            continue

        if ctype is ControlType.RADIO:
            # Unnamed radio without group: keep as single option.
            pass

        if key in used_keys:
            suffix = 2
            while f"{key}_{suffix}" in used_keys:
                suffix += 1
            key = f"{key}_{suffix}"
        used_keys.add(key)
        controls.append(
            FormControl(
                key=key,
                label=label,
                control_type=ctype,
                required=required,
                options=options,
                option_values=option_values,
                option_ids=dict(option_values),
                name=name,
                input_type=input_type,
                evidence=[f"tag={tag}", f"name={name}", f"id={ad.get('id', '')}"],
                confidence=0.9 if key in {"first_name", "last_name", "full_name", "email", "phone", "resume"} else 0.75,
                sensitive=sensitive,
                legal=legal,
                section=section,
                vault_keys=[key],
                accessible_label=label,
                locale=locale,
                constraints=constraints,
                value=ad.get("value") if ctype in (ControlType.CHECKBOX, ControlType.RADIO) else None,
            )
        )
    return controls, doc_locale


def extract_portal_controls(html: str) -> list[FormControl]:
    """Parse semantic HTML controls with labels, locale, options, and constraints."""
    parser = _SemanticFormParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        return []
    controls, _locale = _build_controls(parser)
    return controls


def default_portal_controls() -> list[FormControl]:
    return [
        FormControl(key="full_name", label="Full name", control_type=ControlType.TEXT, required=True, name="full_name"),
        FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email"),
        FormControl(key="phone", label="Phone", control_type=ControlType.TEL, required=False, name="phone"),
        FormControl(key="resume", label="Resume / CV", control_type=ControlType.FILE, required=True, name="resume"),
    ]


def extract_portal_form(
    html: str,
    *,
    url: str,
    platform: str = "generic",
    title: str = "",
    source: str = "",
) -> RealForm:
    """Build a RealForm from an arbitrary company portal page."""
    og = extract_opengraph(html)
    controls = extract_portal_controls(html)
    warnings: list[str] = []
    if not controls:
        controls = default_portal_controls()
        warnings.append("parsed 0 semantic HTML controls; using standard contact and resume controls")
    handoff = detect_handoff(html or "", url)
    postings = extract_portal_postings(html, base_url=url, source=platform)
    posting = postings[0] if postings else None
    resolved_title = title or (posting.title if posting else "") or og.get("title") or og.get("h1") or "Application"
    company = (
        (posting.company if posting else "")
        or og.get("site_name")
        or ""
    )
    tag_prior_employer(controls, company)
    parser_locale = _detect_locale(og.get("locale", ""), " ".join(c.accessible_label for c in controls))
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        host = ""
    slug = _external_id_from_url(url, resolved_title) if url else "portal"
    vault_scopes = [f"{platform}:{host.lower()}" if host else f"{platform}:portal", f"{platform}:{host.lower()}:{slug}"]
    return RealForm(
        platform=platform,
        source=source or platform,
        url=url,
        title=resolved_title,
        controls=controls,
        vault_scopes=vault_scopes,
        warnings=warnings,
        handoff=handoff,
        metadata={
            "company": company,
            "locale": parser_locale,
            "extraction_source": "jsonld" if extract_jsonld_job_postings(html) else "semantic_html",
            "og": og,
        },
    )


# ------------------------------------------------------------------ generic ref/fetch


@dataclass(frozen=True, slots=True)
class UniversalJobRef:
    url: str
    external_id: str = ""
    platform: str = "generic"

    def __post_init__(self) -> None:
        cleaned = (self.url or "").strip()
        try:
            host = extract_public_https_host(cleaned)
        except RedirectOriginError as exc:
            raise ValueError(f"invalid portal URL: {self.url!r}") from exc
        if not host:
            raise ValueError(f"invalid portal URL: {self.url!r}")

    @property
    def page_url(self) -> str:
        return self.url

    @property
    def apply_url(self) -> str:
        return self.url

    @property
    def vault_scopes(self) -> list[str]:
        host = (urlparse(self.url).hostname or "").lower()
        scopes = [f"{self.platform}:{host}"]
        if self.external_id:
            scopes.append(f"{self.platform}:{host}:{self.external_id.lower()}")
        return scopes


def generic_ref_for_job(job: Any) -> UniversalJobRef | None:
    raw_url = str(getattr(job, "url", "") or "").strip()
    try:
        validate_public_https_url(raw_url)
    except RedirectOriginError:
        return None
    external_id = str(getattr(job, "external_id", None) or "").strip()
    try:
        return UniversalJobRef(url=raw_url, external_id=external_id, platform="generic")
    except ValueError:
        return None


def parse_generic_form(html: str, ref: UniversalJobRef, title: str = "") -> RealForm:
    form = extract_portal_form(
        html,
        url=ref.apply_url,
        platform="generic",
        title=title,
        source="generic",
    )
    form.vault_scopes = ref.vault_scopes
    return form


def _fetch_html_form(
    ref: Any,
    *,
    platform: str,
    allowed_domains: tuple[str, ...] | None,
    client: httpx.Client | None,
    timeout: float,
    parse: Any,
) -> RealForm:
    apply_url = str(getattr(ref, "apply_url", "") or "").strip()
    if not apply_url.startswith("https://"):
        raise FormFetchError("form_unavailable", f"{platform} URL must be https://")
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        from app.workday_form import classify_http_liveness_error, single_hop_https_get

        resp = single_hop_https_get(
            http,
            apply_url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            allowed_domains=allowed_domains,
        )
        classified = classify_http_liveness_error(
            resp.status_code,
            platform=platform,
            location=resp.headers.get("location") or "",
            body_text=resp.text or "",
        )
        if classified is not None:
            raise FormFetchError(classified[0], classified[1])
        if resp.status_code == 429:
            raise FormFetchError("blocked_by_bot_check", f"{platform} blocked request: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from {platform}")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", f"{platform} apply page is unexpectedly large")
        return parse(resp.text)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"{platform} unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error from {platform}: {exc}") from exc
    except RuntimeError as exc:
        raise FormFetchError(
            "form_unavailable",
            f"{platform} fetch unavailable; refusing to fall back to a sample form: {exc}",
        ) from exc
    finally:
        if owns_client:
            http.close()


def fetch_generic_form(
    ref: UniversalJobRef,
    *,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RealForm:
    return _fetch_html_form(
        ref,
        platform="generic",
        allowed_domains=None,
        client=client,
        timeout=timeout,
        parse=lambda html: parse_generic_form(html, ref),
    )


# ------------------------------------------------------------------ Agora


@dataclass(frozen=True, slots=True)
class AgoraJobRef:
    posting_id: str
    url: str = ""

    def __post_init__(self) -> None:
        if not _SAFE_ID_RE.match(self.posting_id or ""):
            raise ValueError(f"invalid Agora posting id: {self.posting_id!r}")
        if self.url:
            host = extract_public_https_host(self.url)
            if not host or not any(host_matches_domain(host, d) for d in AGORA_DOMAINS):
                raise ValueError(f"invalid Agora URL: {self.url!r}")

    @property
    def page_url(self) -> str:
        return self.url or f"https://jobs.agora.com/jobs/{self.posting_id}"

    @property
    def apply_url(self) -> str:
        return self.page_url

    @property
    def vault_scopes(self) -> list[str]:
        return [f"agora:{self.posting_id.lower()}"]


def parse_agora_ref(url: str) -> AgoraJobRef | None:
    host = extract_public_https_host(url)
    if not host or not any(host_matches_domain(host, d) for d in AGORA_DOMAINS):
        return None
    parts = [p for p in urlparse((url or "").strip()).path.split("/") if p]
    posting_id = ""
    if "jobs" in parts:
        idx = parts.index("jobs")
        if idx + 1 < len(parts):
            posting_id = parts[idx + 1]
    elif parts:
        posting_id = parts[-1]
    if not posting_id or not _SAFE_ID_RE.match(posting_id):
        return None
    try:
        return AgoraJobRef(posting_id=posting_id, url=(url or "").strip())
    except ValueError:
        return None


def agora_ref_for_job(job: Any) -> AgoraJobRef | None:
    url = str(getattr(job, "url", "") or "").strip()
    ref = parse_agora_ref(url)
    if ref is not None:
        return ref
    source = (str(getattr(job, "source", "") or "") or str(getattr(job, "platform", "") or "")).lower()
    if source == "agora":
        posting_id = str(getattr(job, "external_id", None) or "").strip()
        if posting_id and _SAFE_ID_RE.match(posting_id):
            try:
                return AgoraJobRef(posting_id=posting_id)
            except ValueError:
                return None
    return None


def parse_agora_form(html: str, ref: AgoraJobRef, title: str = "") -> RealForm:
    form = extract_portal_form(
        html,
        url=ref.apply_url,
        platform="agora",
        title=title,
        source="agora",
    )
    form.metadata["apply_mode"] = "agora_portal"
    form.vault_scopes = ref.vault_scopes
    return form


def fetch_agora_form(
    ref: AgoraJobRef,
    *,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RealForm:
    return _fetch_html_form(
        ref,
        platform="agora",
        allowed_domains=AGORA_DOMAINS,
        client=client,
        timeout=timeout,
        parse=lambda html: parse_agora_form(html, ref),
    )


__all__ = [
    "AGORA_DOMAINS",
    "AgoraJobRef",
    "PortalPosting",
    "UniversalJobRef",
    "agora_ref_for_job",
    "default_portal_controls",
    "extract_jsonld_job_postings",
    "extract_opengraph",
    "extract_portal_controls",
    "extract_portal_form",
    "extract_portal_postings",
    "fetch_agora_form",
    "fetch_generic_form",
    "generic_ref_for_job",
    "parse_agora_form",
    "parse_agora_ref",
    "parse_generic_form",
]
