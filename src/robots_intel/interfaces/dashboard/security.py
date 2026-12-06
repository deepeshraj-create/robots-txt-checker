"""The dashboard's browser-facing security: headers, the session cookie and CSRF (Stage 9d, ADR 0024).

* **Headers.** Every ``/dashboard`` response carries the ADR 0006 CSP and
  friends (``middleware.DASHBOARD_HEADERS``);
  :class:`~robots_intel.interfaces.api.middleware.RequestContextMiddleware`
  adds them, so a redirect, an error and a download are covered as well as a page.
* **Session.** The login form exchanges the API key for the ``ri_session``
  cookie, whose value is an HMAC *of* the key (``dashboard_session_token``),
  never the key. ``HttpOnly``, ``SameSite=Strict``, path ``/dashboard``, and
  ``Secure`` whenever the request arrived over HTTPS.
* **CSRF.** Double-submit: a random ``ri_csrf`` cookie and the same value in a
  hidden form field, compared in constant time, plus an ``Origin`` check when
  the browser sends one. It applies with *and* without an API key: a run starts
  requests, so a page on another site must never be able to start one through a
  local, unauthenticated dashboard.
"""

from __future__ import annotations

import re
import secrets
from typing import Final

from starlette.requests import Request
from starlette.responses import Response

__all__ = [
    "CSRF_COOKIE",
    "CSRF_FIELD",
    "csrf_ok",
    "csrf_token",
    "set_csrf_cookie",
    "set_session_cookie",
]

CSRF_COOKIE: Final = "ri_csrf"
CSRF_FIELD: Final = "csrf"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


def _secure(request: Request) -> bool:
    return request.url.scheme == "https"


def csrf_token(request: Request) -> tuple[str, bool]:
    """The browser's token, or a new one; the flag says whether it must be set."""
    current = request.cookies.get(CSRF_COOKIE)
    if current is not None and _TOKEN.fullmatch(current):
        return current, False
    return secrets.token_urlsafe(32), True


def set_csrf_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=_secure(request),
        path="/dashboard",
    )


def set_session_cookie(response: Response, request: Request, name: str, value: str | None) -> None:
    """Set the session cookie, or delete it when ``value`` is ``None``."""
    if value is None:
        response.delete_cookie(name, path="/dashboard", samesite="strict", httponly=True)
        return
    response.set_cookie(
        name, value, httponly=True, samesite="strict", secure=_secure(request), path="/dashboard"
    )


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True  # not every browser sends it on a same-origin POST; the token still must match
    host = request.headers.get("host", "")
    return origin == f"{request.url.scheme}://{host}"


def csrf_ok(request: Request, submitted: object) -> bool:
    cookie = request.cookies.get(CSRF_COOKIE)
    if cookie is None or not isinstance(submitted, str) or not _TOKEN.fullmatch(cookie):
        return False
    return _same_origin(request) and secrets.compare_digest(cookie.encode(), submitted.encode())
