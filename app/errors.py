"""Stable error codes. Responses never echo input values."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers


def error_response(status: int, code: str, message: str, request_id: str | None, **extra) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request_id, **extra}}, status_code=status
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        response = error_response(exc.status, exc.code, exc.message, request.state.request_id)
        response.headers.update(exc.headers or {})
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI's default body repeats the bad input. We return field names only. Our models
        # ignore unknown fields, so a caller's own key names never appear here.
        fields = sorted({".".join(str(part) for part in e["loc"]) for e in exc.errors()})
        return error_response(
            422, "validation_failed", "Invalid request", request.state.request_id, fields=fields
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        codes = {401: "unauthorized", 404: "not_found", 405: "method_not_allowed"}
        code = codes.get(exc.status_code, "http_error")
        response = error_response(exc.status_code, code, code.replace("_", " "), request.state.request_id)
        response.headers.update(exc.headers or {})
        return response
