"""Request context: request IDs, the API key, the body cap and the last-resort 500 (Stage 9b, ADR 0022).

One pure ASGI middleware, outermost of the application's own, so its order is
explicit rather than an accident of FastAPI's dependency resolution:

1. **Request ID.** An incoming ``X-Request-ID`` is kept only when it is 1 to 64
   characters of ``[A-Za-z0-9._-]``; anything else is replaced by a fresh UUID4,
   so a caller cannot inject log lines or header splits through it. The ID is
   returned on every response, bound to the log context as ``correlation_id``
   and put in every problem document.
2. **Local clients only, unless remote access is configured (ADR 0005, open issue 46).**
   The address uvicorn binds is chosen by its own ``--host`` flag, which the
   application never sees, so the loopback rule is enforced on the *client*: a
   request whose peer address is not loopback gets 403 ``remote_access_refused``
   on every path, ``/healthz`` included, unless ``server.allow_remote_bind`` is
   true *and* an API key is configured. The peer is the ASGI ``client`` only;
   ``X-Forwarded-For``, ``Forwarded`` and the like are chosen by the caller and
   never consulted. A client that is not an IP literal is not local (fail closed).
3. **API key (ADR 0005).** When ``server.api_key`` is set, every ``/api/v1``
   route, ``/metrics`` and every dashboard page except its login form require it.
   A dashboard request without a valid session is sent to the login form: a 303,
   or for an HTMX request a 204 with ``HX-Redirect`` (ADR 0025).
   Checked *here*, before the body is read, so a request without a key learns
   nothing about a route's validation rules. ``/healthz`` and ``/readyz`` are
   always open. The comparison is ``secrets.compare_digest``; the key is never
   logged or echoed.
4. **Body cap.** ``analysis.max_upload_bytes`` bounds every request body, by
   ``Content-Length`` up front and by counting the bytes as they arrive.
5. **Dashboard headers.** Every ``/dashboard`` response, including the login
   redirect, an error page and a download, gets ``DASHBOARD_HEADERS``: the
   ADR 0006 CSP, ``nosniff``, ``same-origin`` referrers, ``DENY`` framing, ``no-store``.
6. **Last resort.** An exception no handler took becomes a 500 problem document
   with the request ID; the traceback goes to the log only.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from starlette.datastructures import MutableHeaders

from robots_intel.infrastructure.observability.logging import bind_context, get_logger
from robots_intel.interfaces.api.errors import PROBLEM_JSON, build_problem, problem_bytes

DASHBOARD_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}
"""Every ``/dashboard`` response, redirects and errors included (ADR 0006 plus ``form-action``).

``same-origin``, not ADR 0006's ``no-referrer``: under ``no-referrer`` Chromium sends
``Origin: null`` on a form POST, which the CSRF origin check must refuse. Nothing is
sent to another site either way, because the dashboard links to none (ADR 0024 §6)."""

__all__ = [
    "DASHBOARD_HEADERS",
    "REQUEST_ID_HEADER",
    "SESSION_COOKIE",
    "RequestContextMiddleware",
    "accept_request_id",
    "client_is_local",
    "dashboard_session_token",
    "key_matches",
]

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

REQUEST_ID_HEADER = "X-Request-ID"
SESSION_COOKIE = "ri_session"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_OPEN_PATHS = frozenset({"/healthz", "/readyz"})
_DASHBOARD_OPEN = frozenset(
    {"/dashboard/login", "/dashboard/static/app.css", "/dashboard/static/htmx.min.js"}
)

_log = get_logger(__name__)


def accept_request_id(value: str | None) -> str:
    """The caller's ID when it is safe to repeat, otherwise a new one."""
    if value is not None and _VALID_REQUEST_ID.fullmatch(value):
        return value
    return uuid.uuid4().hex


def client_is_local(client: object) -> bool:
    """Whether an ASGI ``client`` value is this machine.

    ``None`` is a Unix domain socket, which has no network peer. Otherwise the
    first element must be an IP literal that is loopback, or an IPv4-mapped IPv6
    address of a loopback one. Anything else, a host name or a malformed value
    included, is not local: when the peer cannot be identified, refuse.
    """
    if client is None:
        return True
    if not isinstance(client, (tuple, list)) or not client:
        return False
    host = client[0]
    if not isinstance(host, str):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped is not None and mapped.is_loopback


def _remote_allowed(settings: Any) -> bool:
    """Remote clients only with both ``allow_remote_bind`` and a key; no settings, no access."""
    if settings is None:
        return False
    return settings.server.allow_remote_bind is True and settings.server.api_key is not None


def key_matches(presented: str, configured: str) -> bool:
    """Constant-time comparison of two keys, as bytes."""
    return secrets.compare_digest(presented.encode("utf-8"), configured.encode("utf-8"))


def dashboard_session_token(configured: str) -> str:
    """The dashboard cookie's value: a digest *of* the key, never the key itself.

    A stolen cookie is then not the API key, and rotating the key invalidates
    every session at once. HMAC with a fixed label, so the value cannot be
    confused with a token for anything else.
    """
    import hashlib  # noqa: PLC0415 - local: used only here
    import hmac  # noqa: PLC0415

    return hmac.new(
        configured.encode("utf-8"), b"robots-intel-dashboard-session-v1", hashlib.sha256
    ).hexdigest()


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            try:
                return bytes(value).decode("latin-1")
            except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes every byte
                return None
    return None


