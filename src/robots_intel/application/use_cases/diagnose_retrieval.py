"""Diagnose one origin's retrieval: gather what I/O is allowed, then the pure diagnosis.

CF-45 in ``docs/AUDIT.md``, reimplemented from
``cloudflare-master-agent/src/robots/diagnosis.js`` (``diagnoseRetrieval``,
``PROBE_KINDS``), and the wiring the Stage 6 sub-stages left open (PROGRESS
open issue 24).

The order, and the one rule in it:

1. The attempts the ladder already made become an ``Observation`` — the plain
   client's answer on one side, the browser's on the other. **No request is
   made for this step**; every byte read here was already received.
2. The active probe runs **only after a status that means no HTTP answer
   arrived** — ``should_probe``, an allow-list of four statuses. After a 403, a
   challenge or a 404 the origin has already answered, and a probe would be
   traffic it did not invite. The decision is recorded either way.
3. The IP-information lookup, when a provider is configured, asks about this
   system's own address — never the origin's.
4. ``domain.diagnostics.orchestrator.diagnose`` runs every module and names a
   cause; the planner proposes what may be done next; each recognised defect
   gets a patch proposal for a human.

Nothing here changes the retrieval result. A diagnosis explains an outcome; it
never turns ``unknown`` into an answer.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from robots_intel.application.ports.ip import IpIntelligence
from robots_intel.application.ports.probe import NetworkProbe, ProbeRequest, ProbeResult
from robots_intel.application.ports.retrieval import AdapterExecution
from robots_intel.application.ports.system import Clock
from robots_intel.domain.diagnostics.challenges import classify_challenge
from robots_intel.domain.diagnostics.defects import PatchProposal, propose_patch
from robots_intel.domain.diagnostics.ip import IpReport, ip_basics, ip_findings
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.network import should_probe
from robots_intel.domain.diagnostics.observation import (
    Observation,
    RedirectHop,
    ResponseObservation,
    excerpt,
)
from robots_intel.domain.diagnostics.orchestrator import Diagnosis, diagnose
from robots_intel.domain.diagnostics.probe import ProbeEvidence
from robots_intel.domain.diagnostics.recovery import Authorization, RecoveryPlan, plan_recovery
from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.domain.status import ESCALATABLE_STATUSES, AdapterName, RetrievalStatus

__all__ = [
    "BROWSER_ADAPTERS",
    "DiagnoseRetrieval",
    "DiagnosisOptions",
    "RetrievalDiagnosis",
    "observation_from_attempts",
    "probe_evidence",
]

BROWSER_ADAPTERS = frozenset({AdapterName.PLAYWRIGHT, AdapterName.CAMOUFOX})

_HTTPS_PORT = 443
_HTTP_PORT = 80


@dataclass(frozen=True, slots=True)
class DiagnosisOptions:
    network_probe: bool = True
    """Allow the probe after a no-answer status. The rule still decides when."""
    probe_timeout_seconds: float = 5.0
    egress_ip: str | None = None
    """This system's public address, as the operator configured it. Never discovered."""
    authorization: Authorization = field(default_factory=Authorization)


@dataclass(frozen=True, slots=True)
class RetrievalDiagnosis:
    """The diagnosis, the plan and the patch proposals for one origin."""

    diagnosis: Diagnosis
    plan: RecoveryPlan | None
    patches: tuple[PatchProposal, ...] = ()
    ip: IpReport | None = None
    probe_ran: bool = False


def _response(execution: AdapterExecution) -> ResponseObservation:
    error = execution.error_class
    if execution.error_detail:
        error = f"{error}: {execution.error_detail}" if error else execution.error_detail
    body = execution.body
    return ResponseObservation(
        source=execution.adapter.value,
        status=execution.http_status,
        headers=execution.headers,
        body=excerpt(body.content) if body is not None else "",
        error=error,
        redirect_hops=tuple(RedirectHop(hop.status, hop.location or "") for hop in execution.redirect_chain),
        elapsed_ms=execution.timing.total_ms,
        interrupted=execution.http_status is not None and execution.status in ESCALATABLE_STATUSES,
        body_bytes=(body.declared_length or body.length) if body is not None else None,
    )


