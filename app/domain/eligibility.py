"""Who must not be on a call list, and why."""

from app.domain import rules
from app.domain.types import Golden, Member


def must_never_be_called(g: Golden | Member) -> bool:
    return g.outreach_consent == "revoked" or g.enrollment_status == "deceased"


def exclusion_reasons(g: Golden, on_hold: bool, may_be_opted_out: bool = False) -> list[str]:
    """may_be_opted_out: an unanswered review item says this could be the same person as someone
    who must never be called. Until a human answers, we don't risk the call."""
    reasons = []
    if g.enrollment_status in ("deceased", "pending", "disenrolled"):
        reasons.append(g.enrollment_status)
    if g.outreach_consent == "revoked":
        reasons.append("revoked")
    if on_hold:
        reasons.append("on_hold")
    if may_be_opted_out:
        reasons.append("possible_match_opted_out")
    if not rules.MEASURES.intersection(g.open_gaps):
        reasons.append("no_open_gaps")
    return reasons
