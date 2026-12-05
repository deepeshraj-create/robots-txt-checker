"""The directive registry: what a key is, and who actually honours it.

RFC 9309 standardises three directives — ``User-agent``, ``Allow`` and
``Disallow``. Everything else in a real robots.txt is an extension, a
file-scoped record, something one vendor once supported, or a typo. Reporting
all four as "unknown directive" is useless to an operator: ``Crawl-delay`` is
widely honoured, ``Noindex`` in robots.txt has been ignored by Google since
2019, and ``Disalow`` is a typo that silently drops a rule.

So each key carries its standing and a note saying who honours it. The table is
declarative on purpose: adding a directive is a data change with a test, not a
new branch in the parser.

Ported from the legacy ``analyze.js`` ``EXTENSIONS`` and ``MISSPELLINGS`` maps
(``docs/AUDIT.md`` sections 6.3 and 6.4), which are the only parts of that file
reused as *specification*; the code is new.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from robots_intel.domain.status import DirectiveClass, DirectiveStanding

__all__ = [
    "DIRECTIVES",
    "MISSPELLINGS",
    "STANDARD_KEYS",
    "DirectiveSpec",
    "canonical_key",
    "classify_key",
    "normalize_key",
    "suggest_key",
]


@dataclass(frozen=True, slots=True)
class DirectiveSpec:
    """One known key, and how much weight to give it."""

    key: str
    classification: DirectiveClass
    standing: DirectiveStanding
    group_scoped: bool
    """``False`` for a file-scoped record such as ``Sitemap``.

    RFC 9309 section 2.2.3: ``Sitemap`` is not part of any group, so putting it
    inside one changes nothing. Crawlers that treat it as group-scoped are
    wrong, and an operator who indented it under a ``User-agent`` deserves to
    be told it made no difference.
    """
    note: str


TRANSPOSITION_DIFFERENCES: Final = 2
"""Two differing positions is what a swap of adjacent characters looks like."""

STANDARD_KEYS: Final = frozenset({"user-agent", "allow", "disallow"})
"""RFC 9309 section 2.2. Everything else is an extension at best."""

_SPECS: Final[tuple[DirectiveSpec, ...]] = (
    DirectiveSpec(
        "user-agent",
        DirectiveClass.STANDARD,
        DirectiveStanding.RECORD,
        group_scoped=True,
        note="RFC 9309 section 2.2.1. Starts a group; consecutive lines share one.",
    ),
    DirectiveSpec(
        "allow",
        DirectiveClass.STANDARD,
        DirectiveStanding.RECORD,
        group_scoped=True,
        note="RFC 9309 section 2.2.2.",
    ),
    DirectiveSpec(
        "disallow",
        DirectiveClass.STANDARD,
        DirectiveStanding.RECORD,
        group_scoped=True,
        note="RFC 9309 section 2.2.2. An empty value allows everything.",
    ),
    DirectiveSpec(
        "sitemap",
        DirectiveClass.EXTENSION,
        DirectiveStanding.RECORD,
        group_scoped=False,
        note="RFC 9309 section 2.2.3. File-scoped: its position in the file is irrelevant. "
        "Recorded and reported here, never downloaded.",
    ),
    DirectiveSpec(
        "crawl-delay",
        DirectiveClass.EXTENSION,
        DirectiveStanding.EXTENSION,
        group_scoped=True,
        note="Honoured by Bing and Yandex. Google ignores it and says so.",
    ),
    DirectiveSpec(
        "request-rate",
        DirectiveClass.EXTENSION,
        DirectiveStanding.UNSUPPORTED,
        group_scoped=True,
        note="From the 1996 draft. No current major crawler documents support.",
    ),
    DirectiveSpec(
        "visit-time",
        DirectiveClass.EXTENSION,
        DirectiveStanding.UNSUPPORTED,
        group_scoped=True,
        note="From the 1996 draft. No current major crawler documents support.",
    ),
    DirectiveSpec(
        "host",
        DirectiveClass.EXTENSION,
        DirectiveStanding.EXTENSION,
        group_scoped=False,
        note="A Yandex extension naming the canonical mirror. Ignored elsewhere.",
    ),
    DirectiveSpec(
        "clean-param",
        DirectiveClass.EXTENSION,
        DirectiveStanding.EXTENSION,
        group_scoped=True,
        note="A Yandex extension listing query parameters to ignore.",
    ),
    DirectiveSpec(
        "content-signal",
        DirectiveClass.EXTENSION,
        DirectiveStanding.EXTENSION,
        group_scoped=True,
        note="Cloudflare's 2025 preference signal: search / ai-input / ai-train. "
        "An unset preference is not a refusal.",
    ),
    DirectiveSpec(
        "content-usage",
        DirectiveClass.EXTENSION,
        DirectiveStanding.EXTENSION,
        group_scoped=True,
        note="The IETF AIPREF draft's usage preference. Still a draft.",
    ),
    DirectiveSpec(
        "noindex",
        DirectiveClass.EXTENSION,
        DirectiveStanding.UNSUPPORTED,
        group_scoped=True,
        note="Never standardised in robots.txt; Google stopped honouring it in "
        "September 2019. A file relying on it is not protected.",
    ),
    DirectiveSpec(
        "nofollow",
        DirectiveClass.EXTENSION,
        DirectiveStanding.UNSUPPORTED,
        group_scoped=True,
        note="A meta-tag and link attribute, not a robots.txt directive.",
    ),
    DirectiveSpec(
        "noarchive",
        DirectiveClass.EXTENSION,
        DirectiveStanding.UNSUPPORTED,
        group_scoped=True,
        note="A meta-tag directive, not a robots.txt directive.",
    ),
    DirectiveSpec(
        "cache-delay",
        DirectiveClass.EXTENSION,
        DirectiveStanding.UNSUPPORTED,
        group_scoped=True,
        note="Seen in the wild; no documented crawler support.",
    ),
)

DIRECTIVES: Final[dict[str, DirectiveSpec]] = {spec.key: spec for spec in _SPECS}

MISSPELLINGS: Final[dict[str, str]] = {
    "disalow": "disallow",
    "dissallow": "disallow",
    "dissalow": "disallow",
    "diasllow": "disallow",
    "disallows": "disallow",
    "disallo": "disallow",
    "dis-allow": "disallow",
    "disalllow": "disallow",
    "deny": "disallow",
    "allowed": "allow",
    "alow": "allow",
    "allo": "allow",
    "allows": "allow",
    "user agent": "user-agent",
    "user_agent": "user-agent",
    "useragents": "user-agent",
    "user-agents": "user-agent",
    "usragent": "user-agent",
    "user-agnet": "user-agent",
    "crawldelay": "crawl-delay",
    "crawl_delay": "crawl-delay",
    "crawl delay": "crawl-delay",
    "crawler-delay": "crawl-delay",
    "sitemaps": "sitemap",
    "site-map": "sitemap",
    "site_map": "sitemap",
    "sitmap": "sitemap",
}
"""Typos seen in real files, each mapped to what was meant.

