"""Domain and application objects, as the API's response models (Stage 9b).

Pure mapping and nothing else: no decision is made here that a test of the use
case would not see. Every value comes from the stored, rebuilt analysis
(:mod:`robots_intel.application.use_cases.stored_results`); a field the
analysis does not have is left at its documented empty value, never filled in.
"""

from __future__ import annotations

import json
import re
from typing import Final, Literal, cast

from robots_intel.application.inputs import InputPlan
from robots_intel.application.ports.repositories import AttemptRecord, OriginRecord, RunRecord
from robots_intel.application.ports.retrieval import AdapterExecution
from robots_intel.application.use_cases.adapter_status import AdapterStatus
from robots_intel.application.use_cases.analyse_origin import OriginAnalysis
from robots_intel.application.use_cases.diagnose_retrieval import RetrievalDiagnosis
from robots_intel.application.use_cases.stored_results import StoredOrigin
from robots_intel.domain.bots.models import BotPolicy
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.history.changes import SnapshotDiff
from robots_intel.domain.history.snapshots import StoredSnapshot
from robots_intel.domain.robots.identity import AgentMatch, RuleSummary, retrieval_outcome
from robots_intel.domain.robots.models import AnalysisWarning, ParseResult, RobotsRule, UserAgentGroup
from robots_intel.domain.robots.rules import RulesReport
from robots_intel.domain.status import (
    AdapterName,
    ContentValidity,
    EffectivePolicyStatus,
    ProviderName,
    RootCause,
)
from robots_intel.domain.urls.models import RejectedInput
from robots_intel.interfaces.api.schemas import (
    AdapterStatusOut,
    AnalysisOut,
    AttemptOut,
    BotPolicyOut,
    DirectiveOut,
    EncodingOut,
    FindingOut,
    GroupOut,
    HistoryDiffOut,
    HistorySnapshotOut,
    InputValidationOut,
    OriginAgentOut,
    OriginOut,
    OwnAgentOut,
    OwnAgentRuleOut,
    ProviderDiagnosisOut,
    RedirectHopOut,
    RejectedInputOut,
    RuleOut,
    RunOut,
    SitemapOut,
    SkippedAdapterOut,
    WarningOut,
)

__all__ = [
    "adapter_out",
    "analysis_out",
    "attempt_out",
    "bot_out",
    "headline",
    "history_diff_out",
    "origin_out",
    "plan_out",
    "redact_local_paths",
    "rejected_out",
    "run_out",
    "snapshot_out",
    "warning_out",
]

_HEADLINES: dict[EffectivePolicyStatus, str] = {
    EffectivePolicyStatus.RULES_APPLY: "robots.txt was read; its rules apply.",
    EffectivePolicyStatus.FULL_ALLOW: (
        "No robots.txt was served (a 4xx): RFC 9309 treats that as no restriction."
    ),
    EffectivePolicyStatus.FULL_DISALLOW: (
        "The server failed (a 5xx or unreachable): RFC 9309 treats that as complete disallow."
    ),
    EffectivePolicyStatus.UNKNOWN: (
        "robots.txt could not be read; the policy is unknown, which is never permission to crawl."
    ),
}


def headline(policy: EffectivePolicyStatus) -> str:
    """One factual sentence for a policy status. ``unknown`` never reads as permission."""
    return _HEADLINES.get(policy, f"Policy status: {policy}.")


def rejected_out(rejected: RejectedInput) -> RejectedInputOut:
    return RejectedInputOut(
        original=rejected.provenance.original,
        source=rejected.provenance.source,
        row=rejected.provenance.row,
        code=rejected.code,
        reason=rejected.reason,
    )


def plan_out(plan: InputPlan) -> InputValidationOut:
    return InputValidationOut(
        accepted_origins=tuple(resource.origin.key for resource in plan.resources),
        duplicate_count=len(plan.duplicates),
        rejected=tuple(rejected_out(r) for r in plan.rejected),
    )


def run_out(run: RunRecord, rejected: tuple[RejectedInput, ...] = ()) -> RunOut:
    return RunOut(
        run_id=run.run_id,
        state=run.state,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        origin_count=run.origin_count,
        completed_count=run.completed_count,
        failed_count=run.failed_count,
        rejected=tuple(rejected_out(r) for r in rejected),
        note=run.note,
        adapters=_run_adapters(run),
    )


def _run_adapters(run: RunRecord) -> tuple[AdapterName, ...] | None:
    try:
        value = json.loads(run.options).get("adapters")
    except (ValueError, AttributeError):
        return None
    if not isinstance(value, list):
        return None
    try:
        return tuple(AdapterName(str(name)) for name in value)
    except ValueError:
        return None


