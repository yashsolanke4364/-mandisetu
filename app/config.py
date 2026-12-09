"""Application configuration.

All runtime configuration is read from the environment exactly once, validated,
and then exposed as an immutable ``Settings`` object.  Nothing else in the code
base reads ``os.environ`` directly, which keeps configuration auditable and makes
tests able to swap settings deterministically.

Secrets (``GEMINI_API_KEY``, ``DATA_GOV_API_KEY``, ``SESSION_SECRET``) are never
logged or returned by any endpoint; see :mod:`app.logging_setup` for redaction.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

APP_NAME = "MandiSetu"
APP_VERSION = "1.0.0"

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
SEED_DIR = Path(__file__).resolve().parent / "data" / "seed"

_TRUE = {"1", "true", "yes", "on"}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUE


def _env_int(name: str, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"Environment variable {name} must be <= {maximum}")
    return value


def _env_str(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable, validated runtime settings."""

    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000

    # --- Secrets -------------------------------------------------------
    session_secret: str = field(repr=False, default="")
    gemini_api_key: str = field(repr=False, default="")
    data_gov_api_key: str = field(repr=False, default="")

    # --- External services --------------------------------------------
    gemini_model: str = "gemini-2.0-flash"
    gemini_endpoint: str = "https://generativelanguage.googleapis.com/v1beta/models"
    gemini_timeout_s: float = 12.0
    agmarknet_resource_id: str = "9ef84268-d588-465a-a308-a864a43d0070"
    agmarknet_endpoint: str = "https://api.data.gov.in/resource"
    agmarknet_timeout_s: float = 8.0
    live_data_enabled: bool = False

    # --- Caching / limits ----------------------------------------------
    price_cache_ttl_s: int = 900
    advisor_cache_ttl_s: int = 600
    rate_limit_per_minute: int = 120
    advisor_rate_limit_per_minute: int = 12
    max_body_bytes: int = 64 * 1024

    # --- Behaviour ------------------------------------------------------
    log_level: str = "INFO"
    docs_enabled: bool = True

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def gemini_enabled(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def agmarknet_enabled(self) -> bool:
        return self.live_data_enabled and bool(self.data_gov_api_key)


def load_settings() -> Settings:
    """Read and validate settings from the process environment."""
    environment = _env_str("APP_ENV", "development").lower()
    if environment not in {"development", "test", "production"}:
        raise ValueError("APP_ENV must be one of: development, test, production")

    session_secret = _env_str("SESSION_SECRET")
    if not session_secret:
        if environment == "production":
            raise ValueError(
                "SESSION_SECRET must be set in production. "
                "Generate one with: python -c \"import secrets;print(secrets.token_urlsafe(48))\""
            )
        # Ephemeral per-process secret keeps local development zero-config while
        # still signing tokens with real entropy.
        session_secret = secrets.token_urlsafe(48)

    return Settings(
        environment=environment,
        host=_env_str("HOST", "127.0.0.1"),
        port=_env_int("PORT", 8000, minimum=1, maximum=65535),
        session_secret=session_secret,
        gemini_api_key=_env_str("GEMINI_API_KEY"),
        data_gov_api_key=_env_str("DATA_GOV_API_KEY"),
        gemini_model=_env_str("GEMINI_MODEL", "gemini-2.0-flash"),
        live_data_enabled=_env_bool("LIVE_DATA_ENABLED", False),
        price_cache_ttl_s=_env_int("PRICE_CACHE_TTL_S", 900, minimum=0, maximum=86_400),
        advisor_cache_ttl_s=_env_int("ADVISOR_CACHE_TTL_S", 600, minimum=0, maximum=86_400),
        rate_limit_per_minute=_env_int("RATE_LIMIT_PER_MINUTE", 120, minimum=1, maximum=10_000),
        advisor_rate_limit_per_minute=_env_int(
            "ADVISOR_RATE_LIMIT_PER_MINUTE", 12, minimum=1, maximum=1_000
        ),
        log_level=_env_str("LOG_LEVEL", "INFO").upper(),
        docs_enabled=_env_bool("DOCS_ENABLED", environment != "production"),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide cached settings accessor."""
    return load_settings()
