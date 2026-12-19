"""App factory. Run with: uvicorn app.main:app --no-access-log"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health, ingest
from app.config import get_settings
from app.db import get_engine
from app.errors import install_error_handlers
from app.logging import configure_logging
from app.middleware import RequestMiddleware
from app.schema import prepare_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    await prepare_database()
    yield
    await get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="Juniper Hills Member Merge", lifespan=lifespan)
    app.add_middleware(RequestMiddleware, max_body_bytes=settings.max_body_bytes)
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(ingest.router)
    return app


app = create_app()
