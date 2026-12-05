"""The scope guard: the one place that decides what may be requested.

This system is allowed to request exactly three things:

1. ``scheme://host[:port]/robots.txt`` — the root robots.txt of an origin;
2. a redirect target reached while fetching such a URL, within the hop limit;
3. an archive endpoint, on an allow-listed archive host, for a robots.txt URL.

Everything else is refused: homepages, product pages, login pages, internal
links, sitemap XML, directory listings, favicons, a browser's sub-resources.
A ``Sitemap:`` declaration is parsed and reported and is **never** fetched.

The guard is deliberately a positive allow-list, not a blocklist of things to
avoid. A blocklist is a list of what somebody thought of; this is a list of what
the system is for, and anything unlisted is refused by default. There is one
implementation and every adapter passes through it — including browser adapters,
which call ``allows_subresource`` on each intercepted request and abort whatever
it refuses.

``tests/nocrawl/`` is the enforcement: it points the adapters at a fixture server
that serves bait homepages, product pages, login pages and sitemaps, and fails if
any of them is ever requested.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import parse_qs, unquote, urlsplit

from robots_intel.domain.errors import OutOfScopeUrlError, TooManyRedirectsError


def _with_scheme(url: str) -> str:
    """Give a bare ``example.com/robots.txt`` a scheme so it parses as a URL.

    CDX accepts an original URL without one, and ``urlsplit`` would then read
    the whole thing as a path with no host.
    """
    return url if "://" in url else f"https://{url}"


__all__ = [
    "ARCHIVE_HOSTS",
    "ROBOTS_PATH",
    "RobotsOnlyPolicy",
]

ROBOTS_PATH: Final = "/robots.txt"

ALLOWED_SCHEMES: Final = frozenset({"http", "https"})

ARCHIVE_HOSTS: Final = frozenset(
    {
        "web.archive.org",
        "archive.org",
        "index.commoncrawl.org",
        "data.commoncrawl.org",
    }
)
"""Hosts whose own servers may be asked for an archived robots.txt.

Only these, and only for a path that names a robots.txt. The archive is asked
about someone else's robots.txt; it is never a way to reach site content that
the direct path refuses.
"""

MAX_URL_LENGTH: Final = 2048

CC_DATA_HOST: Final = "data.commoncrawl.org"
CC_ROBOTSTXT_WARC: Final = re.compile(
    r"^/crawl-data/CC-MAIN-\d{4}-\d{2}/segments/[0-9.]+/robotstxt/CC-MAIN-[0-9-]+\.warc\.gz$"
)
"""A WARC file of Common Crawl's ``robotstxt`` subset (ADR 0017).

