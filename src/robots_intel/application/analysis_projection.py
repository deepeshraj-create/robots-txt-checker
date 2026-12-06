"""Flatten one origin's analysis into the rows stored for querying (Stage 9a, ADR 0021).

The analysis itself stays the authority: the JSON report and the CLI are built
from ``OriginAnalysis``, and these records are a projection of it for the API
and the dashboard to query across origins. Pure: no I/O, so the mapping is
tested without a database.
"""

from __future__ import annotations

from robots_intel.application.ports.repositories import (
    AnalysisProjection,
    BotPolicyRecord,
    FindingRecord,
    GroupRecord,
    RuleRecord,
)
from robots_intel.application.use_cases.analyse_origin import OriginAnalysis
from robots_intel.domain.bots.models import BotPolicy
from robots_intel.domain.robots.models import AnalysisWarning, RuleAnalysis
from robots_intel.domain.robots.rules import pattern_kind

__all__ = ["project_analysis"]


def project_analysis(analysis: OriginAnalysis, *, profile: str) -> AnalysisProjection | None:
    """The projection of one origin's analysis, or ``None`` when there is nothing to project.

    Nothing is projected without a parse: an unreadable robots.txt has no groups,
    rules or bot verdicts, and an empty projection would read as "a file with no
    rules", which is a different and wrong statement.
    """
    parse = analysis.parse
    if parse is None:
        return None
    rules: dict[int, RuleRecord] = {}
    if analysis.rules is not None:
        for rule_analysis in analysis.rules.analyses:
            # One row per line: a rule shared by merged groups is still one line of the file.
            rules.setdefault(rule_analysis.rule.line, _rule(rule_analysis))
    return AnalysisProjection(
        profile=profile,
        groups=tuple(
            GroupRecord(
                group_index=group.index,
                start_line=group.start_line,
                tokens=group.tokens,
                rule_count=len(group.rules),
                crawl_delays=group.crawl_delays,
                merged_from=group.merged_from,
            )
            for group in parse.groups
        ),
        rules=tuple(rules[line] for line in sorted(rules)),
        bots=tuple(sorted((_bot(policy) for policy in analysis.bots), key=lambda bot: bot.token)),
        findings=tuple(_finding(warning) for warning in analysis.warnings),
    )


def _rule(analysis: RuleAnalysis) -> RuleRecord:
    rule = analysis.rule
    return RuleRecord(
        line=rule.line,
        allow=rule.allow,
        pattern=rule.pattern,
        normalized_pattern=rule.normalized_pattern,
        pattern_kind=pattern_kind(rule),
        specificity=rule.specificity,
        applies_to=analysis.applies_to,
        meaning=analysis.meaning,
        matching=analysis.matching,
        beaten_by_line=analysis.beaten_by.line if analysis.beaten_by is not None else None,
        shadowed=analysis.shadowed,
        redundant=analysis.redundant,
        unreachable=analysis.unreachable,
        conflicts_with_lines=tuple(other.line for other in analysis.conflicts_with),
        explanation=analysis.explanation,
    )


def _bot(policy: BotPolicy) -> BotPolicyRecord:
    signals = policy.content_signals
    return BotPolicyRecord(
        token=policy.bot.token,
        operator=policy.bot.operator,
        purpose=str(policy.bot.purpose),
        catalogue_verified=policy.bot.verified,
        profile=str(policy.profile_used),
        verdict=str(policy.verdict),
        selection_source=policy.selection.source,
        group_lines=policy.selection.group_lines,
        effective_crawl_delay=policy.effective_crawl_delay,
        named_in_file=policy.named_in_file,
        content_signal_search=str(signals.search),
        content_signal_ai_input=str(signals.ai_input),
        content_signal_ai_train=str(signals.ai_train),
    )


def _finding(warning: AnalysisWarning) -> FindingRecord:
    return FindingRecord(
        code=str(warning.code),
        severity=str(warning.severity),
        message=warning.message,
        line=warning.line,
        lines=warning.lines,
    )
