"""Tenant isolation, and no member data in errors, logs or audit rows."""

import base64
import logging
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.ingest import runs
from app.logging import JsonFormatter
from tests.factory import page, raw
from tests.integration.test_idempotency import push
from tests.integration.test_members import lookup

SECRETS = ("Quillfeather", "Robert", "555-010-2000", "5550102000", "SECRET-ID", "Tester")


@pytest.fixture
def logs():
    """Everything the app logs, formatted as in production."""
    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(JsonFormatter().format(record))

    handler = Capture()
    logging.getLogger().addHandler(handler)
    yield lines
    logging.getLogger().removeHandler(handler)


async def test_every_data_route_needs_a_key(anonymous):
    from app.main import app

    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if path in ("/healthz", "/readyz", "/metrics", "/v1/login"):
            continue
        url = path.replace("{care_manager}", "x")
        for name in ("golden_id", "run_id", "item_id", "quarantine_id"):
            url = url.replace("{" + name + "}", str(uuid4()))
        for method in methods:
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"X-Tenant-ID": "tenant-a"}):
                response = await anonymous.request(method.upper(), url, headers=headers, json={})
                assert response.status_code == 401, url
                assert response.json()["error"]["code"] == "unauthorized"
                checked += 1
    assert checked >= 39


async def test_one_tenant_cannot_see_or_change_another(api, other_tenant):
    await push(api, page(raw("A"), raw("B", phone="555-010-9999"), raw("Q", birth_year=None)))
    member = (await lookup(api, "A")).json()
    [item] = (await api.get("/v1/review-items")).json()["items"]
    [bad] = (await api.get("/v1/quarantine")).json()["items"]
    run_id = (await api.get("/admin/status")).json()["latest_run"]["run_id"]

    other_tenant.headers["X-Tenant-ID"] = "tenant-a"  # must be ignored
    assert (await lookup(other_tenant, "A")).status_code == 404
    for url in (f"/v1/members/{member['golden_id']}", f"/v1/members/{member['golden_id']}/history"):
        assert (await other_tenant.get(url)).status_code == 404
    assert (await other_tenant.get(f"/v1/ingest/runs/{run_id}")).status_code == 404
    decision = await other_tenant.post(f"/v1/review-items/{item['id']}/decision", json={"decision": "merge"})
    assert decision.status_code == 404
    assert (await other_tenant.post(f"/v1/quarantine/{bad['id']}/dismiss")).status_code == 404
    correction = {"source_record_ids": ["A", "B"], "decision": "force_merge"}
    assert (await other_tenant.post("/v1/overrides/match", json=correction)).status_code == 404
    for url in ("/v1/members", "/v1/care-managers/Tester A./worklist", "/v1/review-items", "/v1/quarantine"):
        assert (await other_tenant.get(url)).json()["items"] == []
    cursor = {"cursor": member["golden_id"]}
    assert (await other_tenant.get("/v1/care-managers/x/worklist", params=cursor)).status_code == 400
    assert (await other_tenant.get("/admin/status")).json()["source_records"] == 0


async def test_same_vendor_id_in_two_tenants_stays_separate(api, other_tenant):
    await push(api, page(raw("A")))
    await push(other_tenant, page(raw("A", first_name="Zelda")))
    ours, theirs = (await lookup(api, "A")).json(), (await lookup(other_tenant, "A")).json()
    assert (ours["first_name"], theirs["first_name"]) == ("Robert", "Zelda")
    assert ours["golden_id"] != theirs["golden_id"]


async def test_errors_and_logs_contain_no_member_data(api, logs, monkeypatch):
    await push(api, page(raw("SECRET-ID")))
    await api.get("/v1/members", params={"care_manager": "Tester A."}, headers={"X-Request-ID": "Robert"})
    await api.get("/v1/care-managers/Tester A./worklist")
    await api.get("/v1/members/Quillfeather")

    invalid = await api.post("/v1/members/lookup", json={"source_record_id": ["SECRET-ID"]})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["fields"] == ["body.source_record_id"]

    async def failing(session, run, page):  # Postgres repeats the value in this error
        await session.execute(text("SELECT CAST(:v AS text)::int"), {"v": "Robert Quillfeather"})

    monkeypatch.setattr(runs, "store_page", failing)
    broken = await api.post("/v1/ingest/pages", json=page(raw("SECRET-ID")))
    assert broken.status_code == 500
    assert broken.json()["error"]["code"] == "internal_error"

    output = "\n".join([*logs, invalid.text, broken.text])
    assert '"route": "/v1/members/{golden_id}"' in output
    assert "unhandled_error" in output
    for secret in SECRETS:
        assert secret not in output, secret


async def test_audit_rows_contain_no_member_data(api, session):
    await push(api, page(raw("SECRET-ID"), raw("B")))
    await lookup(api, "SECRET-ID")
    rows = (await session.scalars(text("SELECT to_jsonb(t)::text FROM audit_events t"))).all()
    assert len(rows) == 2  # one merge, one read
    for secret in SECRETS:
        assert not any(secret in row for row in rows)


async def test_oversized_body_is_refused(api):
    response = await api.post("/v1/ingest/pages", content=b"x" * (get_settings().max_body_bytes + 1))
    assert response.status_code == 413


async def test_admin_page_uses_a_browser_login_and_shows_counts_only(api, anonymous):
    await push(api, page(raw("SECRET-ID")))
    login = base64.b64encode(b"anyone:key-a").decode()
    response = await anonymous.get("/admin", headers={"Authorization": f"Basic {login}"})
    assert response.status_code == 200
    assert "golden members" in response.text
    for secret in SECRETS:
        assert secret not in response.text


async def test_health_and_docs_are_open(anonymous):
    assert (await anonymous.get("/healthz")).json() == {"status": "ok"}
    assert (await anonymous.get("/readyz")).json() == {"status": "ready"}
    assert (await anonymous.get("/docs")).status_code == 200


async def test_bare_address_leads_to_the_docs(anonymous):
    response = await anonymous.get("/")
    assert (response.status_code, response.headers["location"]) == (307, "/docs")
