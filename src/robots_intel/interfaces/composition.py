"""The composition root.

The one place that builds concrete objects and hands them to everything else.
Nothing below ``interfaces`` constructs an adapter, reads the environment or
reaches for a module-level singleton — that is what makes a use case testable
with a fake and what the legacy system's module-level caches and two
independent schedulers (``docs/AUDIT.md`` R-02, R-13) cost it.

Built once per process by the API's lifespan and by the CLI, and closed on the
way out.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from robots_intel.application.ports.ip import IpIntelligence
from robots_intel.application.ports.jobs import JobType
from robots_intel.application.ports.retrieval import RetrievalAdapter
from robots_intel.application.ports.sources import HistorySource, HostDiscoverySource
from robots_intel.application.use_cases.adapter_status import ReportAdapters
from robots_intel.application.use_cases.analyse_origin import AnalyseOrigin, AnalysisOptions
from robots_intel.application.use_cases.analyse_run import AnalyseRun
from robots_intel.application.use_cases.check_egress import CheckEgress
from robots_intel.application.use_cases.collect_history import CollectHistory, HistoryOptions
from robots_intel.application.use_cases.diagnose_retrieval import DiagnoseRetrieval, DiagnosisOptions
from robots_intel.application.use_cases.discover_hosts import DiscoverHosts, DiscoveryOptions
from robots_intel.application.use_cases.export_run import ExportRun
from robots_intel.application.use_cases.history_changes import ExplainHistory
from robots_intel.application.use_cases.job_worker import JobWorker
from robots_intel.application.use_cases.queued_run import AnalyseQueuedOrigin, EnqueueRun, FinishRunWhenDone
from robots_intel.application.use_cases.reanalyse_origin import ReanalyseOrigin
from robots_intel.application.use_cases.report_diagnosis import ReportDiagnosis
from robots_intel.application.use_cases.retrieve_robots import AdapterLadder
from robots_intel.application.use_cases.run_control import CancelRun, ResumeRun, StartRun, ValidateInputs
from robots_intel.application.use_cases.stored_results import StoredResults
from robots_intel.config import Settings
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import AdapterName, ParserProfile
from robots_intel.infrastructure.bots.catalogue import load_catalogue
from robots_intel.infrastructure.discovery.client import EvidenceClient
from robots_intel.infrastructure.discovery.sources import (
    CertificateTransparencySource,
    CommonCrawlIndexSource,
)
from robots_intel.infrastructure.history.requests import check_archive_request
from robots_intel.infrastructure.history.sources import CommonCrawlHistorySource, WaybackHistorySource
from robots_intel.infrastructure.network.interfaces import SystemNetworkInterfaces
from robots_intel.infrastructure.network.ip_intel import (
    HttpIpIntelligence,
    MockIpIntelligence,
    NoIpIntelligence,
)
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.probe import SocketNetworkProbe
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.observability.logging import configure_logging, get_logger
from robots_intel.infrastructure.observability.metrics import MetricsPort, build_metrics
from robots_intel.infrastructure.persistence.engine import (
    create_engine,
    create_session_factory,
    ping,
)
from robots_intel.infrastructure.persistence.jobs import SqlJobQueue, backoff_delay
from robots_intel.infrastructure.persistence.schema_version import (
    SchemaVersion,
    read_schema_version,
)
from robots_intel.infrastructure.persistence.statistics import SqlStatistics
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from robots_intel.infrastructure.retrieval.browser import (
    BrowserEngine,
    BrowserRetrievalAdapter,
    ChromiumEngine,
)
from robots_intel.infrastructure.retrieval.camoufox import CamoufoxEngine
from robots_intel.infrastructure.retrieval.curl import CurlCffiRetrievalAdapter
from robots_intel.infrastructure.retrieval.http import HttpRetrievalAdapter
from robots_intel.infrastructure.system import (
    PrefixedIdGenerator,
    SystemClock,
    TokenBucketRateLimiter,
    worker_name,
)

__all__ = ["Container", "Readiness", "build_container"]


@dataclass(frozen=True, slots=True)
class Readiness:
    """What ``/readyz`` reports, and why each field is separate.

    ``ready`` covers only what this process needs in order to answer requests
    correctly: the database is reachable and its schema matches the code. A
    missing job *worker* does not make the API unready — reads still answer
    truthfully — but it does mean no run will progress, so it is reported and
    warned about rather than folded into one boolean. Collapsing these would
    hide a stalled fleet behind a green check.
    """

    database: bool
    schema: SchemaVersion
    queue_readable: bool
    job_worker: bool
    stale_leases: int
    warnings: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return self.database and self.schema.at_head and self.queue_readable


@dataclass(slots=True)
class Container:
    """Everything a request handler or a worker is given."""

    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    jobs: SqlJobQueue
    metrics: MetricsPort
    clock: SystemClock
    ids: PrefixedIdGenerator
    rate_limiter: TokenBucketRateLimiter
    ssrf: SsrfGuard
    policy: RobotsOnlyPolicy
    worker_running: bool = False
    """Set by the worker loop when it starts. False here means this process
    serves the API only, which is a valid deployment and is reported as such."""
    _adapters: list[RetrievalAdapter] = field(default_factory=list, repr=False)
    _ladder: AdapterLadder | None = field(default=None, repr=False)
    _ladders: dict[tuple[AdapterName, ...], AdapterLadder] = field(default_factory=dict, repr=False)
    """Per-run rung selections (ADR 0029), one ladder each, sharing the rungs in ``_adapters``."""
    _ip_intelligence: IpIntelligence | None = field(default=None, repr=False)
    _evidence_client: EvidenceClient | None = field(default=None, repr=False)
    _history_client: EvidenceClient | None = field(default=None, repr=False)
    _catalogue: BotCatalogue | None = field(default=None, repr=False)
    _adapter_report: ReportAdapters | None = field(default=None, repr=False)
    _egress: CheckEgress | None = field(default=None, repr=False)
    """One instance, so its health-check lock is shared by every request."""
    _browser_slots: asyncio.Semaphore | None = field(default=None, repr=False)
    """One semaphore for every browser rung, sized by ``retrieval.browser_concurrency``."""

    def __post_init__(self) -> None:
        if self._browser_slots is None:
            self._browser_slots = asyncio.Semaphore(self.settings.retrieval.browser_concurrency)

    def unit_of_work(self) -> SqlUnitOfWork:
        """A fresh transaction. One per request or per job, never shared."""
        return SqlUnitOfWork(self.session_factory, self.clock)

    def retrieval_policy(self) -> RobotsOnlyPolicy:
        """A per-attempt policy instance.

        The policy records its approvals and refusals as evidence, so a shared
        instance would mix one origin's decisions into another's record.
        """
        return RobotsOnlyPolicy(
            max_redirects=self.settings.retrieval.max_redirects,
            allow_archives=self.settings.history.enabled,
        )

    def ssrf_guard(self) -> SsrfGuard:
        """A per-attempt SSRF guard, for the same two reasons as the policy.

        It records every address decision as that attempt's evidence, and the
        list is unbounded: one shared guard across a run of fifty thousand
        origins would accumulate a decision per resolved address for the whole
        run and attribute them all to whichever origin asked last.
        """
        return SsrfGuard(allow_private=self.settings.retrieval.allow_private_addresses)

    def network_probe(self) -> SocketNetworkProbe:
        """The active probe (CF-08). One per container; it holds no connection.

        Takes a fresh guard per probe for the same reason the adapters do, so a
        probe cannot reach an address a fetch could not. ``extra_ca_file`` is
        not wired to settings and never will be: the only caller that passes
        one is the TLS fixture matrix (ADR 0011), and a deployment has no way
        to add a trust anchor here — which is CF-13's whole point.
        """
        return SocketNetworkProbe(guard=self.ssrf_guard())

    def retrieval_adapter(self) -> HttpRetrievalAdapter:
        """The default rung, and the only one that is always present.

        One adapter per container, holding one connection pool. The policy and
        the guard are passed as factories rather than instances, which is how
        an adapter gets a fresh one per attempt without knowing where they come
        from.
        """
        for existing in self._adapters:
            if isinstance(existing, HttpRetrievalAdapter):
                return existing
        adapter = HttpRetrievalAdapter(
            policy_factory=self.retrieval_policy,
            ssrf_factory=self.ssrf_guard,
            clock=self.clock,
            rate_limiter=self.rate_limiter,
        )
        self._adapters.append(adapter)
        return adapter

    def retrieval_ladder(self) -> AdapterLadder:
        """The rungs this configuration enables, in escalation order.

        All four by default (ADR 0036). Each past the first is an optional
        dependency and two of them are browsers, so a minimal install still
        works: the ladder skips a rung that is missing or will not start, and
        records why. The order is ``AdapterName``'s own: cheapest and plainest
        first.

        The adapters are built here rather than in ``AdapterLadder``, which
        owns none of them: the ladder decides when to take the next rung and
        nothing else.
        """
        if self._ladder is not None:
            return self._ladder
        self._ladder = AdapterLadder([self._rung(name) for name in self.configured_adapters()])
        return self._ladder

    def ladder_for(self, names: tuple[AdapterName, ...]) -> AdapterLadder:
        """The ladder for a run's own rung selection, in the order chosen (ADR 0029).

        Any rung may be chosen, enabled in the configuration or not: the configuration only sets
        the default. What a rung may do is unchanged by choosing it: every request still passes
        the one policy, SSRF guard and rate limiter, a browser still aborts everything but the
        robots.txt and serves only the hosts its configuration allows (``camoufox_allow_list``),
        and the ladder still escalates only past a no-answer status (``may_escalate``).
        """
        if not names or len(set(names)) != len(names):
            msg = f"a rung selection must be non-empty and without repeats: {names!r}"
            raise ConfigurationError(msg)
        if names == self.configured_adapters():
            return self.retrieval_ladder()
        ladder = self._ladders.get(names)
        if ladder is None:
            ladder = AdapterLadder([self._rung(name) for name in names])
            self._ladders[names] = ladder
        return ladder

    def _rung(self, name: AdapterName) -> RetrievalAdapter:
        """One adapter per rung per container, built on first use and closed by ``aclose``."""
        for existing in self._adapters:
            if existing.name is name:
                return existing
        if name is AdapterName.HTTP:
            return self.retrieval_adapter()
        retrieval = self.settings.retrieval
        adapter: RetrievalAdapter
        if name is AdapterName.CURL_CFFI:
            adapter = CurlCffiRetrievalAdapter(
                policy_factory=self.retrieval_policy,
                ssrf_factory=self.ssrf_guard,
                clock=self.clock,
                rate_limiter=self.rate_limiter,
                impersonate=retrieval.curl_cffi_profile,
            )
        elif name is AdapterName.PLAYWRIGHT:
            adapter = self._chromium_adapter()
        else:
            adapter = self._camoufox_adapter()
        self._adapters.append(adapter)
        return adapter

    def browser_adapters(self) -> tuple[BrowserRetrievalAdapter, BrowserRetrievalAdapter]:
        """The two browser rungs, built from settings, in ladder order: Playwright, then Camoufox.

        New, unregistered instances: the caller closes them. ``retrieval_adapter``'s cached rungs
        and ``all_adapters`` are built by the same two methods, so they cannot differ.
        """
        return self._chromium_adapter(), self._camoufox_adapter()

    def _chromium_adapter(self) -> BrowserRetrievalAdapter:
        retrieval = self.settings.retrieval
        engine = ChromiumEngine(
            headless=retrieval.browser_headless,
            launch_timeout_seconds=retrieval.browser_launch_timeout_seconds,
        )
        return self._browser_adapter(engine, retrieval.browser_allow_list)

    def _camoufox_adapter(self) -> BrowserRetrievalAdapter:
        retrieval = self.settings.retrieval
        engine = CamoufoxEngine(
            headless=retrieval.browser_headless,
            executable=retrieval.camoufox_executable,
            launch_timeout_seconds=retrieval.browser_launch_timeout_seconds,
        )
        # ``None`` (any public host) only when the operator's settings say so (CF-29, ADR 0036).
        allowed = retrieval.camoufox_allow_list
        return self._browser_adapter(engine, allowed, any_public_host=allowed is None)

    def _browser_adapter(
        self, engine: BrowserEngine, allowed_hosts: frozenset[str] | None, *, any_public_host: bool = False
    ) -> BrowserRetrievalAdapter:
        retrieval = self.settings.retrieval
        directory = retrieval.browser_diagnostics_dir
        return BrowserRetrievalAdapter(
            policy_factory=self.retrieval_policy,
            ssrf_factory=self.ssrf_guard,
            clock=self.clock,
            rate_limiter=self.rate_limiter,
            engine=engine,
            allowed_hosts=allowed_hosts,
            any_public_host=any_public_host,
            browser_slots=self._browser_slots,
            launch_retry_seconds=retrieval.browser_launch_retry_seconds,
            diagnostics_dir=Path(directory) if directory else None,
        )

    def ip_intelligence(self) -> IpIntelligence:
        """The configured IP-information provider (CF-44). ``none`` by default."""
        if self._ip_intelligence is None:
            diagnostics = self.settings.diagnostics
            provider: IpIntelligence
            if diagnostics.ip_intel_provider == "mock" and diagnostics.ip_intel_mock_file:
                provider = MockIpIntelligence(Path(diagnostics.ip_intel_mock_file))
            elif diagnostics.ip_intel_provider == "http" and diagnostics.ip_intel_url_template:
                provider = HttpIpIntelligence(
                    url_template=diagnostics.ip_intel_url_template,
                    clock=self.clock,
                    token=diagnostics.ip_intel_token,
                    timeout_seconds=diagnostics.ip_intel_timeout_seconds,
                    cache_seconds=float(diagnostics.ip_intel_cache_seconds),
                    user_agent=self.settings.retrieval.user_agent,
                )
            else:
                provider = NoIpIntelligence()
            self._ip_intelligence = provider
        return self._ip_intelligence

    def check_egress(self) -> CheckEgress:
        """The egress-region check (ADR 0030). One instance, so its short cache is shared."""
        if self._egress is None:
            egress = self.settings.egress
            self._egress = CheckEgress(
                interfaces=SystemNetworkInterfaces(),
                ip_intelligence=self.ip_intelligence(),
                clock=self.clock,
                required_country=egress.required_country,
                require_tunnel=egress.require_tunnel,
                egress_ip=self.settings.diagnostics.egress_ip,
                cache_seconds=egress.check_cache_seconds,
            )
        return self._egress

    def diagnose_retrieval(self) -> DiagnoseRetrieval | None:
        """The Master Agent, wired (Stage 6e). ``None`` when diagnostics are off."""
        diagnostics = self.settings.diagnostics
        if not diagnostics.enabled:
            return None
        return DiagnoseRetrieval(
            clock=self.clock,
            probe=self.network_probe(),
            ip_intelligence=self.ip_intelligence(),
            options=DiagnosisOptions(
                network_probe=diagnostics.network_probe,
                probe_timeout_seconds=diagnostics.probe_timeout_seconds,
                egress_ip=diagnostics.egress_ip,
                authorization=diagnostics.authorization,
            ),
        )

    def report_diagnosis(self) -> ReportDiagnosis:
        """The on-demand diagnosis report (CF-43): recomputed from stored attempts."""
        return ReportDiagnosis(
            unit_of_work=self.unit_of_work,
            authorization=self.settings.diagnostics.authorization,
        )

    def analyse_run(self) -> AnalyseRun:
        return AnalyseRun(
            analyse_origin=AnalyseOrigin(
                ladder=self.retrieval_ladder(),
                ladders=self.ladder_for,
                clock=self.clock,
                rate_limiter=self.rate_limiter,
                diagnose=self.diagnose_retrieval(),
            ),
            unit_of_work=self.unit_of_work,
            clock=self.clock,
            ids=self.ids,
            discovery=self.discovery_options(),
            discover_hosts=DiscoverHosts(self.discovery_sources()),
            history=self.history_options(),
            collect_history=self.collect_history(),
        )

    # -- the queued path (Stage 9a, ADR 0021) --------------------------- #

    def enqueue_run(self) -> EnqueueRun:
        return EnqueueRun(runs=self.analyse_run(), jobs=self.jobs, clock=self.clock, ids=self.ids)

    def job_worker(self, *, owner: str | None = None) -> JobWorker:
        """The worker that runs queued origins, sized by ``retrieval.global_concurrency``.

        Every job still goes through the one rate limiter, the one SSRF guard
        and the same ladder; the worker adds concurrency *across* hosts, never
        more than one request in flight per host (``hold``).
        """
        runs = self.analyse_run()
        return JobWorker(
            queue=self.jobs,
            handlers={
                JobType.RETRIEVE_ROBOTS: AnalyseQueuedOrigin(
                    runs=runs,
                    clock=self.clock,
                    catalogue=self.bot_catalogue(),
                    rate_limiter=self.rate_limiter,
                    breaker_defer_seconds=self.rate_limiter.breaker_seconds,
                    jobs=self.jobs,
                    egress=self.check_egress() if self.check_egress().enabled else None,
                    egress_retry_seconds=self.settings.egress.retry_seconds,
                )
            },
            clock=self.clock,
            owner=owner or worker_name(),
            retry_delay=backoff_delay,
            concurrency=self.settings.retrieval.global_concurrency,
            after_job=FinishRunWhenDone(runs=runs, jobs=self.jobs, clock=self.clock),
        )

    # -- the API's use cases (Stage 9b, ADR 0022) ------------------------ #

    def statistics(self) -> SqlStatistics:
        """Read-only aggregates for the dashboard (ADR 0028). Never writes, never makes a request."""
        return SqlStatistics(self.session_factory)

    def stored_results(self) -> StoredResults:
        """Stored runs and origins rebuilt from evidence. Never makes a request."""
        return StoredResults(
            self.unit_of_work,
            catalogue=self.bot_catalogue(),
            history_changes=self.explain_history(),
        )

    def export_run(self) -> ExportRun:
        """Build and record a run's export from storage (Stage 9c). Never makes a request."""
        from robots_intel.infrastructure.reporting.exports import writers  # noqa: PLC0415

        return ExportRun(
            stored=self.stored_results(),
            unit_of_work=self.unit_of_work,
            writers=writers(Path(self.settings.analysis.export_dir)),
            clock=self.clock,
            ids=self.ids,
        )

    def reanalyse_origin(self) -> ReanalyseOrigin:
        return ReanalyseOrigin(stored=self.stored_results(), unit_of_work=self.unit_of_work)

    def validate_inputs(self) -> ValidateInputs:
        return ValidateInputs(max_rows=self.settings.analysis.max_input_rows)

    def configured_adapters(self) -> tuple[AdapterName, ...]:
        retrieval = self.settings.retrieval
        names = [AdapterName.HTTP]
        for name, on in (
            (AdapterName.CURL_CFFI, retrieval.enable_curl_cffi),
            (AdapterName.PLAYWRIGHT, retrieval.enable_playwright),
            (AdapterName.CAMOUFOX, retrieval.enable_camoufox),
        ):
            if on:
                names.append(name)
        return tuple(names)

    def start_run(self) -> StartRun:
        def options(profile: ParserProfile | None, probes: tuple[str, ...] | None) -> AnalysisOptions:
            return self.analysis_options(profile=profile, probe_paths=probes)

        return StartRun(
            validate=self.validate_inputs(),
            enqueue=self.enqueue_run(),
            options=options,
            configured_adapters=self.configured_adapters(),
            discovery=self.discovery_options(),
            history=self.history_options(),
            egress=self.check_egress(),
        )

    def cancel_run(self) -> CancelRun:
        return CancelRun(runs=self.analyse_run(), jobs=self.jobs, clock=self.clock)

    def resume_run(self) -> ResumeRun:
        return ResumeRun(runs=self.analyse_run(), jobs=self.jobs, clock=self.clock)

    async def all_adapters(self) -> list[RetrievalAdapter]:
        """Every rung, constructed for an availability report and never asked to fetch.

        Separate instances from the ladder's, closed by the caller: reporting on
        a rung this configuration does not enable must not enable it.
        """
        retrieval = self.settings.retrieval
        return [
            HttpRetrievalAdapter(
                policy_factory=self.retrieval_policy,
                ssrf_factory=self.ssrf_guard,
                clock=self.clock,
                rate_limiter=self.rate_limiter,
            ),
            CurlCffiRetrievalAdapter(
                policy_factory=self.retrieval_policy,
                ssrf_factory=self.ssrf_guard,
                clock=self.clock,
                rate_limiter=self.rate_limiter,
                impersonate=retrieval.curl_cffi_profile,
            ),
            *self.browser_adapters(),
        ]

    def report_adapters(self) -> ReportAdapters:
        if self._adapter_report is None:
            self._adapter_report = ReportAdapters(
                build=self.all_adapters,
                enabled=dict.fromkeys(self.configured_adapters(), True),
            )
        return self._adapter_report

    def evidence_client(self) -> EvidenceClient:
        """The one client for third-party discovery evidence (Stage 7b, ADR 0016)."""
        if self._evidence_client is None:
            discovery = self.settings.discovery
            self._evidence_client = EvidenceClient(
                clock=self.clock,
                rate_limiter=self.rate_limiter,
                user_agent=self.settings.retrieval.user_agent,
                timeout_seconds=discovery.evidence_timeout_seconds,
                cache_seconds=discovery.evidence_cache_seconds,
            )
        return self._evidence_client

    def discovery_sources(self) -> tuple[HostDiscoverySource, ...]:
        """Both built sources. Which ones a run asks is ``DiscoveryOptions``' decision."""
        client = self.evidence_client()
        return (
            CertificateTransparencySource(client),
            CommonCrawlIndexSource(client, max_captures=self.settings.discovery.common_crawl_max_captures),
        )

    def history_client(self) -> EvidenceClient:
        """The one client for archive history (Stage 7c, ADR 0017): archive allow-list, redirects checked."""
        if self._history_client is None:
            history = self.settings.history
            self._history_client = EvidenceClient(
                clock=self.clock,
                rate_limiter=self.rate_limiter,
                user_agent=self.settings.retrieval.user_agent,
                timeout_seconds=history.archive_timeout_seconds,
                cache_seconds=history.archive_cache_seconds,
                check=check_archive_request,
                max_redirects=3,
            )
        return self._history_client

    def history_sources(self) -> tuple[HistorySource, ...]:
        """Both archives. Which ones are asked is ``HistoryOptions``' decision."""
        client = self.history_client()
        return (
            WaybackHistorySource(client),
            CommonCrawlHistorySource(client, collections=self.settings.history.common_crawl_collections),
        )

    def history_options(self) -> HistoryOptions:
        history = self.settings.history
        return HistoryOptions(
            enabled=history.enabled,
            wayback=history.wayback,
            common_crawl=history.common_crawl,
            max_snapshots=history.max_snapshots,
        )

    def collect_history(self) -> CollectHistory:
        return CollectHistory(self.history_sources())

    def explain_history(self, *, agents: tuple[str, ...] = ("*",)) -> ExplainHistory:
        """Diffs and timelines from storage only (ADR 0018), with the configured probe paths and profile."""
        options = self.analysis_options(agents=agents)
        return ExplainHistory(
            self.unit_of_work, tokens=agents, probe_paths=options.probe_paths, profile=options.profile
        )

    def discovery_options(self) -> DiscoveryOptions:
        """Discovery from evidence already held (Stage 7a), from configuration."""
        discovery = self.settings.discovery
        return DiscoveryOptions(
            enabled=discovery.enabled,
            scheme_variant=discovery.include_http_variant,
            www_variant=discovery.include_www_variant,
            default_port_variant=discovery.include_port_variant,
            analyse_threshold=discovery.analyse_threshold,
            max_hosts_per_origin=discovery.max_hosts_per_origin,
            certificate_transparency=discovery.certificate_transparency,
            common_crawl_index=discovery.common_crawl_index,
        )

    def bot_catalogue(self) -> BotCatalogue:
        """Loaded once, strictly (ADR 0020): a bad catalogue refuses to start a run."""
        if self._catalogue is None:
            self._catalogue = load_catalogue(self.settings.analysis.bots_catalogue_path)
        return self._catalogue

    def analysis_options(
        self,
        *,
        agents: tuple[str, ...] = ("*",),
        probe_paths: tuple[str, ...] | None = None,
        profile: ParserProfile | None = None,
    ) -> AnalysisOptions:
        """Options built from the configuration, with per-run overrides.

        The User-Agent, the timeout, the byte cap and the redirect limit always
        come from ``Settings``: they are policy, not a per-call choice, and a
        caller that could pass its own would be able to bypass the honest-UA
        check that ``config.py`` enforces at startup.
        """
        analysis = self.settings.analysis
        retrieval = self.settings.retrieval
        return AnalysisOptions(
            agents=agents,
            probe_paths=probe_paths if probe_paths is not None else analysis.probe_paths,
            profile=profile or ParserProfile(analysis.parser_profile),
            user_agent=retrieval.user_agent,
            timeout_seconds=retrieval.timeout_seconds,
            max_bytes=retrieval.max_bytes,
            max_redirects=retrieval.max_redirects,
            catalogue=self.bot_catalogue(),
            compare_profiles=analysis.report_profile_disagreements,
        )

    async def readiness(self) -> Readiness:
        """Checked on every call rather than cached: a stale green is worse
        than a slow answer, and the checks are two cheap queries."""
        database = await ping(self.engine)
        schema = await read_schema_version(self.engine)
        warnings = list(self.settings.startup_warnings())

        stale = 0
        queue_readable = False
        if database and schema.at_head:
            try:
                stale = await self.jobs.stale_lease_count(now=self.clock.now())
                queue_readable = True
            except Exception as error:
                # A database that claims to be at head but cannot answer a
                # query against a core table is not a database this process can
                # serve from. Reporting 503 is right; a 500 from /readyz is not.
                warnings.append(f"the job queue could not be read: {error.__class__.__name__}")

        if not database:
            warnings.append("the database is not reachable")
        elif not schema.at_head:
            warnings.append(schema.describe())
        if not self.worker_running:
            warnings.append(
                "no job worker is running in this process; runs will not progress unless a "
                "worker runs elsewhere"
            )
        if stale:
            warnings.append(f"{stale} job lease(s) have expired: a worker stopped mid-job")

        return Readiness(
            database=database,
            schema=schema,
            queue_readable=queue_readable,
            job_worker=self.worker_running,
            stale_leases=stale,
            warnings=tuple(warnings),
        )

    async def schema_at_head(self) -> bool:
        """Whether the database is reachable and migrated, so a worker can start (Stage 9b)."""
        try:
            return (await read_schema_version(self.engine)).at_head
        except Exception:  # an unreachable database is "not at head", reported by /readyz
            return False

    async def aclose(self) -> None:
        for adapter in self._adapters:
            await adapter.aclose()
        self._adapters = []
        self._ladder = None
        self._ladders = {}
        if self._ip_intelligence is not None:
            await self._ip_intelligence.aclose()
            self._ip_intelligence = None
        if self._evidence_client is not None:
            await self._evidence_client.aclose()
            self._evidence_client = None
        if self._history_client is not None:
            await self._history_client.aclose()
            self._history_client = None
        await self.engine.dispose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()


