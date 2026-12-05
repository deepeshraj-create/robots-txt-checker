"""The lossless robots.txt parser.

Every line of the input becomes a :class:`RobotsDirective` — blanks, comments,
unknown keys, misspellings and lines that are not ``name: value`` at all. The
legacy parser dropped a line without a colon, discarded comments and unknown
directives, and never recorded an empty ``Disallow:`` (``docs/AUDIT.md`` R-03),
which means it could not report on the parts of a file an operator most often
gets wrong. :func:`to_text` reconstructs the input exactly, and a property test
over arbitrary documents is what keeps that claim true rather than aspirational.

What this module deliberately does **not** do: decide whether a rule is
shadowed, redundant or unreachable, and detect a Cloudflare-managed prepended
block. Those are rule-interaction analysis and provider analysis, and they come
in Stage 8 and Stage 6. The parser's job is to say exactly what is in the file.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from robots_intel.domain.robots.decoding import decode_robots_bytes, detect_eol_style
from robots_intel.domain.robots.directives import (
    DIRECTIVES,
    canonical_key,
    classify_key,
    normalize_key,
    suggest_key,
)
from robots_intel.domain.robots.models import (
    MAX_ROBOTS_BYTES,
    AnalysisWarning,
    ContentSignals,
    EncodingReport,
    ParseResult,
    RobotsDirective,
    RobotsRule,
    SitemapDeclaration,
    UserAgentGroup,
)
from robots_intel.domain.status import (
    ContentSignalValue,
    DirectiveClass,
    DirectiveStanding,
    Severity,
    WarningCode,
)
from robots_intel.domain.urls.normalization import normalize_rule_pattern

__all__ = ["PARSER_VERSION", "parse_robots", "parse_robots_text", "split_lines", "to_text"]

PARSER_VERSION: Final = "1.1.0"
"""1.1.0 (Stage 8): literal ``*``/``$`` and query ``:``/``/`` encoded per RFC 9309 Figures 4 and 6."""
"""Bumped whenever the parse of the same bytes could differ.

Stored parse results are keyed by ``(raw_sha256, parser_version)``, so a bump
is what makes a parser fix re-appliable to history without refetching anything.
"""

_ZERO_WIDTH: Final = frozenset("\u200b\u200c\u200d\u2060\ufeff")
_FULL_WIDTH_COLON: Final = "\uff1a"
_TOKEN_CHARACTERS: Final = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
"""Accepted in a user-agent product token.

