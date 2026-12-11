"""Analyse one origin: retrieve, validate, parse, match.

The use case the whole system is shaped around. It owns the *order* of the
steps and nothing else: the retrieval is an adapter behind a port, the parsing
and the matching are pure domain functions, and the persistence happens one
level up in :mod:`analyse_run`. Nothing here knows what an HTTP client is.

One rule runs through all of it. Every axis of the result is derived from
evidence that was actually obtained, and where no evidence exists the answer is
``unknown`` rather than a default. An unreadable robots.txt yields
``BotVerdict.UNKNOWN``, never ``ALLOWED`` — which is the one substantive thing
the legacy system got right and is worth keeping exactly.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, field, replace

from robots_intel.application.ports.retrieval import (
    AdapterExecution,
    RobotsFetchRequest,
)
from robots_intel.application.ports.system import Clock, RateLimiter
from robots_intel.application.use_cases.diagnose_retrieval import DiagnoseRetrieval, RetrievalDiagnosis
from robots_intel.application.use_cases.retrieve_robots import AdapterLadder, SkippedAdapter
from robots_intel.domain.bots.models import BotCatalogue, BotPolicy
from robots_intel.domain.bots.policy import assess_bot, profile_disagreement_warning, verdict_without_rules
from robots_intel.domain.errors import NoUsableAdapterError
from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.domain.robots.extensions import ExtensionReport, read_extensions
from robots_intel.domain.robots.identity import RuleSummary, assess_own_agent, file_counts
from robots_intel.domain.robots.matcher import (
    GroupSelection,
    GroupSource,
    effective_policy,
    first_crawl_delay,
    match_path,
    select_group,
    verdict_across,
)
from robots_intel.domain.robots.models import AnalysisWarning, ParseResult, RuleMatch
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.robots.rules import RulesReport, analyse_rules
from robots_intel.domain.status import (
    AdapterName,
    BotVerdict,
    ContentValidity,
    EffectivePolicyStatus,
    ParserProfile,
    RetrievalStatus,
)

__all__ = [
    "AgentAssessment",
    "AnalyseOrigin",
    "AnalysisOptions",
    "OriginAnalysis",
    "interpret_execution",
]


@dataclass(frozen=True, slots=True)
class AnalysisOptions:
    """What to ask of one origin.

    ``probe_paths`` are matched against the file's rules. They are **never**
    requested: this is arithmetic on the rules, and the only URL this system
    ever fetches is ``/robots.txt``.
    """

    agents: tuple[str, ...] = ("*",)
    probe_paths: tuple[str, ...] = ("/",)
    profile: ParserProfile = ParserProfile.RFC9309
    user_agent: str = ""
    timeout_seconds: float = 20.0
    max_bytes: int = 512 * 1024
    max_redirects: int = 5
    catalogue: BotCatalogue | None = None
    """The bot catalogue (Stage 8, ADR 0020). ``None`` reports no catalogued bots."""
    compare_profiles: bool = True
    """Report where another parser profile would reach a different verdict for a catalogued bot."""
    adapters: tuple[AdapterName, ...] | None = None
    """The retrieval rungs this run chose, in order (ADR 0029). ``None``: the configured ladder.
    Choosing rungs never changes *when* the ladder escalates: that is ``may_escalate`` alone."""


@dataclass(frozen=True, slots=True)
class AgentAssessment:
    """What one crawler may do, and the working that led there."""

    token: str
    selection: GroupSelection
    verdict: BotVerdict
    matches: tuple[RuleMatch, ...]
    crawl_delay_seconds: float | None
    named_in_file: bool

    @property
    def allowed_paths(self) -> tuple[str, ...]:
        return tuple(match.path for match in self.matches if match.allowed)

    @property
    def blocked_paths(self) -> tuple[str, ...]:
        return tuple(match.path for match in self.matches if not match.allowed)


@dataclass(frozen=True, slots=True)
class OriginAnalysis:
    """Everything concluded about one origin, on every axis separately."""

    resource: RobotsResourceRef
    execution: AdapterExecution
    retrieval_status: RetrievalStatus
    policy_status: EffectivePolicyStatus
    content_validity: ContentValidity | None
    parse: ParseResult | None
    agents: tuple[AgentAssessment, ...]
    correlation_id: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)
    attempts: tuple[AdapterExecution, ...] = field(default_factory=tuple)
    """Every attempt the ladder made, in order, ``execution`` last.

    Usually one. When it is more, the earlier entries are the evidence for why
    a more expensive adapter was reached at all — a report that showed only the
    attempt that worked would make the escalation invisible.
    """

    skipped_adapters: tuple[SkippedAdapter, ...] = field(default_factory=tuple)
    """Adapters the ladder could not use, with the reason.

    "Camoufox was never tried because it is not installed" and "Camoufox was
    tried and refused" are different facts about a run.
    """

    stop_reason: str = ""
    """Why the ladder stopped, in words a report can print."""

    rules: RulesReport | None = None
    """Per-rule analysis under ``options.profile`` (Stage 8); ``None`` when nothing was parsed."""

    bots: tuple[BotPolicy, ...] = field(default_factory=tuple)
    """Every catalogued bot's policy, each under its own profile (Stage 8)."""

    extensions: ExtensionReport | None = None
    """Clean-param, Content-Usage, Request-rate and Visit-time, read (Stage 8). Never a verdict."""

    analysis_warnings: tuple[AnalysisWarning, ...] = field(default_factory=tuple)
    """Warnings from the analysis rather than the parse: dead rules, profile disagreements."""

    summary: RuleSummary | None = None
    """Our own crawler's group and the file's directive counts (ADR 0035), kept apart from the
    retrieval status: "retrieved, no group for us" is a normal answer, never a refusal."""

    diagnosis: RetrievalDiagnosis | None = None
    """The Master Agent's diagnosis of this retrieval (Stage 6e).

    Present for every origin when the use case was given a diagnoser, success
    included — a challenge page mistaken for content is a defect found on a
    "success". ``diagnosis.diagnosis.root_cause`` is ``None`` exactly when
    nothing failed. It explains the result and never changes it."""

    @property
    def escalated(self) -> bool:
        return len(self.attempts) > 1

    @property
    def warnings(self) -> tuple[AnalysisWarning, ...]:
        """The parser's warnings, then the analysis's, in line order (whole-file warnings first)."""
        parsed = self.parse.warnings if self.parse is not None else ()
        if not self.analysis_warnings:
            return parsed
        return tuple(sorted((*parsed, *self.analysis_warnings), key=lambda w: w.line or 0))

    @property
    def readable(self) -> bool:
        """Were the origin's own rules obtained?

        Deliberately not the same question as "did the request succeed". A 404
        is a successful answer and means the rules are known to be absent, which
        is not the same as having read them.
        """
        return self.parse is not None