def _provider(value: str | None) -> ProviderName | None:
    if value is None:
        return None
    try:
        return ProviderName(value)
    except ValueError:
        return None


def origin_out(record: OriginRecord, *, content_validity: ContentValidity | None = None) -> OriginOut:
    return OriginOut(
        origin_id=record.origin_id,
        origin=record.origin.key,
        robots_url=record.origin.robots_url,
        display_host=record.host_for_display,
        retrieval_status=record.retrieval_status,
        policy_status=record.policy_status,
        content_validity=content_validity,
        provider=_provider(record.provider),
        discovery_status=record.discovery_status,
        historical_status=record.historical_status,
        source=record.provenance.source,
        skipped_adapters=tuple(
            SkippedAdapterOut(adapter=name, reason=reason) for name, reason in record.skipped_adapters
        ),
        retrieval_outcome=retrieval_outcome(
            record.retrieval_status,
            content_validity or (record.summary.content_validity if record.summary else None),
        ),
        agent=_origin_agent(record.summary),
    )


def _origin_agent(summary: RuleSummary | None) -> OriginAgentOut | None:
    if summary is None:
        return None
    counts = summary.counts
    return OriginAgentOut(
        match=summary.own.match,
        allow=summary.own.allow,
        disallow=summary.own.disallow,
        file_allow=None if counts is None else counts.allow,
        file_disallow=None if counts is None else counts.disallow,
        file_sitemaps=None if counts is None else counts.sitemaps,
    )


_MATCH_EXPLANATIONS: Final = {
    AgentMatch.MATCHED: "A group in this file names our crawler's product token, so its rules apply to us.",
    AgentMatch.WILDCARD: (
        "No group names our crawler, so the '*' group applies to us (RFC 9309 section 2.2.1)."
    ),
    AgentMatch.NO_MATCH: (
        "The robots.txt was retrieved, but no group names our crawler and there is no '*' group, "
        "so none of its rules apply to us. This is not a refusal: the other groups apply to "
        "other crawlers, and the whole file is shown on the other tabs."
    ),
    AgentMatch.NOT_APPLICABLE: (
        "There is no usable robots.txt to match against (not retrieved, unreadable, not found or "
        "empty), so no group can apply. The policy status says what a crawler must assume."
    ),
}


def own_agent_out(analysis: OriginAnalysis, user_agent: str) -> OwnAgentOut | None:
    summary = analysis.summary
    if summary is None:
        return None
    own, counts = summary.own, summary.counts
    rules: tuple[OwnAgentRuleOut, ...] = ()
    if analysis.parse is not None and own.applies:
        lines = set(own.group_lines)
        rules = tuple(
            OwnAgentRuleOut(line=rule.line, allow=rule.allow, pattern=rule.pattern)
            for group in analysis.parse.groups
            if group.start_line in lines
            for rule in group.rules
        )
    explanation = _MATCH_EXPLANATIONS[own.match]
    if own.token is None and own.match is AgentMatch.NOT_APPLICABLE and analysis.parse is not None:
        explanation = "The configured User-Agent has no product token, so no group can be matched to it."
    return OwnAgentOut(
        user_agent=user_agent,
        token=own.token,
        match=own.match,
        matched_token=own.matched_token,
        group_lines=own.group_lines,
        rules=rules,
        allow=own.allow,
        disallow=own.disallow,
        file_allow=None if counts is None else counts.allow,
        file_disallow=None if counts is None else counts.disallow,
        file_sitemaps=None if counts is None else counts.sitemaps,
        explanation=explanation,
    )


def _attempt(attempt_id: str, sequence: int, execution: AdapterExecution) -> AttemptOut:
    body = execution.body
    return AttemptOut(
        attempt_id=attempt_id,
        sequence=sequence,
        adapter=execution.adapter,
        adapter_version=execution.adapter_version,
        profile=execution.profile,
        requested_url=execution.requested_url,
        final_url=execution.final_url,
        status=execution.status,
        http_status=execution.http_status,
        started_at=execution.started_at,
        finished_at=execution.finished_at,
        total_ms=execution.timing.total_ms,
        resolved_ips=execution.resolved_ips,
        redirect_chain=tuple(
            RedirectHopOut(
                index=hop.index,
                url=hop.url,
                status=hop.status,
                location=hop.location,
                resolved_ip=hop.resolved_ip,
                elapsed_ms=hop.elapsed_ms,
            )
            for hop in execution.redirect_chain
        ),
        raw_sha256=body.sha256 if body is not None else None,
        raw_truncated=body.truncated if body is not None else False,
        error_class=execution.error_class,
        aborted_requests=execution.aborted_requests,
    )


