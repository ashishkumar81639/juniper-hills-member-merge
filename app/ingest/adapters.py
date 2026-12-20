"""Vendor format -> our own Member. One adapter per schema version: a new vendor format is one new
entry here, and nothing after this file knows which format a record came in.

Adapters say what we CAN read. The setting ACCEPTED_SCHEMA_VERSIONS says what we DO accept.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.domain.normalize import parse_utc
from app.domain.types import Member
from app.domain.validate import Rejected, record_id, validate


def _at(raw: Any, *path: str) -> Any:
    """A nested value, or None when any part of the path is missing or not an object."""
    for name in path:
        raw = raw.get(name) if isinstance(raw, dict) else None
    return raw


def _translate(codes: dict, value: Any) -> Any:
    """Our word for a vendor code. An unknown code becomes a word validate() refuses: never guessed."""
    if value is None:
        return None
    known = isinstance(value, str | int) and not isinstance(value, bool)
    return codes.get(value, "unrecognized") if known else "unrecognized"


V2_CONSENT = {"active": "granted", "withdrawn": "revoked", "not_recorded": "unknown"}
V2_COVERAGE = {"enrolled": "active", "disenrolled": "disenrolled", "deceased": "deceased"}
V2_RISK = {1: "Low", 2: "Moderate", 3: "High", 4: "Very High"}


def _from_v2(raw: Any) -> tuple[Member, tuple[str, ...]]:
    """Renames only. The checks are the same ones v1 goes through."""
    if not isinstance(raw, dict):
        raise Rejected("not_an_object")
    gaps = raw.get("gaps")
    if isinstance(gaps, list):
        gaps = [_at(gap, "measure") for gap in gaps]
    outcome = _at(raw, "last_contact", "outcome")
    return validate(
        {
            "mbr_id": raw.get("member_key"),
            "first_name": _at(raw, "name", "given"),
            "last_name": _at(raw, "name", "family"),
            "birth_year": raw.get("birth_year"),
            "sex": raw.get("sex"),
            "phone": raw.get("phone"),
            "preferred_language": raw.get("language"),
            "care_manager": raw.get("assigned_cm"),
            "risk_level": _translate(V2_RISK, raw.get("risk_tier")),
            "open_gaps": gaps,
            "last_contact_at": _at(raw, "last_contact", "at"),
            # Seen in the feed but not in the changelog.
            "last_contact_outcome": "voicemail" if outcome == "left_voicemail" else outcome,
            "outreach_consent": _translate(V2_CONSENT, _at(raw, "consent", "outreach", "status")),
            "enrollment_status": _translate(V2_COVERAGE, _at(raw, "coverage", "status")),
        }
    )


@dataclass(frozen=True)
class Adapter:
    rank: int  # a higher rank wins when two records have the same source time
    id_field: str
    time_field: str  # when the vendor last changed (v2) or extracted (v1) the record
    to_member: Callable[[Any], tuple[Member, tuple[str, ...]]]


ADAPTERS = {
    "v1": Adapter(1, "mbr_id", "extracted_at", validate),
    "v2": Adapter(2, "member_key", "source_updated_at", _from_v2),
}


def version_name(value: Any) -> str:
    """2, "2" and "v2" all mean v2."""
    return "v" + str(value).strip().lower().removeprefix("v")[:20]


def version_of(raw: Any, page_version: str) -> str:
    """Each record says its own version, because one page can hold both. Without one, the page's."""
    value = raw.get("schema_version") if isinstance(raw, dict) else None
    return page_version if value is None else version_name(value)


def adapt(schema_version: str, raw: Any) -> tuple[Member, tuple[str, ...]]:
    adapter = ADAPTERS.get(schema_version)
    if adapter is None:
        raise Rejected("unknown_schema_version")
    member, flags = adapter.to_member(raw)
    if raw.get(adapter.time_field) is not None and source_time(schema_version, raw) is None:
        flags = tuple(sorted({*flags, "invalid:source_time"}))
    return member, flags


def find_record_id(raw: Any) -> str | None:
    """Looks in every version's ID field, so even a record we can't read puts its member on hold."""
    return next((found for a in ADAPTERS.values() if (found := record_id(raw, a.id_field))), None)


def source_time(schema_version: str, raw: Any) -> datetime | None:
    adapter = ADAPTERS.get(schema_version)
    value = raw.get(adapter.time_field) if adapter and isinstance(raw, dict) else None
    try:
        return parse_utc(value) if isinstance(value, str) else None
    except (ValueError, OverflowError):
        return None


def version_rank(schema_version: str) -> int:
    adapter = ADAPTERS.get(schema_version)
    return adapter.rank if adapter else 0
