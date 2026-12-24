"""
Authentication settings (PHASE 2 - TASK 19).

Read from the environment / backend/.env with the AUTH_ prefix:
  AUTH_SECRET_KEY                (required, >= 32 chars, no default)
  AUTH_ACCESS_TOKEN_TTL_MINUTES  (default 15)
  AUTH_REFRESH_TOKEN_TTL_DAYS    (default 14)

There is deliberately NO fallback secret. If the key is missing or too
short, startup fails with a message that never contains the value.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseSettings):
    secret_key: str = Field(min_length=32)
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_ttl_days: int = Field(default=14, ge=1, le=90)

    model_config = SettingsConfigDict(
        env_prefix="AUTH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_auth_settings() -> AuthSettings:
    try:
        return AuthSettings()
    except ValidationError:
        raise RuntimeError(
            "Invalid authentication configuration: AUTH_SECRET_KEY must be set "
            "(at least 32 random characters) in the environment or backend/.env."
        ) from None