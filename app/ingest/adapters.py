"""One adapter per (source, schema version). A new vendor schema is one new entry here."""

from typing import Any

from app.domain.types import Member
from app.domain.validate import Rejected, validate

ADAPTERS = {
    ("corvana", "v1"): validate,
}


def adapt(source: str, schema_version: str, raw: Any) -> tuple[Member, tuple[str, ...]]:
    adapter = ADAPTERS.get((source, schema_version))
    if adapter is None:
        raise Rejected("unknown_schema_version")
    return adapter(raw)