Reported, **never** applied. Silently treating ``Disalow: /admin`` as a
``Disallow`` would make this system's verdict differ from every real crawler's,
which reads the line as an unknown directive and crawls ``/admin``. The warning
tells the operator their file does not do what they think; acting on the guess
would hide exactly that.
"""

_MISSPELLING_ALIASES: Final = frozenset({"useragent"})
"""Accepted as the real key rather than flagged.

``useragent`` without the hyphen is tolerated by Google's parser and by the
legacy implementation, so treating it as a typo would report a warning about a
line that works. Every other entry in ``MISSPELLINGS`` does not work anywhere.
"""


def normalize_key(raw: str) -> str:
    """The lower-case comparison form of a directive key.

    Inner whitespace is kept, because ``user agent`` with a space is a real
    typo that must be reported as one rather than normalised into working.
    """
    return raw.strip().lower()


def classify_key(key: str) -> tuple[DirectiveClass, DirectiveStanding, DirectiveSpec | None]:
    """What is this key? Returns its class, its standing and its spec if known."""
    lookup = "user-agent" if key in _MISSPELLING_ALIASES else key
    spec = DIRECTIVES.get(lookup)
    if spec is not None:
        return spec.classification, spec.standing, spec
    if key in MISSPELLINGS:
        return DirectiveClass.UNKNOWN, DirectiveStanding.MISSPELLING, None
    return DirectiveClass.UNKNOWN, DirectiveStanding.UNKNOWN, None


def canonical_key(key: str) -> str:
    """The key a directive should be recorded under.

    Only the tolerated aliases are rewritten; a misspelling keeps its own
    spelling so the warning and the directive agree about what is in the file.
    """
    return "user-agent" if key in _MISSPELLING_ALIASES else key


def suggest_key(key: str) -> str | None:
    """What this key was probably meant to be, or ``None``.

    The fixed table first, then a single-edit-distance check against the known
    keys. One edit only: at two edits ``allow`` and ``disallow`` start
    suggesting each other, and a wrong suggestion about an access rule is worse
    than none.
    """
    direct = MISSPELLINGS.get(key)
    if direct is not None:
        return direct
    if key in DIRECTIVES or key in _MISSPELLING_ALIASES or not key:
        return None
    for candidate in DIRECTIVES:
        if _within_one_edit(key, candidate):
            return candidate
    return None


def _within_one_edit(left: str, right: str) -> bool:
    """Is one string reachable from the other by a single edit?

    Substitution, insertion, deletion, or the transposition of two adjacent
    characters. Transposition is included because it is the commonest typo
    there is — ``disallwo`` for ``disallow`` — and without it the fixed
    misspelling table would have to list every permutation by hand.

    Written out rather than a full Damerau-Levenshtein matrix: the answer is
    only ever needed for a distance of one, and this is linear with no table to
    get wrong. One edit and no more: at two, ``allow`` and ``disallow`` begin to
    suggest each other, and a wrong guess about an access rule is worse than no
    guess.
    """
    if left == right:
        return False
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        differing = [index for index, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        if len(differing) == 1:
            return True
        if len(differing) == TRANSPOSITION_DIFFERENCES:
            first, second = differing
            return second == first + 1 and left[first] == right[second] and left[second] == right[first]
        return False
    shorter, longer = (left, right) if len(left) < len(right) else (right, left)
    index = 0
    while index < len(shorter) and shorter[index] == longer[index]:
        index += 1
    return shorter[index:] == longer[index + 1 :]
