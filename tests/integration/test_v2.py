"""v1 and v2 records in one feed, and the v1 cutover."""

from itertools import permutations

import pytest

from app.config import get_settings
from tests.factory import page, raw
from tests.integration.test_idempotency import push
from tests.integration.test_members import lookup
from tests.integration.test_pull import corvana, pull_now, serve  # noqa: F401

EARLIER, LATER = "2026-03-05T06:00:00Z", "2026-03-06T06:00:00Z"


def raw2(key="T-1", at=LATER, consent="active", coverage="enrolled", **changes) -> dict:
    """The same person as raw(), in the v2 format."""
    record = {
        "schema_version": 2,
        "member_key": key,
        "name": {"given": "Robert", "family": "Quillfeather"},
        "sex": "M",
        "birth_year": 1950,
        "language": "en",
        "phone": "555-010-2000",
        "assigned_cm": "Tester A.",
        "risk_tier": 3,
        "gaps": [{"measure": "CBP", "opened": "2026-01-05"}],
        "last_contact": {"at": "2026-02-10T10:00:00Z", "outcome": "no_answer"},
        "consent": {"outreach": {"status": consent, "updated_at": None}},
        "coverage": {"status": coverage},
        "source_updated_at": at,
    }
    return record | changes


def feed(*records, number=1, total=None) -> dict:
    return {"page": number, "page_size": 50, "total": total or len(records), "records": list(records)}


async def member(api, key="T-1") -> dict:
    response = await lookup(api, key)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def v1_is_retired(monkeypatch):
    monkeypatch.setattr(get_settings(), "accepted_schema_versions", ["v2"])


async def test_v2_means_the_same_as_v1(api, wipe):
    await push(api, page(raw(extracted_at=LATER)))
    v1 = await member(api)
    await wipe()
    await push(api, page(raw2()))
    assert await member(api) == v1


@pytest.mark.parametrize("consent_v2, consent_v1", [("withdrawn", "granted"), ("active", "revoked")])
@pytest.mark.parametrize("v2_at, v1_at", [(EARLIER, LATER), (LATER, EARLIER), (LATER, LATER)])
async def test_withdrawal_sticks_whichever_version_is_newer(
    api, snapshot, wipe, consent_v2, consent_v1, v2_at, v1_at
):
    records = [raw2(at=v2_at, consent=consent_v2), raw(extracted_at=v1_at, outreach_consent=consent_v1)]
    seen = []
    for order in permutations(records):
        await wipe()
        await push(api, feed(*order))
        assert (await member(api))["exclusion_reasons"] == ["revoked"]
        seen.append(await snapshot())
    assert seen[0] == seen[1]


@pytest.mark.parametrize("v2_at, v1_at, winner", [
    (EARLIER, LATER, "555-010-1111"), (LATER, EARLIER, "555-010-2222"), (LATER, LATER, "555-010-2222"),
])  # fmt: skip
async def test_later_source_time_wins_and_v2_wins_a_tie(api, v2_at, v1_at, winner):
    v1 = raw(extracted_at=v1_at, phone="555-010-1111", last_contact_at="2026-02-20T10:00:00Z")
    await push(api, feed(v1, raw2(at=v2_at, phone="555-010-2222")))
    assert (await member(api))["phone"] == winner


async def test_v2_updates_a_member_merged_from_v1_and_keeps_the_merge(api):
    await push(api, page(raw("A"), raw("B", first_name="Bob")))
    before = await member(api, "A")
    await push(api, feed(raw2("A", risk_tier=4)))
    after = await member(api, "B")
    assert (after["golden_id"], after["source_count"], after["risk_level"]) == (
        before["golden_id"], 2, "Very High",
    )  # fmt: skip


async def test_a_merged_record_missing_from_the_feed_keeps_its_gaps(api):
    await push(api, page(raw("A"), raw("B", first_name="Bob", open_gaps=["EED"])))
    await push(api, feed(raw2("A")))
    assert (await member(api, "A"))["open_gaps"] == ["CBP", "EED"]