def attempt_out(record: AttemptRecord) -> AttemptOut:
    return _attempt(record.attempt_id, record.sequence, record.execution)


def warning_out(warning: AnalysisWarning) -> WarningOut:
    return WarningOut(
        code=warning.code,
        severity=warning.severity,
        message=warning.message,
        line=warning.line,
        lines=tuple(getattr(warning, "lines", ()) or ()),
    )


def bot_out(policy: BotPolicy, analysis: OriginAnalysis) -> BotPolicyOut:
    bot = policy.bot
    source = policy.selection.source
    group_source = cast(
        "Literal['named', 'wildcard', 'none']",
        source if source in ("named", "wildcard", "none") else "none",
    )
    return BotPolicyOut(
        token=bot.token,
        name=bot.name,
        operator=bot.operator,
        purpose=str(bot.purpose),
        verified=bot.verified,
        verdict=policy.verdict,
        policy_status=analysis.policy_status,
        named_in_file=policy.named_in_file,
        group_source=group_source,
        group_lines=tuple(policy.selection.group_lines),
        explanation=policy.selection.explanation,
        effective_crawl_delay=policy.effective_crawl_delay,
        crawl_delay_honoured=policy.crawl_delay_honoured_by_bot,
        profile_used=str(policy.profile_used),
        profile_disagreements=tuple(policy.profile_disagreements),
    )


def _rule(rule: RobotsRule, rules: RulesReport | None) -> RuleOut:
    analysed = rules.for_line(rule.line) if rules is not None else None
    return RuleOut(
        line=rule.line,
        allow=rule.allow,
        pattern=rule.pattern,
        normalized_pattern=rule.normalized_pattern,
        specificity=rule.specificity,
        meaning=analysed.meaning if analysed else "",
        applies_to=tuple(analysed.applies_to) if analysed else (),
        beaten_by_line=analysed.beaten_by.line if analysed and analysed.beaten_by else None,
        shadowed=bool(analysed and analysed.shadowed),
        redundant=bool(analysed and analysed.redundant),
        unreachable=bool(analysed and analysed.unreachable),
    )


def _group(group: UserAgentGroup, rules: RulesReport | None) -> GroupOut:
    delays = group.crawl_delays
    return GroupOut(
        index=group.index,
        start_line=group.start_line,
        tokens=tuple(group.tokens),
        rules=tuple(_rule(rule, rules) for rule in group.rules),
        crawl_delay=str(delays[-1][1]) if delays else None,
        merged_from=tuple(group.merged_from),
    )


def _finding(finding: Finding) -> FindingOut:
    return FindingOut(
        module=finding.module,
        code=finding.code,
        severity=finding.severity,
        confidence=str(finding.confidence),
        basis=str(finding.basis),
        summary=finding.summary,
        evidence=finding.evidence,
        remediation=finding.remediation,
    )


def _diagnosis(result: RetrievalDiagnosis | None) -> ProviderDiagnosisOut | None:
    if result is None:
        return None
    diagnosis = result.diagnosis
    root = diagnosis.root_cause
    return ProviderDiagnosisOut(
        provider=diagnosis.provider.provider,
        confidence=str(diagnosis.provider.confidence),
        challenge_class=diagnosis.challenge.challenge_class,
        error_code=diagnosis.challenge.error_code,
        root_cause=root.cause if root is not None else RootCause.UNKNOWN,
        root_cause_score=root.score if root is not None else 0.0,
        explanation=root.explanation if root is not None else "Nothing failed, so no root cause is named.",
        findings=tuple(_finding(f) for f in diagnosis.findings),
        ip_range_version=diagnosis.provider.ip_range_version,
    )


def _summary_points(stored: StoredOrigin, parse: ParseResult | None) -> tuple[str, ...]:
    analysis = stored.analysis
    points = [
        f"Retrieval: {analysis.retrieval_status} after {len(stored.attempts)} attempt(s).",
        f"Policy status: {analysis.policy_status}.",
    ]
    if parse is not None:
        points.append(
            f"{len(parse.groups)} group(s), {len(parse.sitemaps)} sitemap declaration(s) "
            "(parsed, never fetched)."
        )
    if analysis.warnings:
        points.append(f"{len(analysis.warnings)} warning(s).")
    if stored.catalogue_note:
        points.append(stored.catalogue_note)
    if stored.record.skipped_adapters:
        points.append(
            "Not used for this origin: "
            + "; ".join(f"{name} ({reason})" for name, reason in stored.record.skipped_adapters)
            + "."
        )
    points.append("Rebuilt from the stored bytes; the ladder's stop reason was not stored and is not shown.")
    return tuple(points)


