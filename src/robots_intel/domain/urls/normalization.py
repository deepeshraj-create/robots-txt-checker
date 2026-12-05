"""URL normalisation and the one percent-encoding regime.

Pure: no DNS, no network, and no ``urllib``. The import-linter contract forbids
``urllib`` in the domain, which is a constraint worth having here — ``urlsplit``
is permissive in ways that matter for a scope guard. It accepts a scheme it has
never heard of, keeps userinfo, and treats ``example.com:8080`` as the scheme
``example.com``. This module decides each of those explicitly instead.

There is exactly **one** normalisation, used by the analysis and by the matcher.
The legacy system had two — ``analyze.js`` percent-normalised and ``parser.js``
compared the bytes as written (``docs/AUDIT.md`` R-05) — so a rule could be
explained one way in the report and enforced another way in the verdict. See
ADR 0008.
"""

from __future__ import annotations

import unicodedata
from typing import Final

from robots_intel.domain.errors import (
    BareLabelInputError,
    EmailAddressInputError,
    UrlNormalizationError,
)
from robots_intel.domain.urls.models import NormalizedUrl

__all__ = [
    "DEFAULT_PORTS",
    "MAX_URL_LENGTH",
    "normalize_percent_encoding",
    "normalize_rule_pattern",
    "normalize_url",
    "percent_encoded_target",
]

MAX_URL_LENGTH: Final = 2048
"""Longer than any real robots.txt URL, and short enough to bound the matcher.

The same limit the retrieval policy applies, so an input that would be refused
at the guard is refused at parse time with a reason the operator can read.
"""

MAX_HOST_LENGTH: Final = 253
MAX_LABEL_LENGTH: Final = 63
MIN_PORT: Final = 1
MAX_PORT: Final = 65535
HEX_DIGITS: Final = "0123456789abcdefABCDEF"
PERCENT_ESCAPE_LENGTH: Final = 3

DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}

SUPPORTED_SCHEMES: Final = frozenset({"http", "https"})

_UNRESERVED: Final = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
"""RFC 3986 section 2.3. A percent-escape of one of these is decoded."""

_SUB_DELIMS: Final = frozenset("!$&'()*+,;=")
"""Kept literal. ``*`` and ``$`` are in here, which is what lets a robots
pattern keep its wildcard and its end-anchor through normalisation."""

_PATH_LITERAL: Final = _UNRESERVED | _SUB_DELIMS | frozenset(":@/")
_QUERY_LITERAL: Final = _PATH_LITERAL | frozenset("?")

# The matcher's comparison forms (RFC 9309 section 2.2.2 Figure 4, section 2.2.3
# Figure 6; Stage 8, ADR 0020). A URL cannot contain a wildcard or an anchor, so in
# a *target* a literal ``*`` or ``$`` is encoded (``%2A``, ``%24``) and a rule that
# writes ``%2A`` matches it literally. In a query, ``:`` and ``/`` are encoded, as
# in Figure 4's ``?baz=https%3A%2F%2Ffoo.bar``. A *pattern* is normalised with the
# same sets except that ``*`` stays a wildcard and a final ``$`` stays the anchor,
# so a rule and a URL that spell the same octets differently still compare equal.
_TARGET_PATH_LITERAL: Final = _PATH_LITERAL - frozenset("*$")
_TARGET_QUERY_LITERAL: Final = _QUERY_LITERAL - frozenset("*$:/")
_PATTERN_PATH_LITERAL: Final = _PATH_LITERAL - frozenset("$")
_PATTERN_QUERY_LITERAL: Final = _QUERY_LITERAL - frozenset("$:/")

_FORBIDDEN_HOST_CHARACTERS: Final = frozenset(' \t\n\r\x00#/?@[]\\^|"<>{}`')

_NON_HIERARCHICAL_SCHEMES: Final = frozenset(
    {
        "about",
        "blob",
        "data",
        "file",
        "filesystem",
        "javascript",
        "mailto",
        "tel",
        "urn",
        "view-source",
    }
)
"""Schemes that never carry an authority. Named so the refusal can say why
rather than reporting "no host", which would be true but unhelpful."""


