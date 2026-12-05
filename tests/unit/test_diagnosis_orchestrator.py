"""The orchestrator: CF-32 and CF-34 in ``docs/AUDIT.md``.

CF-32: every module runs for one attempt, in a fixed order, and the diagnostic
version is recorded. Modules that could not run are listed with the reason.
CF-34: every module's output is checked against the shared finding shape at the
boundary, and a module that drifts is named in the error.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from robots_intel.domain.diagnostics import orchestrator
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.diagnostics.orchestrator import (
    DIAGNOSTIC_VERSION,
    MODULE_ORDER,
    check_findings,
    diagnose,
)
from robots_intel.domain.diagnostics.probe import ProbeEvidence
from robots_intel.domain.errors import FindingSchemaError, ObservationRejectedError
from robots_intel.domain.status import Confidence, EvidenceBasis, RetrievalStatus, Severity

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
URL = "https://example.com/robots.txt"
CHALLENGED = Observation(
    URL,
    http=ResponseObservation(
        "http", 403, (("cf-mitigated", "challenge"), ("server", "cloudflare")), "just a moment"
    ),
)
NO_ANSWER = Observation(URL, http=ResponseObservation("http", None, (), "", error="timed out"))


def test_cf_32_every_passive_module_runs_in_order_and_the_version_is_recorded() -> None:
    diagnosis = diagnose(CHALLENGED, status=RetrievalStatus.CHALLENGE_DETECTED, now=NOW)
    assert diagnosis.version == DIAGNOSTIC_VERSION
    passive = [m for m in MODULE_ORDER if m not in {"probe", "ip_intelligence"}]
    assert list(diagnosis.modules_run) == passive
    assert dict(diagnosis.skipped) == {
        "probe": "not requested",
        "ip_intelligence": "no IP-information provider configured",
    }


def test_cf_32_findings_appear_in_module_order() -> None:
    diagnosis = diagnose(CHALLENGED, status=RetrievalStatus.CHALLENGE_DETECTED, now=NOW)
    positions = [MODULE_ORDER.index(f.module) for f in diagnosis.findings]
    assert positions == sorted(positions)


def test_cf_32_gathered_evidence_is_run_when_given() -> None:
    ip = Finding(
        "ip_intelligence",
        "ip_unknown",
        Severity.INFO,
        Confidence.CONFIRMED,
        EvidenceBasis.IP_INTELLIGENCE,
        "s",
        "e",
    )
    diagnosis = diagnose(
        NO_ANSWER,
        status=RetrievalStatus.TIMEOUT,
        now=NOW,
        probe=ProbeEvidence("example.com", 443, "dns", error="timed out"),
        ip_findings=(ip,),
    )
    assert diagnosis.modules_run[-2:] == ("probe", "ip_intelligence")
    assert dict(diagnosis.skipped) == {"rate_limit": "no HTTP answer to read quota headers from"}
    assert {"probe_dns_resolved", "probe_tcp_failed", "ip_unknown"} <= {f.code for f in diagnosis.findings}


def test_cf_32_the_orchestrator_is_pure() -> None:
    first = diagnose(CHALLENGED, status=RetrievalStatus.CHALLENGE_DETECTED, now=NOW)
    second = diagnose(CHALLENGED, status=RetrievalStatus.CHALLENGE_DETECTED, now=NOW)
    assert first == second


def test_cf_32_an_observation_carrying_a_cookie_value_is_refused_before_any_module_runs() -> None:
    leaked = Observation(URL, http=ResponseObservation("http", 200, (("set-cookie", "session=abc123"),), ""))
    with pytest.raises(ObservationRejectedError):
        diagnose(leaked, status=RetrievalStatus.SUCCESS, now=NOW)


# --------------------------------------------------------------------------- #
# CF-34
# --------------------------------------------------------------------------- #

GOOD = Finding(
    "http",
    "http_answered",
    Severity.INFO,
    Confidence.CONFIRMED,
    EvidenceBasis.STATUS_CODE,
    "An answer.",
    "200",
)


def test_cf_34_a_well_formed_finding_is_admitted() -> None:
    assert check_findings("http", (GOOD,)) == (GOOD,)


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ("a string", "is not a Finding"),
        ({"code": "x"}, "is not a Finding"),
        (dataclasses.replace(GOOD, module="network"), "module is 'network'"),
        (dataclasses.replace(GOOD, code="Bad Code"), "not lower_snake_case"),
        (dataclasses.replace(GOOD, code="x"), "not lower_snake_case"),
        (dataclasses.replace(GOOD, summary="  "), "summary is empty"),
        (dataclasses.replace(GOOD, severity="error"), "severity is not a Severity"),  # type: ignore[arg-type]
        (dataclasses.replace(GOOD, confidence="high"), "confidence is not a Confidence"),  # type: ignore[arg-type]
        (dataclasses.replace(GOOD, basis="observed"), "basis is not an EvidenceBasis"),  # type: ignore[arg-type]
    ],
)
def test_cf_34_a_malformed_finding_is_refused_and_the_module_named(item: object, reason: str) -> None:
    with pytest.raises(FindingSchemaError, match="'http'") as raised:
        check_findings("http", (item,))
    assert reason in raised.value.reason


def test_cf_34_a_drifting_module_fails_the_diagnosis_where_it_drifted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check is wired, not only defined: a module returning a stray value stops the run."""
    monkeypatch.setattr(orchestrator, "http_findings", lambda _observation: ("not a finding",))
    with pytest.raises(FindingSchemaError, match="'http'"):
        diagnose(CHALLENGED, status=RetrievalStatus.CHALLENGE_DETECTED, now=NOW)


SHAPES = [
    Observation(URL, http=ResponseObservation("http", status, headers, body, error=error))
    for status, headers, body, error in [
        (200, (("content-type", "text/plain"),), "user-agent: *\ndisallow: /", None),
        (403, (("cf-mitigated", "challenge"),), "<html>just a moment<script></script></html>", None),
        (429, (("retry-after", "5"), ("x-ratelimit-remaining", "0")), "", None),
        (503, (("server", "cloudflare"),), "error code: 1015", None),
        (301, (("location", "https://example.com/"),), "", None),
        (200, (("content-type", "text/html"),), "<div id=root></div><script src=a.js></script>", None),
        (None, (), "", "certificate verify failed: hostname mismatch"),
        (None, (), "", "[Errno 11001] getaddrinfo failed"),
    ]
]


@pytest.mark.parametrize("observation", SHAPES)
def test_cf_34_every_real_module_output_passes_the_boundary(observation: Observation) -> None:
    for status in (RetrievalStatus.SUCCESS, RetrievalStatus.ACCESS_DENIED, RetrievalStatus.TIMEOUT):
        diagnosis = diagnose(observation, status=status, now=NOW)
        assert all(isinstance(f, Finding) for f in diagnosis.findings)
