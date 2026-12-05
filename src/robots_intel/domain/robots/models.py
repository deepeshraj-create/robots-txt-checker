"""The robots.txt domain model.

Lossless by construction: every line of the file becomes a ``RobotsDirective``,
including blanks, comments, unknown keys and invalid syntax. The legacy parser
silently dropped any line without a colon, discarded comments and unknown
directives, and did not record an empty ``Disallow:`` at all
(``docs/AUDIT.md`` R-03). Round-tripping a ``ParseResult`` back to text must
reproduce the original, which is the property test that keeps this honest.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from robots_intel.domain.status import (
    ContentSignalValue,
    DirectiveClass,
    DirectiveStanding,
    EolStyle,
    ParserProfile,
    Severity,
    WarningCode,
)

__all__ = [
    "AnalysisWarning",
    "ContentSignals",
    "EncodingReport",
    "ParseResult",
    "RobotsDirective",
    "RobotsRule",
    "RuleAnalysis",
    "RuleMatch",
    "SitemapDeclaration",
    "UserAgentGroup",
]

MAX_ROBOTS_BYTES: int = 500 * 1024
"""RFC 9309 section 2.5: a crawler must parse at least the first 500 KiB."""

MAX_STORED_BYTES: int = 512 * 1024
"""Cap on the raw evidence we store per the brief's adapter contract."""


@dataclass(frozen=True, slots=True)
class EncodingReport:
    """How the raw bytes were turned into text, and what was lost.

    The pipeline is: BOM detection, then the ``Content-Type`` charset, then
    strict UTF-8, then detection via charset-normalizer for legacy encodings
    (Shift-JIS, GBK/GB18030, EUC-KR, Big5, windows-1251/1252, ISO-8859-x).
    ``lossy`` means replacement characters were produced, which is reported as a
    warning rather than hidden.
    """

    encoding: str
    confidence: float
    had_bom: bool
    declared_charset: str | None
    lossy: bool
    eol_style: EolStyle
    byte_length: int
    truncated: bool

    @property
    def mismatched_declaration(self) -> bool:
        """Did the server declare one charset while the bytes were another?"""
        if self.declared_charset is None:
            return False
        return self.declared_charset.replace("-", "").lower() != self.encoding.replace("-", "").lower()


@dataclass(frozen=True, slots=True)
class RobotsDirective:
    """One line of the file, kept whatever it is.

    ``raw`` is the line exactly as it appeared, without its line terminator.
    ``key`` is the normalised lower-case key, ``None`` for a blank or a
    comment-only line. ``value`` keeps the original spacing-trimmed value.
    ``comment`` holds any inline ``#`` comment, so nothing is thrown away.
    """

    line: int
    raw: str
    key: str | None
    value: str
    comment: str | None
    classification: DirectiveClass
    standing: DirectiveStanding
    suggested_key: str | None = None
    """For a misspelling: the directive it was probably meant to be.

    Reported, never silently applied.
    """
    terminator: str = "\n"
    r"""The line terminator exactly as it appeared: ``\n``, ``\r\n``, ``\r``, or
    ``""`` for a last line with none.

    Kept so the document can be reconstructed byte for byte, including a file
    with mixed terminators. Without it "lossless" would mean "lossless apart
    from the line endings", which is the kind of qualification that makes a
    round-trip property test pass while the claim it supports is false.
    """

    @property
    def is_rule(self) -> bool:
        return self.key in ("allow", "disallow")

    @property
    def is_group_start(self) -> bool:
        return self.key == "user-agent"


@dataclass(frozen=True, slots=True)
class RobotsRule:
    """An ``Allow`` or ``Disallow`` within a group.

    ``pattern`` is the value as written; ``normalized_pattern`` is its
    percent-encoded comparison form. ``specificity`` is the length used for
    longest-match precedence, measured on the normalised form.
    """

    line: int
    allow: bool
    pattern: str
    normalized_pattern: str
    has_wildcard: bool
    is_anchored: bool
    specificity: int
    empty_value: bool = False
    """An empty ``Disallow:`` means allow everything.

    It is a real directive and is kept, unlike in the legacy parser.
    """


