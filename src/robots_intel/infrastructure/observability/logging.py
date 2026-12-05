"""Structured logging.

JSON lines, one event per line, each carrying whichever of ``run_id``,
``origin_id``, ``attempt_id`` and ``correlation_id`` are in scope. Bound through
context variables rather than passed down every call, so a log line from deep
inside an adapter still says which origin it belongs to.

Two processors exist for safety rather than tidiness:

* ``redact_sensitive`` removes cookie *values* and authorization credentials
  from anything logged. Cookie names may appear — they are how a provider is
  identified — but a value never may, and the easiest way to leak one is a
  well-meant ``log.debug("headers", headers=headers)``.
* ``drop_bodies`` keeps response bodies out of the log. A robots.txt body
  belongs in the content-addressed store, not in a log file that gets shipped
  somewhere else.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

import structlog

__all__ = [
    "REDACTED",
    "add_context",
    "bind_context",
    "configure_logging",
    "drop_bodies",
    "get_logger",
    "redact_sensitive",
]

REDACTED = "[redacted]"

_SENSITIVE_KEYS = frozenset(
    {
        "cookie",
        "cookies",
        "set-cookie",
        "set_cookie",
        "authorization",
        "proxy-authorization",
        "api_key",
        "apikey",
        "token",
        "secret",
        "password",
    }
)

_BODY_KEYS = frozenset({"body", "content", "raw", "raw_body", "text", "html"})

_HEADER_PAIR_LENGTH = 2
"""A header pair is ``(name, value)``; anything longer is not one."""

_COOKIE_PAIR = re.compile(r"([A-Za-z0-9_.\-]+)=([^;,\s]+)")
_BEARER = re.compile(r"\b(Bearer|Basic|Token)\s+\S+", re.IGNORECASE)

_run_id: ContextVar[str | None] = ContextVar("run_id", default=None)
_origin_id: ContextVar[str | None] = ContextVar("origin_id", default=None)
_attempt_id: ContextVar[str | None] = ContextVar("attempt_id", default=None)
_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

_CONTEXT_VARS = {
    "run_id": _run_id,
    "origin_id": _origin_id,
    "attempt_id": _attempt_id,
    "correlation_id": _correlation_id,
}


def redact_sensitive(
    _logger: object, _name: str, event: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Strip credential values from an event, however they were passed.

    Cookie *names* survive: ``__cf_bm`` present is evidence of a provider, and
    the diagnosis needs it. The value after the ``=`` is removed, because it is
    a session credential and because replaying one is forbidden anyway.
    """
    for key in list(event):
        if key.lower() in _SENSITIVE_KEYS:
            event[key] = _redact_value(event[key])
        elif isinstance(event[key], (dict, list, tuple, str)):
            event[key] = _scrub(event[key])
    return event


def drop_bodies(_logger: object, _name: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Replace a logged body with its size. The bytes live in the evidence store."""
    for key in list(event):
        if key.lower() in _BODY_KEYS and isinstance(event[key], (bytes, str)):
            event[key] = f"<{len(event[key])} bytes, not logged>"
    return event


def add_context(_logger: object, _name: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Attach whichever identifiers are in scope."""
    for name, variable in _CONTEXT_VARS.items():
        value = variable.get()
        if value is not None and name not in event:
            event[name] = value
    return event


def _redact_value(value: object) -> object:
    if isinstance(value, dict):
        return dict.fromkeys(value, REDACTED)
    if isinstance(value, (list, tuple)):
        return [REDACTED for _ in value]
    return REDACTED


def _is_sensitive_pair(value: list[Any] | tuple[Any, ...]) -> bool:
    """Is this a ``(name, value)`` header pair whose name is a credential?

    Headers arrive as pairs as often as they arrive as a mapping — ``items()``,
    ``raw``, a list of tuples from an adapter. Without this the pair falls
    through to the string branch, which happens to redact the value after the
    ``=`` but by accident rather than by rule.
    """
    return (
        len(value) == _HEADER_PAIR_LENGTH
        and isinstance(value[0], str)
        and value[0].lower() in _SENSITIVE_KEYS
    )


def _scrub(value: object) -> object:
    """Walk a structure, redacting credential values wherever they are nested."""
    if isinstance(value, dict):
        return {
            key: (_redact_value(item) if str(key).lower() in _SENSITIVE_KEYS else _scrub(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        if _is_sensitive_pair(value):
            pair = (value[0], _redact_value(value[1]))
            return pair if isinstance(value, tuple) else list(pair)
        scrubbed = [_scrub(item) for item in value]
        return tuple(scrubbed) if isinstance(value, tuple) else scrubbed
    if isinstance(value, str):
        text = _BEARER.sub(lambda match: f"{match.group(1)} {REDACTED}", value)
        return _COOKIE_PAIR.sub(lambda match: f"{match.group(1)}={REDACTED}", text)
    return value


def configure_logging(
    *,
    level: Literal["debug", "info", "warning", "error"] = "info",
    log_format: Literal["json", "console"] = "json",
) -> None:
    """Install the logging configuration. Idempotent; called by the composition root."""
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        add_context,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        redact_sensitive,
        drop_bodies,
    ]
    renderer: Any = (
        structlog.processors.JSONRenderer()
        if log_format == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    # stderr, not stdout. Logs are diagnostics, and stdout is where this
    # program's *output* goes: `robots-intel analyse --output -` promises JSON
    # and nothing else so the report can be piped into jq, and an e2e test
    # caught a startup warning landing in front of the document. Container
    # runtimes collect stderr as readily as stdout, so nothing is lost.
    logging.basicConfig(format="%(message)s", stream=sys.stderr, level=level.upper(), force=True)
    structlog.configure(
        processors=[*shared, structlog.processors.format_exc_info, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelNamesMapping()[level.upper()]),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> Any:
    """A bound logger. ``Any`` because structlog's bound type is not public."""
    return structlog.get_logger(name)


@contextmanager
def bind_context(
    *,
    run_id: str | None = None,
    origin_id: str | None = None,
    attempt_id: str | None = None,
    correlation_id: str | None = None,
) -> Any:
    """Bind identifiers for the duration of a block, then restore them.

    Context variables, so this works across ``await`` and across the tasks a
    worker spawns without threading identifiers through every signature.
    """
    tokens = []
    for name, value in (
        ("run_id", run_id),
        ("origin_id", origin_id),
        ("attempt_id", attempt_id),
        ("correlation_id", correlation_id),
    ):
        if value is not None:
            tokens.append((_CONTEXT_VARS[name], _CONTEXT_VARS[name].set(value)))
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
