from datetime import UTC, datetime

from app.domain.survivorship import build_golden, build_record
from app.domain.types import Outcome
from tests.factory import DAY1, DAY2, DAY3, record, version

EARLY, LATE = "2026-02-01T10:00:00Z", "2026-02-20T10:00:00Z"


def golden(*records, outcomes=()):
    return build_golden(list(records), list(outcomes))


# --- Versions of one record ---


def test_newest_event_time_wins_even_if_it_arrived_first():
    newer = version(first=DAY1, last_contact_at=LATE, risk_level="Low")
    older = version(first=DAY2, last_contact_at=EARLY, risk_level="High")
    for order in ([newer, older], [older, newer]):
        assert golden(build_record(order)).risk_level == "Low"


def test_consent_given_again_is_honoured_when_content_is_identical_to_an_old_version():
    granted = version(first=DAY1, last=DAY3)  # exported on day 1 and again on day 3
    revoked = version(first=DAY2, outreach_consent="revoked")
    assert golden(build_record([granted, revoked])).outreach_consent == "granted"


def test_revoked_in_the_newest_export_counts_even_with_an_older_contact_time():
    before = version(first=DAY1, last_contact_at=LATE)
    after = version(first=DAY2, last_contact_at=None, outreach_consent="revoked")
    assert golden(build_record([before, after])).outreach_consent == "revoked"


def test_reused_id_is_held_back_until_accepted():
    before = version(first=DAY1, last=DAY3)
    other_person = version(first=DAY2, first_name="Zelda", last_name="Another", birth_year=1980)
    disputed = build_record([before, other_person])
    assert disputed.current == before
    assert disputed.disputed == ((before, other_person),)

    accepted = build_record([before, other_person], frozenset({other_person.raw_hash}))
    assert accepted.disputed == ()
    assert accepted.current == other_person


def test_last_name_change_alone_is_not_a_new_person():
    r = build_record([version(), version(first=DAY2, last_name="Married")])
    assert r.disputed == ()
    assert golden(r).last_name == "Married"


# --- Records of one person ---


def test_conflicts_resolve_by_event_time_compared_in_utc():
    # 23:30-05:00 is 04:30Z next day, later than 02:00Z although the text looks earlier.
    a = record("A", last_contact_at="2026-02-10T23:30:00-05:00", first_name="Bob")
    b = record("B", last_contact_at="2026-02-11T02:00:00Z", first_name="Robert")
    g = golden(b, a)
    assert g.first_name == "Bob"
    assert g.lineage["first_name"] == {"record": "corvana:A", "rule": "newest"}


def test_revoked_anywhere_wins_and_unknown_is_not_an_opt_out():
    old_revoked = record("A", last_contact_at=EARLY, outreach_consent="revoked")
    new_granted = record("B", last_contact_at=LATE)
    g = golden(old_revoked, new_granted)
    assert g.outreach_consent == "revoked"
    assert "consent_conflict" in g.flags
    unknown = golden(record("A", outreach_consent="unknown"), new_granted)
    assert unknown.outreach_consent == "granted"


def test_deceased_is_sticky():
    r = build_record(
        [version(first=DAY1, enrollment_status="deceased"), version(first=DAY2, last_contact_at=LATE)]
    )
    g = golden(r)
    assert g.enrollment_status == "deceased"
    assert "deceased_reversed" in g.flags


def test_gaps_are_the_union_of_the_newest_export_only():
    a = record("A", first=DAY1, last=DAY2, open_gaps=["CBP"])  # unchanged, exported again on day 2
    b = record("B", first=DAY2, open_gaps=["EED"])
    stale = record("C", first=DAY1, open_gaps=["BCS-E"])
    assert golden(a, b, stale).open_gaps == ["CBP", "EED"]


def test_closed_gap_is_removed_and_unknown_gaps_keep_the_last_known():
    closed = build_record([version(open_gaps=["CBP"]), version(first=DAY2, open_gaps=[])])
    assert golden(closed).open_gaps == []
    unknown = build_record([version(open_gaps=["CBP"]), version(first=DAY2, open_gaps=None)])
    assert golden(unknown).open_gaps == ["CBP"]
    assert "gaps_unknown" in golden(unknown).flags


def test_tie_on_care_manager_is_stable_and_flagged():
    a, b = record("A", care_manager="Tester A."), record("B", care_manager="Tester B.")
    assert golden(a, b).care_manager == golden(b, a).care_manager == "Tester A."
    assert "care_manager_conflict" in golden(a, b).flags


def test_only_a_newer_reported_call_replaces_the_contact():
    r = record("A", last_contact_at="2026-02-10T10:00:00Z", last_contact_outcome="voicemail")
    older = Outcome("1", "reached", datetime(2026, 2, 1, tzinfo=UTC))
    newer = Outcome("2", "wrong_number", datetime(2026, 2, 12, tzinfo=UTC))
    assert golden(r, outcomes=[older]).last_contact_outcome == "voicemail"
    g = golden(r, outcomes=[older, newer])
    assert (g.last_contact_outcome, g.last_contact_at) == ("wrong_number", newer.contacted_at)
    assert "verify_phone" in g.flags
