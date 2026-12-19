"""The live pull against a fake Corvana (respx intercepts the HTTP calls)."""

import asyncio
import json
import threading
import time

import httpx
import pytest
import respx
import uvicorn
from fastapi import FastAPI
from sqlalchemy import text

from app import mock_corvana
from app.config import get_settings
from app.ingest import pull
from app.ingest.sources import HttpPageSource, SourceError, next_page_number
from app.mock_corvana import MEMBERS
from deploy.vendor.server import make_server
from tests.factory import DAY2, page, raw
from tests.integration.test_members import lookup

URL = "https://corvana.test/v1/members"


def people(*ids):
    return [raw(i, birth_year=1940 + n, phone=f"555-040-000{n}") for n, i in enumerate(ids)]


@pytest.fixture
def corvana():
    with respx.mock(assert_all_called=False) as router:
        yield router


async def pull_now(api) -> dict:
    response = await api.post("/v1/ingest/runs")
    assert response.status_code == 202, response.text
    await asyncio.gather(*pull._tasks)
    return (await api.get(f"/v1/ingest/runs/{response.json()['run_id']}")).json()


def serve(corvana, *pages):
    for number, answers in enumerate(pages, start=1):
        answers = answers if isinstance(answers, list) else [answers]
        replies = [a if isinstance(a, httpx.Response) else httpx.Response(200, json=a) for a in answers]
        corvana.get(URL, params={"page": number}).mock(side_effect=replies + [replies[-1]] * 10)


async def test_pull_reads_every_page_and_survives_429_and_500(api, corvana):
    a, b = people("A", "B")
    busy = httpx.Response(429, headers={"Retry-After": "0"})
    serve(corvana, [busy, page(a, page=1, total=2)], [httpx.Response(503), page(b, page=2, total=2)])
    run = await pull_now(api)
    assert (run["status"], run["pages_stored"], run["records_with_id"]) == ("complete", 2, 2)
    assert corvana.calls.last.request.headers["Authorization"] == "Bearer test-token"


async def test_failed_pull_resumes_at_the_missing_page(api, corvana):
    a, b = people("A", "B")
    first = corvana.get(URL, params={"page": 1}).respond(json=page(a, page=1, total=2))
    second = corvana.get(URL, params={"page": 2}).respond(401)
    failed = await pull_now(api)
    assert (failed["status"], failed["error_code"], failed["pages_stored"]) == (
        "failed",
        "source_http_401",
        1,
    )
    assert second.call_count == 1  # no point in repeating a 401

    second.respond(json=page(b, page=2, total=2))
    resumed = await pull_now(api)
    assert resumed["run_id"] == failed["run_id"]
    assert resumed["status"] == "complete"
    assert first.call_count == 1


async def test_records_that_moved_are_read_again(api, corvana):
    """B moved from page 1 to page 2 while we read, which pushed C off what we saw."""
    a, b, c = people("A", "B", "C")
    serve(
        corvana,
        [page(a, b, page=1, total=2), page(a, page=1, total=2)],
        [page(b, page=2, total=2), page(b, c, page=2, total=2)],
    )
    run = await pull_now(api)
    assert (run["status"], run["problems"], run["records_with_id"]) == ("complete", [], 3)
    assert (await lookup(api, "C")).status_code == 200


async def test_export_that_never_settles_is_reported(api, corvana):
    a, b = people("A", "B")
    serve(corvana, page(a, page=1, total=2), page(b, page=2, total=2, snapshot=DAY2))
    run = await pull_now(api)
    assert (run["status"], run["problems"]) == ("inconsistent", ["mixed_export"])


async def test_only_one_pull_at_a_time_but_a_dead_one_is_taken_over(api, corvana, session):
    serve(corvana, page(*people("A")))
    start = "INSERT INTO ingest_runs (run_id, tenant_id, source_system, mode, status, problems, heartbeat_at)"
    values = " VALUES (gen_random_uuid(), 'tenant-a', 'corvana', 'pull', 'running', '{}', now())"
    await session.execute(text(start + values))
    await session.commit()
    assert (await api.post("/v1/ingest/runs")).json()["error"]["code"] == "run_in_progress"

    await session.execute(text("UPDATE ingest_runs SET heartbeat_at = now() - interval '6 minutes'"))
    await session.commit()
    assert (await pull_now(api))["status"] == "complete"


async def test_page_that_is_not_an_export_fails_safely(api, corvana):
    corvana.get(URL).respond(text="<html>")
    assert (await pull_now(api))["error_code"] == "source_invalid_page"


async def test_requests_are_paced(corvana):
    serve(corvana, page(*people("A")))
    async with httpx.AsyncClient() as client:
        source = HttpPageSource(client, "https://corvana.test/v1", "t", rps=20, retry_base=0)
        started = time.monotonic()
        for _ in range(4):
            await source.fetch(1)
    assert time.monotonic() - started >= 0.15


async def test_pull_from_the_mock_over_real_http_rules(clean):
    """No token configured: the request must still be valid HTTP, and the mock must page correctly."""
    server = FastAPI()
    server.include_router(mock_corvana.router)
    config = uvicorn.Config(server, port=0, log_config=None, lifespan="off")
    running = uvicorn.Server(config)
    task = asyncio.create_task(running.serve())
    while not running.started:
        await asyncio.sleep(0.01)
    port = running.servers[0].sockets[0].getsockname()[1]
    seen, number = 0, 1
    async with httpx.AsyncClient() as client:
        base = f"http://127.0.0.1:{port}/mock/corvana/v1"
        source = HttpPageSource(client, base, token="", rps=100, retry_base=0)  # too fast: gets 429s
        while number:
            export = await source.fetch(number)
            seen += len(export.data)
            number = next_page_number(export)
    running.should_exit = True
    await task
    assert seen == len(MEMBERS)


def test_mock_people_are_synthetic():
    assert all(m["mbr_id"].startswith("MOCK-") and m["phone"].startswith("555-030-") for m in MEMBERS)
    assert get_settings().mock_corvana is False  # off unless asked for


async def test_tenant_without_a_vendor_cannot_pull_someone_elses_export(other_tenant):
    response = await other_tenant.post("/v1/ingest/runs")
    assert (response.status_code, response.json()["error"]["code"]) == (503, "source_not_configured")


async def test_pull_from_the_vendor_stand_in(tmp_path):
    """The small server that hands out export files: needs the token, limits the rate, pages right."""
    for n, member in enumerate(people("A", "B", "C", "D", "E"), start=1):
        (tmp_path / f"members_page_{n}.json").write_text(json.dumps(page(member, page=n, total=5)))
    server = make_server(0, tmp_path, "right", host="127.0.0.1")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        async with httpx.AsyncClient() as client:
            with pytest.raises(SourceError, match="source_http_401"):
                await HttpPageSource(client, base, "wrong", rps=100, retry_base=0).fetch(1)
            source = HttpPageSource(client, base, "right", rps=100, retry_base=0)  # too fast: gets 429s
            number, seen = 1, 0
            while number:
                export = await source.fetch(number)
                seen += len(export.data)
                number = next_page_number(export)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == 5