def normalize_url(raw: str, *, default_scheme: str = "https") -> NormalizedUrl:
    """Normalise one input string into a :class:`NormalizedUrl`.

    Raises :class:`UrlNormalizationError` with a readable reason. Callers that
    process a batch catch it and record a ``RejectedInput`` — one bad row must
    not end a run.

    The steps, in order, each recorded on the result so a report can say what
    was changed rather than silently presenting a different URL than the
    operator typed:

    1. strip surrounding whitespace and the tab/newline characters a URL may
       never contain (they arrive from spreadsheet cells and wrapped emails);
    2. resolve the scheme, defaulting to https;
    3. drop the fragment, and drop userinfo while recording that it was there;
    4. lower-case the host, strip one trailing dot, and convert an IDN to
       punycode while keeping the Unicode form for display;
    5. drop the port when it is the scheme's default;
    6. normalise percent-encoding in the path and query.
    """
    text = _strip_url_whitespace(raw)
    if not text:
        msg = "the input is empty"
        raise UrlNormalizationError(msg)
    if len(text) > MAX_URL_LENGTH:
        msg = f"the URL is {len(text)} characters, longer than the {MAX_URL_LENGTH} allowed"
        raise UrlNormalizationError(msg)

    scheme, remainder, scheme_was_explicit = _split_scheme(text, default_scheme=default_scheme)
    remainder, had_fragment = _split_fragment(remainder)
    authority, path, query = _split_authority(remainder)

    authority, had_userinfo = _strip_userinfo(authority)
    if had_userinfo and not scheme_was_explicit:
        msg = (
            f"{text!r} looks like an email address, not an origin; "
            "if it really is a URL with credentials, write the scheme"
        )
        raise EmailAddressInputError(msg)

    host_text, port_text = _split_port(authority)
    host, display_host, was_idn, had_trailing_dot = _normalize_host(host_text)
    _refuse_bare_label(host, scheme_was_explicit=scheme_was_explicit, original=text)
    port = _parse_port(port_text)

    default_port_removed = port is not None and DEFAULT_PORTS.get(scheme) == port
    if default_port_removed:
        port = None

    return NormalizedUrl(
        scheme=scheme,
        host=host,
        port=port,
        path=normalize_percent_encoding(path, literal=_PATH_LITERAL) if path else "",
        query=normalize_percent_encoding(query, literal=_QUERY_LITERAL) if query else "",
        display_host=display_host,
        had_userinfo=had_userinfo,
        had_fragment=had_fragment,
        was_idn=was_idn,
        had_trailing_dot=had_trailing_dot,
        default_port_removed=default_port_removed,
    )


def percent_encoded_target(path: str, query: str) -> str:
    """The comparison target for rule matching: normalised path plus query.

    RFC 9309 section 2.2.2 compares the percent-encoded path. Google's
    documented behaviour, and every real crawler's, includes the query string,
    so a rule like ``Disallow: /*?sort=`` works — and it is the only reading
    under which such a rule means anything at all.

    An empty path becomes ``/``: a request for ``https://example.com`` asks for
    the root, and a rule ``Disallow: /`` must match it.
    """
    normalized = normalize_percent_encoding(path, literal=_TARGET_PATH_LITERAL) if path else ""
    if not normalized.startswith("/"):
        normalized = f"/{normalized}"
    if query:
        return f"{normalized}?{normalize_percent_encoding(query, literal=_TARGET_QUERY_LITERAL)}"
    return normalized