@dataclass(slots=True)
class AnalyseOrigin:
    """Retrieve and analyse one origin's robots.txt."""

    ladder: AdapterLadder
    clock: Clock
    rate_limiter: RateLimiter | None = None
    """The run's one limiter (AUDIT R-13). Held around the whole ladder so at
    most ``max_in_flight_per_host`` requests are open on the origin's host,
    whichever rung is making them. ``None`` only in tests that need no
    politeness."""
    ladders: Callable[[tuple[AdapterName, ...]], AdapterLadder] | None = None
    """Builds the ladder for a run's own rung selection (ADR 0029). ``None``: only ``ladder``."""
    diagnose: DiagnoseRetrieval | None = None
    """Runs after the ladder, outside the host hold: the probe it may run is
    its own connection, and holding the slot across it would delay the next
    origin on the same host for a diagnosis. ``None`` in tests that need none."""

    async def __call__(
        self,
        resource: RobotsResourceRef,
        options: AnalysisOptions,
        *,
        correlation_id: str = "",
    ) -> OriginAnalysis:
        ladder = self.ladder
        if options.adapters is not None and self.ladders is not None:
            ladder = self.ladders(options.adapters)
        async with self._hold(resource.origin.host):
            outcome = await ladder.retrieve(
                RobotsFetchRequest(
                    resource=resource,
                    user_agent=options.user_agent,
                    timeout_seconds=options.timeout_seconds,
                    max_bytes=options.max_bytes,
                    max_redirects=options.max_redirects,
                    correlation_id=correlation_id,
                )
            )
        if outcome.chosen is None:
            reason = outcome.stop_reason
            if outcome.skipped:
                # Nothing was sent; say which methods were passed over and why, so the
                # job's record shows it (ADR 0029). No status is invented for the origin.
                reason = f"{reason}; nothing was sent: " + "; ".join(
                    f"{skip.adapter.value}: {skip.reason}" for skip in outcome.skipped
                )
            raise NoUsableAdapterError(resource.url, reason=reason)
        analysis = self.interpret(resource, outcome.chosen, options, correlation_id=correlation_id)
        diagnosis = (
            await self.diagnose(
                resource,
                outcome.attempts or (outcome.chosen,),
                status=analysis.retrieval_status,
                correlation_id=correlation_id,
            )
            if self.diagnose is not None
            else None
        )
        return replace(
            analysis,
            attempts=outcome.attempts,
            skipped_adapters=outcome.skipped,
            stop_reason=outcome.stop_reason,
            diagnosis=diagnosis,
        )

    def _hold(self, host: str) -> AbstractAsyncContextManager[None]:
        if self.rate_limiter is None:
            return nullcontext()
        return self.rate_limiter.hold(host)

    def interpret(
        self,
        resource: RobotsResourceRef,
        execution: AdapterExecution,
        options: AnalysisOptions,
        *,
        correlation_id: str = "",
    ) -> OriginAnalysis:
        """Derive every conclusion from one execution. Delegates, keeps no state."""
        return interpret_execution(resource, execution, options, correlation_id=correlation_id)


