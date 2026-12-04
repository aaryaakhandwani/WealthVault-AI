from functools import lru_cache
from typing import List, Literal, Union
import json

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    AUTH_ENFORCEMENT_MODE: Literal["disabled", "required"] = "disabled"

    @field_validator("ENVIRONMENT", "AUTH_ENFORCEMENT_MODE", mode="before")
    @classmethod
    def normalize_environment(cls, value: Union[str, None]) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value  # type: ignore[return-value]

    @field_validator("ALLOWED_ORIGINS", "TRUSTED_HOSTS", mode="before")
    @classmethod
    def parse_string_list(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            if stripped.startswith("[") and stripped.endswith("]"):
                try:
                    parsed = json.loads(stripped)
                    if isinstance(parsed, list):
                        return [str(i).strip() for i in parsed if str(i).strip()]
                except json.JSONDecodeError:
                    pass
            return [i.strip() for i in stripped.split(",") if i.strip()]
        if isinstance(v, list):
            return [str(i).strip() for i in v if str(i).strip()]
        return []

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        has_wildcard_origin = any(origin == "*" for origin in self.ALLOWED_ORIGINS)
        if self.CORS_ALLOW_CREDENTIALS and has_wildcard_origin:
            raise ValueError(
                "CORS_ALLOW_CREDENTIALS=true cannot be combined with wildcard '*' in ALLOWED_ORIGINS."
            )
        if self.ENVIRONMENT == "production":
            if self.DEBUG:
                raise ValueError("DEBUG=true is not permitted when ENVIRONMENT=production.")
            if has_wildcard_origin:
                raise ValueError(
                    "Wildcard '*' in ALLOWED_ORIGINS is not permitted when ENVIRONMENT=production."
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
