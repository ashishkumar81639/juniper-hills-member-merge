"""Vendor JSON record -> Member, by class of field.

Identity or safety field bad    -> reject (quarantine). We never guess who someone is or
                                   whether they may be called.
Operational field bad           -> accept, set it to None, add a flag.
"""

from datetime import date
from typing import Any

from app.domain import rules
from app.domain.normalize import normalize_name, parse_utc, phone_digits
from app.domain.types import Member


class Rejected(Exception):
    """Carries a reason code only, never a value."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def record_id(raw: Any, field: str = "mbr_id") -> str | None:
    value = raw.get(field) if isinstance(raw, dict) else None
    return value.strip() if isinstance(value, str) and 0 < len(value.strip()) <= 100 else None


def validate(raw: Any) -> tuple[Member, tuple[str, ...]]:
    if not isinstance(raw, dict):
        raise Rejected("not_an_object")
    if record_id(raw) is None:
        raise Rejected("invalid:mbr_id")

    for name in ("first_name", "last_name"):
        if not isinstance(raw.get(name), str) or not normalize_name(raw[name]):
            raise Rejected(f"invalid:{name}")
    year = raw.get("birth_year")
    if type(year) is not int or not 1900 <= year <= date.today().year:
        raise Rejected("invalid:birth_year")
    for name, allowed in (("outreach_consent", rules.CONSENT), ("enrollment_status", rules.ENROLLMENT)):
        if not isinstance(raw.get(name), str) or raw[name] not in allowed:
            raise Rejected(f"invalid:{name}")

    flags: set[str] = set()

    def optional(name: str, allowed=None) -> str | None:
        value = raw.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip() or (allowed and value not in allowed):
            flags.add(f"invalid:{name}")
            return None
        return value.strip()

    phone = optional("phone")
    if phone and not phone_digits(phone):
        flags.add("invalid:phone")
        phone = None

    language = optional("preferred_language")
    care_manager = optional("care_manager")
    if care_manager is None:
        flags.add("missing:care_manager")  # would otherwise silently be on nobody's list

    contact = None
    if contact_text := optional("last_contact_at"):
        try:
            contact = parse_utc(contact_text)
            if contact is None:
                flags.add("timestamp_no_timezone")
        except (ValueError, OverflowError):
            flags.add("invalid:last_contact_at")

    gaps = raw.get("open_gaps")
    if isinstance(gaps, list) and all(isinstance(g, str) for g in gaps):
        gaps = tuple(sorted(set(gaps)))
        if set(gaps) - rules.MEASURES:
            flags.add("unknown_gap_code")
    else:
        if gaps is not None:
            flags.add("invalid:open_gaps")
        gaps = None

    member = Member(
        first_name=raw["first_name"].strip(),
        last_name=raw["last_name"].strip(),
        birth_year=year,
        outreach_consent=raw["outreach_consent"],
        enrollment_status=raw["enrollment_status"],
        sex=optional("sex", {"M", "F", "X"}),
        phone=phone,
        preferred_language=rules.LANGUAGE_CODES.get(language, language),
        care_manager=care_manager,
        risk_level=optional("risk_level", rules.RISK_RANK),
        open_gaps=gaps,
        last_contact_at=contact,
        last_contact_outcome=optional("last_contact_outcome", rules.OUTCOMES),
    )
    return member, tuple(sorted(flags))
