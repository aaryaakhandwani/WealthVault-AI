from functools import lru_cache
from typing import List, Literal, Optional, Union
import json

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.security import ALLOWED_OIDC_ASYMMETRIC_ALGS


class Settings(BaseSettings):
    """Application runtime settings loaded from environment or .env file."""

    PROJECT_NAME: str = "WealthVault-AI"
    VERSION: str = "0.1.0"
    ENVIRONMENT: Literal["development", "staging", "production"] = "development"
    DEBUG: bool = False
    API_V1_STR: str = "/api/v1"

    # Security, CORS, and resource limits
    ALLOWED_ORIGINS: Union[List[str], str] = [
        "http://localhost:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    CORS_ALLOW_CREDENTIALS: bool = False
    TRUSTED_HOSTS: Union[List[str], str] = []
    EXPOSE_API_DOCS_IN_PRODUCTION: bool = False
    MAX_REQUEST_BODY_BYTES: int = Field(default=10_485_760, ge=1024, le=104_857_600)

    # Provider-neutral auth & standards-based OIDC/JWKS verifier settings
    AUTH_ENFORCEMENT_MODE: Literal["disabled", "required"] = "disabled"
    OIDC_ISSUER: Optional[str] = None
    OIDC_AUDIENCE: Optional[str] = None
    OIDC_JWKS_URL: Optional[str] = None
    OIDC_ALGORITHMS: Union[List[str], str] = ["RS256", "ES256"]
    OIDC_TENANT_CLAIM: str = "tenant_id"
    OIDC_SCOPE_CLAIM: str = "scope"
    OIDC_JWKS_CACHE_TTL_SECONDS: int = Field(default=300, ge=30, le=86400)
    OIDC_CLOCK_SKEW_LEEWAY_SECONDS: int = Field(default=30, ge=0, le=300)

    # Tenant-aware PostgreSQL 15/16 + SQLAlchemy 2.x persistence
    DATABASE_URL: Optional[str] = None
    DATABASE_POOL_SIZE: int = Field(default=5, ge=1, le=100)
    DATABASE_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DATABASE_POOL_RECYCLE_SECONDS: int = Field(default=1800, ge=60, le=86400)
    DATABASE_POOL_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=300)
    DATABASE_CONNECT_TIMEOUT_SECONDS: int = Field(default=10, ge=1, le=120)
    DATABASE_STATEMENT_TIMEOUT_MS: int = Field(default=30_000, ge=0, le=600_000)
    DATABASE_ECHO: bool = False

    # Safe logging controls (`text` keeps default logs unchanged; `json` emits structured JSON)
    LOG_FORMAT: Literal["text", "json"] = "text"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("ENVIRONMENT", "AUTH_ENFORCEMENT_MODE", "LOG_FORMAT", mode="before")
    @classmethod
    def normalize_environment(cls, value: Union[str, None]) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value  # type: ignore[return-value]

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def normalize_log_level(cls, value: Union[str, None]) -> str:
        if isinstance(value, str):
            return value.strip().upper()
        return value  # type: ignore[return-value]

    @field_validator("OIDC_ISSUER", "OIDC_AUDIENCE", "OIDC_JWKS_URL", "DATABASE_URL", mode="before")
    @classmethod
    def normalize_optional_oidc_str(cls, value: Optional[str]) -> Optional[str]:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @field_validator("ALLOWED_ORIGINS", "TRUSTED_HOSTS", "OIDC_ALGORITHMS", mode="before")
    @classmethod
    def parse_string_list(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in v):
                raise ValueError("Configuration list contains disallowed control characters.")
            stripped = v.strip()
            if not stripped:
                return []
            if stripped.startswith("[") and stripped.endswith("]"):
                try:
                    parsed = json.loads(stripped)
                    if isinstance(parsed, list):
                        for item in parsed:
                            if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(item)):
                                raise ValueError(
                                    "Configuration list contains disallowed control characters."
                                )
                        return [str(i).strip() for i in parsed if str(i).strip()]
                except json.JSONDecodeError:
                    pass
            return [i.strip() for i in stripped.split(",") if i.strip()]
        if isinstance(v, list):
            for item in v:
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(item)):
                    raise ValueError("Configuration list contains disallowed control characters.")
            return [str(i).strip() for i in v if str(i).strip()]
        return []

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        has_wildcard_origin = any(origin == "*" for origin in self.ALLOWED_ORIGINS)
        if self.CORS_ALLOW_CREDENTIALS and has_wildcard_origin:
            raise ValueError(
                "CORS_ALLOW_CREDENTIALS=true cannot be combined with wildcard '*' in ALLOWED_ORIGINS."
            )
        if not self.OIDC_TENANT_CLAIM.strip() or not self.OIDC_SCOPE_CLAIM.strip():
            raise ValueError("OIDC_TENANT_CLAIM and OIDC_SCOPE_CLAIM must be non-empty.")
        self.OIDC_TENANT_CLAIM = self.OIDC_TENANT_CLAIM.strip()
        self.OIDC_SCOPE_CLAIM = self.OIDC_SCOPE_CLAIM.strip()

        for val in (
            *self.ALLOWED_ORIGINS,
            *self.TRUSTED_HOSTS,
            self.OIDC_ISSUER,
            self.OIDC_AUDIENCE,
            self.OIDC_JWKS_URL,
            self.OIDC_TENANT_CLAIM,
            self.OIDC_SCOPE_CLAIM,
            self.API_V1_STR,
        ):
            if val is not None and any(ord(ch) < 32 or ord(ch) == 127 for ch in val):
                raise ValueError("Configuration strings cannot contain control characters.")

        if not self.OIDC_ALGORITHMS:
            raise ValueError("OIDC_ALGORITHMS cannot be empty.")
        invalid_algs = [a for a in self.OIDC_ALGORITHMS if a not in ALLOWED_OIDC_ASYMMETRIC_ALGS]
        if invalid_algs:
            raise ValueError(
                f"Unsupported or insecure OIDC algorithm(s) {invalid_algs}; "
                "only asymmetric JWKS algorithms (e.g. RS256, ES256) are allowed."
            )

        if self.ENVIRONMENT == "production":
            if self.DEBUG:
                raise ValueError("DEBUG=true is not permitted when ENVIRONMENT=production.")
            if has_wildcard_origin:
                raise ValueError(
                    "Wildcard '*' in ALLOWED_ORIGINS is not permitted when ENVIRONMENT=production."
                )
            if any(host == "*" for host in self.TRUSTED_HOSTS):
                raise ValueError(
                    "Wildcard '*' in TRUSTED_HOSTS is not permitted when ENVIRONMENT=production."
                )
            if self.AUTH_ENFORCEMENT_MODE != "required":
                raise ValueError(
                    "AUTH_ENFORCEMENT_MODE='required' is mandatory when ENVIRONMENT=production."
                )
            if self.OIDC_JWKS_URL is not None and not self.OIDC_JWKS_URL.lower().startswith("https://"):
                raise ValueError(
                    "OIDC_JWKS_URL must use https:// when ENVIRONMENT=production."
                )
            oidc_values = (self.OIDC_ISSUER, self.OIDC_AUDIENCE, self.OIDC_JWKS_URL)
            if any(oidc_values) and not all(oidc_values):
                raise ValueError(
                    "Partial OIDC configuration in production is not permitted; set OIDC_ISSUER, "
                    "OIDC_AUDIENCE, and OIDC_JWKS_URL together."
                )
            if self.DATABASE_URL is not None and self.DATABASE_URL.lower().startswith("sqlite"):
                raise ValueError(
                    "SQLite DATABASE_URL is not permitted in production; use PostgreSQL."
                )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