def build_container(settings: Settings | None = None) -> Container:
    """Wire the process.

    Takes ``settings`` so a test can build a container without the environment;
    defaults to reading it, which is the only place that happens outside
    ``config.py`` itself.
    """
    resolved = settings or Settings()
    configure_logging(
        level=resolved.observability.log_level,
        log_format=resolved.observability.log_format,
    )
    logger = get_logger(__name__)

    engine = create_engine(resolved.database)
    session_factory = create_session_factory(engine)
    clock = SystemClock()

    container = Container(
        settings=resolved,
        engine=engine,
        session_factory=session_factory,
        jobs=SqlJobQueue(session_factory),
        metrics=build_metrics(enabled=resolved.observability.metrics_enabled),
        clock=clock,
        ids=PrefixedIdGenerator(),
        rate_limiter=TokenBucketRateLimiter(
            requests_per_second=resolved.retrieval.requests_per_second_per_host,
            clock=clock,
        ),
        ssrf=SsrfGuard(allow_private=resolved.retrieval.allow_private_addresses),
        policy=RobotsOnlyPolicy(
            max_redirects=resolved.retrieval.max_redirects,
            allow_archives=resolved.history.enabled,
        ),
    )

    for warning in resolved.startup_warnings():
        logger.warning("startup_warning", warning=warning)

    return container
