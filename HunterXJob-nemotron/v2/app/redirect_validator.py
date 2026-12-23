"""Phase 4: Redirect and origin validation before credential retrieval or file upload.

Enforces fail-closed origin verification using canonical ``scheme://host[:port]``
comparison against ``TenantCapability.allowed_redirect_origins`` (and any explicit
expected origin). Rejects insecure schemes, embedded userinfo credentials,
substring/lookalike hostnames, and cross-origin redirect chains.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from app.adapter_capability import get_capability

_DEFAULT_PORTS = {"https": 443, "http": 80}


class RedirectOriginError(ValueError):
    """Raised when a URL or redirect chain violates origin security policy."""


@dataclass(frozen=True, slots=True)
class OriginValidationResult:
    """Structured outcome of validating a target URL or redirect origin."""

    allowed: bool
    origin: str | None
    reason: str
    tenant: str | None = None


def _is_loopback_host(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def normalize_origin(
    url_or_origin: str,
    *,
    allow_loopback_http: bool = False,
) -> str:
    """Return canonical ``scheme://host[:port]`` or raise :class:`RedirectOriginError`.

    Rejects empty strings, control characters, embedded credentials
    (``user:pass@``), non-HTTPS schemes (except loopback HTTP when explicitly
    allowed for local test fixtures), and unparseable ports.
    """
    raw = (url_or_origin or "").strip()
    if not raw or any(ord(ch) < 32 or ch.isspace() for ch in raw):
        raise RedirectOriginError("empty or malformed URL/origin")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise RedirectOriginError(f"invalid URL/origin: {url_or_origin!r}") from exc

    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if not scheme or not host:
        raise RedirectOriginError(f"missing scheme or host in {url_or_origin!r}")
    if parts.username or parts.password:
        raise RedirectOriginError("embedded credentials in URL are forbidden")

    if scheme == "https":
        pass
    elif scheme == "http":
        if not (allow_loopback_http and _is_loopback_host(host)):
            raise RedirectOriginError(f"insecure http origin forbidden: {scheme}://{host}")
    else:
        raise RedirectOriginError(f"unsupported URL scheme {scheme!r}")

    formatted_host = f"[{host}]" if ":" in host else host
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        return f"{scheme}://{formatted_host}:{port}"
    return f"{scheme}://{formatted_host}"


def allowed_origins_for_tenant(
    tenant: str,
    *,
    allow_loopback_http: bool = False,
) -> tuple[str, ...]:
    """Return normalized allowed origins for ``tenant`` from ``TENANT_CAPABILITIES``."""
    cap = get_capability((tenant or "").strip().lower())
    if cap is None:
        return ()
    candidates: list[str] = []
    if cap.official_entry_url:
        candidates.append(cap.official_entry_url)
    candidates.extend(cap.allowed_redirect_origins)

    normalized: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            origin = normalize_origin(candidate, allow_loopback_http=allow_loopback_http)
        except RedirectOriginError:
            continue
        if origin not in seen:
            seen.add(origin)
            normalized.append(origin)
    return tuple(normalized)


def validate_redirect_origin(
    target_url: str,
    *,
    tenant: str | None = None,
    allowed_origins: Iterable[str] | None = None,
    expected_origin: str | None = None,
    allow_loopback_http: bool = False,
) -> OriginValidationResult:
    """Validate ``target_url`` against tenant/expected origin allowlists (fail-closed)."""
    try:
        target_origin = normalize_origin(target_url, allow_loopback_http=allow_loopback_http)
    except RedirectOriginError as exc:
        return OriginValidationResult(allowed=False, origin=None, reason=str(exc), tenant=tenant)

    expected_norm: str | None = None
    if expected_origin is not None:
        try:
            expected_norm = normalize_origin(expected_origin, allow_loopback_http=allow_loopback_http)
        except RedirectOriginError as exc:
            return OriginValidationResult(
                allowed=False,
                origin=target_origin,
                reason=f"invalid expected origin: {exc}",
                tenant=tenant,
            )

    allowlist: set[str] = set()
    if allowed_origins is not None:
        for item in allowed_origins:
            try:
                allowlist.add(normalize_origin(item, allow_loopback_http=allow_loopback_http))
            except RedirectOriginError:
                continue
        if not allowlist and expected_norm is None:
            return OriginValidationResult(
                allowed=False,
                origin=target_origin,
                reason="no valid allowed origins configured",
                tenant=tenant,
            )
    elif tenant is not None:
        tenant_origins = allowed_origins_for_tenant(tenant, allow_loopback_http=allow_loopback_http)
        if not tenant_origins:
            return OriginValidationResult(
                allowed=False,
                origin=target_origin,
                reason=f"tenant {tenant!r} has no allowed redirect origins",
                tenant=tenant,
            )
        allowlist.update(tenant_origins)

    if expected_norm is not None and target_origin != expected_norm:
        return OriginValidationResult(
            allowed=False,
            origin=target_origin,
            reason=f"cross-origin redirect blocked: {target_origin} != {expected_norm}",
            tenant=tenant,
        )

    if allowlist and target_origin not in allowlist:
        return OriginValidationResult(
            allowed=False,
            origin=target_origin,
            reason=f"origin {target_origin} is not in allowlist for {tenant or 'target'}",
            tenant=tenant,
        )

    if not allowlist and expected_norm is None:
        return OriginValidationResult(
            allowed=False,
            origin=target_origin,
            reason="no tenant, expected_origin, or allowed_origins supplied",
            tenant=tenant,
        )

    return OriginValidationResult(
        allowed=True,
        origin=target_origin,
        reason="origin allowed",
        tenant=tenant,
    )


def require_allowed_origin(
    target_url: str,
    *,
    tenant: str | None = None,
    allowed_origins: Iterable[str] | None = None,
    expected_origin: str | None = None,
    allow_loopback_http: bool = False,
) -> str:
    """Return canonical origin if allowed, or raise :class:`RedirectOriginError`."""
    result = validate_redirect_origin(
        target_url,
        tenant=tenant,
        allowed_origins=allowed_origins,
        expected_origin=expected_origin,
        allow_loopback_http=allow_loopback_http,
    )
    if not result.allowed or result.origin is None:
        raise RedirectOriginError(result.reason)
    return result.origin


def validate_redirect_chain(
    urls: Iterable[str],
    *,
    tenant: str | None = None,
    allowed_origins: Iterable[str] | None = None,
    expected_origin: str | None = None,
    allow_loopback_http: bool = False,
) -> list[str]:
    """Validate every hop in a redirect chain; returns normalized hop origins."""
    hops = list(urls)
    if not hops:
        raise RedirectOriginError("empty redirect chain")
    verified_origins: list[str] = []
    for hop in hops:
        verified_origins.append(
            require_allowed_origin(
                hop,
                tenant=tenant,
                allowed_origins=allowed_origins,
                expected_origin=expected_origin,
                allow_loopback_http=allow_loopback_http,
            )
        )
    return verified_origins


def _is_private_or_reserved_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    ):
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return _is_private_or_reserved_ip(addr.ipv4_mapped)
    return False


def is_private_or_reserved_host(host: str) -> bool:
    """Return True if ``host`` is a loopback, private, link-local, or internal address/name."""
    cleaned = (host or "").strip().lower().rstrip(".")
    if not cleaned or "%" in cleaned:
        return True
    if cleaned == "localhost" or cleaned.endswith((".localhost", ".local", ".internal", ".localdomain")):
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return _is_private_or_reserved_ip(addr)


def validate_public_https_url(
    url: str,
    *,
    allow_loopback_http: bool = False,
) -> str:
    """Validate that ``url`` targets a public HTTPS origin (fail-closed against SSRF)."""
    origin = normalize_origin(url, allow_loopback_http=allow_loopback_http)
    host = (urlsplit(url.strip()).hostname or "").lower().rstrip(".")
    if allow_loopback_http and _is_loopback_host(host):
        return origin
    if is_private_or_reserved_host(host):
        raise RedirectOriginError(f"private or reserved host forbidden: {host}")
    return origin


def _check_allowed_domains(url: str, allowed_domains: tuple[str, ...] | None) -> None:
    if allowed_domains is None:
        return
    if not allowed_domains:
        raise RedirectOriginError("no allowed domains configured")
    host = (urlsplit(url.strip()).hostname or "").lower().rstrip(".")
    if not any(host_matches_domain(host, domain) for domain in allowed_domains):
        raise RedirectOriginError(f"host {host!r} is outside allowed domains")


def safe_https_get(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    max_redirects: int = 5,
    allow_loopback_http: bool = False,
    allowed_domains: Iterable[str] | None = None,
) -> httpx.Response:
    """Issue a read-only GET following at most ``max_redirects`` public-HTTPS hops."""
    if max_redirects < 0:
        raise RedirectOriginError("max_redirects must be non-negative")
    domains = tuple(d for d in allowed_domains if (d or "").strip()) if allowed_domains is not None else None
    current = (url or "").strip()
    validate_public_https_url(current, allow_loopback_http=allow_loopback_http)
    _check_allowed_domains(current, domains)
    for hop in range(max_redirects + 1):
        response = client.get(current, headers=headers, follow_redirects=False)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = (response.headers.get("location") or "").strip()
        if not location:
            return response
        if hop >= max_redirects:
            raise RedirectOriginError(f"exceeded maximum redirect limit ({max_redirects})")
        current = urljoin(current, location)
        validate_public_https_url(current, allow_loopback_http=allow_loopback_http)
        _check_allowed_domains(current, domains)
    raise RedirectOriginError(f"exceeded maximum redirect limit ({max_redirects})")


def host_matches_domain(host: str, domain: str) -> bool:
    """Return True if ``host`` equals ``domain`` or is a subdomain of ``domain``."""
    h = (host or "").strip().lower().rstrip(".")
    d = (domain or "").strip().lower().lstrip(".").rstrip(".")
    return bool(h and d and (h == d or h.endswith(f".{d}")))


def extract_public_https_host(url: str) -> str | None:
    """Return normalized hostname if ``url`` is a public HTTPS URL, else ``None``."""
    try:
        validate_public_https_url(url, allow_loopback_http=False)
    except RedirectOriginError:
        return None
    return (urlsplit((url or "").strip()).hostname or "").lower().rstrip(".") or None


def validate_upload_origin(
    page_url: str,
    *,
    tenant: str | None = None,
    allowed_origins: Iterable[str] | None = None,
    expected_origin: str | None = None,
    allow_loopback_http: bool = False,
) -> str:
    """Validate the active page URL before uploading documents (resume/cover letter)."""
    return require_allowed_origin(
        page_url,
        tenant=tenant,
        allowed_origins=allowed_origins,
        expected_origin=expected_origin,
        allow_loopback_http=allow_loopback_http,
    )


__all__ = [
    "OriginValidationResult",
    "RedirectOriginError",
    "allowed_origins_for_tenant",
    "extract_public_https_host",
    "host_matches_domain",
    "is_private_or_reserved_host",
    "normalize_origin",
    "require_allowed_origin",
    "safe_https_get",
    "validate_public_https_url",
    "validate_redirect_chain",
    "validate_redirect_origin",
    "validate_upload_origin",
]
