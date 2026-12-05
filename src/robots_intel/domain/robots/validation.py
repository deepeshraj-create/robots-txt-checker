"""Was this actually a robots.txt?

A 200 response is not an answer. The three things servers really return in
place of a robots.txt are a styled HTML "page not found" (a soft 404), the
site's own homepage, and a challenge interstitial — all with status 200 and
often with ``Content-Type: text/html``. Parsing one of those as a robots.txt
produces a file with no groups and no rules, which looks exactly like a
permissive robots.txt and would be reported as one.

So content is classified before it is parsed, and the classification is its own
axis (:class:`ContentValidity`) rather than folded into the retrieval status.
A real robots.txt served as ``application/octet-stream`` is usable and is
reported as such; an HTML page served as ``text/plain`` is not.

Pure: bytes and a header string in, a classification out. The adapter turns the
result into the port's ``ContentValidation``; the judgement itself is here so it
is the same judgement whichever adapter fetched the bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from robots_intel.domain.status import ContentValidity

__all__ = [
    "HTML_MARKERS",
    "ROBOTS_KEYS",
    "ContentClassification",
    "classify_content",
    "parse_content_type",
]

HTML_MARKERS: Final[tuple[bytes, ...]] = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"<body",
    b"<script",
    b"<meta",
    b"<title",
    b"<?xml",
)
"""Lower-cased byte markers that mean this is markup, not a robots.txt.

``<?xml`` is in the list because a server that answers ``/robots.txt`` with a
sitemap XML document is a real and common misconfiguration, and the brief
forbids this system from touching sitemap XML at all — so recognising it is how
the document gets discarded rather than parsed.
"""

ROBOTS_KEYS: Final[tuple[str, ...]] = (
    "user-agent:",
    "useragent:",
    "disallow:",
    "allow:",
    "sitemap:",
    "crawl-delay:",
    "host:",
    "content-signal:",
)
"""A line starting with one of these is evidence of a real robots.txt."""

_SNIFF_BYTES: Final = 2048
"""How far into the body to look for markup. A document that only reveals
itself as HTML after 2 KiB has 2 KiB of something else in front of it, and that
something else is what gets classified."""

_TEXT_TYPES: Final = frozenset({"text/plain"})
_TOLERATED_TYPES: Final = frozenset(
    {
        "application/octet-stream",
        "text/x-robots",
        "text/robots",
        "binary/octet-stream",
        "application/robots+txt",
    }
)
"""Content types that are wrong but whose body is still worth parsing.

