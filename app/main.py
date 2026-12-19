"""App factory. Run with: uvicorn app.main:app --no-access-log"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app import mock_corvana
from app.api import admin, health, ingest, members, outcomes, review
from app.api.schemas import errors
from app.config import get_settings
from app.db import get_engine
from app.errors import install_error_handlers
from app.ingest.pull import stop_pulls
from app.logging import configure_logging
from app.middleware import RequestMiddleware
from app.schema import prepare_database

DESCRIPTION = """
Turns member exports into one trusted record per person, and a call list per care manager.

* **API key:** send `Authorization: Bearer <key>`. The key decides the tenant; nothing else can.
* **Replays are safe:** send any page again, in any order. Nothing is counted twice.
* **Member IDs never go in URLs,** because URLs end up in logs. Look people up with
  `POST /v1/members/lookup`; the `golden_id` you get back is opaque and safe to use in a path.

All examples are invented.
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    await prepare_database()
    yield
    await stop_pulls()
    await get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="Juniper Hills Member Merge", version="1.0.0", description=DESCRIPTION, lifespan=lifespan
    )
    app.add_middleware(RequestMiddleware, max_body_bytes=settings.max_body_bytes)
    install_error_handlers(app)
    app.include_router(health.router)

    @app.get("/", include_in_schema=False)
    async def home():
        """Someone opening the bare address should land on the API docs."""
        return RedirectResponse("/docs")

    for module in (ingest, members, outcomes, review, admin):
        app.include_router(module.router, responses=errors(e401="unauthorized", e422="validation_failed"))
    if settings.mock_corvana:
        app.include_router(mock_corvana.router)
    return app


app = create_app()
