"""Who must not be on a call list, and why."""

from app.domain import rules
from app.domain.types import Golden


def exclusion_reasons(g: Golden, on_hold: bool) -> list[str]:
    reasons = []
    if g.enrollment_status in ("deceased", "pending"):
        reasons.append(g.enrollment_status)
    if g.outreach_consent == "revoked":
        reasons.append("revoked")
    if on_hold:
        reasons.append("on_hold")
    if not rules.MEASURES.intersection(g.open_gaps):
        reasons.append("no_open_gaps")
    return reasons
