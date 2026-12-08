"""The JSON report.

Plain JSON-serialisable mappings rather than pydantic models, because this
module sits in ``infrastructure`` and the API's models sit in ``interfaces``,
which it may not import. The field **names** are deliberately the same as
``interfaces.api.schemas``, so the file a CLI writes and the document the API
returns describe an origin identically — and
``tests/unit/test_json_report.py`` asserts that agreement rather than leaving
it to care, because two shapes that drift apart is the normal outcome
otherwise.

Two rules the shape obeys:

* **Every status axis stays separate.** ``retrieval.status``,
  ``policy_status``, ``content_validity`` and each bot's ``verdict`` are four
  different facts and the report never folds them into one.
* **A verdict never travels without its policy status.** ``ALLOWED`` under
  ``full_allow`` (the origin answered 404) means something very different from
  ``ALLOWED`` under ``rules_apply`` (a file was read and it permits this
  crawler), so every bot entry carries both.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Final, Self

from robots_intel.application.ports.retrieval import AdapterExecution
from robots_intel.application.use_cases.analyse_origin import AgentAssessment, OriginAnalysis
from robots_intel.application.use_cases.analyse_run import RunResult
from robots_intel.application.use_cases.collect_history import HistoryOutcome
from robots_intel.application.use_cases.discover_hosts import DiscoveryOutcome
from robots_intel.application.use_cases.history_changes import HistoryChanges
from robots_intel.domain.bots.models import BotCatalogue, BotPolicy
from robots_intel.domain.origins.models import DiscoveredHost
from robots_intel.domain.robots.extensions import ExtensionReport
from robots_intel.domain.robots.models import EncodingReport, ParseResult, RobotsRule
from robots_intel.domain.robots.rules import RulesReport
from robots_intel.infrastructure.reporting.diagnosis_report import diagnosis_document

__all__ = [
    "LIMITS_NOTE",
    "REPORT_VERSION",
    "SCHEMA_VERSION",
    "ReportStream",
    "build_report",
    "catalogue_document",
    "origin_document",
    "render_json",
]

REPORT_VERSION: Final = "1.1.0"
"""1.1.0 (Stage 8): per-rule analysis on each rule, ``catalogue_bots``, ``bot_catalogue``."""
SCHEMA_VERSION: Final = "1.0.0"
"""Kept equal to ``interfaces.api.schemas.SCHEMA_VERSION`` by a test.

Duplicated rather than imported because of the layering rule above. A test
compares the two constants, so they cannot silently diverge.
"""

LIMITS_NOTE: Final = (
    "robots.txt is the site owner's published crawling policy. It does not reveal any "
    "bot-protection service's own bot-detection decisions."
)
"""Printed on every origin.

