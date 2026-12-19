from app.rebuild import rebuild_tenant
from tests.factory import DAY2, page, raw
from tests.integration.test_idempotency import push
from tests.integration.test_members import lookup


async def test_reviewer_merges_an_unsure_pair(api, snapshot):
    unsure = page(raw("A"), raw("B", phone="555-010-9999"))
    await push(api, unsure)
    [item] = (await api.get("/v1/review-items")).json()["items"]
    assert item["reasons"] == ["phone_differs"]
    url = f"/v1/review-items/{item['id']}/decision"
    assert (await api.post(url, json={"decision": "accept"})).status_code == 422
    assert (await api.post(url, json={"decision": "merge"})).status_code == 200
    assert (await api.post(url, json={"decision": "merge"})).json()["error"]["code"] == "already_decided"
    assert (await lookup(api, "A")).json()["source_count"] == 2

    before = await snapshot()
    await push(api, unsure)
    assert await snapshot() == before  # the decision survives a replay


async def test_rejected_pair_is_not_asked_again(api):
    await push(api, page(raw("A"), raw("B", phone="555-010-9999")))
    [item] = (await api.get("/v1/review-items")).json()["items"]
    await api.post(f"/v1/review-items/{item['id']}/decision", json={"decision": "reject"})
    await push(api, page(raw("A"), raw("B", phone="555-010-9999", risk_level="Low"), snapshot=DAY2))
    assert (await api.get("/v1/review-items")).json()["items"] == []


async def test_wrong_automatic_merge_can_be_undone_and_redone(api):
    await push(api, page(raw("A"), raw("B")))
    original = (await lookup(api, "B")).json()["golden_id"]
    body = {"source_record_ids": ["B", "A"], "decision": "never_merge"}
    split = (await api.post("/v1/overrides/match", json=body)).json()
    assert len(split["golden_ids"]) == 2
    assert (await lookup(api, "A")).json()["golden_id"] == original
    assert (await lookup(api, "B")).json()["golden_id"] != original
    kinds = [e["kind"] for e in (await api.get(f"/v1/members/{original}/history")).json()["events"]]
    assert sorted(kinds) == ["merge", "never_merge", "split"]

    await api.post("/v1/overrides/match", json=body | {"decision": "force_merge"})
    assert (await lookup(api, "B")).json()["golden_id"] == original


async def test_reused_id_is_held_until_a_human_accepts(api):
    await push(api, page(raw("A")))
    someone_else = raw("A", first_name="Zelda", last_name="Another", birth_year=1980)
    await push(api, page(someone_else, snapshot=DAY2))
    held = (await lookup(api, "A")).json()
    assert (held["first_name"], held["exclusion_reasons"]) == ("Robert", ["on_hold"])
    [item] = (await api.get("/v1/review-items")).json()["items"]
    assert item["kind"] == "identity_change"
    await api.post(f"/v1/review-items/{item['id']}/decision", json={"decision": "accept"})
    released = (await lookup(api, "A")).json()
    assert (released["first_name"], released["contactable"]) == ("Zelda", True)


async def test_full_rebuild_changes_nothing(api, snapshot):
    await push(api, page(raw("A"), raw("B"), raw("C", phone="555-010-9999"), raw("D", birth_year=1970)))
    before = await snapshot()
    assert await rebuild_tenant("tenant-a") == 4
    assert await snapshot() == before


async def test_unsure_match_with_an_opted_out_person_is_not_called(api):
    """They may be the same person, so don't call either until a human has answered."""
    other = raw("B", phone="555-010-9999")
    await push(api, page(raw("A", outreach_consent="revoked"), other))
    b = (await lookup(api, "B")).json()
    assert (b["outreach_consent"], b["exclusion_reasons"]) == ("granted", ["possible_match_opted_out"])

    [item] = (await api.get("/v1/review-items")).json()["items"]
    await api.post(f"/v1/review-items/{item['id']}/decision", json={"decision": "reject"})
    assert (await lookup(api, "B")).json()["contactable"] is True  # a different person after all


async def test_opt_out_on_a_later_page_still_protects_the_unsure_match(api):
    await push(api, page(raw("B", phone="555-010-9999"), page=1, total=2))
    assert (await lookup(api, "B")).json()["contactable"] is True
    await push(api, page(raw("A", enrollment_status="deceased"), page=2, total=2))
    assert (await lookup(api, "B")).json()["exclusion_reasons"] == ["possible_match_opted_out"]
