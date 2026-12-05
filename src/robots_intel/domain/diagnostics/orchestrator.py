"""Every diagnostic module, for one attempt, in one order, then the correlation.

CF-32 and CF-34 in ``docs/AUDIT.md``, reimplemented from
``cloudflare-master-agent/src/diagnostics/orchestrator.js`` (``runDiagnostics``,
``DIAGNOSTIC_VERSION``).

**What it runs.** The passive modules — providers, challenge, HTTP, headers,
the reported network error, rate limiting, JavaScript — read the observation
and nothing else. Evidence that needed I/O arrives already gathered, as
arguments: the probe's result (CF-45 decides elsewhere whether it may run) and
the IP-information findings (CF-44). This function makes no request and reads
no clock; ``now`` is given.

**The boundary (CF-34).** Every module's output is checked before it joins the
pool: each item a ``Finding``, from the module that claims it, with a code in
the shared form and the enums it should carry. A module that drifts fails here,
by name, rather than confusing the root-cause analysis three steps later.

**The version.** ``DIAGNOSTIC_VERSION`` is recorded on every diagnosis, so a
stored conclusion can be told apart from one the current rules would draw.
Bump it when a weight, a rule or a module changes what a diagnosis says.

Pure.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from robots_intel.domain.diagnostics.challenges import MODULE as CHALLENGE_MODULE
from robots_intel.domain.diagnostics.challenges import classify_challenge
from robots_intel.domain.diagnostics.defects import DefectEvidence, recognise_defects
from robots_intel.domain.diagnostics.http import MODULE as HTTP_MODULE
from robots_intel.domain.diagnostics.http import http_findings
from robots_intel.domain.diagnostics.http_headers import MODULE as HEADERS_MODULE
from robots_intel.domain.diagnostics.http_headers import header_findings
from robots_intel.domain.diagnostics.ip import MODULE as IP_MODULE
from robots_intel.domain.diagnostics.javascript import MODULE as JS_MODULE
from robots_intel.domain.diagnostics.javascript import JavaScriptDiagnosis, diagnose_javascript
from robots_intel.domain.diagnostics.models import (
    ChallengeDiagnosis,
    Finding,
    ProviderDiagnosis,
    RootCauseAnalysis,
)
from robots_intel.domain.diagnostics.network import MODULE as NETWORK_MODULE
from robots_intel.domain.diagnostics.network import diagnose_observed_errors
from robots_intel.domain.diagnostics.observation import Observation, validate_observation
from robots_intel.domain.diagnostics.probe import MODULE as PROBE_MODULE
from robots_intel.domain.diagnostics.probe import ProbeEvidence, probe_findings
from robots_intel.domain.diagnostics.providers import MODULE as PROVIDERS_MODULE
from robots_intel.domain.diagnostics.providers import detect_providers
from robots_intel.domain.diagnostics.rate_limit import MODULE as RATE_LIMIT_MODULE
from robots_intel.domain.diagnostics.rate_limit import RateLimitDiagnosis, analyse_rate_limit
from robots_intel.domain.diagnostics.rootcause import analyse_root_cause, explain_failure, is_failure
from robots_intel.domain.errors import FindingSchemaError
from robots_intel.domain.status import Confidence, EvidenceBasis, RetrievalStatus, Severity

__all__ = [
    "DIAGNOSTIC_VERSION",
    "MODULE_ORDER",
    "Diagnosis",
    "check_findings",
    "diagnose",
]

DIAGNOSTIC_VERSION: Final = "1.0.0"

MODULE_ORDER: Final[tuple[str, ...]] = (
    PROVIDERS_MODULE,
    CHALLENGE_MODULE,
    HTTP_MODULE,
    HEADERS_MODULE,
    NETWORK_MODULE,
    RATE_LIMIT_MODULE,
    JS_MODULE,
    PROBE_MODULE,
    IP_MODULE,
)
"""The order modules run in, and the order their findings appear in."""

CODE_FORM: Final = re.compile(r"^[a-z][a-z0-9_]{1,79}$")


def check_findings(module: str, items: tuple[object, ...]) -> tuple[Finding, ...]:
    """Admit one module's output, or raise :class:`FindingSchemaError` naming the module. CF-34."""
    admitted: list[Finding] = []
    for item in items:
        if not isinstance(item, Finding):
            raise FindingSchemaError(module, reason=f"{type(item).__name__} is not a Finding")
        problems = [
            f"module is {item.module!r}" if item.module != module else "",
            f"code {item.code!r} is not lower_snake_case" if not CODE_FORM.match(item.code) else "",
            "severity is not a Severity" if not isinstance(item.severity, Severity) else "",
            "confidence is not a Confidence" if not isinstance(item.confidence, Confidence) else "",
            "basis is not an EvidenceBasis" if not isinstance(item.basis, EvidenceBasis) else "",
            "summary is empty" if not item.summary.strip() else "",
        ]
        if reasons := [problem for problem in problems if problem]:
            raise FindingSchemaError(module, reason=f"{item.code}: {'; '.join(reasons)}")
        admitted.append(item)
    return tuple(admitted)


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """One attempt, diagnosed. ``root_cause`` is ``None`` only when nothing failed."""

    url: str
    status: RetrievalStatus
    version: str
    provider: ProviderDiagnosis
    challenge: ChallengeDiagnosis
    javascript: JavaScriptDiagnosis
    rate_limit: RateLimitDiagnosis | None
    findings: tuple[Finding, ...]
    modules_run: tuple[str, ...]
    skipped: tuple[tuple[str, str], ...]
    root_cause: RootCauseAnalysis | None
    defects: tuple[DefectEvidence, ...] = field(default_factory=tuple)
    probe: ProbeEvidence | None = None

    @property
    def failure(self) -> tuple[str, str] | None:
        """``(machine code, human explanation)`` of the retrieval outcome, when it failed. CF-41."""
        return explain_failure(self.status) if is_failure(self.status) else None


