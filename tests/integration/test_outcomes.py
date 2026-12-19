from uuid import uuid4

from tests.factory import page, raw
from tests.integration.test_idempotency import push
from tests.integration.test_members import lookup


def report(golden_id, **changes):
    body = {"outcome_id": str(uuid4()), "golden_id": golden_id, "outcome": "reached"}
    return body | {"contacted_at": "2026-02-20T09:00:00-05:00"} | changes


async def test_retried_report_counts_once(api):
    await push(api, page(raw("A")))
    body = report((await lookup(api, "A")).json()["golden_id"])
    assert (await api.post("/v1/outcomes", json=body)).status_code == 201
    again = await api.post("/v1/outcomes", json=body)
    assert (again.status_code, again.json()["created"]) == (200, False)
    reused = await api.post("/v1/outcomes", json=body | {"outcome": "voicemail"})
    assert reused.json()["error"]["code"] == "outcome_id_reused"

    member = (await lookup(api, "A")).json()
    assert (member["last_contact_outcome"], member["last_contact_at"]) == ("reached", "2026-02-20T14:00:00Z")


async def test_report_moves_the_member_down_and_survives_a_replay(api):
    export = page(raw("A"), raw("X", last_name="Other", phone="555-010-7777"))
    await push(api, export)

    async def names():
        return [
            m["last_name"] for m in (await api.get("/v1/care-managers/Tester A./worklist")).json()["items"]
        ]

    first = (await api.get("/v1/care-managers/Tester A./worklist")).json()["items"][0]
    before = await names()
    await api.post("/v1/outcomes", json=report(first["golden_id"]))
    assert await names() == before[::-1]
    await push(api, export)
    assert await names() == before[::-1]


async def test_outcome_never_changes_consent_and_wrong_number_goes_last(api):
    await push(api, page(raw("A", outreach_consent="revoked")))
    golden_id = (await lookup(api, "A")).json()["golden_id"]
    await api.post("/v1/outcomes", json=report(golden_id, outcome="wrong_number"))
    member = (await lookup(api, "A")).json()
    assert member["outreach_consent"] == "revoked"
    assert "verify_phone" in member["flags"]


async def test_bad_reports_are_refused(api, other_tenant):
    await push(api, page(raw("A")))
    golden_id = (await lookup(api, "A")).json()["golden_id"]
    for change in ({"outcome": "hung_up"}, {"contacted_at": "2026-02-20T09:00:00"}):
        assert (await api.post("/v1/outcomes", json=report(golden_id, **change))).status_code == 422
    future = report(golden_id, contacted_at="2099-01-01T00:00:00Z")
    assert (await api.post("/v1/outcomes", json=future)).status_code == 422
    assert (await other_tenant.post("/v1/outcomes", json=report(golden_id))).status_code == 404


async def test_claims_are_stored_once(api):
    feed = {"data": [{"mbr_id": "A", "code": "X-LAB"}, {"mbr_id": "A", "code": "X-LAB"}, {"code": "X"}]}
    assert (await api.post("/v1/ingest/claims", json=feed)).json() == {"seen": 3, "new": 1, "rejected": 1}
    assert (await api.post("/v1/ingest/claims", json=feed)).json()["new"] == 0


async def test_metrics_are_totals_without_names(api, anonymous):
    await push(api, page(raw("A")))
    body = (await anonymous.get("/metrics")).text
    assert "golden_members 1\n" in body
    assert "tenant-a" not in body and "Quillfeather" not in body
