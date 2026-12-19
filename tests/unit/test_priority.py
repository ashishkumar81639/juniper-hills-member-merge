import pytest

from app.domain.eligibility import exclusion_reasons
from app.domain.priority import priority
from app.domain.survivorship import build_golden
from tests.factory import record


def golden(**changes):
    return build_golden([record(**changes)])


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"outreach_consent": "revoked"}, "revoked"),
        ({"enrollment_status": "deceased"}, "deceased"),
        ({"enrollment_status": "pending"}, "pending"),
        ({"open_gaps": []}, "no_open_gaps"),
        ({"open_gaps": ["OTHER"]}, "no_open_gaps"),
    ],
)
def test_who_must_not_be_called(changes, reason):
    assert exclusion_reasons(golden(**changes), on_hold=False) == [reason]


def test_hold_excludes_and_unknown_consent_does_not():
    assert exclusion_reasons(golden(), on_hold=True) == ["on_hold"]
    unknown = golden(outreach_consent="unknown")
    assert exclusion_reasons(unknown, on_hold=False) == []
    assert "ask_consent" in unknown.flags


def test_call_order():
    """Each member beats the next one on exactly one rule, in rule order."""
    in_order = [
        golden(risk_level="Very High", open_gaps=["CBP"]),
        golden(risk_level="High", open_gaps=["CBP", "EED"]),
        golden(risk_level="High", last_contact_at=None, last_contact_outcome=None),
        golden(risk_level="High", last_contact_at="2026-01-01T00:00:00Z"),
        golden(risk_level="High", last_contact_at="2026-02-01T00:00:00Z"),
        golden(risk_level="Low"),
        golden(risk_level=None),
        golden(risk_level="Very High", last_contact_outcome="wrong_number"),
    ]
    keys = [priority(g) for g in in_order]
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)


def test_codes_outside_the_three_measures_do_not_raise_priority():
    assert priority(golden(open_gaps=["CBP", "XX1", "XX2"])) == priority(golden(open_gaps=["CBP"]))