def _cookie(scope: Scope, name: str) -> str | None:
    raw = _header(scope, b"cookie")
    if raw is None:
        return None
    for part in raw.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def _decorate(headers: MutableHeaders, path: str, request_id: str) -> None:
    headers[REQUEST_ID_HEADER] = request_id
    if path.startswith("/dashboard"):
        for name, value in DASHBOARD_HEADERS.items():
            headers[name] = value


def _needs_key(path: str) -> bool:
    if path in _OPEN_PATHS:
        return False
    return path.startswith(("/api/", "/metrics"))


def _dashboard_needs_session(path: str) -> bool:
    return path.startswith("/dashboard") and path not in _DASHBOARD_OPEN


class _BodyTooLargeError(Exception):
    pass


class RequestContextMiddleware:
    """See the module docstring. ``configured_key`` and ``max_body`` are read per
    request from the app's bound container, so a test or the lifespan can swap it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = accept_request_id(_header(scope, b"x-request-id"))
        scope.setdefault("state", {})["request_id"] = request_id
        path: str = scope.get("path", "")
        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                _decorate(MutableHeaders(scope=message), path, request_id)
            await send(message)

        async def answer(status: int, code: str, detail: str, headers: dict[str, str] | None = None) -> None:
            body = problem_bytes(
                build_problem(status=status, code=code, detail=detail, instance=path, request_id=request_id)
            )
            raw_headers = [
                (b"content-type", PROBLEM_JSON.encode()),
                (b"content-length", str(len(body)).encode()),
            ]
            raw_headers.extend(
                (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()
            )
            await send_with_id({"type": "http.response.start", "status": status, "headers": raw_headers})
            await send_with_id({"type": "http.response.body", "body": body})

        with bind_context(correlation_id=request_id):
            settings = _settings(scope)
            if not client_is_local(scope.get("client")) and not _remote_allowed(settings):
                await answer(
                    403,
                    "remote_access_refused",
                    "This server accepts requests from this machine only. Remote access needs "
                    "server.allow_remote_bind=true and server.api_key (ADR 0005).",
                )
                return
            refusal = _refusal(scope, path, _configured_key(settings))
            if refusal == _LOGIN:
                await send_with_id(_login_redirect(scope))
                await send_with_id({"type": "http.response.body", "body": b""})
                return
            if refusal is not None:
                await answer(401, refusal[0], refusal[1], {"WWW-Authenticate": 'Bearer realm="robots-intel"'})
                return

            max_body = _max_body(settings)
            declared = _header(scope, b"content-length")
            if declared is not None and declared.isdigit() and int(declared) > max_body:
                await answer(413, "payload_too_large", f"The request body exceeds {max_body} bytes.")
                return

            received = 0

            async def counted_receive() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > max_body:
                        raise _BodyTooLargeError
                return message

            try:
                await self.app(scope, counted_receive, send_with_id)
            except _BodyTooLargeError:
                if not started:
                    await answer(413, "payload_too_large", f"The request body exceeds {max_body} bytes.")
            except Exception as error:  # last resort: never a traceback on the wire
                _log.error(
                    "api.unhandled_exception", path=path, error_class=type(error).__name__, exc_info=error
                )
                if not started:
                    await answer(
                        500,
                        "internal_error",
                        "An unexpected error occurred. It has been logged with this request's id.",
                    )


_LOGIN = ("login", "")


def _login_redirect(scope: Scope) -> Message:
    """Send a browser without a valid session to the login form; the body is always empty.

    A plain request gets a 303. An HTMX request (``HX-Request: true``) gets a 204 with
    ``HX-Redirect`` instead. The browser would follow a 303 inside the XHR, and HTMX
    would then swap the whole login page into a fragment's slot. With ``HX-Redirect``,
    HTMX loads the login page as a full page (ADR 0025).
    """
    if _header(scope, b"hx-request") == "true":
        status, location = 204, b"hx-redirect"
    else:
        status, location = 303, b"location"
    return {
        "type": "http.response.start",
        "status": status,
        "headers": [(location, b"/dashboard/login"), (b"content-length", b"0")],
    }


def _refusal(scope: Scope, path: str, configured: str | None) -> tuple[str, str] | None:
    """Why this request may not proceed, or ``None``. ``_LOGIN`` sends a browser to the login form."""
    if configured is None:
        return None
    if _needs_key(path):
        return _check_bearer(_header(scope, b"authorization"), configured)
    if _dashboard_needs_session(path):
        cookie = _cookie(scope, SESSION_COOKIE)
        if cookie is None or not key_matches(cookie, dashboard_session_token(configured)):
            return _LOGIN
    return None


def _check_bearer(header: str | None, configured: str) -> tuple[str, str] | None:
    """``None`` when the key is right; otherwise ``(code, detail)``. Never says how close."""
    if header is None or not header.strip():
        return ("auth_missing", "An API key is required: send 'Authorization: Bearer <key>'.")
    scheme, _, value = header.strip().partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value or " " in value:
        return ("auth_malformed", "The Authorization header must be 'Bearer <key>'.")
    if not key_matches(value, configured):
        return ("auth_invalid", "The API key is not valid.")
    return None


def _settings(scope: Scope) -> Any:
    app = scope.get("app")
    state = getattr(app, "state", None)
    container = getattr(state, "container", None)
    settings = getattr(container, "settings", None)
    if settings is None:
        settings = getattr(state, "settings", None)
    return settings


def _configured_key(settings: Any) -> str | None:
    if settings is None:
        return None
    secret = settings.server.api_key
    return None if secret is None else str(secret.get_secret_value())


DEFAULT_MAX_BODY = 10 * 1024 * 1024


def _max_body(settings: Any) -> int:
    if settings is None:
        return DEFAULT_MAX_BODY
    return int(settings.analysis.max_upload_bytes)