def normalize_rule_pattern(pattern: str) -> str:
    """Put an ``Allow``/``Disallow`` pattern into the matcher's comparison form.

    Here rather than in the parser so that the one normalisation regime lives
    in one module — the fix for ``docs/AUDIT.md`` R-05 is only real if there is
    nowhere else a second regime could grow.

    Two things a pattern needs that a path does not:

    * a trailing ``$`` is the **end-of-match anchor**, not a character in the
      path, so it is held back from encoding and re-attached;
    * ``?`` stays literal. A pattern is one string that may reach across the
      query — ``Disallow: /*?sort=`` is a real and useful rule — whereas a path
      and its query are normalised separately and rejoined, so a ``?`` inside
      the path part there is an ordinary character and is encoded. Encoding it
      in a pattern made ``/*?sort=`` into ``/*%3Fsort=``, which matched nothing
      at all.

    ``*`` is kept literal, so the matcher sees it as a wildcard; a ``$`` that is
    not the last character is encoded (``%24``), because only a final ``$`` is
    an anchor and a target encodes a literal one. The part after the first
    ``?`` is normalised as a query, as the target's query is (Stage 8).
    """
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    path, separator, query = body.partition("?")
    normalized = normalize_percent_encoding(path, literal=_PATTERN_PATH_LITERAL)
    if separator:
        normalized += "?" + normalize_percent_encoding(query, literal=_PATTERN_QUERY_LITERAL)
    return f"{normalized}$" if anchored else normalized


def normalize_percent_encoding(text: str, *, literal: frozenset[str] = _PATH_LITERAL) -> str:
    """Put one string into RFC 9309 section 2.2.2 comparison form.

    Three rules, applied in one left-to-right pass so the result is stable and
    the cost is linear in the input:

    * a percent-escape of an unreserved character is **decoded** — ``%7Euser``
      and ``~user`` are the same resource, so a rule written either way must
      match a path written either way;
    * any other percent-escape keeps its escape and its hex digits are
      **upper-cased** — ``%2f`` and ``%2F`` are one octet, and it is not ``/``;
    * every octet that may not appear literally is **encoded** as UTF-8 —
      non-ASCII, control characters, space, and the delimiters a path may not
      contain.

    A lone ``%`` that does not begin a valid escape is itself encoded, to
    ``%25``. It cannot be left as written: ``%2`` and ``%252`` would otherwise
    compare equal after a second pass, and normalisation that is not idempotent
    is not a normalisation.
    """
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "%" and _is_escape(text, index):
            decoded = chr(int(text[index + 1 : index + PERCENT_ESCAPE_LENGTH], 16))
            if decoded in _UNRESERVED:
                out.append(decoded)
            else:
                out.append(f"%{text[index + 1 : index + PERCENT_ESCAPE_LENGTH].upper()}")
            index += PERCENT_ESCAPE_LENGTH
            continue
        if character in literal:
            out.append(character)
        else:
            out.extend(f"%{byte:02X}" for byte in character.encode("utf-8"))
        index += 1
    return "".join(out)


# --------------------------------------------------------------------------- #
# the steps
# --------------------------------------------------------------------------- #


def _strip_url_whitespace(raw: str) -> str:
    """Strip surrounding whitespace and remove embedded tabs and newlines.

    Removed rather than rejected, and rather than percent-encoded: these arrive
    from wrapped text and spreadsheet cells, where they are an artefact of the
    transport and never part of the URL. Encoding them would turn a
    recoverable paste into a URL that cannot resolve.
    """
    return raw.strip().replace("\t", "").replace("\n", "").replace("\r", "")


