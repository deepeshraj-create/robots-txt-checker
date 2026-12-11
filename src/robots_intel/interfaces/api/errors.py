"""RFC 9457 problem+json for every error the API can return (Stage 9b, ADR 0022).

Before Stage 9b only a :class:`~robots_intel.domain.errors.DomainError` was a
problem document; a 404, a 422 and a 501 used FastAPI's default ``{"detail": …}``.
Here every error path produces the same shape, with a stable ``code`` and the
request's ``request_id``:

* :class:`ApiError` — raised by routes, carries its own ``code``;
* ``HTTPException`` — anything Starlette or FastAPI raises (404 route, 405);
* ``RequestValidationError`` — 422 with the failing fields, **without** the
  offending input value, which may be a secret pasted into the wrong field;
* any other exception — 500 with a generic detail. The traceback is logged,
  never returned.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from robots_intel.domain.errors import DomainError
from robots_intel.infrastructure.observability.logging import get_logger
from robots_intel.interfaces.api.schemas import FieldErrorOut, Problem

__all__ = [
    "PROBLEM_JSON",
    "ApiError",
    "install_error_handlers",
    "problem_bytes",
    "problem_response",
]

PROBLEM_JSON = "application/problem+json"

_log = get_logger(__name__)

_CODE_FOR_STATUS: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_failed",
    429: "too_many_requests",
    500: "internal_error",
    501: "not_implemented",
    503: "unavailable",
}

DOMAIN_STATUS: dict[str, int] = {
    "input_rejected": 400,
    "url_normalization_failed": 400,
    "unsafe_upload": 413,
    "unsupported_upload_type": 415,
    "unreadable_upload": 400,
    "out_of_scope_url": 403,
    "ssrf_blocked": 403,
    "too_many_redirects": 502,
    "policy_violation": 403,
    "retrieval_policy_error": 500,
    "configuration_error": 500,
    "adapter_unavailable": 503,
    "no_usable_adapter": 503,
    "unknown_parser_profile": 400,
    "option_not_supported_on_queued_run": 422,
    "egress_not_verified": 409,
    "run_state_conflict": 409,
}
"""A domain error's HTTP status; any other code is 400."""


class ApiError(Exception):
    """An error a route means to return, with its own stable ``code``."""

    def __init__(
        self,
        status: int,
        code: str,
        detail: str,
        *,
        headers: dict[str, str] | None = None,
        errors: tuple[FieldErrorOut, ...] = (),
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.headers = headers or {}
        self.errors = errors


def _title(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def build_problem(
    *,
    status: int,
    code: str,
    detail: str | None,
    instance: str | None,
    request_id: str | None,
    errors: tuple[FieldErrorOut, ...] = (),
) -> Problem:
    return Problem(
        title=_title(status),
        status=status,
        detail=detail,
        instance=instance,
        code=code,
        request_id=request_id,
        errors=errors,
    )


def problem_bytes(problem: Problem) -> bytes:
    """The problem document as UTF-8 JSON, for the ASGI middleware that answers
    before any route (and so before any ``Request`` object) exists."""
    return json.dumps(problem.model_dump(mode="json"), ensure_ascii=False).encode("utf-8")


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str | None,
    headers: dict[str, str] | None = None,
    errors: tuple[FieldErrorOut, ...] = (),
) -> JSONResponse:
    problem = build_problem(
        status=status,
        code=code,
        detail=detail,
        instance=request.url.path,
        request_id=_request_id(request),
        errors=errors,
    )
    return JSONResponse(
        status_code=status,
        content=problem.model_dump(mode="json"),
        media_type=PROBLEM_JSON,
        headers=headers,
    )


def _field_errors(exc: RequestValidationError) -> tuple[FieldErrorOut, ...]:
    """Where and why, never the rejected value (``input`` is deliberately dropped)."""
    found: list[FieldErrorOut] = []
    for error in exc.errors():
        location = tuple(str(part) for part in error.get("loc", ()))
        found.append(
            FieldErrorOut(
                location=location,
                message=str(error.get("msg", "invalid")),
                kind=str(error.get("type", "invalid")),
            )
        )
    return tuple(found)


def install_error_handlers(app: FastAPI) -> None:
    """Map every error path to problem+json."""

    async def _api_error(request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, ApiError):  # registered for ApiError only
            raise TypeError(type(exc).__name__)
        return problem_response(
            request,
            status=exc.status,
            code=exc.code,
            detail=exc.detail,
            headers=exc.headers,
            errors=exc.errors,
        )

    async def _http_error(request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, StarletteHTTPException):  # registered for StarletteHTTPException only
            raise TypeError(type(exc).__name__)
        detail = exc.detail if isinstance(exc.detail, str) else _title(exc.status_code)
        headers: dict[str, Any] | None = getattr(exc, "headers", None)
        return problem_response(
            request,
            status=exc.status_code,
            code=_CODE_FOR_STATUS.get(exc.status_code, "http_error"),
            detail=detail,
            headers={str(k): str(v) for k, v in (headers or {}).items()},
        )

    async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, RequestValidationError):  # registered for RequestValidationError only
            raise TypeError(type(exc).__name__)
        errors = _field_errors(exc)
        return problem_response(
            request,
            status=422,
            code="validation_failed",
            detail=f"The request failed validation ({len(errors)} problem(s)).",
            errors=errors,
        )

    async def _domain_error(request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, DomainError):  # registered for DomainError only
            raise TypeError(type(exc).__name__)
        return problem_response(
            request,
            status=DOMAIN_STATUS.get(exc.code, 400),
            code=exc.code,
            detail=str(exc),
        )

    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        _log.error(
            "api.unhandled_exception",
            path=request.url.path,
            error_class=type(exc).__name__,
            exc_info=exc,
        )
        return problem_response(
            request,
            status=500,
            code="internal_error",
            detail="An unexpected error occurred. It has been logged with this request's id.",
        )

    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(Exception, _unexpected)