def observation_from_attempts(url: str, attempts: tuple[AdapterExecution, ...]) -> Observation:
    """The last plain-client attempt and the last browser attempt, as one observation.

    Two sides rather than the last attempt alone: when the ladder escalated,
    the plain client's answer is the evidence for why, and a plain client and
    a browser answered differently is itself a finding (CF-27).
    """
    if not attempts:
        msg = "a diagnosis needs at least one attempt"
        raise ValueError(msg)
    plain = [a for a in attempts if a.adapter not in BROWSER_ADAPTERS]
    browser = [a for a in attempts if a.adapter in BROWSER_ADAPTERS]
    return Observation(
        url=url,
        http=_response(plain[-1]) if plain else None,
        browser=_response(browser[-1]) if browser else None,
    )


def probe_evidence(result: ProbeResult, *, use_tls: bool) -> ProbeEvidence:
    """The port's result, reduced to what the domain needs."""
    stages = (result.dns, result.tcp, result.tls)
    error = next((stage.error for stage in stages if stage is not None and stage.error), None)
    reached = result.reached
    return ProbeEvidence(
        host=result.host,
        port=result.port,
        reached="tls"
        if reached == "tls"
        else "tcp"
        if reached == "tcp"
        else "dns"
        if reached == "dns"
        else "nothing",
        failure=result.failure,
        error=error,
        tls_attempted=use_tls,
        tls_verified=result.tls.verified if result.tls is not None else None,
    )


@dataclass(slots=True)
class DiagnoseRetrieval:
    clock: Clock
    probe: NetworkProbe | None = None
    ip_intelligence: IpIntelligence | None = None
    options: DiagnosisOptions = field(default_factory=DiagnosisOptions)

    async def __call__(
        self,
        resource: RobotsResourceRef,
        attempts: tuple[AdapterExecution, ...],
        *,
        status: RetrievalStatus,
        attempt: int = 1,
        correlation_id: str = "",
    ) -> RetrievalDiagnosis:
        observation = observation_from_attempts(resource.url, attempts)
        evidence, skip_reason = await self._probe(resource, status, correlation_id=correlation_id)
        report, found, ip_skip = await self._ip(observation)
        diagnosis = diagnose(
            observation,
            status=status,
            now=self.clock.now(),
            probe=evidence,
            probe_skipped_because=skip_reason,
            ip_findings=found,
            ip_skipped_because=ip_skip,
            attempt=attempt,
        )
        plan = (
            plan_recovery(
                diagnosis.root_cause,
                url=resource.url,
                authorization=self.options.authorization,
                rate_limit=diagnosis.rate_limit,
                attempt=attempt,
            )
            if diagnosis.root_cause is not None
            else None
        )
        patches = tuple(propose_patch(found_defect.defect) for found_defect in diagnosis.defects)
        return RetrievalDiagnosis(diagnosis, plan, patches, report, probe_ran=evidence is not None)

    async def _probe(
        self, resource: RobotsResourceRef, status: RetrievalStatus, *, correlation_id: str
    ) -> tuple[ProbeEvidence | None, str]:
        if not should_probe(status):
            return None, (
                f"{status.value} is not a no-answer status; the origin already answered or was "
                "never asked, so a probe would be uninvited traffic"
            )
        if self.probe is None:
            return None, "no network probe is configured"
        if not self.options.network_probe:
            return None, "the network probe is disabled by configuration"
        origin = resource.origin
        use_tls = origin.scheme == "https"
        port = origin.port or (_HTTPS_PORT if use_tls else _HTTP_PORT)
        result = await self.probe.probe(
            ProbeRequest(
                host=origin.host,
                port=port,
                use_tls=use_tls,
                timeout_seconds=self.options.probe_timeout_seconds,
                correlation_id=correlation_id,
            )
        )
        return probe_evidence(result, use_tls=use_tls), ""

    async def _ip(self, observation: Observation) -> tuple[IpReport | None, tuple[Finding, ...] | None, str]:
        if self.ip_intelligence is None:
            return None, None, "no IP-information provider is configured"
        provider = self.ip_intelligence.provider
        address = ip_basics(self.options.egress_ip).ip
        if address is None:
            report = IpReport(ip=None, provider=provider)
        elif ip_basics(address).private:
            report = IpReport(
                ip=address,
                provider=provider,
                source="configured",
                lookup_error="private address: not looked up",
            )
        else:
            lookup = await self.ip_intelligence.lookup(address)
            report = IpReport(
                ip=address,
                provider=provider,
                source=lookup.source,
                lookup_error=lookup.error,
                record=lookup.record,
                cached=lookup.cached,
            )
        challenge = classify_challenge(observation)
        geographic = challenge.error_code == "1009" or any(
            finding.code == "geographic_restriction" for finding in challenge.findings
        )
        return report, ip_findings(report, geographic_restriction=geographic), ""
