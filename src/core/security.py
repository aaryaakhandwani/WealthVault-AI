"""Provider-neutral authentication and authorization boundary for WealthVault-AI.

Defines generic `AuthPrincipal` and `AuthVerifier` protocol abstractions without
locking in any specific identity provider (OIDC/JWKS/API-key/mTLS) or tenant model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol, runtime_checkable

from fastapi import Depends, HTTPException, Request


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


async def get_current_principal(request: Request) -> AuthPrincipal:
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
        except AuthenticationRequiredError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AuthorizationDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not principal.is_authenticated:
            raise HTTPException(status_code=401, detail="Authentication required.")
        request.state.principal = principal
        return principal

    # Optional verifier in non-enforced mode still attaches verified principal when present
    if verifier is not None:
        try:
            principal = await verifier.verify(request)
        except AuthenticationRequiredError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AuthorizationDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        request.state.principal = principal
        return principal

    principal = await DisabledAuthVerifier().verify(request)
    request.state.principal = principal
    return principal


def require_scopes(*required_scopes: str) -> Callable[..., AuthPrincipal]:
    """Dependency factory requiring all named scopes when auth is enforced."""

    async def _dependency(
        request: Request,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> AuthPrincipal:
        mode: str = getattr(request.app.state, "auth_enforcement_mode", "disabled")
        if mode != "required":
            return principal
        missing = [s for s in required_scopes if not principal.has_scope(s)]
        if missing:
            raise HTTPException(
                status_code=403,
                detail=f"Missing required scope(s): {', '.join(missing)}.",
            )
        return principal

    return _dependency
