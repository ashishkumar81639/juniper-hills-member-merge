"""All settings come from environment variables."""

from functools import lru_cache

from pydantic import field_validator, model_validator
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
    rate_limit_rps: float = 2.5  # the vendor allows 3
    retry_base_seconds: float = 0.5
    mock_corvana: bool = False
    mock_tenant: str = "demo-mock"  # the only tenant that may pull the mock's invented people
    port: int = 8000

    @model_validator(mode="after")
    def mock_is_the_default_source(self):
        if self.mock_corvana and not self.corvana_base_url:
            self.corvana_base_url = f"http://127.0.0.1:{self.port}/mock/corvana/v1"
        return self

    def may_pull(self, tenant_id: str) -> bool:
        from_mock = "/mock/corvana/" in self.corvana_base_url
        return bool(self.corvana_base_url) and (not from_mock or tenant_id == self.mock_tenant)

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
