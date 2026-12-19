"""Call order. Every part sorts ascending, so the first row is the first call."""

from datetime import UTC, datetime, time
from typing import NamedTuple

from app.domain import rules
from app.domain.types import Golden

NEVER_CONTACTED = datetime(1900, 1, 1, tzinfo=UTC)


class Priority(NamedTuple):
    tier: int  # 0 = callable, 1 = last call reached a wrong number
    risk: int  # 0 = Very High
    gaps: int  # minus the number of open gaps in scope
    contact: datetime  # longest wait first


def priority(g: Golden) -> Priority:
    contact = g.last_contact_at or NEVER_CONTACTED
    if "contact_after_snapshot" in g.flags:
        contact = datetime.combine(g.last_seen_snapshot, time.max, UTC)
    return Priority(
        tier=1 if "verify_phone" in g.flags else 0,
        risk=rules.RISK_RANK.get(g.risk_level, rules.UNKNOWN_RISK_RANK),
        gaps=-len(rules.MEASURES.intersection(g.open_gaps)),
        contact=contact,
    )


def priority_reasons(risk_level, open_gaps, last_contact_at, flags) -> list[str]:
    reasons = [f"risk:{risk_level or 'unknown'}", f"gaps:{len(rules.MEASURES.intersection(open_gaps))}"]
    reasons.append("never_contacted" if last_contact_at is None else "longest_wait_first")
    if "verify_phone" in flags:
        reasons.append("wrong_number_last")
    return reasons
