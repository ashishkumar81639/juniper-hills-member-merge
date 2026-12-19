"""App factory. Run with: uvicorn app.main:app --no-access-log"""

from fastapi import FastAPI

from app.api import health
from app.config import get_settings
from app.errors import install_error_handlers
from app.logging import configure_logging
from app.middleware import RequestMiddleware


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="Juniper Hills Member Merge")
    app.add_middleware(RequestMiddleware, max_body_bytes=settings.max_body_bytes)
    install_error_handlers(app)
    app.include_router(health.router)
    return app


app = create_app()
