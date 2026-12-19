"""All settings come from environment variables."""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # Secret. Golden IDs are derived from it, so changing it changes every golden ID.
    golden_id_namespace: str
    # JSON {tenant_id: sha256 hex of that tenant's API key}. Plain keys are never configured.
    bootstrap_tenants: dict[str, str] = {}

    db_pool_size: int = 5
    db_max_overflow: int = 5
    max_body_bytes: int = 2 * 1024 * 1024
    block_cap: int = 50
    log_level: str = "INFO"

    corvana_base_url: str = ""
    corvana_token: str = ""
    rate_limit_rps: float = 2.5
    mock_corvana: bool = False
    port: int = 8000

    @field_validator("database_url")
    @classmethod
    def use_asyncpg(cls, url: str) -> str:
        """Railway gives postgres(ql)://; the async driver needs its own scheme."""
        for scheme in ("postgresql://", "postgres://"):
            if url.startswith(scheme):
                return "postgresql+asyncpg://" + url.removeprefix(scheme)
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