async def test_exact_duplicate_and_replay_change_nothing(api, snapshot):
    await push(api, feed(raw2(), raw2()))
    before = await snapshot()
    body = await push(api, feed(raw2(), raw2()))
    assert (body["records"]["new"], await snapshot()) == (0, before)


async def test_v2_codes(api):
    contact = {"at": "2026-02-10T10:00:00Z", "outcome": "left_voicemail"}
    people = [
        raw2("D", coverage="disenrolled", birth_year=1941, phone="555-010-0001"),
        raw2("V", last_contact=contact, consent="not_recorded", birth_year=1942, phone="555-010-0002"),
    ]
    await push(api, feed(*people))
    assert (await member(api, "D"))["exclusion_reasons"] == ["disenrolled"]
    v = await member(api, "V")
    assert (v["last_contact_outcome"], v["outreach_consent"], v["contactable"]) == (
        "voicemail",
        "unknown",
        True,
    )


@pytest.mark.parametrize("broken", [
    {"consent": {"outreach": {"status": ["x"]}}}, {"coverage": None},
    {"coverage": {"status": "paused"}}, {"name": None}, {"schema_version": 3},
])  # fmt: skip
async def test_unreadable_v2_record_holds_its_member(api, broken):
    await push(api, page(raw()))
    await push(api, feed(raw2(**broken), raw2("OK", birth_year=1941, phone="555-010-0001")))
    assert (await member(api))["exclusion_reasons"] == ["on_hold"]
    assert (await member(api, "OK"))["contactable"] is True


async def test_bad_operational_v2_fields_do_not_fail_the_page(api):
    bad = raw2(risk_tier=True, gaps=[1], last_contact="x", source_updated_at="soon")
    await push(api, feed(bad))
    flags = (await member(api))["flags"]
    assert {"invalid:risk_level", "invalid:open_gaps", "invalid:source_time"} <= set(flags)


async def test_people_missing_from_an_undated_feed_are_not_flagged_absent(api):
    other = raw("X", birth_year=1941, phone="555-010-0001")
    await push(api, page(raw(), other))
    body = await push(api, feed(raw2()))
    assert body["run_status"] == "complete"
    assert "absent_from_latest_export" not in (await member(api, "X"))["flags"]


async def test_pull_follows_the_overlap_pages(api, corvana):  # noqa: F811
    first = raw2("A", at=EARLIER)
    second = raw2("B", birth_year=1941, phone="555-010-0001")
    serve(corvana, feed(first, total=51), feed(second, number=2, total=51))
    run = await pull_now(api)
    assert (run["status"], run["pages_stored"], run["problems"]) == ("complete", 2, ["undated_export"])


async def test_after_the_cutover_v1_changes_nothing_and_empties_no_list(api, monkeypatch):
    other = raw("X", birth_year=1941, phone="555-010-0001")
    await push(api, page(raw(), other))
    before = await member(api)
    monkeypatch.setattr(get_settings(), "accepted_schema_versions", ["v2"])
    late = raw(extracted_at=LATER, risk_level="Low")
    late_opt_out = other | {"extracted_at": LATER, "outreach_consent": "revoked"}
    await push(api, feed(late, late_opt_out))
    assert await member(api) == before
    assert (await member(api, "X"))["exclusion_reasons"] == ["on_hold"]

    # Rollback: accept v1 again and replay.
    monkeypatch.setattr(get_settings(), "accepted_schema_versions", ["v1", "v2"])
    assert (await api.post("/v1/quarantine/replay")).json()["still_quarantined"] == 0
    assert (await member(api))["risk_level"] == "Low"
    assert (await member(api, "X"))["exclusion_reasons"] == ["revoked"]


async def test_v2_still_lands_after_the_cutover(api, v1_is_retired):
    await push(api, feed(raw2()))
    assert (await member(api))["contactable"] is True