@dataclass(frozen=True, slots=True)
class UserAgentGroup:
    """One group: its user-agent tokens and the rules that follow them.

    Consecutive ``User-agent`` lines share a group. Duplicate groups naming the
    same token are merged per RFC 9309, with a
    ``WarningCode.DUPLICATE_GROUP_MERGED`` so the operator can see it happened.
    """

    index: int
    start_line: int
    tokens: tuple[str, ...]
    rules: tuple[RobotsRule, ...]
    crawl_delays: tuple[tuple[int, str], ...] = field(default_factory=tuple)
    """Every ``Crawl-delay`` in the group as ``(line, raw value)``.

    The legacy parser kept only the first and never validated it
    (``docs/AUDIT.md`` R-04).
    """
    directives: tuple[RobotsDirective, ...] = field(default_factory=tuple)
    merged_from: tuple[int, ...] = field(default_factory=tuple)

    @property
    def is_wildcard(self) -> bool:
        return "*" in self.tokens


@dataclass(frozen=True, slots=True)
class SitemapDeclaration:
    """A ``Sitemap:`` line. Parsed, recorded, and never fetched."""

    line: int
    url: str
    is_absolute: bool
    cross_host: bool
    host: str | None


@dataclass(frozen=True, slots=True)
class ContentSignals:
    """Parsed ``Content-Signal`` preferences. ``UNSET`` is not ``NO``."""

    search: ContentSignalValue = ContentSignalValue.UNSET
    ai_input: ContentSignalValue = ContentSignalValue.UNSET
    ai_train: ContentSignalValue = ContentSignalValue.UNSET
    raw_values: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class AnalysisWarning:
    """One anomaly, with a stable code and a human explanation.

    Reports and regression tests key on ``code``; the dashboard shows
    ``message``. ``line`` is ``None`` for a whole-file warning such as oversize.
    """

    code: WarningCode
    severity: Severity
    message: str
    line: int | None = None
    lines: tuple[int, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class RuleMatch:
    """The outcome of matching one path against a group's rules.

    ``deciding_rule`` is ``None`` when no rule matched, which per RFC 9309 means
    allowed. The rule is carried by identity, not by text, so two rules that
    normalise identically are still distinguishable — the legacy code looked the
    winner up by value and reported the wrong line (``docs/AUDIT.md`` R-06).
    """

    path: str
    normalized_path: str
    allowed: bool
    deciding_rule: RobotsRule | None
    profile: ParserProfile


@dataclass(frozen=True, slots=True)
class RuleAnalysis:
    """Everything worth saying about one rule.

    ``beaten_by`` is the rule that wins wherever both match, which is how
    shadowed, redundant and unreachable rules are reported.
    """

    rule: RobotsRule
    meaning: str
    matching: str
    applies_to: tuple[str, ...]
    beaten_by: RobotsRule | None = None
    shadowed: bool = False
    redundant: bool = False
    unreachable: bool = False
    conflicts_with: tuple[RobotsRule, ...] = field(default_factory=tuple)
    explanation: str = ""


@dataclass(frozen=True, slots=True)
class ParseResult:
    """The complete, lossless parse of one robots.txt document.

    Keyed in storage by ``(raw_document_sha256, parser_version)`` so a parser
    fix can be re-applied to historical documents without refetching anything.
    """

    parser_version: str
    encoding: EncodingReport
    directives: tuple[RobotsDirective, ...]
    groups: tuple[UserAgentGroup, ...]
    sitemaps: tuple[SitemapDeclaration, ...]
    content_signals: ContentSignals
    warnings: tuple[AnalysisWarning, ...]
    rules_outside_group: tuple[RobotsRule, ...] = field(default_factory=tuple)
    cloudflare_managed_lines: tuple[int, ...] = field(default_factory=tuple)
    """Lines belonging to a Cloudflare-managed prepended block, if one is present.

    The analysis is then split into a managed section and an origin-authored
    section. The legacy system had no such detection.
    """

    @property
    def line_count(self) -> int:
        return len(self.directives)

    @property
    def has_managed_section(self) -> bool:
        return bool(self.cloudflare_managed_lines)
