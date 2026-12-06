"""Tabular views of a stored origin, shared by the CSV and XLSX exports (Stage 9c).

One definition of every column, so a CSV and a workbook built from the same
run cannot disagree. Every value comes from the rebuilt analysis
(:class:`~robots_intel.application.use_cases.stored_results.StoredOrigin`);
a value that is not known is ``None`` (an empty cell), never a guess.

Two columns are worded so they cannot be over-read:

* ``provider_indicated`` / ``provider_confidence`` — a provider is at most
  *indicated*, never confirmed (``domain/diagnostics/providers.py``);
* ``bot_verified`` — whether the catalogue entry's operator details were
  checked. Every seeded entry is ``false`` today (open issue 31).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Final

from robots_intel.application.use_cases.stored_results import StoredOrigin

__all__ = ["TABLES", "Cell", "Row", "Table", "rows_for"]

Cell = str | int | float | bool | None
Row = tuple[Cell, ...]


@dataclass(frozen=True, slots=True)
class Table:
    name: str
    columns: tuple[str, ...]


ORIGINS: Final = Table(
    "origins",
    (
        "origin_id",
        "origin",
        "robots_url",
        "input_source",
        "input_row",
        "retrieval_status",
        "policy_status",
        "content_validity",
        "rules_were_read",
        "http_status",
        "final_url",
        "attempts",
        "last_adapter",
        "raw_sha256",
        "raw_truncated",
        "error_class",
        "groups",
        "rules",
        "sitemaps_declared_never_fetched",
        "warnings",
        "provider_indicated",
        "provider_confidence",
        "challenge_class",
        "root_cause",
        "root_cause_score",
        "discovery_status",
        "historical_status",
        "parser_version",
        "note",
    ),
)
RULES: Final = Table(
    "rules",
    (
        "origin",
        "group_index",
        "group_user_agents",
        "line",
        "directive",
        "pattern",
        "normalized_pattern",
        "specificity",
        "meaning",
        "applies_to",
        "beaten_by_line",
        "shadowed",
        "redundant",
        "unreachable",
        "conflicts_with_lines",
    ),
)
BOTS: Final = Table(
    "bot_policies",
    (
        "origin",
        "policy_status",
        "bot_token",
        "bot_name",
        "operator",
        "purpose",
        "bot_verified",
        "verdict",
        "named_in_file",
        "group_source",
        "group_lines",
        "allowed_probe_paths",
        "blocked_probe_paths",
        "effective_crawl_delay",
        "crawl_delay_honoured_by_bot",
        "profile_used",
        "profile_disagreements",
        "signal_search",
        "signal_ai_input",
        "signal_ai_train",
        "explanation",
    ),
)
WARNINGS: Final = Table("warnings", ("origin", "code", "severity", "line", "lines", "message"))
FINDINGS: Final = Table(
    "findings",
    ("origin", "module", "code", "severity", "confidence", "basis", "summary", "evidence", "remediation"),
)
DIRECTIVES: Final = Table(
    "directives",
    ("origin", "line", "key", "value", "comment", "classification", "standing", "suggested_key"),
)
HISTORY: Final = Table(
    "history",
    ("origin", "archive", "timestamp", "status", "raw_sha256", "truncated", "error", "archive_url"),
)

TABLES: Final = (ORIGINS, RULES, BOTS, WARNINGS, FINDINGS, DIRECTIVES, HISTORY)


def _join(values: Iterable[object]) -> str:
    return "; ".join(str(v) for v in values)


def _origin_row(stored: StoredOrigin) -> Row:
    analysis = stored.analysis
    execution = analysis.execution
    body = execution.body
    parse = analysis.parse
    diagnosis = analysis.diagnosis.diagnosis if analysis.diagnosis is not None else None
    root = diagnosis.root_cause if diagnosis is not None else None
    record = stored.record
    return (
        record.origin_id,
        record.origin.key,
        record.origin.robots_url,
        record.provenance.source,
        record.provenance.row,
        str(analysis.retrieval_status),
        str(analysis.policy_status),
        str(analysis.content_validity) if analysis.content_validity is not None else None,
        analysis.readable,
        execution.http_status,
        execution.final_url,
        len(stored.attempts),
        str(execution.adapter),
        body.sha256 if body is not None else None,
        body.truncated if body is not None else None,
        execution.error_class,
        len(parse.groups) if parse is not None else None,
        sum(len(g.rules) for g in parse.groups) if parse is not None else None,
        _join(s.url for s in parse.sitemaps) if parse is not None else None,
        len(analysis.warnings),
        str(diagnosis.provider.provider) if diagnosis is not None else None,
        str(diagnosis.provider.confidence) if diagnosis is not None else None,
        str(diagnosis.challenge.challenge_class) if diagnosis is not None else None,
        str(root.cause) if root is not None else None,
        root.score if root is not None else None,
        str(record.discovery_status),
        str(record.historical_status),
        parse.parser_version if parse is not None else None,
        stored.catalogue_note or None,
    )


def _rule_rows(stored: StoredOrigin) -> Iterator[Row]:
    parse = stored.analysis.parse
    if parse is None:
        return
    rules = stored.analysis.rules
    key = stored.record.origin.key
    for group in parse.groups:
        for rule in group.rules:
            analysed = rules.for_line(rule.line) if rules is not None else None
            yield (
                key,
                group.index,
                _join(group.tokens),
                rule.line,
                "allow" if rule.allow else "disallow",
                rule.pattern,
                rule.normalized_pattern,
                rule.specificity,
                analysed.meaning if analysed else None,
                _join(analysed.applies_to) if analysed else None,
                analysed.beaten_by.line if analysed and analysed.beaten_by else None,
                bool(analysed and analysed.shadowed),
                bool(analysed and analysed.redundant),
                bool(analysed and analysed.unreachable),
                _join(o.line for o in analysed.conflicts_with) if analysed else None,
            )


def _bot_rows(stored: StoredOrigin) -> Iterator[Row]:
    analysis = stored.analysis
    key = stored.record.origin.key
    for policy in analysis.bots:
        bot = policy.bot
        yield (
            key,
            str(analysis.policy_status),
            bot.token,
            bot.name,
            bot.operator,
            str(bot.purpose),
            bot.verified,
            str(policy.verdict),
            policy.named_in_file,
            policy.selection.source,
            _join(policy.selection.group_lines),
            _join(m.path for m in policy.probe_results if m.allowed),
            _join(m.path for m in policy.probe_results if not m.allowed),
            policy.effective_crawl_delay,
            policy.crawl_delay_honoured_by_bot,
            str(policy.profile_used),
            _join(policy.profile_disagreements),
            str(policy.content_signals.search),
            str(policy.content_signals.ai_input),
            str(policy.content_signals.ai_train),
            policy.selection.explanation,
        )


def _warning_rows(stored: StoredOrigin) -> Iterator[Row]:
    key = stored.record.origin.key
    for warning in stored.analysis.warnings:
        yield (
            key,
            str(warning.code),
            str(warning.severity),
            warning.line,
            _join(getattr(warning, "lines", ()) or ()),
            warning.message,
        )


def _finding_rows(stored: StoredOrigin) -> Iterator[Row]:
    diagnosis = stored.analysis.diagnosis
    if diagnosis is None:
        return
    key = stored.record.origin.key
    for finding in diagnosis.diagnosis.findings:
        yield (
            key,
            finding.module,
            finding.code,
            str(finding.severity),
            str(finding.confidence),
            str(finding.basis),
            finding.summary,
            finding.evidence,
            finding.remediation,
        )


def _directive_rows(stored: StoredOrigin) -> Iterator[Row]:
    parse = stored.analysis.parse
    if parse is None:
        return
    key = stored.record.origin.key
    for d in parse.directives:
        if d.key is None and not d.comment:
            continue  # a blank line carries nothing
        yield (
            key,
            d.line,
            d.key,
            d.value,
            d.comment,
            str(d.classification),
            str(d.standing),
            d.suggested_key,
        )


def _history_rows(stored: StoredOrigin) -> Iterator[Row]:
    key = stored.record.origin.key
    for snapshot in stored.snapshots:
        ref = snapshot.ref
        yield (
            key,
            ref.archive,
            ref.timestamp.isoformat(),
            ref.status,
            snapshot.raw_sha256,
            snapshot.truncated,
            snapshot.error,
            ref.archive_url,
        )


_ROWS: Final = {
    "origins": lambda s: iter((_origin_row(s),)),
    "rules": _rule_rows,
    "bot_policies": _bot_rows,
    "warnings": _warning_rows,
    "findings": _finding_rows,
    "directives": _directive_rows,
    "history": _history_rows,
}


def rows_for(table: Table, stored: StoredOrigin) -> Iterator[Row]:
    """The rows one origin contributes to ``table``."""
    rows: Iterator[Row] = _ROWS[table.name](stored)
    return rows
