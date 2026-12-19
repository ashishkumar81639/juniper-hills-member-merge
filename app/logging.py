"""JSON logs built from an allowlist of fields, so member data can't slip in."""

import json
import logging
from datetime import UTC, datetime

ALLOWED = (
    "request_id", "tenant_id", "method", "route", "status", "duration_ms", "error_type",
    "run_id", "page", "seen", "new", "unchanged", "quarantined", "problems",
)  # fmt: skip

log = logging.getLogger("app")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        line |= {k: getattr(record, k) for k in ALLOWED if getattr(record, k, None) is not None}
        # Type only: exception messages and tracebacks can contain member values.
        if record.exc_info and record.exc_info[0]:
            line["error_type"] = record.exc_info[0].__name__
        return json.dumps(line, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    # These print raw URLs.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("httpx").setLevel(logging.WARNING)
