"""Benchmark network isolation: the fleet's exact pairs, and nothing else.

The benchmark must reach its own loopback fleet and nothing more: not other
loopback ports, not RFC 1918, not cloud metadata, not a hostname, and not any
destination supplied through input. The production switch
``retrieval.allow_private_addresses`` is **not** used for this, because it
opens all of ``127.0.0.0/8`` and RFC 1918 on every port from 1024 up
(``ssrf.py`` ``_is_local_fixture_range``, ``UNPRIVILEGED_PORT_FLOOR``). It stays
``False`` here, and production SSRF code is unchanged.

Instead:

* ``FixtureOnlyGuard`` subclasses the production ``SsrfGuard`` and refuses any
  host that is not a canonical IP literal listed in the fleet manifest with that
  exact port. Only then does it run the production classification, as a second
  check that still refuses metadata, multicast, reserved and the rest.
* ``BenchmarkContainer`` subclasses the production ``Container`` and overrides
  ``ssrf_guard()``. Every adapter and the active probe get their guard from that
  method (``ssrf_factory=self.ssrf_guard``), so the override reaches every
  request path; ``tests/benchmarks/test_isolation.py`` fails if a new path builds
  a plain ``SsrfGuard`` somewhere else.
* ``check_benchmark_settings`` refuses a configuration that could reach outside
  the fleet without a guard at all: third-party discovery evidence, archive
  history, an HTTP IP-intelligence provider, or ``allow_private_addresses``.

ADR 0026 records the decision; ``docs/STAGE_10_BENCHMARK_PLAN.md`` §N the plan.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from typing import Final, NoReturn

from benchmarks.fleet import FleetManifest
from robots_intel.config import (
    AnalysisSettings,
    DatabaseSettings,
    DiagnosticsSettings,
    DiscoverySettings,
    HistorySettings,
    ObservabilitySettings,
    RetrievalSettings,
    ServerSettings,
    Settings,
)
from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.infrastructure.network.ssrf import (
    AddressDecision,
    SsrfGuard,
    classify_address,
    parse_address,
)
from robots_intel.interfaces.composition import Container, build_container

__all__ = [
    "BenchmarkConfigurationError",
    "BenchmarkContainer",
    "FixtureOnlyGuard",
    "benchmark_settings",
    "build_benchmark_container",
    "check_benchmark_settings",
    "check_input_origins",
]

SHOWN_REFUSALS: Final = 5
NOT_IN_MANIFEST: Final = (
    "not a benchmark fixture endpoint: only the fleet manifest's exact (address, port) pairs are allowed"
)


class BenchmarkConfigurationError(ValueError):
    """The benchmark refuses to run with a setting that could reach outside the fleet."""


@dataclass(slots=True)
class FixtureOnlyGuard(SsrfGuard):
    """An ``SsrfGuard`` that allows the fleet manifest's exact pairs and nothing else.

    Same interface as the production guard (``check_literal``,
    ``resolve_and_check``, ``check_pinned``, ``decisions``), so adapters and the
    probe use it unchanged. ``allow_private`` stays ``False`` and is refused if
    set.
    """

    manifest: FleetManifest = field(default_factory=FleetManifest)

    def __post_init__(self) -> None:
        if self.allow_private:
            msg = "FixtureOnlyGuard never uses allow_private: the manifest is the only allow-list"
            raise BenchmarkConfigurationError(msg)
        if self.resolver is not None:
            msg = "FixtureOnlyGuard never resolves names, so it takes no resolver"
            raise BenchmarkConfigurationError(msg)

    def check_literal(self, host: str, *, port: int | None = None) -> tuple[str, ...]:
        text = host.strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1]
        address = parse_address(text)
        if address is None:
            self._refuse(host, text, "not an IP literal; the benchmark guard never resolves names")
        canonical = str(address)
        if text != canonical:
            # 2130706693, 0x7f.0.1.5, 127.1.5 and ::ffff:127.0.1.5 can all mean a
            # listed address. Only the manifest's own spelling is accepted, so a
            # check never depends on how many spellings an address has.
            self._refuse(host, text, f"not the manifest's canonical form of {canonical}; {NOT_IN_MANIFEST}")
        if port is None or not self.manifest.allows(canonical, port):
            shown = canonical if port is None else f"{canonical}:{port}"
            self._refuse(host, shown, NOT_IN_MANIFEST)

        # Second check: the production classification, with loopback opened for
        # this exact pair only. Metadata, multicast, broadcast and reserved
        # addresses are refused here whatever the manifest says (a manifest
        # cannot list them anyway: FleetManifest accepts IPv4 loopback only).
        production = classify_address(address, allow_private=True)
        if not production.allowed:
            self._refuse(host, canonical, production.reason)

        self.decisions.append(
            AddressDecision(canonical, allowed=True, reason=f"benchmark fixture endpoint {canonical}:{port}")
        )
        return (canonical,)

    def resolve_and_check(self, host: str, *, port: int | None = None) -> tuple[str, ...]:
        if parse_address(host.strip().strip("[]")) is None:
            self._refuse(host, host, "a hostname; the benchmark guard accepts manifest IP literals only")
        return self.check_literal(host, port=port)

    def _refuse(self, host: str, shown: str, reason: str) -> NoReturn:
        self.decisions.append(AddressDecision(shown, allowed=False, reason=reason))
        raise SsrfBlockedError(host, shown, reason=reason)


@dataclass(slots=True)
class BenchmarkContainer(Container):
    """The production container, with every SSRF guard replaced by ``FixtureOnlyGuard``."""

    manifest: FleetManifest = field(default_factory=FleetManifest)

    def ssrf_guard(self) -> SsrfGuard:
        return FixtureOnlyGuard(manifest=self.manifest)


def check_benchmark_settings(settings: Settings) -> None:
    """Refuse any setting that could send a request somewhere other than the fleet."""
    problems: list[str] = []
    if settings.environment == "production":
        problems.append("environment is production")
    if settings.retrieval.allow_private_addresses:
        problems.append(
            "retrieval.allow_private_addresses is on (the benchmark uses the manifest guard instead)"
        )
    discovery = settings.discovery
    if (
        discovery.enabled
        or discovery.certificate_transparency
        or discovery.common_crawl_index
        or discovery.passive_dns
    ):
        problems.append("discovery is on (third-party evidence requests do not go through the fleet guard)")
    if settings.history.enabled:
        problems.append("history is on (archive requests do not go through the fleet guard)")
    if settings.diagnostics.ip_intel_provider == "http":
        problems.append("diagnostics.ip_intel_provider is http (an outbound lookup)")
    if problems:
        raise BenchmarkConfigurationError("the benchmark refuses to run: " + "; ".join(problems))


HTTP_ONLY: Final = RetrievalSettings(enable_curl_cffi=False, enable_playwright=False, enable_camoufox=False)
"""What a benchmark measures unless it says otherwise. Spelled out since ADR 0036 turned every rung on
by default: the recorded performance figures are of the HTTP rung alone, and stay comparable."""


def benchmark_settings(
    *,
    database_url: str,
    export_dir: str,
    retrieval: RetrievalSettings | None = None,
    run_worker: bool = False,
) -> Settings:
    """Settings for a benchmark run: production defaults but ``HTTP_ONLY``, every group explicit.

    No ``.env`` file is read. Politeness (one request per second per host,
    ``global_concurrency``) is the default unless ``retrieval`` says otherwise,
    and ``check_benchmark_settings`` still runs on the result. ``run_worker`` is on only for
    the queued path (P6), where the API process runs the job worker.
    """
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="local",
        retrieval=retrieval or HTTP_ONLY,
        database=DatabaseSettings(url=database_url),
        server=ServerSettings(run_worker=run_worker),
        discovery=DiscoverySettings(),
        history=HistorySettings(),
        observability=ObservabilitySettings(log_level="warning", metrics_enabled=False),
        analysis=AnalysisSettings(export_dir=export_dir),
        diagnostics=DiagnosticsSettings(),
    )
    check_benchmark_settings(settings)
    return settings


def build_benchmark_container(settings: Settings, manifest: FleetManifest) -> BenchmarkContainer:
    """The production wiring (``build_container``), with the fixture-only guard."""
    check_benchmark_settings(settings)
    if not manifest.endpoints:
        msg = "the fleet manifest is empty"
        raise BenchmarkConfigurationError(msg)
    base = build_container(settings)
    values = {f.name: getattr(base, f.name) for f in fields(Container)}
    values["ssrf"] = FixtureOnlyGuard(manifest=manifest)
    return BenchmarkContainer(**values, manifest=manifest)


def check_input_origins(origins: Sequence[str], manifest: FleetManifest) -> tuple[str, ...]:
    """Defence in depth: refuse, before submitting, any input origin not in the manifest."""
    allowed = set(manifest.origins)
    refused = [origin for origin in origins if origin not in allowed]
    if refused:
        shown = ", ".join(refused[:SHOWN_REFUSALS]) + (" ..." if len(refused) > SHOWN_REFUSALS else "")
        msg = f"input origins not in the fleet manifest: {shown}"
        raise BenchmarkConfigurationError(msg)
    return tuple(origins)