# --------------------------------------------------------------------------- #


def interpret_execution(
    resource: RobotsResourceRef,
    execution: AdapterExecution,
    options: AnalysisOptions,
    *,
    correlation_id: str = "",
) -> OriginAnalysis:
    """Derive every conclusion from one execution, without any I/O.

    A free function rather than only a method, because a stored attempt can be
    reinterpreted — a new parser version, a new probe path, a different profile
    — straight from the evidence store. That is the whole reason the evidence is
    immutable, and the caller doing it has no adapter and no clock to hand:
    making it build one it never uses would be a lie about what the work needs.
    """
    policy_status = effective_policy(execution.status, execution.http_status)
    parse = _parse_if_usable(resource, execution)
    agents = tuple(_assess(parse, token, options, policy_status) for token in options.agents)
    rules = analyse_rules(parse, profile=options.profile) if parse is not None else None
    extensions = read_extensions(parse) if parse is not None else None
    bots = (
        tuple(
            assess_bot(
                parse,
                bot,
                probe_paths=options.probe_paths,
                policy_status=policy_status,
                compare_profiles=options.compare_profiles,
            )
            for bot in options.catalogue.entries
        )
        if options.catalogue is not None
        else ()
    )
    split = profile_disagreement_warning(bots)
    content_validity = execution.validation.validity if execution.validation else None
    summary = RuleSummary(
        content_validity=content_validity,
        own=assess_own_agent(parse, options.user_agent, profile=options.profile),
        counts=file_counts(parse) if parse is not None else None,
    )
    return OriginAnalysis(
        resource=resource,
        execution=execution,
        retrieval_status=execution.status,
        policy_status=policy_status,
        content_validity=content_validity,
        parse=parse,
        agents=agents,
        rules=rules,
        summary=summary,
        bots=bots,
        extensions=extensions,
        analysis_warnings=(
            *(rules.warnings if rules else ()),
            *(extensions.warnings if extensions else ()),
            *((split,) if split else ()),
        ),
        correlation_id=correlation_id,
        notes=resource.notes,
    )


# --------------------------------------------------------------------------- #


def _parse_if_usable(resource: RobotsResourceRef, execution: AdapterExecution) -> ParseResult | None:
    """Parse the body, or return ``None`` when there is nothing to parse.

    ``None`` is a load-bearing answer: it is what makes
    :attr:`OriginAnalysis.readable` false and every verdict ``UNKNOWN``. Parsing
    an HTML challenge page would produce a ``ParseResult`` with no rules, which
    reads exactly like a permissive robots.txt — the single most dangerous
    thing this system could get wrong.
    """
    if execution.body is None or execution.validation is None:
        return None
    if execution.validation.validity not in _PARSEABLE:
        return None
    return parse_robots(
        execution.body.content,
        declared_charset=execution.validation.declared_charset,
        truncated=execution.body.truncated,
        origin_host=resource.origin.host,
    )


_PARSEABLE: frozenset[ContentValidity] = frozenset(
    {
        ContentValidity.VALID_ROBOTS,
        ContentValidity.EMPTY,
        ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE,
    }
)


def _assess(
    parse: ParseResult | None,
    token: str,
    options: AnalysisOptions,
    policy_status: EffectivePolicyStatus,
) -> AgentAssessment:
    if parse is None:
        return AgentAssessment(
            token=token,
            selection=GroupSelection(
                token=token.strip().lower(),
                source=GroupSource.NONE,
                groups=(),
                rules=(),
                matched_token=None,
                profile=options.profile,
            ),
            verdict=verdict_without_rules(policy_status),
            matches=(),
            crawl_delay_seconds=None,
            named_in_file=False,
        )

    selection = select_group(parse, token, profile=options.profile)
    matches = tuple(_match(selection, path) for path in options.probe_paths)
    return AgentAssessment(
        token=token,
        selection=selection,
        verdict=verdict_across(matches),
        matches=matches,
        crawl_delay_seconds=first_crawl_delay(selection),
        named_in_file=selection.source is GroupSource.NAMED,
    )


def _match(selection: GroupSelection, probe: str) -> RuleMatch:
    path, separator, query = probe.partition("?")
    return match_path(selection, path, query if separator else "")
