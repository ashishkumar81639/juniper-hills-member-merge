from tests.factory import DAY2, page, raw
from tests.integration.test_idempotency import push


async def lookup(api, mbr_id):
    return await api.post("/v1/members/lookup", json={"source_record_id": mbr_id})


async def test_lookup_returns_the_merged_member_with_lineage(api):
    await push(api, page(raw("A", open_gaps=["CBP"]), raw("B", first_name="Bob", open_gaps=["EED"])))
    by_a, by_b = (await lookup(api, "A")).json(), (await lookup(api, "B")).json()
    assert by_a == by_b
    assert by_a["source_records"] == ["corvana:A", "corvana:B"]
    assert by_a["open_gaps"] == ["CBP", "EED"]
    assert by_a["lineage"]["first_name"]["record"] == "corvana:A"
    assert (await api.get(f"/v1/members/{by_a['golden_id']}")).json() == by_a
    assert (await lookup(api, "missing")).status_code == 404


async def test_golden_id_from_before_a_merge_still_works(api):
    await push(api, page(raw("B"), page=1, total=2))
    old_id = (await lookup(api, "B")).json()["golden_id"]
    await push(api, page(raw("A"), page=2, total=2))
    merged = (await api.get(f"/v1/members/{old_id}")).json()
    assert merged["golden_id"] != old_id
    assert merged["source_count"] == 2
    history = (await api.get(f"/v1/members/{old_id}/history")).json()["events"]
    assert [e["kind"] for e in history] == ["merge"]
    assert old_id in history[0]["details"]["records"]


async def test_worklist_order_and_exclusions(api):
    def member(n, **changes):
        return raw(str(n), last_name=f"Person{'abcdefghij'[n]}", phone=f"555-020-000{n}", **changes)

    await push(
        api,
        page(
            member(0, risk_level="Low"),
            member(1, risk_level="Very High"),
            member(2, risk_level="High", open_gaps=["CBP", "EED"]),
            member(3, risk_level="High"),
            member(4, risk_level="Very High", last_contact_outcome="wrong_number"),
            member(5, outreach_consent="revoked"),
            member(6, enrollment_status="deceased"),
            member(7, enrollment_status="pending"),
            member(8, open_gaps=[]),
            member(9, care_manager="Tester B."),
        ),
    )
    items = (await api.get("/v1/care-managers/Tester%20A./worklist")).json()["items"]
    assert [i["last_name"][-1] for i in items] == ["b", "c", "d", "a", "e"]
    assert items[0]["priority_reasons"] == ["risk:Very High", "gaps:1", "longest_wait_first"]

    # Same order when read two at a time.
    paged, cursor = [], None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        body = (await api.get("/v1/care-managers/Tester A./worklist", params=params)).json()
        paged += body["items"]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert paged == items

    # The list still shows excluded members, with the reason.
    everyone = (await api.get("/v1/members", params={"care_manager": "Tester A."})).json()["items"]
    assert len(everyone) == 9
    reasons = {m["last_name"][-1]: m["exclusion_reasons"] for m in everyone if not m["contactable"]}
    assert reasons == {"f": ["revoked"], "g": ["deceased"], "h": ["pending"], "i": ["no_open_gaps"]}


async def test_revoked_duplicate_removes_the_whole_person_from_the_worklist(api):
    revoked = raw("B", first_name="Bob", outreach_consent="revoked", last_contact_at=None)
    await push(api, page(raw("A"), revoked))
    assert (await api.get("/v1/care-managers/Tester A./worklist")).json()["items"] == []
    assert (await lookup(api, "A")).json()["exclusion_reasons"] == ["revoked"]


async def test_bad_record_holds_a_known_member_until_handled(api):
    await push(api, page(raw("A")))
    await push(api, page(raw("A", outreach_consent="withdrawn"), snapshot=DAY2))
    assert (await lookup(api, "A")).json()["exclusion_reasons"] == ["on_hold"]
    assert (await api.get("/v1/care-managers/Tester A./worklist")).json()["items"] == []

    replayed = (await api.post("/v1/quarantine/replay")).json()
    assert replayed == {"tried": 1, "accepted": 0, "still_quarantined": 1}
    [item] = (await api.get("/v1/quarantine")).json()["items"]
    assert item["reason"] == "invalid:outreach_consent"
    assert (await api.post(f"/v1/quarantine/{item['id']}/dismiss")).status_code == 200
    assert (await lookup(api, "A")).json()["contactable"] is True


async def test_record_missing_from_the_newest_export_is_flagged_not_deleted(api):
    await push(api, page(raw("A"), raw("X", birth_year=1970)))
    await push(api, page(raw("A"), snapshot=DAY2))
    assert "absent_from_latest_export" in (await lookup(api, "X")).json()["flags"]
    assert "absent_from_latest_export" not in (await lookup(api, "A")).json()["flags"]