Not boilerplate: the single most common misreading of a report like this is
that a permissive robots.txt means a crawler will be let through, and that a
restrictive one is what blocked it. Neither follows, and saying so once per
origin is cheaper than correcting it later.
"""


def render_json(result: RunResult, *, generated_at: str, indent: int | None = 2) -> bytes:
    """The whole run as UTF-8 JSON bytes.

    ``ensure_ascii=False`` with an explicit UTF-8 encode, so a Cyrillic or CJK
    path in a rule appears as itself in the file rather than as a wall of
    ``\\uXXXX``. Written as bytes rather than a string because that is what a
    caller writes to a file or a response.
    """
    document = build_report(result, generated_at=generated_at)
    return json.dumps(document, indent=indent, ensure_ascii=False, sort_keys=False).encode("utf-8")


def build_report(result: RunResult, *, generated_at: str) -> dict[str, Any]:
    """Build the report document for a finished run whose analyses were kept."""
    return {
        **_head(result, generated_at=generated_at),
        "origins": [
            _origin(
                analysis,
                result.origin_ids.get(analysis.resource.origin.key, ""),
                result.discovery.get(analysis.resource.origin.key),
                result.history.get(analysis.resource.origin.key),
                result.history_changes.get(analysis.resource.origin.key),
            )
            for analysis in result.analyses
        ],
    }


def _head(result: RunResult, *, generated_at: str) -> dict[str, Any]:
    """Everything before ``origins``, which is the last key of the document."""
    return {
        "schema_version": SCHEMA_VERSION,
        "report_version": REPORT_VERSION,
        "generated_at": generated_at,
        "run": {
            "run_id": result.run_id,
            "state": str(result.state),
            "origin_count": result.plan.origin_count,
            "completed_count": result.completed,
            "failed_count": result.failed,
            "readable_count": result.readable,
        },
        "inputs": {
            "rejected": [
                {
                    "source": rejected.provenance.source,
                    "row": rejected.provenance.row,
                    "original": rejected.provenance.original,
                    "code": rejected.code,
                    "reason": rejected.reason,
                }
                for rejected in result.plan.rejected
            ],
            "duplicates": [
                {
                    "source": provenance.source,
                    "row": provenance.row,
                    "original": provenance.original,
                    "collapsed_into": origin.key,
                }
                for provenance, origin in result.plan.duplicates
            ],
        },
        "bot_catalogue": _catalogue(result.catalogue),
    }


class ReportStream:
    """The same report as :func:`render_json`, built one origin at a time (Stage 10 T2).

    A run hands each origin over as it is stored (``AnalyseRun``'s consumer);
    its block is serialised at once into a temporary spool file and the
    analysis is let go. :meth:`write` then writes the head, whose ``run``
    counts are known only at the end, and copies the spool after it. The
    result is byte-for-byte what ``render_json`` gives for the same run, with
    or without ``indent``: each block is serialised by the same ``_origin`` and
    indented to the depth ``json.dumps`` would give it inside the list. No more
    than one origin's document is ever in memory.

    The spool is an anonymous temporary file, removed when it is closed, and
    :meth:`write_file` replaces its target only once the whole report is
    written, so a failure leaves neither a spool nor a half-written report.
    """

    def __init__(self, *, indent: int | None = 2) -> None:
        self._indent = indent
        self._spool: IO[bytes] = tempfile.TemporaryFile()  # noqa: SIM115 - closed by close()
        self._count = 0

    def add(
        self,
        analysis: OriginAnalysis,
        origin_id: str,
        discovery: DiscoveryOutcome | None,
        history: HistoryOutcome | None = None,
        changes: HistoryChanges | None = None,
    ) -> None:
        document = _origin(analysis, origin_id, discovery, history, changes)
        if self._indent is None:
            text = json.dumps(document, ensure_ascii=False)
            separator = ", "
        else:
            pad = "\n" + " " * (2 * self._indent)
            text = pad[1:] + json.dumps(document, indent=self._indent, ensure_ascii=False).replace("\n", pad)
            separator = ",\n"
        self._spool.write(((separator if self._count else "") + text).encode("utf-8"))
        self._count += 1

    def write(self, result: RunResult, out: IO[bytes], *, generated_at: str) -> None:
        """The whole report to ``out``: the head, then the spooled origins."""
        head = _head(result, generated_at=generated_at)
        self._spool.flush()
        self._spool.seek(0)
        if self._indent is None:
            out.write((json.dumps(head, ensure_ascii=False)[:-1] + ', "origins": [').encode("utf-8"))
            shutil.copyfileobj(self._spool, out)
            out.write(b"]}")
            return
        level = " " * self._indent
        # ``json.dumps`` of a non-empty dict with an indent ends with "\n}".
        out.write((json.dumps(head, indent=self._indent, ensure_ascii=False)[:-2]).encode("utf-8"))
        if not self._count:
            out.write(f',\n{level}"origins": []\n}}'.encode())
            return
        out.write(f',\n{level}"origins": [\n'.encode())
        shutil.copyfileobj(self._spool, out)
        out.write(f"\n{level}]\n}}".encode())

    def write_file(self, result: RunResult, target: Path, *, generated_at: str) -> None:
        """Write the report beside ``target`` and rename it into place on success."""
        with _atomic(target) as handle:
            self.write(result, handle, generated_at=generated_at)

    def close(self) -> None:
        self._spool.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


@contextlib.contextmanager
def _atomic(target: Path) -> Iterator[IO[bytes]]:
    """As the exports write (``exports._atomic``): a temporary file beside ``target``, renamed on success."""
    handle = tempfile.NamedTemporaryFile(  # noqa: SIM115 - closed below in every path
        "wb", dir=target.parent, prefix=".partial-", delete=False
    )
    try:
        yield handle
        handle.close()
        Path(handle.name).replace(target)
    except BaseException:
        handle.close()
        Path(handle.name).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- #


def _origin(
    analysis: OriginAnalysis,
    origin_id: str,
    discovery: DiscoveryOutcome | None,
    history: HistoryOutcome | None = None,
    changes: HistoryChanges | None = None,
) -> dict[str, Any]:
    return {
        "origin_id": origin_id,
        "origin": analysis.resource.origin.key,
        "robots_url": analysis.resource.url,
        "resource_kind": str(analysis.resource.kind),
        "correlation_id": analysis.correlation_id,
        "retrieval_status": str(analysis.retrieval_status),
        "policy_status": str(analysis.policy_status),
        "content_validity": (
            str(analysis.content_validity) if analysis.content_validity is not None else None
        ),
        "rules_were_read": analysis.readable,
        "retrieval": _retrieval(analysis.execution),
        "ladder": _ladder(analysis),
        "analysis": _analysis(analysis.parse, analysis),
        "bots": [_bot(agent, analysis) for agent in analysis.agents],
        "catalogue_bots": [_catalogue_bot(policy, analysis) for policy in analysis.bots],
        "notes": list(analysis.notes),
        "diagnosis": diagnosis_document(analysis.diagnosis) if analysis.diagnosis is not None else None,
        "discovered_from": _discovered_host(analysis.resource.discovered_from)
        if analysis.resource.discovered_from is not None
        else None,
        "discovery": _discovery(discovery) if discovery is not None else None,
        "history": _history(history, changes) if history is not None else None,
        "limits_note": LIMITS_NOTE,
    }


def _discovered_host(host: DiscoveredHost) -> dict[str, Any]:
    return {
        "host": host.host,
        "source": str(host.source),
        "evidence": host.evidence,
        "confidence": host.confidence,
        "discovered_at": host.discovered_at.isoformat(),
    }


def _discovery(outcome: DiscoveryOutcome) -> dict[str, Any]:
    """What discovery found for one origin (Stage 7a).

    ``hosts`` is everything evidence named; ``analysed`` and ``not_analysed``
    say what became of each. ``candidates`` are robots.txt URLs below the root
    that evidence mentioned: recorded, never fetched.
    """
    return {
        "status": str(outcome.status),
        "note": outcome.note,
        "hosts": [_discovered_host(host) for host in outcome.hosts],
        "variants": [
            {"origin": variant.origin.key, "reason": variant.reason} for variant in outcome.variants
        ],
        "analysed": [
            {"origin": planned.resource.origin.key, "reason": planned.reason}
            for planned in outcome.plan.planned
        ],
        "not_analysed": [{"origin": key, "reason": reason} for key, reason in outcome.plan.not_analysed],
        "candidates": [
            {"url": candidate.url, "kind": str(candidate.kind), "notes": list(candidate.notes)}
            for candidate in outcome.candidates
        ],
        "sources": [
            {
                "source": str(report.source),
                "hosts": report.hosts,
                "truncated": report.truncated,
                "unavailable_reason": report.unavailable_reason,
                "rate_limited": report.rate_limited,
            }
            for report in outcome.sources
        ],
    }


def _history(outcome: HistoryOutcome, changes: HistoryChanges | None) -> dict[str, Any]:
    """Archived copies of the robots.txt and what they show (Stage 7e, ADR 0019).

    Dated evidence beside the live result, never in place of it. A period's
    start is a window between two snapshots, not a date; ``unreadable`` counts
    versions that were not a robots.txt or could not be fetched.
    """
    return {
        "status": str(outcome.status),
        "note": HISTORY_NOTE,
        "archives": [
            {
                "archive": report.archive,
                "kept": report.kept,
                "captures_seen": report.captures_seen,
                "unavailable_reason": report.unavailable_reason,
                "rate_limited": report.rate_limited,
                "fetch_errors": report.fetch_errors,
            }
            for report in outcome.archives
        ],
        "snapshots": [
            {
                "archive": snapshot.ref.archive,
                "timestamp": snapshot.ref.timestamp.isoformat(),
                "original_url": snapshot.ref.original_url,
                "archive_url": snapshot.ref.archive_url,
                "digest": snapshot.ref.digest,
                "raw_sha256": snapshot.raw_sha256,
                "truncated": snapshot.truncated,
                "error": snapshot.error,
            }
            for snapshot in outcome.snapshots
        ],
        "unreadable": changes.unreadable if changes is not None else None,
        "diffs": [
            {
                "from": diff.from_time.isoformat(),
                "to": diff.to_time.isoformat(),
                "added_rules": [rule.describe() for rule in diff.added_rules],
                "removed_rules": [rule.describe() for rule in diff.removed_rules],
                "bots": [change.describe() for change in diff.bots],
            }
            for diff in (changes.diffs if changes is not None else ())
        ],
        "timeline": {
            token: [
                {
                    "verdict": str(period.verdict),
                    "first_seen": period.first_seen.isoformat(),
                    "last_seen": period.last_seen.isoformat(),
                    "changed_after": period.changed_after.isoformat() if period.changed_after else None,
                    "snapshots": period.snapshots,
                    "summary": period.describe(),
                }
                for period in periods
            ]
            for token, periods in (changes.timelines.items() if changes is not None else ())
        },
    }


HISTORY_NOTE = (
    "Archived copies are a sample and never alter the live result. A change between two kept "
    "snapshots that was reversed before the next is invisible; a period's start is the window "
    "between the last snapshot showing the old verdict and the first showing the new one."
)


def _ladder(analysis: OriginAnalysis) -> dict[str, Any]:
    """How the retrieval was reached, and what was not tried.

    Four fields rather than one, because each answers a question a reader of a
    report actually asks. ``escalated`` says whether a cheaper client failed
    first; ``attempts`` names each one with its status, so the cost is
    explained; ``stop_reason`` says why the walk ended, which is how a reader
    tells "the origin refused" from "we ran out of adapters"; and ``skipped``
    distinguishes an adapter that was never tried from one that was tried and
    failed.
    """
    return {
        "escalated": analysis.escalated,
        "stop_reason": analysis.stop_reason,
        "attempts": [
            {
                "sequence": sequence,
                "adapter": str(attempt.adapter),
                "profile": attempt.profile,
                "status": str(attempt.status),
                "http_status": attempt.http_status,
                "total_ms": round(attempt.timing.total_ms, 3),
                "aborted_requests": list(attempt.aborted_requests),
            }
            for sequence, attempt in enumerate(analysis.attempts or (analysis.execution,), start=1)
        ],
        "skipped": [
            {
                "adapter": str(skipped.adapter),
                "reason": skipped.reason,
                "install_hint": skipped.install_hint,
            }
            for skipped in analysis.skipped_adapters
        ],
    }


def _retrieval(execution: AdapterExecution) -> dict[str, Any]:
    """The attempt, as evidence.

    ``headers`` arrive with cookie values already redacted by the adapter and
    are included whole: a ``cf-mitigated`` or ``server`` header is the evidence
    a provider diagnosis rests on, and a report that summarised it away could
    not be checked.
    """
    return {
        "adapter": str(execution.adapter),
        "adapter_version": execution.adapter_version,
        "profile": execution.profile,
        "status": str(execution.status),
        "http_status": execution.http_status,
        "requested_url": execution.requested_url,
        "final_url": execution.final_url,
        "started_at": execution.started_at.isoformat(),
        "finished_at": execution.finished_at.isoformat(),
        "total_ms": round(execution.timing.total_ms, 3),
        "ttfb_ms": None if execution.timing.ttfb_ms is None else round(execution.timing.ttfb_ms, 3),
        "resolved_ips": list(execution.resolved_ips),
        "headers": [{"name": name, "value": value} for name, value in execution.headers],
        "redirect_chain": [
            {
                "index": hop.index,
                "url": hop.url,
                "status": hop.status,
                "location": hop.location,
                "resolved_ip": hop.resolved_ip,
                "elapsed_ms": round(hop.elapsed_ms, 3),
                "policy_checked": hop.policy_checked,
                "ssrf_checked": hop.ssrf_checked,
            }
            for hop in execution.redirect_chain
        ],
        "tls": None
        if execution.tls is None
        else {
            "version": execution.tls.version,
            "cipher": execution.tls.cipher,
            "alpn": execution.tls.alpn,
            "certificate_subject": execution.tls.certificate_subject,
            "certificate_issuer": execution.tls.certificate_issuer,
            "subject_alt_names": list(execution.tls.subject_alt_names),
            "not_before": execution.tls.not_before,
            "not_after": execution.tls.not_after,
        },
        "body": None
        if execution.body is None
        else {
            "raw_sha256": execution.body.sha256,
            "length": execution.body.length,
            "truncated": execution.body.truncated,
            "declared_length": execution.body.declared_length,
        },
        "validation": None
        if execution.validation is None
        else {
            "validity": str(execution.validation.validity),
            "content_type": execution.validation.content_type,
            "declared_charset": execution.validation.declared_charset,
            "looks_like_html": execution.validation.looks_like_html,
            "notes": list(execution.validation.notes),
        },
        "error_class": execution.error_class,
        "error_detail": execution.error_detail,
        "aborted_requests": list(execution.aborted_requests),
    }


def _catalogue(catalogue: BotCatalogue | None) -> dict[str, Any] | None:
    """Which catalogue judged the bots, and how much of it is unverified."""
    if catalogue is None:
        return None
    return {
        "source": catalogue.source,
        "version": catalogue.version,
        "entries": len(catalogue.entries),
        "unverified": [entry.token for entry in catalogue.unverified],
        "note": "An unverified entry's operator, purpose and documentation were not checked "
        "against the operator's own page; its verdict is still computed from the file.",
    }


def _catalogue_bot(policy: BotPolicy, analysis: OriginAnalysis) -> dict[str, Any]:
    """One catalogued bot, in ``BotPolicyOut``'s names, judged under its own profile."""
    bot = policy.bot
    return {
        "token": bot.token,
        "name": bot.name,
        "operator": bot.operator,
        "purpose": str(bot.purpose),
        "verified": bot.verified,
        "last_verified": bot.last_verified.isoformat() if bot.last_verified else None,
        "documentation_url": bot.documentation_url,
        "verdict": str(policy.verdict),
        "policy_status": str(analysis.policy_status),
        "named_in_file": policy.named_in_file,
        "group_source": policy.selection.source,
        "group_lines": list(policy.selection.group_lines),
        "explanation": policy.selection.explanation,
        "effective_crawl_delay": policy.effective_crawl_delay,
        "crawl_delay_honoured": policy.crawl_delay_honoured_by_bot,
        "profile_used": str(policy.profile_used),
        "profile_disagreements": list(policy.profile_disagreements),
        "content_signals": {
            "search": str(policy.content_signals.search),
            "ai_input": str(policy.content_signals.ai_input),
            "ai_train": str(policy.content_signals.ai_train),
        },
        "probe_results": [
            {
                "path": match.path,
                "allowed": match.allowed,
                "deciding_line": match.deciding_rule.line if match.deciding_rule else None,
            }
            for match in policy.probe_results
        ],
    }


def _rule(rule: RobotsRule, rules: RulesReport | None) -> dict[str, Any]:
    analysed = rules.for_line(rule.line) if rules is not None else None
    return {
        "line": rule.line,
        "allow": rule.allow,
        "pattern": rule.pattern,
        "normalized_pattern": rule.normalized_pattern,
        "specificity": rule.specificity,
        "has_wildcard": rule.has_wildcard,
        "is_anchored": rule.is_anchored,
        "empty_value": rule.empty_value,
        "meaning": analysed.meaning if analysed else "",
        "matching": analysed.matching if analysed else "",
        "applies_to": list(analysed.applies_to) if analysed else [],
        "beaten_by_line": analysed.beaten_by.line if analysed and analysed.beaten_by else None,
        "shadowed": bool(analysed and analysed.shadowed),
        "redundant": bool(analysed and analysed.redundant),
        "unreachable": bool(analysed and analysed.unreachable),
        "conflicts_with_lines": [other.line for other in analysed.conflicts_with] if analysed else [],
        "explanation": analysed.explanation if analysed else "",
    }


def _analysis(parse: ParseResult | None, origin: OriginAnalysis | None = None) -> dict[str, Any] | None:
    """The parse, or ``None`` when no rules were read.

    ``None`` rather than an empty analysis object: an empty ``groups`` list
    next to an empty ``warnings`` list looks like a permissive robots.txt, and
    a reader skimming the file must not be able to mistake "we could not read
    it" for "it allows everything".
    """
    if parse is None:
        return None
    rules = origin.rules if origin is not None else None
    return {
        "parser_version": parse.parser_version,
        "encoding": _encoding(parse.encoding),
        "line_count": parse.line_count,
        "directives": [
            {
                "line": directive.line,
                "raw": directive.raw,
                "key": directive.key,
                "value": directive.value,
                "comment": directive.comment,
                "classification": str(directive.classification),
                "standing": str(directive.standing),
                "suggested_key": directive.suggested_key,
            }
            for directive in parse.directives
        ],
        "groups": [
            {
                "index": group.index,
                "start_line": group.start_line,
                "tokens": list(group.tokens),
                "merged_from": list(group.merged_from),
                "crawl_delay_lines": [{"line": line, "value": value} for line, value in group.crawl_delays],
                "rules": [_rule(rule, rules) for rule in group.rules],
            }
            for group in parse.groups
        ],
        "rules_outside_group": [
            {
                "line": rule.line,
                "allow": rule.allow,
                "pattern": rule.pattern,
                "unreachable": True,
                "explanation": "before any User-agent line: applies to no crawler",
            }
            for rule in parse.rules_outside_group
        ],
        "sitemaps": [
            {
                "line": sitemap.line,
                "url": sitemap.url,
                "is_absolute": sitemap.is_absolute,
                "cross_host": sitemap.cross_host,
                "host": sitemap.host,
                "fetched": False,
            }
            for sitemap in parse.sitemaps
        ],
        "content_signals": {
            "search": str(parse.content_signals.search),
            "ai_input": str(parse.content_signals.ai_input),
            "ai_train": str(parse.content_signals.ai_train),
        },
        "warnings": [
            {
                "code": str(warning.code),
                "severity": str(warning.severity),
                "message": warning.message,
                "line": warning.line,
                "lines": list(warning.lines),
            }
            for warning in (origin.warnings if origin is not None else parse.warnings)
        ],
        "cloudflare_managed_lines": list(parse.cloudflare_managed_lines),
        "extensions": _extensions(origin.extensions) if origin is not None and origin.extensions else None,
    }


def _extensions(report: ExtensionReport) -> dict[str, Any]:
    """Extension directives as read (Stage 8). Reported beside the verdicts, never part of them."""
    return {
        "clean_params": [
            {"line": c.line, "params": list(c.params), "path_prefix": c.path_prefix}
            for c in report.clean_params
        ],
        "content_usage": [
            {
                "line": u.line,
                "path": u.path,
                "preferences": [{"key": k, "value": v} for k, v in u.preferences],
            }
            for u in report.content_usage
        ],
        "request_rates": [
            {
                "line": r.line,
                "requests": r.requests,
                "per_seconds": r.per_seconds,
                "window": list(r.window) if r.window else None,
            }
            for r in report.request_rates
        ],
        "visit_times": [{"line": t.line, "start": t.start, "end": t.end} for t in report.visit_times],
    }


def _encoding(report: EncodingReport) -> dict[str, Any]:
    return {
        "encoding": report.encoding,
        "confidence": round(report.confidence, 3),
        "had_bom": report.had_bom,
        "declared_charset": report.declared_charset,
        "lossy": report.lossy,
        "eol_style": str(report.eol_style),
        "byte_length": report.byte_length,
        "truncated": report.truncated,
        "mismatched_declaration": report.mismatched_declaration,
    }


def _bot(agent: AgentAssessment, analysis: OriginAnalysis) -> dict[str, Any]:
    return {
        "token": agent.token,
        "verdict": str(agent.verdict),
        "policy_status": str(analysis.policy_status),
        "named_in_file": agent.named_in_file,
        "group_source": str(agent.selection.source),
        "group_lines": list(agent.selection.group_lines),
        "multiple_groups": agent.selection.multiple_groups,
        "matched_token": agent.selection.matched_token,
        "profile_used": str(agent.selection.profile),
        "effective_crawl_delay": agent.crawl_delay_seconds,
        "probe_results": [
            {
                "path": match.path,
                "normalized_path": match.normalized_path,
                "allowed": match.allowed,
                "deciding_rule": None
                if match.deciding_rule is None
                else {
                    "line": match.deciding_rule.line,
                    "allow": match.deciding_rule.allow,
                    "pattern": match.deciding_rule.pattern,
                    "normalized_pattern": match.deciding_rule.normalized_pattern,
                },
            }
            for match in agent.matches
        ],
        "allowed_paths": list(agent.allowed_paths),
        "blocked_paths": list(agent.blocked_paths),
    }


origin_document = _origin
"""One origin's block of the report, for the streamed export (Stage 9c): the same function
``build_report`` uses, so a streamed file and an in-memory one cannot differ per origin."""

catalogue_document = _catalogue
"""The ``bot_catalogue`` block, for the streamed export (Stage 9c)."""
