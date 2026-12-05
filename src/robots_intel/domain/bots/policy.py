"""What one robots.txt means for each catalogued bot. Stage 8, ADR 0020.

Pure. Each bot is judged under **its own** parser profile from the catalogue
(Googlebot under ``google``, YandexBot under ``yandex``), because that is the
parser that will actually read the file for it. Where another profile would
reach a different verdict, the difference is reported beside the answer, never
instead of it (brief §7.5: "report where the profiles disagree").

The verdict without rules (a 404, an unreachable origin, a challenge) is
:func:`verdict_without_rules`, shared with the configured-agent assessment in
``analyse_origin`` so the two can never disagree about what "no rules" means.
"""

from __future__ import annotations

from collections.abc import Sequence

from robots_intel.domain.bots.models import BotDefinition, BotPolicy, GroupSelectionReport
from robots_intel.domain.robots.matcher import (
    GroupSelection,
    GroupSource,
    first_crawl_delay,
    match_path,
    select_group,
    verdict_across,
)
from robots_intel.domain.robots.models import AnalysisWarning, ContentSignals, ParseResult, RuleMatch
from robots_intel.domain.status import (
    BotVerdict,
    EffectivePolicyStatus,
    ParserProfile,
    Severity,
    WarningCode,
)

__all__ = [
    "assess_bot",
    "profile_disagreement_warning",
    "selection_report",
    "verdict_for",
    "verdict_without_rules",
]


def verdict_without_rules(policy_status: EffectivePolicyStatus) -> BotVerdict:
    """The verdict when no rules could be read.

    ``FULL_ALLOW`` means the origin answered that there is no robots.txt, which
    really is permission; ``FULL_DISALLOW`` means it was unreachable, which RFC
    9309 section 2.3.1.4 says to treat as a complete disallow. Anything else is
    ``UNKNOWN``, which is never shown as permission.
    """
    if policy_status is EffectivePolicyStatus.FULL_ALLOW:
        return BotVerdict.ALLOWED
    if policy_status is EffectivePolicyStatus.FULL_DISALLOW:
        return BotVerdict.FULLY_BLOCKED
    return BotVerdict.UNKNOWN


def _probe(selection: GroupSelection, probe: str) -> RuleMatch:
    path, separator, query = probe.partition("?")
    return match_path(selection, path, query if separator else "")


def verdict_for(
    parse: ParseResult, token: str, *, probe_paths: Sequence[str], profile: ParserProfile
) -> tuple[GroupSelection, tuple[RuleMatch, ...], BotVerdict]:
    selection = select_group(parse, token, profile=profile)
    matches = tuple(_probe(selection, probe) for probe in probe_paths)
    return selection, matches, verdict_across(matches)


def selection_report(selection: GroupSelection) -> GroupSelectionReport:
    """The prose and line numbers a reader needs, without the matcher's internals."""
    lines = selection.group_lines
    where = ", ".join(str(line) for line in lines)
    if selection.source is GroupSource.NAMED:
        own = selection.matched_token == selection.token
        named = "its own" if own else f"the {selection.matched_token!r}"
        explanation = (
            f"The file has {named} group (line {where}); the '*' group does not apply to it."
            if len(lines) == 1
            else f"The file names it in {len(lines)} groups (lines {where}); their rules are combined "
            "(RFC 9309 section 2.2.1)."
        )
    elif selection.source is GroupSource.WILDCARD:
        explanation = f"The file does not name it, so the 'User-agent: *' group applies (line {where})."
    else:
        explanation = "The file has neither a group for it nor a '*' group, so nothing restricts it."
    return GroupSelectionReport(
        source=str(selection.source),
        group_indexes=tuple(group.index for group in selection.groups),
        group_lines=lines,
        tokens_matched=(selection.matched_token,) if selection.matched_token else (),
        merged=selection.multiple_groups,
        explanation=explanation,
    )


def assess_bot(
    parse: ParseResult | None,
    bot: BotDefinition,
    *,
    probe_paths: Sequence[str],
    policy_status: EffectivePolicyStatus,
    compare_profiles: bool = True,
) -> BotPolicy:
    """The bot's policy under its own profile, with the profiles that disagree."""
    if parse is None:
        return BotPolicy(
            bot=bot,
            selection=GroupSelectionReport(
                "none", (), (), (), merged=False, explanation="No rules were read for this origin."
            ),
            verdict=verdict_without_rules(policy_status),
            probe_results=(),
            effective_crawl_delay=None,
            crawl_delay_honoured_by_bot=bot.honours_crawl_delay is True,
            content_signals=ContentSignals(),
            named_in_file=False,
            profile_used=bot.profile,
        )
    selection, matches, verdict = verdict_for(parse, bot.token, probe_paths=probe_paths, profile=bot.profile)
    disagreements: tuple[str, ...] = ()
    if compare_profiles:
        others = []
        for profile in ParserProfile:
            if profile is bot.profile:
                continue
            _, _, other = verdict_for(parse, bot.token, probe_paths=probe_paths, profile=profile)
            if other is not verdict:
                others.append(f"{profile}: {other}")
        disagreements = tuple(others)
    return BotPolicy(
        bot=bot,
        selection=selection_report(selection),
        verdict=verdict,
        probe_results=matches,
        effective_crawl_delay=first_crawl_delay(selection),
        crawl_delay_honoured_by_bot=bot.honours_crawl_delay is True,
        content_signals=parse.content_signals,
        named_in_file=selection.source is GroupSource.NAMED,
        profile_used=bot.profile,
        profile_disagreements=disagreements,
    )


def profile_disagreement_warning(policies: Sequence[BotPolicy]) -> AnalysisWarning | None:
    """One whole-file warning naming the bots whose verdict depends on the parser profile."""
    split = [p for p in policies if p.profile_disagreements]
    if not split:
        return None
    named = "; ".join(
        f"{p.bot.token} is {p.verdict} under {p.profile_used} ({', '.join(p.profile_disagreements)})"
        for p in split
    )
    return AnalysisWarning(
        WarningCode.PROFILE_DISAGREEMENT,
        Severity.INFO,
        f"The verdict depends on whose parser reads the file: {named}.",
    )
