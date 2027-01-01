"""What a diagnosis is allowed to read.

Every diagnostic module in this package is a pure function of an
``Observation``: it reads what already happened and returns findings. Nothing
here makes a request, and nothing here can — the domain may not import
``socket`` or an HTTP client, and ``import-linter`` enforces it. That is
``docs/AUDIT.md`` CF-39, which the legacy agent achieved by discipline and this
package achieves by construction.

The other rule the shape enforces is CF-40: a cookie **value** may not enter a
diagnosis. ``validate_observation`` refuses one rather than quietly stripping
it, because a value that reached this far means the redaction upstream failed,
and that is worth a loud failure rather than a silent repair.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from robots_intel.domain.errors import ObservationRejectedError

__all__ = [
    "BODY_EXCERPT_LIMIT",
    "REDACTED",
    "Observation",
    "RedirectHop",
    "RequestObservation",
    "ResponseObservation",
    "cookie_names",
    "excerpt",
    "validate_observation",
]

BODY_EXCERPT_LIMIT: Final = 64 * 1024
"""How much of a body a diagnosis reads.

Enough for any interstitial's markers — they are in the first few kilobytes of
a page that exists to be read by a browser — and small enough that the excerpt
is cheap to store next to a finding. The legacy agent read 50,000 characters
for challenge classification and 200,000 for bot detection; one limit is easier
to reason about than two.
"""

REDACTED: Final = "[redacted]"
"""What ``redact_cookie`` leaves in place of a value. The only value allowed."""

COOKIE_HEADERS: Final = frozenset({"set-cookie", "cookie"})


def excerpt(raw: bytes, limit: int = BODY_EXCERPT_LIMIT) -> str:
    """Decode a body for marker matching, lossily and on purpose.

    ``errors="replace"`` rather than the careful detection in
    ``domain/robots/decoding.py``: that module decides what a robots.txt *says*
    and a mis-decode there changes a policy. This decides whether a page
    contains ``cf-chl-``, every marker is ASCII, and a replacement character
    in the middle of an unrelated word changes nothing.
    """
    return raw[:limit].decode("utf-8", errors="replace").lower()


def cookie_names(headers: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    """The names of the cookies a response set, in order, without duplicates.

    Names are evidence: ``__cf_bm`` being present is how Cloudflare Bot
    Management is identified (CF-05). Values are credentials and never appear.
    """
    seen: list[str] = []
    for name, value in headers:
        if name.lower() != "set-cookie":
            continue
        cookie, separator, _ = value.partition("=")
        if not separator:
            continue
        stripped = cookie.strip()
        if stripped and stripped not in seen:
            seen.append(stripped)
    return tuple(seen)


@dataclass(frozen=True, slots=True)
class RedirectHop:
    """One step of a redirect chain: the answer that redirected, and where to.

    Per-hop rather than a list of destinations, because the status is the
    interesting half. A 301 from ``/robots.txt`` to ``/`` is a permanent
    soft-404 and the body at the end is a homepage; a 307 to the same path on
    another host is a CDN doing its job. The chain's shape is the same in both
    cases and only the statuses tell them apart (``docs/AUDIT.md`` CF-17).
    """

    status: int
    location: str


@dataclass(frozen=True, slots=True)
class RequestObservation:
    """What *we* sent. The subject of a self-check, not of a diagnosis of them.

    This system is the client, so request-header analysis (``docs/AUDIT.md``
    CF-16) reads our own configuration and reports where it is dishonest,
    impolite or broken. Every finding it can produce is about something we
    control and would have to fix.

    Headers are lower-cased name/value pairs, as a response's are, and a
    ``cookie`` value is as unwelcome here as a ``set-cookie`` value is there —
    ``validate_observation`` refuses both.
    """

    source: str
    headers: tuple[tuple[str, str], ...] = ()
    method: str = "GET"

    def header(self, name: str) -> str | None:
        wanted = name.lower()
        return next((value for header, value in self.headers if header == wanted), None)

    def has(self, name: str) -> bool:
        return self.header(name) is not None


@dataclass(frozen=True, slots=True)
class ResponseObservation:
    """One answer, as it was observed. Headers are already lower-cased and redacted.

    ``webdriver`` is read from the browser and never altered (CF-26): a browser
    that declares automation is reported as declaring it. There is no code
    anywhere in this tree that writes that property, and
    ``tests/nocrawl/test_tree_contains_no_crawler.py`` fails if any appears.
    """

    source: str
    status: int | None = None
    headers: tuple[tuple[str, str], ...] = ()
    body: str = ""
    error: str | None = None
    redirect_hops: tuple[RedirectHop, ...] = ()
    webdriver: bool | None = None
    elapsed_ms: float | None = None
    """How long the attempt took, as the adapter measured it."""
    body_bytes: int | None = None
    """The size of the body on the wire, before the excerpt was taken.

    Separate from ``len(body)`` because ``body`` is a lower-cased, truncated,
    lossily decoded excerpt for marker matching. A size claim has to come from
    the adapter that counted the bytes, not from the excerpt.
    """
    interrupted: bool = False
    """A 2xx whose body never finished arriving (ADR 0036): there is a status, and no document."""

    def header(self, name: str) -> str | None:
        """The first value of a header, or ``None``.

        First rather than joined: a joined value would make a marker match
        across two headers that never appeared together. Use
        :meth:`header_values` to look for a token, because the first value is
        not necessarily the interesting one — see that method.
        """
        values = self.header_values(name)
        return values[0] if values else None

    def header_values(self, name: str) -> tuple[str, ...]:
        """Every value of a header, in the order received.

        A response really can carry a header twice, and which copy comes first
        is not ours to choose. A proxy in front of an origin appends its own
        ``server`` rather than replacing the origin's, so ``server: cloudflare``
        can arrive *second*; reading only the first value missed it entirely
        until a Stage 6a demonstration against the fixture server showed two
        ``server`` headers on one response. Token scans use this.
        """
        wanted = name.lower()
        return tuple(value for header, value in self.headers if header == wanted)

    def has(self, name: str) -> bool:
        return self.header(name) is not None

    def has_prefixed(self, prefix: str) -> tuple[str, ...]:
        """Header names starting with ``prefix`` — for families like ``x-kpsdk-``."""
        return tuple(sorted({header for header, _ in self.headers if header.startswith(prefix)}))

    @property
    def redirect_locations(self) -> tuple[str, ...]:
        """Just the destinations, in order — what marker matching needs.

        Challenge classification looks for ``/cdn-cgi/challenge-platform`` in a
        hop target and does not care which status carried it, so it reads this
        rather than unpacking the hops itself.
        """
        return tuple(hop.location for hop in self.redirect_hops)

    @property
    def cookie_names(self) -> tuple[str, ...]:
        return cookie_names(self.headers)

    @property
    def answered(self) -> bool:
        """Did the origin answer at all? A status, however unwelcome, is an answer."""
        return self.status is not None and self.status > 0


@dataclass(frozen=True, slots=True)
class Observation:
    """Everything known about one attempt on one URL.

    Two responses rather than one, because the legacy agent's most useful
    comparison was between a plain HTTP client and a browser receiving
    different answers for the same URL — that difference is the site's own
    decision about client types, and it is reported as such.
    """

    url: str
    http: ResponseObservation | None = None
    browser: ResponseObservation | None = None
    reported_error: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)
    request: RequestObservation | None = None
    """What we sent, when the adapter recorded it. ``None`` means not recorded,
    which is different from "we sent nothing": the request self-check reports
    nothing at all rather than guessing."""

    @property
    def responses(self) -> tuple[ResponseObservation, ...]:
        return tuple(response for response in (self.http, self.browser) if response is not None)

    @property
    def is_empty(self) -> bool:
        return not self.responses and self.reported_error is None


def validate_observation(observation: Observation) -> None:
    """Refuse an observation carrying anything a diagnosis may not read.

    Only one rule so far, and it is the one that matters: a ``Cookie`` or
    ``Set-Cookie`` header whose value survived redaction. ``redact_cookie``
    leaves ``name=[redacted]``, so anything else after the ``=`` is a real
    credential, and a diagnosis that accepted it would put it in a finding and
    then in a report. CF-40.
    """
    if observation.is_empty:
        msg = "an observation with no response and no reported error says nothing"
        raise ObservationRejectedError(observation.url, reason=msg)
    sides: list[tuple[str, tuple[tuple[str, str], ...]]] = [
        (response.source, response.headers) for response in observation.responses
    ]
    if observation.request is not None:
        sides.append((observation.request.source, observation.request.headers))
    for source, headers in sides:
        _refuse_cookie_values(observation.url, source=source, headers=headers)


def _refuse_cookie_values(url: str, *, source: str, headers: tuple[tuple[str, str], ...]) -> None:
    """The one rule, applied to both sides.

    Both, because a request ``Cookie`` is as much a credential as a response
    ``Set-Cookie`` — more so, since it is one the client decided to send. The
    request self-check reports how *many* cookies went out and never which.
    """
    for name, value in headers:
        if name.lower() not in COOKIE_HEADERS:
            continue
        _, separator, rest = value.partition("=")
        if separator and not rest.startswith(REDACTED):
            msg = (
                f"the {name!r} header from {source!r} still carries a cookie value. "
                "Redact it before diagnosing: a value is a credential, and a finding is "
                "stored and reported"
            )
            raise ObservationRejectedError(url, reason=msg)
