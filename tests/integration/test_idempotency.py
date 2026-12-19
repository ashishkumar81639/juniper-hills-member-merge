"""Replaying, reordering or repeating pages must never change the result."""

import asyncio
import json
from itertools import permutations

from sqlalchemy import text

from tests.factory import DAY1, DAY2, page, raw


def export_pages():
    """One person's three records are spread over three pages, next to awkward neighbours."""
    return [
        page(raw("B", first_name="Bob"), raw("T1", first_name="Jon", phone="555-010-3000"), page=1, total=3),
        page(
            raw("C", first_name="Rob", last_contact_at="2026-02-27T08:00:00-05:00", open_gaps=["EED"]),
            raw("T2", first_name="Jonathan", phone="555-010-3000"),
            raw("Q", outreach_consent="maybe"),
            page=2,
            total=3,
        ),
        page(
            raw("A", outreach_consent="unknown"),
            raw("T3", first_name="Jonas", phone="555-010-3000"),
            raw("N", phone="555-010-4000"),  # same name as A, other phone: review
            page=3,
            total=3,
        ),
    ]


async def push(api, *pages):
    for p in pages:
        response = await api.post("/v1/ingest/pages", json=p)
        assert response.status_code == 200, response.text
    return response.json()


async def test_any_page_order_and_any_repetition_gives_the_same_result(api, snapshot, wipe):
    pages = export_pages()
    await push(api, *pages)
    expected = await snapshot()
    assert len(expected["source_versions"]) == 7
    assert len(expected["golden_members"]) == 5  # A+B+C, N, T1, T2, T3
    assert len(expected["quarantine"]) == 1

    for order in permutations(pages):
        await wipe()
        await push(api, *order, order[0], *reversed(order))
        assert await snapshot() == expected


async def test_replay_writes_nothing_new(api, snapshot, session):
    pages = export_pages()
    await push(api, *pages)
    before = await snapshot()
    updated = text("SELECT golden_id, updated_at FROM golden_members ORDER BY 1")
    audit = text("SELECT count(*) FROM audit_events")
    times = (await session.execute(updated)).all()
    events = await session.scalar(audit)

    for p in pages:
        body = await push(api, p)
        assert body["records"]["new"] == 0
        assert body["run_status"] == "complete"
    assert await snapshot() == before
    assert (await session.execute(updated)).all() == times
    assert await session.scalar(audit) == events
    assert await session.scalar(text("SELECT count(*) FROM ingest_runs")) == 1


async def test_pages_pushed_at_the_same_moment_give_the_same_result(api, snapshot, wipe):
    pages = export_pages()
    await push(api, *pages)
    expected = await snapshot()
    await wipe()
    await asyncio.gather(*(push(api, p) for p in pages * 2))
    assert await snapshot() == expected


async def test_records_moving_between_pages_are_not_counted_twice(api, snapshot):
    await push(api, page(raw("A"), raw("X", birth_year=1970)))
    before = await snapshot()
    body = await push(api, page(raw("X", birth_year=1970), raw("A"), raw("A")))
    assert body["records"] == {"seen": 3, "new": 0, "unchanged": 3, "quarantined": 0}
    assert await snapshot() == before


async def test_replaying_an_old_export_after_a_new_one_changes_nothing(api, snapshot):
    old = page(raw("A"), raw("B", first_name="Bob"))
    new = page(raw("A", outreach_consent="revoked"), raw("B", first_name="Bob", open_gaps=[]), snapshot=DAY2)
    await push(api, old, new)
    after_new = await snapshot()
    await push(api, old)
    assert await snapshot() == after_new


async def test_export_order_does_not_matter(api, snapshot, wipe):
    """Day 2 arriving before day 1 ends in the same state, including a reused ID."""
    day1 = page(raw("A"), raw("R"), snapshot=DAY1)
    day2 = page(
        raw("A", last_contact_at=None, outreach_consent="revoked"),
        raw("R", first_name="Zelda", last_name="Another", birth_year=1980),
        snapshot=DAY2,
    )
    await push(api, day1, day2)
    expected = await snapshot()
    await wipe()
    await push(api, day2, day1)
    assert await snapshot() == expected


async def test_export_status(api):
    pages = export_pages()
    first = await push(api, pages[0])
    assert first["run_status"] == "running"
    done = await push(api, pages[2], pages[1])
    assert done["run_status"] == "complete"
    run = (await api.get(f"/v1/ingest/runs/{done['run_id']}")).json()
    assert (run["pages_stored"], run["records_quarantined"], run["problems"]) == (3, 1, [])

    moved = await push(api, page(raw("B", first_name="Bob"), page=3, total=3))
    assert moved["run_status"] == "inconsistent"


async def test_values_postgres_cannot_store_do_not_fail_the_page(api):
    odd_id = "Z" + chr(0) + chr(0xD800)  # NUL and half of a surrogate pair
    records = [None, float("nan"), {"mbr_id": odd_id}]
    body = json.dumps({"snapshot_date": "2026-03-01", "page": 1, "total_pages": 1, "data": records})
    response = await api.post("/v1/ingest/pages", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 200, response.text
    assert response.json()["records"]["quarantined"] == 3
