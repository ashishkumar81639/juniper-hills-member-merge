from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.conftest import client_for
from tests.factory import page, raw
from tests.integration.test_idempotency import push
from tests.integration.test_members import lookup

USER = {"username": "tester.a", "password": "a-long-made-up-password", "care_manager": "Tester A."}


@pytest.fixture
async def manager(api, anonymous):
    """Tester A., logged in. Member A is theirs; member B belongs to Tester B."""
    other = raw("B", last_name="Other", phone="555-010-3000", care_manager="Tester B.")
    await push(api, page(raw("A"), other))
    assert (await api.post("/v1/users", json=USER)).status_code == 201
    form = {"username": USER["username"], "password": USER["password"]}
    token = (await anonymous.post("/v1/login", data=form)).json()["access_token"]
    async with client_for(token) as client:
        yield client


async def test_care_manager_sees_only_their_own_members(api, manager):
    assert [m["last_name"] for m in (await manager.get("/v1/members")).json()["items"]] == ["Quillfeather"]
    assert len((await manager.get("/v1/care-managers/Tester A./worklist")).json()["items"]) == 1
    assert (await lookup(manager, "A")).status_code == 200

    for url in ("/v1/care-managers/Tester B./worklist", "/v1/members?care_manager=Tester B."):
        assert (await manager.get(url)).json()["error"]["code"] == "not_your_list"
    theirs = (await lookup(api, "B")).json()["golden_id"]
    assert (await lookup(manager, "B")).status_code == 404
    assert (await manager.get(f"/v1/members/{theirs}")).status_code == 404
    call = {"outcome_id": str(uuid4()), "outcome": "reached", "contacted_at": "2026-03-02T10:00:00Z"}
    assert (await manager.post("/v1/outcomes", json=call | {"golden_id": theirs})).status_code == 404
    mine = (await lookup(manager, "A")).json()["golden_id"]
    assert (await manager.post("/v1/outcomes", json=call | {"golden_id": mine})).status_code == 201


async def test_care_manager_cannot_use_system_routes(manager):
    for method, url in [
        ("POST", "/v1/ingest/runs"),
        ("POST", "/v1/users"),
        ("GET", "/v1/review-items"),
        ("GET", "/v1/quarantine"),
        ("GET", "/admin/status"),
    ]:
        response = await manager.request(method, url, json=USER if url == "/v1/users" else None)
        assert (response.status_code, response.json()["error"]["code"]) == (403, "api_key_required"), url


async def test_logout_and_expiry_end_the_session(manager, anonymous, session):
    assert (await manager.post("/v1/logout")).status_code == 204
    assert (await manager.get("/v1/members")).status_code == 401

    form = {"username": USER["username"], "password": USER["password"]}
    token = (await anonymous.post("/v1/login", data=form)).json()["access_token"]
    async with client_for(token) as again:
        assert (await again.get("/v1/members")).status_code == 200
        await session.execute(text("UPDATE login_sessions SET expires_at = now() - interval '1 second'"))
        await session.commit()
        assert (await again.get("/v1/members")).status_code == 401


async def test_wrong_password_and_unknown_user_look_the_same(manager, anonymous):
    wrong = await anonymous.post("/v1/login", data={"username": "tester.a", "password": "nope"})
    unknown = await anonymous.post("/v1/login", data={"username": "nobody", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["code"] == unknown.json()["error"]["code"] == "invalid_login"


async def test_users_need_a_real_care_manager_and_a_free_name(api, manager):
    taken = await api.post("/v1/users", json=USER)
    assert taken.json()["error"]["code"] == "username_taken"
    nobody = await api.post("/v1/users", json=USER | {"username": "other", "care_manager": "Nobody"})
    assert nobody.json()["error"]["code"] == "unknown_care_manager"
    short = await api.post("/v1/users", json=USER | {"password": "short-one"})
    assert short.status_code == 422
    assert "short-one" not in short.text


async def test_password_and_token_are_never_stored(manager, session):
    token = manager.headers["Authorization"].split()[1]
    rows = (
        await session.scalars(
            text(
                "SELECT to_jsonb(u)::text FROM users u "
                "UNION ALL SELECT to_jsonb(s)::text FROM login_sessions s"
            )
        )
    ).all()
    assert len(rows) == 2
    assert not any(token in row or USER["password"] in row for row in rows)


async def test_audit_says_who_looked(manager, session):
    await lookup(manager, "A")
    by = await session.scalars(text("SELECT details->>'by' FROM audit_events WHERE kind = 'member_read'"))
    assert "tester.a" in by.all()
