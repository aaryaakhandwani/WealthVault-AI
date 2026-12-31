"""Provider-neutral authentication and standards-based OIDC/JWKS JWT verifier.

Defines `AuthPrincipal` and `AuthVerifier` protocol abstractions plus an explicit
standards-based `OidcJwtAuthVerifier` configured strictly via caller/env
issuer, audience, and JWKS URL (no hardcoded IdP vendor, secrets, or credentials).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, Sequence, runtime_checkable

import anyio
import jwt
from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWTError

_bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerAuth",
    description=(
        "OIDC/JWKS RS256/ES256 Bearer JWT required when `AUTH_ENFORCEMENT_MODE='required'`. "
        "Tenant-isolated endpoints require a non-empty tenant claim (default `tenant_id`)."
    ),
)

_MAX_TENANT_ID_LENGTH = 64
_MAX_SUBJECT_LENGTH = 256


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _extract_scopes(raw_value: Any, *, claim_name: str) -> set[str]:
    if raw_value is None:
        return set()
    if isinstance(raw_value, str):
        if _has_control_chars(raw_value):
            raise AuthenticationRequiredError(
                f"JWT claim {claim_name!r} contains disallowed control characters."
            )
        return {s for s in raw_value.split() if s}
    if isinstance(raw_value, (list, tuple)):
        extracted: set[str] = set()
        for item in raw_value:
            if not isinstance(item, str):
                raise AuthenticationRequiredError(
                    f"JWT claim {claim_name!r} list entries must be strings."
                )
            if _has_control_chars(item):
                raise AuthenticationRequiredError(
                    f"JWT claim {claim_name!r} contains disallowed control characters."
                )
            cleaned = item.strip()
            if cleaned:
                extracted.add(cleaned)
        return extracted
    raise AuthenticationRequiredError(
        f"JWT claim {claim_name!r} must be a string or list of strings."
    )


ALLOWED_OIDC_ASYMMETRIC_ALGS: frozenset[str] = frozenset(
    {
        "RS256",
        "RS384",
        "RS512",
        "PS256",
        "PS384",
        "PS512",
        "ES256",
        "ES384",
        "ES512",
        "EdDSA",
    }
)


@dataclass(frozen=True)
class AuthPrincipal:
    """Normalized caller identity extracted by an external `AuthVerifier`."""

    subject: Optional[str]
    auth_mechanism: str
    scopes: frozenset[str] = field(default_factory=frozenset)
    tenant_id: Optional[str] = None
    is_authenticated: bool = False

    def has_scope(self, scope: str) -> bool:
        """Return True when principal holds the named permission scope."""
        return scope in self.scopes

    def has_any_scope(self, *scopes: str) -> bool:
        """Return True when principal holds at least one of `scopes`."""
        return any(s in self.scopes for s in scopes)


class AuthenticationRequiredError(Exception):
    """Raised by an `AuthVerifier` when credentials are missing or invalid."""


class AuthorizationDeniedError(Exception):
    """Raised when an authenticated principal lacks required privileges."""


class AuthProviderUnavailableError(Exception):
    """Raised when the external authentication provider / JWKS endpoint is unreachable."""


@runtime_checkable
class AuthVerifier(Protocol):
    """Provider-neutral verification seam for FastAPI request authentication."""

    async def verify(self, request: Request) -> AuthPrincipal:
        """Validate request credentials and return an `AuthPrincipal`."""
        ...


class DisabledAuthVerifier:
    """Explicit no-op verifier used only when `AUTH_ENFORCEMENT_MODE='disabled'`."""

    async def verify(self, request: Request) -> AuthPrincipal:
        """Return an explicit unauthenticated principal."""
        return AuthPrincipal(
            subject=None,
            auth_mechanism="disabled",
            scopes=frozenset(),
            tenant_id=None,
            is_authenticated=False,
        )


class OidcJwtAuthVerifier:
    """Standards-based OIDC/JWKS Bearer JWT verifier with strict asymmetric key checks."""

    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        jwks_url: Optional[str] = None,
        jwk_client: Optional[PyJWKClient] = None,
        algorithms: Sequence[str] = ("RS256", "ES256"),
        tenant_claim: str = "tenant_id",
        scope_claim: str = "scope",
        jwks_cache_ttl_seconds: int = 300,
        leeway_seconds: int = 30,
    ) -> None:
        clean_issuer = issuer.strip()
        clean_audience = audience.strip()
        if not clean_issuer or not clean_audience:
            raise ValueError("issuer and audience must be non-empty.")
        if leeway_seconds < 0 or leeway_seconds > 300:
            raise ValueError("leeway_seconds must lie in [0, 300].")
        if jwk_client is None:
            if not jwks_url or not jwks_url.strip():
                raise ValueError("Either jwks_url or jwk_client must be supplied.")
            jwk_client = PyJWKClient(
                jwks_url.strip(),
                cache_jwk_set=True,
                lifespan=jwks_cache_ttl_seconds,
                timeout=5,
            )
        if not algorithms:
            raise ValueError("algorithms must contain at least one asymmetric JWT algorithm.")
        disallowed = [a for a in algorithms if a not in ALLOWED_OIDC_ASYMMETRIC_ALGS]
        if disallowed:
            raise ValueError(
                f"Disallowed JWT signing algorithm(s) {disallowed}; only asymmetric JWKS algorithms are permitted."
            )

        clean_tenant_claim = tenant_claim.strip()
        clean_scope_claim = scope_claim.strip()
        if not clean_tenant_claim or not clean_scope_claim:
            raise ValueError("tenant_claim and scope_claim must be non-empty.")

        self.issuer = clean_issuer
        self.audience = clean_audience
        self.jwk_client = jwk_client
        self.algorithms = tuple(algorithms)
        self.tenant_claim = clean_tenant_claim
        self.scope_claim = clean_scope_claim
        self.leeway_seconds = int(leeway_seconds)

    async def verify(self, request: Request) -> AuthPrincipal:
        """Extract Bearer JWT, verify JWKS signature/claims, and build `AuthPrincipal`."""
        auth_header = request.headers.get("Authorization")
        if not auth_header:
            raise AuthenticationRequiredError("Missing Authorization Bearer header.")
        parts = auth_header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthenticationRequiredError("Authorization header must use Bearer scheme.")
        token = parts[1].strip()

        try:
            header = jwt.get_unverified_header(token)
        except PyJWTError as exc:
            raise AuthenticationRequiredError("Malformed JWT header.") from exc

        alg = header.get("alg")
        if not isinstance(alg, str) or alg not in self.algorithms:
            raise AuthenticationRequiredError("Unsupported or disallowed JWT signing algorithm.")

        try:
            signing_key = await anyio.to_thread.run_sync(
                self.jwk_client.get_signing_key_from_jwt, token
            )
            claims: dict[str, Any] = jwt.decode(
                token,
                signing_key.key,
                algorithms=list(self.algorithms),
                issuer=self.issuer,
                audience=self.audience,
                leeway=self.leeway_seconds,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except PyJWKClientConnectionError as exc:
            raise AuthProviderUnavailableError("Unable to reach OIDC JWKS endpoint.") from exc
        except PyJWTError as exc:
            raise AuthenticationRequiredError("Invalid or expired bearer token.") from exc

        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise AuthenticationRequiredError("JWT token missing valid subject claim.")
        clean_subject = subject.strip()
        if len(clean_subject) > _MAX_SUBJECT_LENGTH or _has_control_chars(clean_subject):
            raise AuthenticationRequiredError("JWT token subject claim is invalid or overlong.")

        raw_tenant = claims.get(self.tenant_claim)
        if raw_tenant is not None and not isinstance(raw_tenant, str):
            raise AuthenticationRequiredError(
                f"JWT claim {self.tenant_claim!r} must be a string."
            )
        tenant_id: Optional[str] = None
        if isinstance(raw_tenant, str) and raw_tenant.strip():
            clean_tenant = raw_tenant.strip()
            if len(clean_tenant) > _MAX_TENANT_ID_LENGTH or _has_control_chars(clean_tenant):
                raise AuthenticationRequiredError(
                    f"JWT claim {self.tenant_claim!r} is invalid or exceeds {_MAX_TENANT_ID_LENGTH} characters."
                )
            tenant_id = clean_tenant

        scopes = _extract_scopes(claims.get(self.scope_claim), claim_name=self.scope_claim)
        # Optional standard Azure/Okta `scp` list support when scope_claim != 'scp'
        if self.scope_claim != "scp" and "scp" in claims:
            scopes |= _extract_scopes(claims.get("scp"), claim_name="scp")

        return AuthPrincipal(
            subject=clean_subject,
            auth_mechanism="oidc_jwt",
            scopes=frozenset(scopes),
            tenant_id=tenant_id,
            is_authenticated=True,
        )


async def get_current_principal(
    request: Request,
    _bearer: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
) -> AuthPrincipal:
    """Resolve `AuthPrincipal` using app-configured verifier with fail-closed enforcement."""
    mode: str = getattr(request.app.state, "auth_enforcement_mode", "disabled")
    verifier: Optional[AuthVerifier] = getattr(request.app.state, "auth_verifier", None)

    if mode == "required":
        if verifier is None:
            raise HTTPException(
                status_code=503,
                detail="Authentication is required, but no AuthVerifier provider is configured.",
            )
        try:
            principal = await verifier.verify(request)
        except AuthProviderUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except AuthenticationRequiredError as exc:
            raise HTTPException(
                status_code=401,
                detail=str(exc),
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        except AuthorizationDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not principal.is_authenticated:
            raise HTTPException(
                status_code=401,
                detail="Authentication required.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.principal = principal
        return principal

    if verifier is not None:
        try:
            principal = await verifier.verify(request)
        except AuthProviderUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except AuthenticationRequiredError as exc:
            raise HTTPException(
                status_code=401,
                detail=str(exc),
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        except AuthorizationDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        request.state.principal = principal
        return principal

    principal = await DisabledAuthVerifier().verify(request)
    request.state.principal = principal
    return principal


def require_scopes(*required_scopes: str) -> Callable[..., AuthPrincipal]:
    """Dependency factory requiring all named scopes when auth is enforced or active."""
    cleaned_scopes: list[str] = []
    for raw in required_scopes:
        if not isinstance(raw, str):
            raise ValueError("required_scopes entries must be non-empty strings.")
        cleaned = raw.strip()
        if not cleaned or _has_control_chars(cleaned) or any(ch.isspace() for ch in cleaned):
            raise ValueError(
                f"Invalid scope name {raw!r}: must be non-empty with no whitespace or control characters."
            )
        if cleaned not in cleaned_scopes:
            cleaned_scopes.append(cleaned)
    if not cleaned_scopes:
        raise ValueError("require_scopes requires at least one non-empty scope name.")

    async def _dependency(
        request: Request,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> AuthPrincipal:
        mode: str = getattr(request.app.state, "auth_enforcement_mode", "disabled")
        if mode != "required" and not principal.is_authenticated:
            return principal
        missing = [s for s in cleaned_scopes if not principal.has_scope(s)]
        if missing:
            raise HTTPException(
                status_code=403,
                detail=f"Missing required scope(s): {', '.join(missing)}.",
            )
        return principal

    return _dependency


async def require_tenant_principal(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
) -> AuthPrincipal:
    """Enforce non-empty `tenant_id` on tenant-scoped endpoints whenever auth is required or active."""
    mode: str = getattr(request.app.state, "auth_enforcement_mode", "disabled")
    if mode == "required" or principal.is_authenticated:
        if not isinstance(principal.tenant_id, str) or not principal.tenant_id.strip():
            raise HTTPException(
                status_code=403,
                detail="Authenticated principal missing required tenant_id claim.",
            )
    return principal
