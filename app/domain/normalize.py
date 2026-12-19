"""Turn messy values into comparable ones."""

import unicodedata
from datetime import UTC, datetime


def normalize_name(name: str) -> str:
    """Letters only, no accents, lower case: O'Brien -> obrien, José -> jose."""
    decomposed = unicodedata.normalize("NFKD", name).casefold()
    return "".join(c for c in decomposed if c.isalpha())


def phone_digits(phone: str | None) -> str | None:
    digits = "".join(c for c in phone or "" if c.isdigit())
    if len(digits) == 11 and digits.startswith("1"):  # US country code
        digits = digits[1:]
    return digits if len(digits) >= 7 else None


def parse_utc(value: str) -> datetime | None:
    """UTC time, or None when the text has no timezone (we don't guess one)."""
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(UTC) if parsed.tzinfo else None