def diagnose(
    observation: Observation,
    *,
    status: RetrievalStatus,
    now: datetime,
    probe: ProbeEvidence | None = None,
    probe_skipped_because: str = "not requested",
    ip_findings: tuple[Finding, ...] | None = None,
    ip_skipped_because: str = "no IP-information provider configured",
    history: tuple[int, ...] = (),
    attempt: int = 1,
) -> Diagnosis:
    """Run every module over one observation, check what each said, and correlate."""
    validate_observation(observation)
    run: list[str] = []
    skipped: list[tuple[str, str]] = []
    pool: list[Finding] = []

    def admit(module: str, produce: Callable[[], tuple[Finding, ...]]) -> None:
        pool.extend(check_findings(module, produce()))
        run.append(module)

    provider = detect_providers(observation)
    admit(PROVIDERS_MODULE, lambda: provider.findings)
    challenge = classify_challenge(observation)
    admit(CHALLENGE_MODULE, lambda: challenge.findings)
    admit(HTTP_MODULE, lambda: http_findings(observation))
    admit(HEADERS_MODULE, lambda: header_findings(observation, now=now))
    admit(NETWORK_MODULE, lambda: diagnose_observed_errors(observation))

    answered = tuple(response for response in observation.responses if response.answered)
    rate_limit: RateLimitDiagnosis | None = None
    if answered:
        rate_limit = analyse_rate_limit(answered[0], now=now, history=history, attempt=attempt)
        admit(RATE_LIMIT_MODULE, lambda: rate_limit.findings if rate_limit else ())
    else:
        skipped.append((RATE_LIMIT_MODULE, "no HTTP answer to read quota headers from"))

    javascript = diagnose_javascript(observation)
    admit(JS_MODULE, lambda: javascript.findings)

    if probe is not None:
        admit(PROBE_MODULE, lambda: probe_findings(probe))
    else:
        skipped.append((PROBE_MODULE, probe_skipped_because))

    if ip_findings is not None:
        admit(IP_MODULE, lambda: ip_findings)
    else:
        skipped.append((IP_MODULE, ip_skipped_because))

    findings = tuple(pool)
    root_cause = (
        analyse_root_cause(findings, status=status, answered=bool(answered), error_code=challenge.error_code)
        if is_failure(status)
        else None
    )
    return Diagnosis(
        url=observation.url,
        status=status,
        version=DIAGNOSTIC_VERSION,
        provider=provider,
        challenge=challenge,
        javascript=javascript,
        rate_limit=rate_limit,
        findings=findings,
        modules_run=tuple(run),
        skipped=tuple(skipped),
        root_cause=root_cause,
        defects=recognise_defects(findings, status=status),
        probe=probe,
    )