RFC 9309's ABNF allows only ``-``, ``_`` and letters, but real tokens contain
digits (``MJ12bot``) and dots, and flagging those would bury the warning that
matters — a token that is a sentence, a URL or a comma-separated list — under
noise about files that work everywhere.
"""

_COMMENT_RATIO_THRESHOLD: Final = 0.9
_COMMENT_COUNT_THRESHOLD: Final = 20


def parse_robots(
    raw: bytes,
    *,
    declared_charset: str | None = None,
    truncated: bool = False,
    origin_host: str | None = None,
    parse_limit: int = MAX_ROBOTS_BYTES,
) -> ParseResult:
    """Decode and parse raw response bytes.

    ``origin_host`` is the punycode host the document was retrieved from, used
    only to tell a same-host ``Sitemap`` declaration from a cross-host one. It
    is optional because a document can be reparsed from the evidence store with
    no origin in hand, and a missing host must not invent a warning.
    """
    decoded = decode_robots_bytes(
        raw,
        declared_charset=declared_charset,
        truncated=truncated,
        parse_limit=parse_limit,
    )
    return parse_robots_text(
        decoded.text,
        encoding=decoded.report,
        origin_host=origin_host,
        bytes_beyond_limit=max(0, len(raw) - parse_limit),
    )


def parse_robots_text(
    text: str,
    *,
    encoding: EncodingReport | None = None,
    origin_host: str | None = None,
    bytes_beyond_limit: int = 0,
) -> ParseResult:
    """Parse text that has already been decoded.

    Exists so the parser can be tested and fuzzed without a byte-encoding step
    in the way, and so a fixture can be written as a string.
    """
    report = encoding or _text_only_report(text)
    parser = _Parser(origin_host=origin_host)
    for number, (content, terminator) in enumerate(split_lines(text), start=1):
        parser.feed(number, content, terminator)
    return parser.finish(report, bytes_beyond_limit=bytes_beyond_limit)


def split_lines(text: str) -> list[tuple[str, str]]:
    r"""Split into ``(content, terminator)`` pairs, keeping the terminators.

    Hand-written rather than ``str.splitlines()``, which also breaks on the
    vertical tab, the form feed, the file/group/record separators, NEL, and the
    Unicode line and paragraph separators. No
    robots.txt parser in the wild does that, so a file containing a form feed
    would be parsed here differently from how every real crawler reads it — and
    the round trip would silently rewrite the file.
    """
    lines: list[tuple[str, str]] = []
    buffer: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "\r":
            terminator = "\r\n" if index + 1 < length and text[index + 1] == "\n" else "\r"
            lines.append(("".join(buffer), terminator))
            buffer.clear()
            index += len(terminator)
            continue
        if character == "\n":
            lines.append(("".join(buffer), "\n"))
            buffer.clear()
            index += 1
            continue
        buffer.append(character)
        index += 1
    if buffer:
        lines.append(("".join(buffer), ""))
    return lines


def to_text(result: ParseResult) -> str:
    """Reconstruct the document exactly as it was parsed.

    The losslessness claim, made executable. If this ever stops reproducing the
    input, the parser has thrown something away.
    """
    return "".join(f"{directive.raw}{directive.terminator}" for directive in result.directives)


# --------------------------------------------------------------------------- #


def _text_only_report(text: str) -> EncodingReport:
    """A report for text parsed without a byte stage, e.g. in a fixture."""
    return EncodingReport(
        encoding="utf-8",
        confidence=1.0,
        had_bom=False,
        declared_charset=None,
        lossy=False,
        eol_style=detect_eol_style(text),
        byte_length=len(text.encode("utf-8")),
        truncated=False,
    )


@dataclass(slots=True)
class _GroupBuilder:
    """A group under construction. Mutable here, frozen on the way out."""

    index: int
    start_line: int
    tokens: list[str] = field(default_factory=list)
    rules: list[RobotsRule] = field(default_factory=list)
    crawl_delays: list[tuple[int, str]] = field(default_factory=list)
    directives: list[RobotsDirective] = field(default_factory=list)

    def build(self, merged_from: tuple[int, ...]) -> UserAgentGroup:
        return UserAgentGroup(
            index=self.index,
            start_line=self.start_line,
            tokens=tuple(self.tokens),
            rules=tuple(self.rules),
            crawl_delays=tuple(self.crawl_delays),
            directives=tuple(self.directives),
            merged_from=merged_from,
        )


@dataclass(slots=True)
class _Parser:
    """The line-by-line state machine.

    One object per document, created and discarded by :func:`parse_robots_text`.
    No module-level state anywhere: the legacy parser's global pattern cache
    (``docs/AUDIT.md`` R-02) is why that is written down as a rule.
    """

    origin_host: str | None = None
    directives: list[RobotsDirective] = field(default_factory=list)
    groups: list[_GroupBuilder] = field(default_factory=list)
    sitemaps: list[SitemapDeclaration] = field(default_factory=list)
    warnings: list[AnalysisWarning] = field(default_factory=list)
    rules_outside_group: list[RobotsRule] = field(default_factory=list)
    current: _GroupBuilder | None = None
    reading_agents: bool = False
    host_lines: list[int] = field(default_factory=list)
    signal_values: list[str] = field(default_factory=list)
    comment_lines: int = 0
    content_lines: int = 0

    # -- the line loop ----------------------------------------------------- #

    def feed(self, number: int, raw: str, terminator: str) -> None:
        content, comment = _split_comment(raw)
        if not content.strip():
            self._add_blank_or_comment(number, raw, terminator, comment)
            return

        self.content_lines += 1
        self._warn_on_odd_characters(number, content)

        key_text, separator, value_text = content.partition(":")
        if not separator:
            self._add_invalid(number, raw, terminator, comment, content)
            return

        key = canonical_key(normalize_key(key_text))
        classification, standing, _spec = classify_key(key)
        directive = RobotsDirective(
            line=number,
            raw=raw,
            key=key,
            value=value_text.strip(),
            comment=comment,
            classification=classification,
            standing=standing,
            suggested_key=suggest_key(key) if standing is DirectiveStanding.MISSPELLING else None,
            terminator=terminator,
        )
        self.directives.append(directive)
        self._dispatch(directive)

    def _dispatch(self, directive: RobotsDirective) -> None:
        key = directive.key or ""
        if key == "user-agent":
            self._on_user_agent(directive)
            return

        # Every directive other than User-agent closes the agent list, so a
        # later User-agent starts a new group. Comments and blank lines do not,
        # which is why they never reach here.
        self.reading_agents = False
        if self.current is not None and key in _GROUP_SCOPED:
            self.current.directives.append(directive)
        handler = _HANDLERS.get(key, _Parser._on_unknown)
        handler(self, directive)

    # -- per-directive handlers -------------------------------------------- #

    def _on_user_agent(self, directive: RobotsDirective) -> None:
        if not self.reading_agents or self.current is None:
            self.current = _GroupBuilder(index=len(self.groups), start_line=directive.line)
            self.groups.append(self.current)
            self.reading_agents = True
        self.current.directives.append(directive)

        token = directive.value.split("/", 1)[0].strip().lower()
        if not token:
            self._warn(
                WarningCode.USER_AGENT_EMPTY,
                Severity.ERROR,
                "User-agent has no value, so this group names no crawler and nothing applies it.",
                directive.line,
            )
            return
        if not _user_agent_is_well_formed(directive.value):
            self._warn(
                WarningCode.USER_AGENT_NOT_A_TOKEN,
                Severity.WARNING,
                f"{directive.value!r} is not a crawler product token. A crawler compares this "
                "value exactly, so a sentence, URL or comma-separated list matches nothing.",
                directive.line,
            )
        self.current.tokens.append(token)

    def _on_rule(self, directive: RobotsDirective) -> None:
        rule = self._build_rule(directive)
        if self.current is None:
            self.rules_outside_group.append(rule)
            self._warn(
                WarningCode.RULE_BEFORE_ANY_USER_AGENT,
                Severity.ERROR,
                f"{directive.key} appears before any User-agent line, so it belongs to no group "
                "and no crawler applies it.",
                directive.line,
            )
            return
        self._warn_on_conflict(self.current, rule)
        self.current.rules.append(rule)

    def _build_rule(self, directive: RobotsDirective) -> RobotsRule:
        value = directive.value
        empty = not value
        pattern = self._rule_pattern(directive, value)
        if any(not character.isascii() for character in pattern):
            self._warn(
                WarningCode.NON_ASCII_UNENCODED_PATH,
                Severity.INFO,
                f"{value!r} contains characters outside ASCII. It is compared percent-encoded as "
                "UTF-8, per RFC 9309 section 2.2.2.",
                directive.line,
            )
        if empty and directive.key == "disallow":
            self._warn(
                WarningCode.EMPTY_DISALLOW,
                Severity.INFO,
                "An empty Disallow: allows everything for this group. It is a real directive and is kept.",
                directive.line,
            )
        normalized = normalize_rule_pattern(pattern)
        return RobotsRule(
            line=directive.line,
            allow=directive.key == "allow",
            pattern=value,
            normalized_pattern=normalized,
            has_wildcard="*" in normalized,
            is_anchored=normalized.endswith("$"),
            specificity=len(normalized),
            empty_value=empty,
        )

    def _rule_pattern(self, directive: RobotsDirective, value: str) -> str:
        """The pattern text, with a missing leading slash supplied and reported.

        A value that is only the ``$`` anchor is left exactly as written. It
        matches nothing — every path starts with ``/``, and an anchored empty
        pattern can only equal an empty path — and prepending a slash would
        silently turn "matches nothing" into "matches the root and only the
        root", which is a different rule from the one in the file.
        """
        if not value or value.startswith(("/", "*")) or value == "$":
            return value
        if value.lower().startswith(("http://", "https://")):
            self._warn(
                WarningCode.FULL_URL_IN_PATH_FIELD,
                Severity.ERROR,
                f"{directive.key} takes a path, not a URL. {value!r} is compared as a path, so it "
                "matches nothing.",
                directive.line,
            )
        else:
            self._warn(
                WarningCode.PATH_MISSING_LEADING_SLASH,
                Severity.WARNING,
                f"{value!r} does not start with / or *. It is read as /{value}.",
                directive.line,
            )
        return f"/{value}"

    def _on_crawl_delay(self, directive: RobotsDirective) -> None:
        if self.current is None:
            self._warn(
                WarningCode.CRAWL_DELAY_OUTSIDE_GROUP,
                Severity.WARNING,
                "Crawl-delay appears before any User-agent line, so it belongs to no group.",
                directive.line,
            )
            return
        if self.current.crawl_delays:
            first = self.current.crawl_delays[0][0]
            self._warn(
                WarningCode.CRAWL_DELAY_DUPLICATE,
                Severity.WARNING,
                f"This group already set Crawl-delay on line {first}. Crawlers that honour it take "
                "one value; which one is specified nowhere.",
                directive.line,
                lines=(first, directive.line),
            )
        if not _is_non_negative_number(directive.value):
            self._warn(
                WarningCode.CRAWL_DELAY_NOT_NUMERIC,
                Severity.WARNING,
                f"Crawl-delay {directive.value!r} is not a non-negative number, so it is ignored.",
                directive.line,
            )
        self.current.crawl_delays.append((directive.line, directive.value))

    def _on_sitemap(self, directive: RobotsDirective) -> None:
        value = directive.value
        absolute = value.lower().startswith(("http://", "https://"))
        host = _host_of(value) if absolute else None
        if not absolute:
            self._warn(
                WarningCode.SITEMAP_NOT_ABSOLUTE_URL,
                Severity.WARNING,
                f"Sitemap must be an absolute http(s) URL; {value!r} is not, so crawlers ignore it.",
                directive.line,
            )
        cross_host = bool(host and self.origin_host and host != self.origin_host)
        if cross_host:
            self._warn(
                WarningCode.SITEMAP_CROSS_HOST,
                Severity.INFO,
                f"The sitemap is on {host}, not {self.origin_host}. That is allowed, and it means "
                "the other host must authorise the URLs it lists.",
                directive.line,
            )
        self.sitemaps.append(
            SitemapDeclaration(
                line=directive.line,
                url=value,
                is_absolute=absolute,
                cross_host=cross_host,
                host=host,
            )
        )

    def _on_host(self, directive: RobotsDirective) -> None:
        if self.host_lines:
            self._warn(
                WarningCode.DUPLICATE_HOST_DIRECTIVE,
                Severity.WARNING,
                f"Host is already set on line {self.host_lines[0]}. Yandex, the only crawler that "
                "reads it, takes one value.",
                directive.line,
                lines=(*self.host_lines, directive.line),
            )
        self.host_lines.append(directive.line)

    def _on_content_signal(self, directive: RobotsDirective) -> None:
        self.signal_values.append(directive.value)

    def _on_extension(self, directive: RobotsDirective) -> None:
        if directive.standing is DirectiveStanding.UNSUPPORTED:
            spec = DIRECTIVES[directive.key or ""]
            self._warn(
                WarningCode.UNSUPPORTED_DIRECTIVE,
                Severity.WARNING,
                f"{directive.key} is not honoured by any current major crawler. {spec.note}",
                directive.line,
            )

    def _on_unknown(self, directive: RobotsDirective) -> None:
        if directive.standing is DirectiveStanding.MISSPELLING:
            self._warn(
                WarningCode.MISSPELLED_DIRECTIVE,
                Severity.ERROR,
                f"{directive.key!r} looks like {directive.suggested_key!r}. It is reported, not "
                "corrected: a crawler reads this line as an unknown directive and ignores it, so "
                "the rule it was meant to express is not in force.",
                directive.line,
            )
            return
        self._warn(
            WarningCode.UNKNOWN_DIRECTIVE,
            Severity.INFO,
            f"{directive.key!r} is not a directive this system or any documented crawler knows.",
            directive.line,
        )

    # -- line kinds that are not directives -------------------------------- #

    def _add_blank_or_comment(self, number: int, raw: str, terminator: str, comment: str | None) -> None:
        is_comment = comment is not None
        if is_comment:
            self.comment_lines += 1
        self.directives.append(
            RobotsDirective(
                line=number,
                raw=raw,
                key=None,
                value="",
                comment=comment,
                classification=DirectiveClass.COMMENT if is_comment else DirectiveClass.BLANK,
                standing=DirectiveStanding.RECORD,
                terminator=terminator,
            )
        )

    def _add_invalid(self, number: int, raw: str, terminator: str, comment: str | None, content: str) -> None:
        self.directives.append(
            RobotsDirective(
                line=number,
                raw=raw,
                key=None,
                value=content.strip(),
                comment=comment,
                classification=DirectiveClass.INVALID,
                standing=DirectiveStanding.UNKNOWN,
                terminator=terminator,
            )
        )
        full_width = _FULL_WIDTH_COLON in content
        self._warn(
            WarningCode.FULL_WIDTH_COLON if full_width else WarningCode.NOT_A_NAME_VALUE_LINE,
            Severity.ERROR,
            (
                "The separator is a full-width colon (U+FF1A), not ':'. Crawlers see no colon and "
                "ignore the line."
                if full_width
                else "A robots.txt line must be 'name: value'. This line has no colon and is ignored."
            ),
            number,
        )

    def _warn_on_odd_characters(self, number: int, content: str) -> None:
        if any(character in _ZERO_WIDTH for character in content):
            self._warn(
                WarningCode.ZERO_WIDTH_CHARACTER,
                Severity.ERROR,
                "The line contains a zero-width or invisible character. It is invisible in an "
                "editor and makes the key or path compare as different text.",
                number,
            )

    def _warn_on_conflict(self, group: _GroupBuilder, rule: RobotsRule) -> None:
        for existing in group.rules:
            if existing.normalized_pattern == rule.normalized_pattern and existing.allow != rule.allow:
                self._warn(
                    WarningCode.CONFLICTING_ALLOW_DISALLOW,
                    Severity.WARNING,
                    f"{rule.pattern!r} is both allowed and disallowed in this group (lines "
                    f"{existing.line} and {rule.line}). On an equal-length match Allow wins, so "
                    "the path is allowed.",
                    rule.line,
                    lines=(existing.line, rule.line),
                )
                return

    # -- finishing --------------------------------------------------------- #

    def finish(self, report: EncodingReport, *, bytes_beyond_limit: int = 0) -> ParseResult:
        groups = self._build_groups()
        self._warn_on_encoding(report)
        self._warn_on_size(report, bytes_beyond_limit)
        self._warn_on_comment_ratio()
        self._warn_on_blanket_disallow(groups)
        return ParseResult(
            parser_version=PARSER_VERSION,
            encoding=report,
            directives=tuple(self.directives),
            groups=groups,
            sitemaps=tuple(self.sitemaps),
            content_signals=_parse_content_signals(self.signal_values),
            warnings=tuple(self.warnings),
            rules_outside_group=tuple(self.rules_outside_group),
        )

    def _build_groups(self) -> tuple[UserAgentGroup, ...]:
        """Freeze the groups, recording which others share a token with each.

        The groups are **not** merged here. Merging would throw away where each
        rule was written, and RFC 9309 section 2.2.1 does not merge groups
        anyway — it says a crawler applies the union of every group naming its
        own token, which is a question about one crawler and so belongs to group
        selection in the matcher. ``merged_from`` records the other groups
        selection will union with this one, and the warning tells the operator
        that it will happen.
        """
        sharing: list[tuple[int, ...]] = []
        for group in self.groups:
            tokens = set(group.tokens)
            others = tuple(
                other.index
                for other in self.groups
                if other.index != group.index and tokens & set(other.tokens)
            )
            sharing.append(others)
            if others:
                lines = sorted({group.start_line, *(self.groups[index].start_line for index in others)})
                self._warn(
                    WarningCode.DUPLICATE_GROUP_MERGED,
                    Severity.INFO,
                    f"The group starting on line {group.start_line} names a crawler that another "
                    f"group also names (lines {', '.join(str(line) for line in lines)}). A crawler "
                    "applies the union of all of them.",
                    group.start_line,
                    lines=tuple(lines),
                )
        return tuple(group.build(others) for group, others in zip(self.groups, sharing, strict=True))

    def _warn_on_encoding(self, report: EncodingReport) -> None:
        if report.lossy:
            self._warn(
                WarningCode.ENCODING_LOSSY,
                Severity.ERROR,
                f"The bytes could not be decoded cleanly as {report.encoding}; characters were "
                "replaced. Any rule containing one of them will not match what the server serves.",
                None,
            )
        if report.encoding == "latin-1" and report.confidence == 0.0:
            self._warn(
                WarningCode.INVALID_UTF8,
                Severity.ERROR,
                "The file is not valid UTF-8 and no encoding could be detected. It was read as "
                "latin-1 so that no byte is lost, but the text may be wrong.",
                None,
            )
        if report.mismatched_declaration:
            self._warn(
                WarningCode.ENCODING_MISMATCH,
                Severity.WARNING,
                f"The server declared charset {report.declared_charset!r} but the bytes are "
                f"{report.encoding}.",
                None,
            )

    def _warn_on_size(self, report: EncodingReport, bytes_beyond_limit: int) -> None:
        if report.truncated:
            self._warn(
                WarningCode.OVERSIZE_TRUNCATED,
                Severity.WARNING,
                f"The response was longer than the retrieval cap; {report.byte_length} bytes were "
                "kept. The rest was never received and is not analysed.",
                None,
            )
        if bytes_beyond_limit:
            self._warn(
                WarningCode.CONTENT_AFTER_LIMIT,
                Severity.WARNING,
                f"{bytes_beyond_limit} bytes follow the {MAX_ROBOTS_BYTES}-byte parse limit of RFC "
                "9309 section 2.5. A compliant crawler is not required to read them, so nothing "
                "after the limit can be relied on.",
                None,
            )

    def _warn_on_comment_ratio(self) -> None:
        total = self.comment_lines + self.content_lines
        if (
            self.comment_lines >= _COMMENT_COUNT_THRESHOLD
            and total
            and self.comment_lines / total >= _COMMENT_RATIO_THRESHOLD
        ):
            self._warn(
                WarningCode.EXCESSIVE_COMMENTS,
                Severity.INFO,
                f"{self.comment_lines} of {total} non-blank lines are comments. The file is mostly "
                "prose, which often means the rules were commented out.",
                None,
            )

    def _warn_on_blanket_disallow(self, groups: tuple[UserAgentGroup, ...]) -> None:
        if not self.sitemaps:
            return
        for group in groups:
            if not group.is_wildcard:
                continue
            blanket = [rule for rule in group.rules if not rule.allow and rule.normalized_pattern == "/"]
            if blanket and not any(rule.allow for rule in group.rules):
                self._warn(
                    WarningCode.BLANKET_DISALLOW_WITH_SITEMAPS,
                    Severity.WARNING,
                    "The file disallows everything for all crawlers and still declares a sitemap. "
                    "The two contradict each other: nothing the sitemap lists may be fetched.",
                    blanket[0].line,
                    lines=tuple(sitemap.line for sitemap in self.sitemaps),
                )
                return

    def _warn(
        self,
        code: WarningCode,
        severity: Severity,
        message: str,
        line: int | None,
        *,
        lines: tuple[int, ...] = (),
    ) -> None:
        self.warnings.append(
            AnalysisWarning(code=code, severity=severity, message=message, line=line, lines=lines)
        )


type _Handler = Callable[[_Parser, RobotsDirective], None]

_HANDLERS: Final[dict[str, _Handler]] = {
    "allow": _Parser._on_rule,
    "disallow": _Parser._on_rule,
    "crawl-delay": _Parser._on_crawl_delay,
    "sitemap": _Parser._on_sitemap,
    "host": _Parser._on_host,
    "content-signal": _Parser._on_content_signal,
    **{
        key: _Parser._on_extension
        for key in DIRECTIVES
        if key not in {"user-agent", "allow", "disallow", "crawl-delay", "sitemap", "host", "content-signal"}
    },
}
"""Key to handler. A table rather than a chain of ``if`` inside ``_dispatch``,
which is the shape that grows a branch per directive and eventually hides one."""

_GROUP_SCOPED: Final = frozenset(key for key, spec in DIRECTIVES.items() if spec.group_scoped)


def _split_comment(raw: str) -> tuple[str, str | None]:
    """Split a line into its content and its inline comment.

    The comment is returned without the ``#`` and is never trimmed, so
    :func:`to_text` can rebuild the line and so a comment that encodes
    structure — a Cloudflare-managed block marker, for instance — survives for
    a later stage to read.
    """
    index = raw.find("#")
    if index < 0:
        return raw, None
    return raw[:index], raw[index + 1 :]


def _is_product_token(value: str) -> bool:
    if value == "*":
        return True
    return bool(value) and all(character in _TOKEN_CHARACTERS for character in value)


def _user_agent_is_well_formed(value: str) -> bool:
    """Is this value a product token, optionally with a version after a slash?

    The slash split exists so ``Googlebot/2.1`` names the token ``googlebot``.
    Checking only the part before the slash let a pasted browser User-Agent
    (``Mozilla/5.0 (Windows NT 10.0; Win64; x64)``) through as the perfectly
    well-formed token ``mozilla``, which is the most common way this field is
    filled in wrongly. So the part after the slash has to look like a version
    too: no spaces, no parentheses, no semicolons.
    """
    head, separator, tail = value.partition("/")
    if not _is_product_token(head.strip().lower()):
        return False
    if not separator:
        return True
    rest = tail.strip()
    return bool(rest) and all(character in _TOKEN_CHARACTERS for character in rest)


def _is_non_negative_number(value: str) -> bool:
    try:
        return float(value) >= 0
    except ValueError:
        return False


def _host_of(url: str) -> str | None:
    """The host of an absolute URL, lower-cased, or ``None``.

    Deliberately minimal: this is for a same-host comparison in a warning, not
    for anything that will be requested. A ``Sitemap`` URL is never fetched.
    """
    rest = url.split("://", 1)[1] if "://" in url else url
    authority = rest.split("/", 1)[0].split("?", 1)[0].rpartition("@")[2]
    if authority.startswith("["):
        closing = authority.find("]")
        return authority[: closing + 1].lower() if closing > 0 else None
    host = authority.split(":", 1)[0].strip().rstrip(".").lower()
    return host or None


def _parse_content_signals(values: list[str]) -> ContentSignals:
    """Parse ``Content-Signal: search=yes, ai-train=no`` lines.

    The last statement of a preference wins, matching how the directive is
    described. An unlisted preference stays ``UNSET``, which is **not** ``NO``:
    reporting absence as refusal would invent a restriction the operator never
    expressed.
    """
    fields: dict[str, ContentSignalValue] = {}
    for value in values:
        for part in value.split(","):
            name, separator, setting = part.partition("=")
            if not separator:
                continue
            text = setting.strip().lower()
            if text in ("yes", "no"):
                fields[name.strip().lower().replace("_", "-")] = ContentSignalValue(text)
    return ContentSignals(
        search=fields.get("search", ContentSignalValue.UNSET),
        ai_input=fields.get("ai-input", ContentSignalValue.UNSET),
        ai_train=fields.get("ai-train", ContentSignalValue.UNSET),
        raw_values=tuple(values),
    )
