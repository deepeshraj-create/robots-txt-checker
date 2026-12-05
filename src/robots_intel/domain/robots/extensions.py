"""Typed readings of the extension directives the brief lists. Stage 8, ADR 0020.

Brief §7.5: Clean-param "parsed into params and path prefix", Content-Usage
"IETF AIPREF draft syntax, tolerant parsing", plus Request-rate and Visit-time
from the 1996 draft. Pure, and derived from the stored directives, so a parse
already in storage gains these readings without a new parser version.

Each reading keeps its line. A value that cannot be read is reported with
``extension_value_invalid`` and kept as raw text: an unreadable extension is
never silently dropped and never guessed at. None of these directives changes a
verdict here — ``Allow``/``Disallow`` alone decide (RFC 9309) — they are reported
beside it. Content-Usage follows a draft that may change; it is read tolerantly
and every unrecognised preference is kept as written.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from robots_intel.domain.robots.models import AnalysisWarning, ParseResult, RobotsDirective
from robots_intel.domain.status import Severity, WarningCode

__all__ = [
    "CleanParam",
    "ContentUsage",
    "ExtensionReport",
    "RequestRate",
    "VisitTime",
    "read_extensions",
]

_PARAM: Final = re.compile(r"[A-Za-z0-9_.\-\[\]]+")
_RATE: Final = re.compile(r"^(\d+)\s*/\s*(\d+)\s*([smhd]?)\s*(?:(\d{4})\s*-\s*(\d{4}))?$", re.IGNORECASE)
_TIME: Final = re.compile(r"^(\d{4})\s*-\s*(\d{4})$")
_UNIT_SECONDS: Final = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
_MAX_HOUR: Final = 23
_MAX_MINUTE: Final = 59
_HHMM: Final = 4


@dataclass(frozen=True, slots=True)
class CleanParam:
    """Yandex ``Clean-param: p1&p2 [/path-prefix]``: query parameters to ignore under a prefix."""

    line: int
    params: tuple[str, ...]
    path_prefix: str | None
    """``None`` means every path."""


@dataclass(frozen=True, slots=True)
class ContentUsage:
    """IETF AIPREF ``Content-Usage: [/path] key=value, ...``. Draft syntax, read tolerantly."""

    line: int
    path: str | None
    preferences: tuple[tuple[str, str], ...]
    """Every ``key=value`` as written, lower-cased keys; ``y``/``n`` are the draft's values."""


@dataclass(frozen=True, slots=True)
class RequestRate:
    """1996 draft ``Request-rate: n/T[unit] [HHMM-HHMM]``."""

    line: int
    requests: int
    per_seconds: int
    window: tuple[str, str] | None


@dataclass(frozen=True, slots=True)
class VisitTime:
    """1996 draft ``Visit-time: HHMM-HHMM`` (UTC)."""

    line: int
    start: str
    end: str


@dataclass(frozen=True, slots=True)
class ExtensionReport:
    clean_params: tuple[CleanParam, ...]
    content_usage: tuple[ContentUsage, ...]
    request_rates: tuple[RequestRate, ...]
    visit_times: tuple[VisitTime, ...]
    warnings: tuple[AnalysisWarning, ...]

    @property
    def empty(self) -> bool:
        return not (self.clean_params or self.content_usage or self.request_rates or self.visit_times)


def _invalid(directive: RobotsDirective, why: str) -> AnalysisWarning:
    return AnalysisWarning(
        WarningCode.EXTENSION_VALUE_INVALID,
        Severity.WARNING,
        f"{directive.key} on line {directive.line} could not be read ({why}); it is kept as written "
        "and has no effect here.",
        directive.line,
    )


def _valid_hhmm(text: str) -> bool:
    return len(text) == _HHMM and int(text[:2]) <= _MAX_HOUR and int(text[2:]) <= _MAX_MINUTE


def _clean_param(directive: RobotsDirective) -> CleanParam | str:
    parts = directive.value.split()
    if not parts or len(parts) > 2:  # noqa: PLR2004 - params, then an optional prefix
        return "expected 'param1&param2 [/path]'"
    params = tuple(p for p in parts[0].split("&") if p)
    if not params or not all(_PARAM.fullmatch(p) for p in params):
        return "parameter names may contain only letters, digits, '_', '.', '-' and '[]'"
    prefix = parts[1] if len(parts) == 2 else None  # noqa: PLR2004
    if prefix is not None and not prefix.startswith(("/", "*")):
        return "the path prefix must start with '/'"
    return CleanParam(directive.line, params, prefix)


def _content_usage(directive: RobotsDirective) -> ContentUsage | str:
    value = directive.value.strip()
    path: str | None = None
    if value.startswith("/"):
        path, _, value = value.partition(" ")
        value = value.strip()
    pairs = []
    for item in (part.strip() for part in value.split(",")):
        if not item:
            continue
        key, separator, setting = item.partition("=")
        if not separator or not key.strip() or not setting.strip():
            return f"{item!r} is not key=value"
        pairs.append((key.strip().lower(), setting.strip()))
    if not pairs:
        return "no preference given"
    return ContentUsage(directive.line, path, tuple(pairs))


def _request_rate(directive: RobotsDirective) -> RequestRate | str:
    match = _RATE.match(directive.value.strip())
    if match is None:
        return "expected 'n/T' such as '1/10s', optionally followed by 'HHMM-HHMM'"
    requests, period, unit, start, end = match.groups()
    if int(requests) == 0 or int(period) == 0:
        return "requests and period must be positive"
    window = None
    if start is not None and end is not None:
        if not (_valid_hhmm(start) and _valid_hhmm(end)):
            return "the time window is not HHMM-HHMM"
        window = (start, end)
    return RequestRate(directive.line, int(requests), int(period) * _UNIT_SECONDS[unit.lower()], window)


def _visit_time(directive: RobotsDirective) -> VisitTime | str:
    match = _TIME.match(directive.value.strip())
    if match is None or not (_valid_hhmm(match.group(1)) and _valid_hhmm(match.group(2))):
        return "expected HHMM-HHMM"
    return VisitTime(directive.line, match.group(1), match.group(2))


def _collect[T](
    parse: ParseResult,
    key: str,
    reader: Callable[[RobotsDirective], T | str],
    warnings: list[AnalysisWarning],
) -> tuple[T, ...]:
    """Every ``key`` directive read with ``reader``; a reason string becomes a warning."""
    found: list[T] = []
    for directive in parse.directives:
        if directive.key != key:
            continue
        reading = reader(directive)
        if isinstance(reading, str):
            warnings.append(_invalid(directive, reading))
        else:
            found.append(reading)
    return tuple(found)


def read_extensions(parse: ParseResult) -> ExtensionReport:
    warnings: list[AnalysisWarning] = []
    clean = _collect(parse, "clean-param", _clean_param, warnings)
    usage = _collect(parse, "content-usage", _content_usage, warnings)
    rates = _collect(parse, "request-rate", _request_rate, warnings)
    times = _collect(parse, "visit-time", _visit_time, warnings)
    warnings.sort(key=lambda w: w.line or 0)
    return ExtensionReport(clean, usage, rates, times, tuple(warnings))