def _split_scheme(text: str, *, default_scheme: str) -> tuple[str, str, bool]:
    """Return ``(scheme, the rest after "//", whether the input said the scheme)``.

    ``example.com:8080/robots.txt`` is the case that makes this fiddly:
    ``example.com`` is a syntactically valid scheme under RFC 3986, so a
    permissive parser reads it as one. The rule here is that a scheme is
    accepted only when it is ``http`` or ``https``; a colon followed by digits
    is a port on a host with no scheme; anything else is refused by name.

    The third element is what the caller needs to tell a URL from a word. With
    a scheme written down, the input is a URL and is taken at its word; without
    one it is a guess, and two guesses are refused — ``someone@example.com``,
    which is an email address, and a single dotless label such as a
    spreadsheet's ``Domain`` heading.
    """
    head, separator, tail = text.partition(":")
    if not separator or not _is_scheme_token(head):
        return default_scheme, text, False

    scheme = head.lower()
    if scheme in SUPPORTED_SCHEMES:
        if not tail.startswith("//"):
            msg = f"{head}: must be followed by // and a host"
            raise UrlNormalizationError(msg)
        return scheme, tail[2:], True

    if scheme in _NON_HIERARCHICAL_SCHEMES:
        msg = f"the {scheme} scheme has no host to request a robots.txt from"
        raise UrlNormalizationError(msg)
    if tail.startswith("//"):
        msg = f"the {scheme} scheme is not supported; this system speaks http and https only"
        raise UrlNormalizationError(msg)
    if _looks_like_port(tail):
        return default_scheme, text, False

    msg = f"{head!r} is neither a supported scheme nor a host with a port"
    raise UrlNormalizationError(msg)


def _refuse_bare_label(host: str, *, scheme_was_explicit: bool, original: str) -> None:
    """Refuse a dotless host that the input only implied.

    ``Domain``, ``Origin``, ``Status`` — the heading row of the spreadsheet the
    origins were pasted from. Each is a syntactically valid host name, so a
    permissive parser turns it into ``https://domain/robots.txt`` and the run
    reports a DNS failure for an origin nobody asked about. Rejecting it names
    the real problem instead.

    An explicit scheme is taken at its word: a dotless host written with its
    scheme is a real origin on a corporate network, and an operator who wrote
    the scheme has said they meant a URL. ``localhost`` is always allowed: it is
    reserved, it is what the test fixture server runs on, and nobody types it
    as a column heading. A bracketed IPv6 literal has no dot either and is
    likewise allowed.
    """
    if scheme_was_explicit or "." in host or host.startswith("["):
        return
    if host == "localhost":
        return
    msg = (
        f"{original!r} is a single word with no dot, so it looks like a label "
        "rather than a host; write the scheme if it really is an origin"
    )
    raise BareLabelInputError(msg)


def _is_scheme_token(text: str) -> bool:
    """RFC 3986 section 3.1: ALPHA *( ALPHA / DIGIT / "+" / "-" / "." )."""
    if not text or not text[0].isascii() or not text[0].isalpha():
        return False
    return all(character.isascii() and (character.isalnum() or character in "+-.") for character in text)


def _looks_like_port(tail: str) -> bool:
    digits = tail.split("/", 1)[0].split("?", 1)[0]
    return bool(digits) and digits.isdigit()


def _split_fragment(text: str) -> tuple[str, bool]:
    head, separator, _ = text.partition("#")
    return head, bool(separator)


def _split_authority(text: str) -> tuple[str, str, str]:
    """Split ``host[:port]/path?query`` into its three parts.

    The authority ends at the first ``/`` or ``?``. An IPv6 literal is bounded
    by brackets, which contain neither, so no special case is needed here.
    """
    cut = len(text)
    for index, character in enumerate(text):
        if character in "/?":
            cut = index
            break
    authority, rest = text[:cut], text[cut:]
    path, separator, query = rest.partition("?")
    return authority, path, query if separator else ""


def _strip_userinfo(authority: str) -> tuple[str, bool]:
    """Remove ``user:password@``, recording that it was present.

    Stripped rather than kept: credentials must never reach a log, a report or
    the wire, and ``had_userinfo`` is what the report says instead. The
    retrieval policy separately refuses a URL still carrying them, so a URL
    that bypassed normalisation is still stopped.
    """
    if "@" not in authority:
        return authority, False
    return authority.rpartition("@")[2], True


