"""Settings. The only place in the system that reads environment variables.

Every variable is prefixed ``ROBOTS_INTEL__`` and nested sections use a double
underscore, e.g. ``ROBOTS_INTEL__RETRIEVAL__USER_AGENT``. ``.env.example``
documents all of them.

Validation happens at startup and refuses to boot on a dangerous configuration,
rather than discovering it mid-run. Two checks are policy, not taste:

* the User-Agent must stay honest and identifying (ADR 0003);
* binding beyond loopback requires an API key and an explicit opt-in (ADR 0005).

The legacy system already did both of these, in ``src/robots/config.js``
``robotsConfigProblems`` and ``src/config.js`` ``configProblems``; the rules are
carried over deliberately.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from robots_intel.domain.diagnostics.browser import normalise_allowed_hosts
from robots_intel.domain.diagnostics.ip import ip_basics
from robots_intel.domain.diagnostics.recovery import Authorization, permitted_methods
from robots_intel.domain.errors import RefusedProposalError

__all__ = ["Settings", "get_settings"]

DEFAULT_USER_AGENT = "RobotsIntelligenceBot/1.0 (+https://example.invalid/robots-intelligence-bot)"
PLACEHOLDER_CONTACT = "example.invalid"
MIN_API_KEY_LENGTH = 32
"""Shorter keys are brute-forceable; the validator refuses them outright."""

_BROWSER_UA = re.compile(r"mozilla|chrome/|safari/|edg/|firefox/|webkit", re.IGNORECASE)
_HAS_PRODUCT_TOKEN = re.compile(r"^[A-Za-z0-9._-]+/\d")
_HAS_CONTACT = re.compile(r"\(\+[^)]+\)")
_PLACEHOLDER_SECRET = re.compile(r"example|changeme|change-me|replace|placeholder|xxxx", re.IGNORECASE)


class RetrievalSettings(BaseModel):
    """How robots.txt is asked for, and how politely."""

    user_agent: str = DEFAULT_USER_AGENT
    timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 20.0
    max_bytes: Annotated[int, Field(ge=1024, le=4 * 1024 * 1024)] = 512 * 1024
    max_redirects: Annotated[int, Field(ge=0, le=5)] = 5
    requests_per_second_per_host: Annotated[float, Field(gt=0, le=10)] = 1.0
    cache_max_age_seconds: Annotated[int, Field(ge=0)] = 86_400
    allow_private_addresses: bool = False
    """Local fixture servers only. Never enable on a shared deployment."""

    enable_curl_cffi: bool = True
    enable_playwright: bool = True
    enable_camoufox: bool = True
    """Every rung is on by default (ADR 0036), tried in the fixed order http, curl_cffi, playwright,
    camoufox. On means *allowed*, not *required*: a rung whose package or browser is missing, or
    that will not start, is skipped with its reason. None is ever used to get past a refusal."""
    curl_cffi_profile: str = "chrome124"
    """The single fixed impersonation profile. Never rotated; see ADR 0003."""

    browser_concurrency: Annotated[int, Field(ge=1, le=8)] = 2
    global_concurrency: Annotated[int, Field(ge=1, le=128)] = 8
    browser_allowed_hosts: tuple[str, ...] = ()
    """The only hosts a browser rung may serve, when any are named (CF-28).

    Entries are ``host`` or ``host:port``, never URLs. Empty: no restriction by
    name, so Playwright may serve any public host, and so may Camoufox while
    ``camoufox_public_hosts`` is on. Non-empty: both browser rungs serve only
    these hosts (and loopback), and a redirect may not carry a browser off
    them. Never taken from a request. ADR 0013, ADR 0036.

    This is a choice of names, not the private-network protection: the SSRF
    guard judges every address on every rung and hop, whatever is listed here.
    """
    camoufox_public_hosts: bool = True
    """With ``browser_allowed_hosts`` empty, may Camoufox try any public host? (ADR 0036)

    On: Camoufox gets its turn on the same ``/robots.txt`` after the earlier
    rungs got no answer. Off: it serves loopback only until hosts are listed,
    which was the rule of ADR 0013. Either way private and internal addresses
    stay refused by the SSRF guard.
    """

    browser_headless: bool = True
    """Run both browser rungs headless. ``False`` shows the window, for local diagnosis only; the
    mode is recorded in the profile and never changes the pinned identity (ADR 0034)."""
    browser_launch_timeout_seconds: Annotated[float, Field(gt=0, le=180)] = 30.0
    """Playwright's own bound on starting a browser."""
    browser_launch_retry_seconds: Annotated[float, Field(ge=0, le=3600)] = 300.0
    """After a browser fails to launch, how long later attempts report that failure instead of
    launching again. ``0`` retries every time."""
    browser_diagnostics_dir: str | None = None
    """An absolute directory for opt-in diagnostics: a viewport screenshot and a JSON summary of
    each answered browser attempt. Unset: nothing is written (ADR 0034)."""

    camoufox_executable: str | None = None
    """The Camoufox binary's own path, when the camoufox package cannot find it.

    Unset: the package's default fetch location. Set this when the build was
    fetched by a process whose ``%LOCALAPPDATA%`` is redirected (an MSIX-packaged
    app such as the Claude desktop app): such a build launches only by its real
    path. It says *where* the one fixed build is; it changes nothing about the
    identity, which stays pinned (ADR 0003, ADR 0031).
    """

    @field_validator("camoufox_executable")
    @classmethod
    def _camoufox_executable_is_a_binary_path(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        windows, posix = PureWindowsPath(value), PurePosixPath(value)
        if not (windows.is_absolute() or posix.is_absolute()):
            msg = f"retrieval.camoufox_executable must be an absolute path (got {value!r})."
            raise ValueError(msg)
        if windows.name.lower() not in {"camoufox.exe", "camoufox"}:
            msg = (
                "retrieval.camoufox_executable must name the camoufox binary itself "
                f"(camoufox.exe or camoufox), got {windows.name!r}."
            )
            raise ValueError(msg)
        return value

    @field_validator("browser_diagnostics_dir")
    @classmethod
    def _diagnostics_dir_is_absolute(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        if not (PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute()):
            msg = f"retrieval.browser_diagnostics_dir must be an absolute path (got {value!r})."
            raise ValueError(msg)
        return value

    @field_validator("browser_allowed_hosts")
    @classmethod
    def _allowed_hosts_are_hosts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(normalise_allowed_hosts(value)))

    @property
    def browser_allow_list(self) -> frozenset[str] | None:
        """The list for the Playwright rung: ``None`` when none is configured."""
        return frozenset(self.browser_allowed_hosts) or None

    @property
    def camoufox_allow_list(self) -> frozenset[str] | None:
        """The list for the Camoufox rung: ``None`` is any public host, empty is loopback only."""
        if self.browser_allowed_hosts or not self.camoufox_public_hosts:
            return frozenset(self.browser_allowed_hosts)
        return None

    @field_validator("user_agent")
    @classmethod
    def _user_agent_must_be_honest(cls, value: str) -> str:
        value = value.strip()
        if not value:
            msg = "retrieval.user_agent must not be empty."
            raise ValueError(msg)
        if _BROWSER_UA.search(value):
            msg = (
                "retrieval.user_agent must identify this tool honestly, not imitate a browser "
                f"(got {value!r}). See docs/adr/0003-user-agent-and-adapter-profile-policy.md."
            )
            raise ValueError(msg)
        if not _HAS_PRODUCT_TOKEN.match(value):
            msg = (
                "retrieval.user_agent must start with a product token and version, "
                f"e.g. 'MyBot/1.0' (got {value!r})."
            )
            raise ValueError(msg)
        if not _HAS_CONTACT.search(value):
            msg = (
                "retrieval.user_agent must carry a contact URL in parentheses, "
                f"e.g. '(+https://example.org/bot)' (got {value!r})."
            )
            raise ValueError(msg)
        return value

    @property
    def user_agent_is_placeholder(self) -> bool:
        """Is the contact URL still the shipped placeholder?

        ``/readyz`` warns while this is true and ``LIMITATIONS.md`` records it.
        It must be replaced before any live run.
        """
        return PLACEHOLDER_CONTACT in self.user_agent


class DatabaseSettings(BaseModel):
    url: str = "sqlite+aiosqlite:///./var/robots_intel.db"
    echo: bool = False
    pool_size: Annotated[int, Field(ge=1, le=64)] = 5

    @property
    def is_sqlite(self) -> bool:
        return self.url.startswith("sqlite")


class ServerSettings(BaseModel):
    """Bind address and authentication. Defaults are deliberately local-only."""

    host: str = "127.0.0.1"
    port: Annotated[int, Field(ge=1, le=65535)] = 8000
    api_key: SecretStr | None = None
    """``SecretStr`` so the key never appears in ``repr(Settings)``, a log line or a
    traceback (Stage 9b, ADR 0022). Read it with ``get_secret_value()`` only where
    it is compared."""
    allow_remote_bind: bool = False
    run_worker: bool = True
    """Run the job worker inside the API process (ADR 0022). One process only:
    the rate limiter and circuit breaker are process-local (open issue 39)."""

    @field_validator("api_key", mode="before")
    @classmethod
    def _api_key_must_be_real(cls, value: object) -> SecretStr | None:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if raw is None or raw == "":
            return None
        if not isinstance(raw, str):
            msg = "server.api_key must be a string."
            raise ValueError(msg)  # noqa: TRY004 - pydantic reports ValueError, not TypeError
        if len(raw) < MIN_API_KEY_LENGTH:
            msg = f"server.api_key must be at least {MIN_API_KEY_LENGTH} characters."
            raise ValueError(msg)
        if _PLACEHOLDER_SECRET.search(raw):
            msg = "server.api_key still looks like a placeholder. Generate a real random secret."
            raise ValueError(msg)
        return SecretStr(raw)

    @property
    def is_loopback(self) -> bool:
        return self.host in ("127.0.0.1", "localhost", "::1")

    @model_validator(mode="after")
    def _remote_bind_needs_a_key(self) -> ServerSettings:
        if self.is_loopback:
            return self
        if not self.allow_remote_bind:
            msg = (
                f"server.host={self.host} exposes this service beyond this machine. "
                "Set server.allow_remote_bind=true to confirm, and put TLS in front of it."
            )
            raise ValueError(msg)
        if self.api_key is None:
            msg = (
                f"server.host={self.host} is not loopback, so server.api_key is required. "
                "See docs/adr/0005-api-authentication.md."
            )
            raise ValueError(msg)
        return self


class DiscoverySettings(BaseModel):
    """Off by default. Subdomains are never brute-forced, only evidenced."""

    enabled: bool = False
    certificate_transparency: bool = False
    passive_dns: bool = False
    passive_dns_api_key: str | None = None
    common_crawl_index: bool = False
    include_http_variant: bool = False
    """The scheme variant: http beside an https origin, and https beside an http one."""
    include_www_variant: bool = False
    include_port_variant: bool = False
    """The default port beside an origin the input named with an explicit port."""
    analyse_threshold: Annotated[float, Field(ge=0.0, le=1.0)] = 0.5
    """Evidenced hosts below this confidence are recorded and not analysed (ADR 0015)."""
    max_hosts_per_origin: Annotated[int, Field(ge=1, le=1000)] = 50
    evidence_timeout_seconds: Annotated[float, Field(gt=0, le=300)] = 60.0
    """crt.sh routinely takes 20 s to answer (measured 2026-12-05)."""
    evidence_cache_seconds: Annotated[float, Field(ge=0)] = 86_400.0
    common_crawl_max_captures: Annotated[int, Field(ge=1, le=5000)] = 500

    @model_validator(mode="after")
    def _passive_dns_needs_a_key(self) -> DiscoverySettings:
        if self.passive_dns and not self.passive_dns_api_key:
            msg = "discovery.passive_dns is on but discovery.passive_dns_api_key is not set."
            raise ValueError(msg)
        return self


class EgressSettings(BaseModel):
    """An optional egress-region requirement, for regional availability testing (ADR 0030).

    Off by default. Detection and reporting only: nothing connects or switches a VPN,
    and a requirement is never a way around a refusal (``NO_LOCATION_WORKAROUND``).
    """

    required_country: str | None = None
    """ISO 3166-1 alpha-2, e.g. ``US``. Runs send nothing unless the provider places
    ``diagnostics.egress_ip`` in this country."""
    require_tunnel: bool = False
    """Runs send nothing unless a VPN tunnel interface is up (Windows: ``Get-NetAdapter``)."""
    check_cache_seconds: Annotated[float, Field(ge=0, le=600)] = 30.0
    retry_seconds: Annotated[float, Field(gt=0, le=3600)] = 60.0
    """How long a queued origin waits before the egress is checked again."""

    @field_validator("required_country")
    @classmethod
    def _alpha_2(cls, value: str | None) -> str | None:
        if value is None:
            return None
        code = value.strip().upper()
        if len(code) != 2 or not code.isascii() or not code.isalpha():  # noqa: PLR2004 - ISO alpha-2
            msg = f"egress.required_country must be an ISO 3166-1 alpha-2 code such as US, got {value!r}"
            raise ValueError(msg)
        return code


class HistorySettings(BaseModel):
    """Off by default. Never overrides a live result."""

    enabled: bool = False
    wayback: bool = True
    common_crawl: bool = False
    max_snapshots: Annotated[int, Field(ge=1, le=500)] = 25
    common_crawl_collections: Annotated[int, Field(ge=1, le=24)] = 3
    """How many of the newest Common Crawl indexes are asked: one request each (ADR 0017)."""
    archive_timeout_seconds: Annotated[float, Field(gt=0, le=300)] = 60.0
    archive_cache_seconds: Annotated[float, Field(ge=0)] = 86_400.0


class ObservabilitySettings(BaseModel):
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    log_format: Literal["json", "console"] = "json"
    metrics_enabled: bool = True


class AnalysisSettings(BaseModel):
    parser_profile: Literal["rfc9309", "google", "bing", "yandex", "legacy_1994"] = "rfc9309"
    report_profile_disagreements: bool = True
    probe_paths: tuple[str, ...] = ("/",)
    bots_catalogue_path: str = "src/robots_intel/domain/bots/bots.yaml"
    max_upload_bytes: Annotated[int, Field(ge=1024)] = 10 * 1024 * 1024
    max_input_rows: Annotated[int, Field(ge=1)] = 50_000
    export_dir: str = "var/exports"
    """Where export files are written (Stage 9c), one folder per run. Never served by path:
    a download is looked up by export id."""


class DiagnosticsSettings(BaseModel):
    """The Master Agent's diagnosis of each retrieval (Stage 6e, ADR 0014)."""

    enabled: bool = True
    network_probe: bool = True
    """DNS + TCP + TLS, no HTTP, and only after a status meaning no answer arrived."""
    probe_timeout_seconds: Annotated[float, Field(gt=0, le=30)] = 5.0
    egress_ip: str | None = None
    """This system's public address. Configured, never discovered; absent means unknown."""
    ip_intel_provider: Literal["none", "mock", "http"] = "none"
    ip_intel_mock_file: str | None = None
    ip_intel_url_template: str | None = None
    """An HTTPS URL template containing ``{ip}``, for a service the operator is authorised to use."""
    ip_intel_token: str | None = None
    ip_intel_timeout_seconds: Annotated[float, Field(gt=0, le=30)] = 3.0
    ip_intel_cache_seconds: Annotated[int, Field(ge=0)] = 3600
    authorization_reference: str | None = None
    """The operator's pointer to the site owner's agreement: a ticket, an email."""
    recovery_methods: tuple[str, ...] = ()
    """Owner-authorised recovery methods. Refused at startup if any is not permitted."""

    @field_validator("egress_ip")
    @classmethod
    def _egress_ip_is_an_address(cls, value: str | None) -> str | None:
        if value is not None and ip_basics(value).ip is None:
            msg = f"diagnostics.egress_ip is not an IP address: {value!r}"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _provider_is_configured(self) -> DiagnosticsSettings:
        if self.ip_intel_provider == "mock" and not self.ip_intel_mock_file:
            msg = "diagnostics.ip_intel_provider=mock needs diagnostics.ip_intel_mock_file"
            raise ValueError(msg)
        if self.ip_intel_provider == "http":
            template = self.ip_intel_url_template or ""
            if urlsplit(template).scheme != "https" or "{ip}" not in template:
                msg = "diagnostics.ip_intel_provider=http needs an HTTPS ip_intel_url_template with {ip}"
                raise ValueError(msg)
        try:
            permitted_methods(self.authorization)
        except RefusedProposalError as refused:
            raise ValueError(str(refused)) from refused
        return self

    @property
    def authorization(self) -> Authorization:
        return Authorization(self.authorization_reference, self.recovery_methods)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ROBOTS_INTEL__",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        frozen=True,
    )

    environment: Literal["local", "ci", "production"] = "local"
    retrieval: RetrievalSettings = RetrievalSettings()
    database: DatabaseSettings = DatabaseSettings()
    server: ServerSettings = ServerSettings()
    discovery: DiscoverySettings = DiscoverySettings()
    history: HistorySettings = HistorySettings()
    observability: ObservabilitySettings = ObservabilitySettings()
    analysis: AnalysisSettings = AnalysisSettings()
    diagnostics: DiagnosticsSettings = DiagnosticsSettings()
    egress: EgressSettings = EgressSettings()

    @model_validator(mode="after")
    def _egress_country_can_be_checked(self) -> Settings:
        if self.egress.required_country is not None and (
            self.diagnostics.egress_ip is None or self.diagnostics.ip_intel_provider == "none"
        ):
            msg = (
                "egress.required_country needs diagnostics.egress_ip (configured, never discovered: "
                "ADR 0014) and a diagnostics.ip_intel_provider to place it"
            )
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _private_addresses_only_locally(self) -> Settings:
        if self.retrieval.allow_private_addresses and self.environment == "production":
            msg = (
                "retrieval.allow_private_addresses is for local fixture servers and must not be "
                "enabled in production: it disables the SSRF guard."
            )
            raise ValueError(msg)
        return self

    def startup_warnings(self) -> tuple[str, ...]:
        """Non-fatal problems, reported by ``/readyz`` and recorded in reports."""
        warnings: list[str] = []
        if self.retrieval.user_agent_is_placeholder:
            warnings.append(
                "retrieval.user_agent still carries the placeholder contact URL "
                f"({PLACEHOLDER_CONTACT}). Replace it before any live run."
            )
        if self.retrieval.allow_private_addresses:
            warnings.append("retrieval.allow_private_addresses is enabled: the SSRF guard is relaxed.")
        if self.server.api_key is None and not self.server.is_loopback:
            warnings.append("No API key is configured.")
        unbuilt = [name for name, on in (("discovery.passive_dns", self.discovery.passive_dns),) if on]
        if unbuilt:
            warnings.append(
                f"{', '.join(unbuilt)} is on, and is not implemented yet (ADR 0016: no key and no "
                "provider chosen): it does nothing in this version."
            )
        if self.retrieval.enable_camoufox and self.retrieval.camoufox_allow_list == frozenset():
            warnings.append(
                "retrieval.enable_camoufox is on, but retrieval.camoufox_public_hosts is off and "
                "retrieval.browser_allowed_hosts is empty: the Camoufox rung will serve loopback "
                "only and skip every real origin."
            )
        return tuple(warnings)


def get_settings() -> Settings:
    """Build settings from the environment.

    Called once, by the composition root. Nothing else may read the environment.
    """
    return Settings()