Common Crawl stores its robots.txt fetches apart from page captures, in
``segments/<id>/robotstxt/``. Those files hold nothing but robots.txt
responses, so this one path shape is the Common Crawl equivalent of a Wayback
replay URL naming a robots.txt. A page WARC (``/warc/``) is refused."""


@dataclass(slots=True)
class RobotsOnlyPolicy:
    """The ``RetrievalPolicy`` port. Stateless apart from its audit log.

    ``refusals`` and ``approvals`` record what the guard was asked about, which
    is what lets a browser adapter report the sub-resources it aborted and lets
    the no-crawl suite assert on the guard's own decisions rather than only on
    network traffic.
    """

    max_redirects: int = 5
    allow_archives: bool = False
    """Off unless history is enabled, so a run that did not ask for archives
    cannot reach one even by redirect."""

    approvals: list[str] = field(default_factory=list)
    refusals: list[tuple[str, str]] = field(default_factory=list)

    # ----------------------------------------------------------------- #
    # The port
    # ----------------------------------------------------------------- #

    def check_target(self, url: str) -> None:
        """Raise ``OutOfScopeUrlError`` if this URL may not be requested."""
        reason = self._refusal_reason(url)
        if reason is not None:
            self.refusals.append((url, reason))
            raise OutOfScopeUrlError(url, reason=reason)
        self.approvals.append(url)

    def check_redirect(self, from_url: str, to_url: str, hop: int) -> None:
        """Raise if this hop may not be followed, or the limit is exceeded.

        The hop limit is checked first: a redirect loop that stays inside scope
        would otherwise spin until something else noticed.
        """
        if hop > self.max_redirects:
            self.refusals.append((to_url, f"redirect limit of {self.max_redirects} hops exceeded"))
            raise TooManyRedirectsError(from_url, hops=hop, limit=self.max_redirects)

        reason = self._refusal_reason(to_url)
        if reason is not None:
            detail = f"redirect from {from_url} at hop {hop}: {reason}"
            self.refusals.append((to_url, detail))
            raise OutOfScopeUrlError(to_url, reason=detail)
        self.approvals.append(to_url)

    def allows_subresource(self, url: str) -> bool:
        """Whether a browser may let this request through.

        Always ``False`` for anything but a robots.txt — favicons, stylesheets,
        scripts, fonts, preconnects, beacons and the page's own images included.
        A browser adapter aborts everything this refuses and records it.
        """
        allowed = self._refusal_reason(url) is None
        if not allowed:
            self.refusals.append((url, "sub-resource request, not the target robots.txt"))
        return allowed

    # ----------------------------------------------------------------- #
    # The decision
    # ----------------------------------------------------------------- #

    def _refusal_reason(  # noqa: PLR0911 - a flat list of refusal reasons, one return each
        self, url: str
    ) -> str | None:
        """``None`` if the URL is in scope, else why it is not."""
        if not url or len(url) > MAX_URL_LENGTH:
            return f"URL is empty or longer than {MAX_URL_LENGTH} characters"

        try:
            parts = urlsplit(url)
        except ValueError as exc:
            return f"unparseable URL: {exc}"

        if parts.scheme.lower() not in ALLOWED_SCHEMES:
            return f"scheme {parts.scheme!r} is not http or https"
        if not parts.hostname:
            return "no host"
        if parts.username or parts.password:
            return "credentials in the URL"
        if parts.fragment:
            return "fragment in the URL"

        host = parts.hostname.lower().rstrip(".")

        if self._is_robots_path(parts.path):
            if parts.query:
                return "query string on a robots.txt URL"
            return None

        if host in ARCHIVE_HOSTS:
            return self._archive_refusal(host, url)

        shown = parts.path or "/"
        return f"path {shown!r} is not {ROBOTS_PATH}"

    def _archive_refusal(self, host: str, url: str) -> str | None:
        if not self.allow_archives:
            return f"archive host {host} is not enabled for this run"
        parts = urlsplit(url)
        if host == CC_DATA_HOST:
            if parts.query or not CC_ROBOTSTXT_WARC.match(parts.path):
                return f"Common Crawl file is not a robots.txt WARC: {parts.path}"
            return None
        if not self._names_a_robots_txt(url):
            return f"archive URL does not name a robots.txt: {parts.path}"
        return None

    @staticmethod
    def _is_robots_path(path: str) -> bool:
        """Exactly ``/robots.txt`` at the root, case-insensitively.

        Percent-encoding is decoded once and then the whole path must *equal*
        ``/robots.txt``. Equality, not a suffix or a substring test, is what
        makes the traversal tricks fail: ``/a/..%2frobots.txt`` decodes to
        ``/a/../robots.txt``, which is not equal, so it is refused rather than
        being normalised into the root path by whatever is downstream.
        """
        if not path:
            return False
        return unquote(path).lower() == ROBOTS_PATH

    @classmethod
    def _names_a_robots_txt(cls, url: str) -> bool:
        """Does an archive URL refer to a robots.txt, and only to one?

        The archived original is extracted and then judged by the same rule as a
        direct request, so the archive cannot become a way to read a page the
        direct path would refuse. Two shapes carry it:

        * Wayback replay — the original is embedded in the path, as in
          ``/web/20260101000000id_/https://example.com/robots.txt``;
        * the CDX and Common Crawl index APIs — the original is the ``url``
          query parameter.

        A URL where ``/robots.txt`` merely *appears* somewhere, such as
        ``/web/2026/https://example.com/page.html?x=/robots.txt``, names a page
        and is refused.
        """
        parts = urlsplit(url)

        for key, values in parse_qs(parts.query).items():
            if key.lower() != "url":
                continue
            # Every ``url`` value must be a robots.txt, not merely one of them:
            # a request carrying both a page and a robots.txt is asking for the
            # page too.
            return bool(values) and all(
                cls._is_robots_path(urlsplit(_with_scheme(value)).path) for value in values
            )

        lowered = parts.path.lower()
        for marker in ("/https://", "/http://", "/https:/", "/http:/"):
            index = lowered.rfind(marker)
            if index != -1:
                original = parts.path[index + 1 :]
                return cls._is_robots_path(urlsplit(original).path)
        return False
