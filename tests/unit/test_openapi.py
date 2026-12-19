import re

from app.main import app
from scripts.export_openapi import PATH, render


def test_committed_api_docs_match_the_code():
    assert PATH.read_text() == render(), "run: uv run python -m scripts.export_openapi"


def test_every_route_is_documented_and_every_data_route_shows_its_lock():
    for path, methods in app.openapi()["paths"].items():
        for route in methods.values():
            assert route["summary"] and route["tags"], path
            assert route.get("description"), path
            assert ("security" in route) == (path not in ("/healthz", "/readyz", "/metrics", "/v1/login")), (
                path
            )
        # Only opaque IDs and staff names may appear in a path.
        allowed = {"golden_id", "run_id", "item_id", "quarantine_id", "care_manager"}
        assert set(re.findall(r"{(\w+)}", path)) <= allowed