def _split_port(authority: str) -> tuple[str, str]:
    if authority.startswith("["):
        closing = authority.find("]")
        if closing < 0:
            msg = f"{authority!r} opens an IPv6 literal that is never closed"
            raise UrlNormalizationError(msg)
        host = authority[: closing + 1]
        rest = authority[closing + 1 :]
        if rest.startswith(":"):
            return host, rest[1:]
        if rest:
            msg = f"{authority!r} has {rest!r} after the IPv6 literal"
            raise UrlNormalizationError(msg)
        return host, ""
    host, separator, port = authority.partition(":")
    return host, port if separator else ""


def _parse_port(text: str) -> int | None:
    if not text:
        return None
    if not text.isdigit():
        msg = f"{text!r} is not a port number"
        raise UrlNormalizationError(msg)
    port = int(text)
    if not MIN_PORT <= port <= MAX_PORT:
        msg = f"port {port} is outside 1..{MAX_PORT}"
        raise UrlNormalizationError(msg)
    return port


def _normalize_host(text: str) -> tuple[str, str, bool, bool]:
    """Return ``(punycode host, display host, was_idn, had_trailing_dot)``."""
    if not text:
        msg = "the URL has no host"
        raise UrlNormalizationError(msg)
    if text.startswith("["):
        return _normalize_ipv6_literal(text)

    display = unicodedata.normalize("NFC", text).lower()
    # No special case for a host of exactly ".": stripping its dot leaves
    # nothing, and the "no host" check below refuses it. The DNS root is not an
    # origin, and a guard that accepted it would hand "https://./robots.txt" to
    # an adapter.
    had_trailing_dot = display.endswith(".")
    if had_trailing_dot:
        display = display[:-1]

    for character in display:
        if character in _FORBIDDEN_HOST_CHARACTERS:
            msg = f"the host {text!r} contains {character!r}, which a host name may not contain"
            raise UrlNormalizationError(msg)

    if not display:
        msg = "the URL has no host"
        raise UrlNormalizationError(msg)
    if ".." in display:
        msg = f"the host {text!r} has an empty label"
        raise UrlNormalizationError(msg)

    was_idn = not display.isascii()
    host = _to_punycode(display) if was_idn else display
    _check_host_length(host)
    return host, display, was_idn, had_trailing_dot


def _normalize_ipv6_literal(text: str) -> tuple[str, str, bool, bool]:
    inner = text[1:-1] if text.endswith("]") else ""
    if not inner or not all(character in "0123456789abcdefABCDEF:." for character in inner):
        msg = f"{text!r} is not a valid IPv6 literal"
        raise UrlNormalizationError(msg)
    literal = f"[{inner.lower()}]"
    return literal, literal, False, False


def _to_punycode(display: str) -> str:
    """Encode an internationalised host label by label.

    Label by label rather than ``display.encode("idna")`` in one go, because the
    whole-string codec refuses a name with an empty label anywhere and reports
    it as a length error, which is not what went wrong.
    """
    labels: list[str] = []
    for label in display.split("."):
        if not label:
            msg = f"the host {display!r} has an empty label"
            raise UrlNormalizationError(msg)
        if label.isascii():
            labels.append(label)
            continue
        try:
            labels.append(label.encode("idna").decode("ascii"))
        except UnicodeError as error:
            msg = f"the host label {label!r} is not a valid internationalised name: {error}"
            raise UrlNormalizationError(msg) from error
    return ".".join(labels)


def _check_host_length(host: str) -> None:
    if len(host) > MAX_HOST_LENGTH:
        msg = f"the host is {len(host)} characters, longer than the {MAX_HOST_LENGTH} allowed"
        raise UrlNormalizationError(msg)
    for label in host.split("."):
        if len(label) > MAX_LABEL_LENGTH:
            msg = f"the host label {label!r} is longer than the {MAX_LABEL_LENGTH} characters allowed"
            raise UrlNormalizationError(msg)


def _is_escape(text: str, index: int) -> bool:
    return (
        index + PERCENT_ESCAPE_LENGTH <= len(text)
        and text[index + 1] in HEX_DIGITS
        and text[index + 2] in HEX_DIGITS
    )
