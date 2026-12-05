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
    redirect_locations: tuple[str, ...] = ()
    webdriver: bool | None = None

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
    for response in observation.responses:
        for name, value in response.headers:
            if name.lower() not in COOKIE_HEADERS:
                continue
            _, separator, rest = value.partition("=")
            if separator and not rest.startswith(REDACTED):
                msg = (
                    f"the {name!r} header from {response.source!r} still carries a cookie value. "
                    "Redact it before diagnosing: a value is a credential, and a finding is "
                    "stored and reported"
                )
                raise ObservationRejectedError(observation.url, reason=msg)
