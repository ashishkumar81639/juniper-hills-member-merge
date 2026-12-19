"""One ASGI middleware: request ID, body-size limit, safe request log, catch-all 500."""

import re
import time
from uuid import uuid4

from app.errors import error_response
from app.logging import log
from app.metrics import observe

SAFE_REQUEST_ID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class RequestMiddleware:
    def __init__(self, app, max_body_bytes: int):
        self.app, self.max_body = app, max_body_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        # Only UUIDs are accepted: free text from a caller would end up in the logs.
        given = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = given if SAFE_REQUEST_ID.fullmatch(given) else str(uuid4())
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started, status = time.perf_counter(), None

        async def tracked_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [*message.get("headers", []), (b"x-request-id", request_id.encode())]
            await send(message)

        try:
            body = await self._read_body(receive)
            if body is None:
                response = error_response(413, "payload_too_large", "Request body is too large", request_id)
                await response(scope, receive, tracked_send)
            else:
                await self.app(scope, _replay(body, receive), tracked_send)
        except Exception as exc:  # caught here so Uvicorn never prints the traceback
            log.error("unhandled_error", extra={"request_id": request_id, "error_type": type(exc).__name__})
            if status is None:
                response = error_response(500, "internal_error", "Internal error", request_id)
                await response(scope, receive, tracked_send)
        finally:
            # The route template ("/v1/members/{golden_id}"), never the real path or query.
            route = getattr(scope.get("route"), "path", "unmatched")
            duration = time.perf_counter() - started
            observe(scope["method"], route, status or 0, duration)
            log.info(
                "request",
                extra={
                    "request_id": request_id,
                    "tenant_id": state.get("tenant_id"),
                    "method": scope["method"],
                    "route": route,
                    "status": status,
                    "duration_ms": round(duration * 1000, 1),
                },
            )

    async def _read_body(self, receive) -> bytes | None:
        """The whole body, or None as soon as it passes the limit (works without Content-Length)."""
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if len(body) > self.max_body:
                return None
            if not message.get("more_body"):
                return body


def _replay(body: bytes, receive):
    """Hand the body we already read to the app, then pass later messages through."""
    sent = False

    async def replayed():
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return replayed