Google's own documented behaviour: the content type is not trusted, the body
is. A file served as ``application/octet-stream`` governs crawlers exactly as
one served as ``text/plain`` does, so reporting it as unusable would be wrong —
but it is still worth telling the operator their server is misconfigured.
"""

_CONTROL_BYTES: Final = frozenset(range(0, 9)) | frozenset(range(14, 32))
"""Control characters that no text file contains. Tab (9), LF (10), CR (13) and
VT/FF (11, 12) are excluded: they appear in real, if untidy, text files."""

_BINARY_RATIO: Final = 0.05


@dataclass(frozen=True, slots=True)
class ContentClassification:
    """What the bytes were, and why that was concluded."""

    validity: ContentValidity
    content_type: str | None
    declared_charset: str | None
    looks_like_html: bool
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def parseable(self) -> bool:
        """May this body be handed to the parser?

        An empty body is parseable and means "no rules", which is a valid and
        common robots.txt. HTML, XML and binary are not: parsing them would
        yield an empty rule set that is indistinguishable from a permissive
        file.
        """
        return self.validity in (
            ContentValidity.VALID_ROBOTS,
            ContentValidity.EMPTY,
            ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE,
        )


def parse_content_type(header: str | None) -> tuple[str | None, str | None]:
    """Split a ``Content-Type`` into ``(lower-cased type, charset)``.

    Hand-written rather than via ``email.message``: the only two things needed
    here are the media type and the charset, and a malformed header must yield
    ``None`` rather than raise.
    """
    if not header:
        return None, None
    parts = header.split(";")
    media = parts[0].strip().lower() or None
    charset: str | None = None
    for part in parts[1:]:
        name, separator, value = part.partition("=")
        if separator and name.strip().lower() == "charset":
            charset = value.strip().strip("\"'") or None
    return media, charset


def classify_content(raw: bytes, content_type: str | None = None) -> ContentClassification:
    """Decide what ``raw`` is.

    Order matters: emptiness first (it is unambiguous), then markup, then
    binary, then the content type. The body outranks the header throughout,
    because a header is a claim and the body is the evidence.
    """
    media, charset = parse_content_type(content_type)

    if not raw.strip():
        return ContentClassification(
            validity=ContentValidity.EMPTY,
            content_type=media,
            declared_charset=charset,
            looks_like_html=False,
            notes=("the body is empty, which is a valid robots.txt meaning no rules",),
        )

    head = raw[:_SNIFF_BYTES].lstrip()
    looks_like_html = _looks_like_markup(head)
    if looks_like_html:
        marker = _first_marker(head)
        return ContentClassification(
            validity=ContentValidity.HTML_SOFT_404,
            content_type=media,
            declared_charset=charset,
            looks_like_html=True,
            notes=(
                f"the body begins with {marker!r}, so it is markup and not a robots.txt",
                "it is not parsed: an HTML page parses to zero rules, which would read as a "
                "permissive robots.txt",
            ),
        )

    if _looks_binary(head):
        return ContentClassification(
            validity=ContentValidity.BINARY,
            content_type=media,
            declared_charset=charset,
            looks_like_html=False,
            notes=("the body contains control bytes, so it is not a text file",),
        )

    return _classify_text(
        media=media,
        charset=charset,
        has_directive=_has_robots_directive(raw),
    )


def _classify_text(
    *,
    media: str | None,
    charset: str | None,
    has_directive: bool,
) -> ContentClassification:
    """Classify a body that is text and is not markup.

    Two facts decide it: whether the server declared a plausible content type,
    and whether any line looks like a robots.txt directive. The second wins
    where they disagree — a file full of ``Disallow:`` lines is a robots.txt
    whatever the header says, and a text file with none of them is not one even
    when the header is perfect.
    """
    wrong_type = media is not None and media not in _TEXT_TYPES
    if wrong_type and (media in _TOLERATED_TYPES or has_directive):
        return ContentClassification(
            validity=ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE,
            content_type=media,
            declared_charset=charset,
            looks_like_html=False,
            notes=(
                f"served as {media!r} rather than 'text/plain'; the body is parsed anyway, "
                "because crawlers trust the body and not the header",
            ),
        )
    if wrong_type:
        return ContentClassification(
            validity=ContentValidity.NOT_ROBOTS,
            content_type=media,
            declared_charset=charset,
            looks_like_html=False,
            notes=(f"served as {media!r} and the body contains no robots.txt directive",),
        )
    if not has_directive:
        return ContentClassification(
            validity=ContentValidity.NOT_ROBOTS,
            content_type=media,
            declared_charset=charset,
            looks_like_html=False,
            notes=(
                "the body is text but contains no User-agent, Allow, Disallow or Sitemap line, "
                "so there is no evidence it is a robots.txt",
            ),
        )
    return ContentClassification(
        validity=ContentValidity.VALID_ROBOTS,
        content_type=media,
        declared_charset=charset,
        looks_like_html=False,
    )


# --------------------------------------------------------------------------- #


def _looks_like_markup(head: bytes) -> bool:
    lowered = head[:256].lower()
    return any(lowered.startswith(marker) for marker in HTML_MARKERS)


def _first_marker(head: bytes) -> str:
    lowered = head[:256].lower()
    for marker in HTML_MARKERS:
        if lowered.startswith(marker):
            return marker.decode("ascii")
    return ""  # pragma: no cover - only called when a marker matched


def _looks_binary(head: bytes) -> bool:
    if b"\x00" in head:
        return True
    control = sum(1 for byte in head if byte in _CONTROL_BYTES)
    return bool(head) and control / len(head) > _BINARY_RATIO


def _has_robots_directive(raw: bytes) -> bool:
    """Does any line start with a robots.txt key?

    Decoded as latin-1 rather than UTF-8: this is a check for ASCII keys, it
    must never raise on arbitrary bytes, and latin-1 maps every byte.
    """
    for line in raw[:_SNIFF_BYTES].decode("latin-1").splitlines():
        stripped = line.strip().lower()
        if stripped.startswith(ROBOTS_KEYS):
            return True
    return False