def analysis_out(stored: StoredOrigin) -> AnalysisOut:
    analysis = stored.analysis
    parse = analysis.parse
    rules = analysis.rules
    return AnalysisOut(
        origin_id=stored.record.origin_id,
        origin=stored.record.origin.key,
        parser_version=parse.parser_version if parse is not None else "",
        policy_status=analysis.policy_status,
        content_validity=analysis.content_validity,
        encoding=(
            EncodingOut(
                encoding=parse.encoding.encoding,
                confidence=round(parse.encoding.confidence, 3),
                had_bom=parse.encoding.had_bom,
                declared_charset=parse.encoding.declared_charset,
                lossy=parse.encoding.lossy,
                eol_style=str(parse.encoding.eol_style),
                byte_length=parse.encoding.byte_length,
                truncated=parse.encoding.truncated,
            )
            if parse is not None
            else None
        ),
        headline=headline(analysis.policy_status),
        summary_points=_summary_points(stored, parse),
        directives=(
            tuple(
                DirectiveOut(
                    line=d.line,
                    raw=d.raw,
                    key=d.key,
                    value=d.value,
                    comment=d.comment,
                    classification=str(d.classification),
                    standing=str(d.standing),
                    suggested_key=d.suggested_key,
                )
                for d in parse.directives
            )
            if parse is not None
            else ()
        ),
        groups=tuple(_group(g, rules) for g in parse.groups) if parse is not None else (),
        sitemaps=(
            tuple(
                SitemapOut(line=s.line, url=s.url, is_absolute=s.is_absolute, cross_host=s.cross_host)
                for s in parse.sitemaps
            )
            if parse is not None
            else ()
        ),
        bots=tuple(bot_out(p, analysis) for p in analysis.bots),
        warnings=tuple(warning_out(w) for w in analysis.warnings),
        diagnosis=_diagnosis(analysis.diagnosis),
        own_agent=own_agent_out(analysis, stored.options.user_agent),
        cloudflare_managed_lines=tuple(parse.cloudflare_managed_lines) if parse is not None else (),
    )


_LOCAL_PATH = re.compile(
    r"(?:(?<![\w])[A-Za-z]:[\\/]|\\\\|(?<![\w:/.])/(?:home|Users|tmp|var|opt|usr|root|mnt|private)/)[^\s\"'<>|,;]*"
)
"""An absolute Windows drive or UNC path, or a POSIX path under a user or system root.

Web addresses are left alone: a drive letter must not follow a word character, and a
POSIX root must not follow ``:``, a letter or another ``/``."""


def redact_local_paths(text: str) -> str:
    """The same text with every local filesystem path replaced by ``<local path>``.

    For the public API only: a launch error carries Playwright's call log and the MSIX hint
    (ADR 0034), both of which name absolute paths on this machine. The dashboard, which is the
    operator's own console on loopback, keeps them; that is where they are actionable.
    """
    return _LOCAL_PATH.sub("<local path>", text)


def adapter_out(status: AdapterStatus, *, redact_paths: bool = False) -> AdapterStatusOut:
    availability = status.availability
    reason = availability.reason or status.health_detail
    if redact_paths and reason is not None:
        reason = redact_local_paths(reason)
    return AdapterStatusOut(
        adapter=availability.adapter,
        installed=availability.installed,
        usable=availability.usable,
        version=availability.version,
        browser_present=availability.browser_present,
        healthy=status.healthy,
        latency_ms=status.latency_ms,
        profile=status.profile,
        reason=reason,
        install_hint=availability.install_hint,
    )


def snapshot_out(stored: StoredSnapshot) -> HistorySnapshotOut:
    """One stored archive snapshot (shared by the API and the dashboard)."""
    return HistorySnapshotOut(
        archive=stored.ref.archive,
        timestamp=stored.ref.timestamp,
        original_url=stored.ref.original_url,
        archive_url=stored.ref.archive_url,
        status=stored.ref.status,
        digest=stored.ref.digest,
        raw_sha256=stored.raw_sha256,
        truncated=stored.truncated,
        error=stored.error,
    )


def history_diff_out(diff: SnapshotDiff) -> HistoryDiffOut:
    """A diff of two stored versions, rules described as they apply to a bot (ADR 0018)."""
    return HistoryDiffOut(
        from_timestamp=diff.from_time,
        to_timestamp=diff.to_time,
        readable=diff.readable,
        added_rules=tuple(rule.describe() for rule in diff.added_rules),
        removed_rules=tuple(rule.describe() for rule in diff.removed_rules),
        changed_bots=diff.changed_bots,
        bots=tuple(change.describe() for change in diff.bots),
    )
