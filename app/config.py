"""All settings come from environment variables."""

from datetime import time
from functools import lru_cache

from pydantic import BaseModel, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.ingest.adapters import ADAPTERS


class VendorSource(BaseModel):
    base_url: str
    token: str = ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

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

    # JSON {tenant_id: {"base_url": ..., "token": ...}}. Secret. Each tenant pulls only from its own
    # vendor account, so one tenant's export can never land in another.
    vendor_sources: dict[str, VendorSource] = {}
    # Vendor formats we accept now. At the v1 cutover set it to ["v2"]. Stored records are not affected.
    accepted_schema_versions: list[str] = ["v1", "v2"]
    daily_pull_utc: time | None = None  # "10:00". Empty: no schedule, start pulls through the API
    session_hours: float = 8
    rate_limit_rps: float = 2.5  # the vendor allows 3
    retry_base_seconds: float = 0.5
    mock_corvana: bool = False
    mock_tenant: str = "demo-mock"  # the only tenant that pulls the mock's invented people
    port: int = 8000

    @model_validator(mode="after")
    def mock_serves_its_own_tenant(self):
        if self.mock_corvana:
            url = f"http://127.0.0.1:{self.port}/mock/corvana/v1"
            self.vendor_sources = self.vendor_sources | {self.mock_tenant: VendorSource(base_url=url)}
        return self

    @field_validator("accepted_schema_versions")
    @classmethod
    def only_versions_we_can_read(cls, versions: list[str]) -> list[str]:
        """A typo must stop the start, not quietly quarantine the whole feed."""
        if not versions or set(versions) - ADAPTERS.keys():
            raise ValueError(f"choose one or more of {sorted(ADAPTERS)}")
        return versions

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
