"""The domain error hierarchy.

Every error carries a stable machine-readable ``code`` and an operator-facing
message. The API maps them to RFC 9457 problem+json documents; the CLI prints
the message; reports record the code. Adding a code is a schema change.

Nothing here is raised for an ordinary negative result. A 404, a challenge or a
refusal is *data* — a ``RetrievalStatus`` with evidence — not an exception. These
errors are for inputs we reject, invariants we broke, and policy we enforce.
"""

from __future__ import annotations

__all__ = [
    "AdapterLaunchError",
    "AdapterSkippedError",
    "AdapterUnavailableError",
    "BareLabelInputError",
    "BrowserCrashedError",
    "ConfigurationError",
    "DomainError",
    "EgressNotVerifiedError",
    "EmailAddressInputError",
    "FindingSchemaError",
    "HostNotAllowedError",
    "HostResolutionError",
    "InputRejectedError",
    "NoUsableAdapterError",
    "ObservationRejectedError",
    "OutOfScopeUrlError",
    "ParserProfileError",
    "PolicyViolationError",
    "RefusedProposalError",
    "RunStateConflictError",
    "SsrfBlockedError",
    "TooManyRedirectsError",
    "UnreadableUploadError",
    "UnsafeUploadError",
    "UnsupportedRunOptionError",
    "UnsupportedUploadError",
    "UrlNormalizationError",
]


class DomainError(Exception):
    """Base class. ``code`` is stable; the message is for a human."""

    code: str = "domain_error"

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        return f"{self.message} ({self.detail})" if self.detail else self.message


# --------------------------------------------------------------------------- #
# Input
# --------------------------------------------------------------------------- #


class InputRejectedError(DomainError):
    """An input could not be turned into an origin.

    One rejected input never aborts a batch: the use case collects these and
    reports them alongside the origins it did accept.
    """

    code = "input_rejected"


class UrlNormalizationError(InputRejectedError):
    code = "url_normalization_failed"


class EmailAddressInputError(UrlNormalizationError):
    """A row that is an email address rather than an origin.

    Its own code because it is the most common thing in a pasted spreadsheet
    column that is not a domain, and an operator is better served by "14 rows
    look like email addresses" than by 14 generic normalisation failures.
    """

    code = "input_looks_like_an_email_address"


class BareLabelInputError(UrlNormalizationError):
    """A single word with no dot and no scheme, such as a column heading.

    Separate from the generic failure for the same reason: a run whose rejected
    rows are all bare labels almost certainly swallowed a header row.
    """

    code = "input_looks_like_a_label"


class UnsafeUploadError(InputRejectedError):
    """An upload exceeded a limit or carried something we refuse to open.

    Size, row count, extension/MIME mismatch, or a spreadsheet with macros.
    """

    code = "unsafe_upload"


class UnsupportedUploadError(UnsafeUploadError):
    """An upload's type is not one we read, or its declared MIME contradicts its extension (415)."""

    code = "unsupported_upload_type"


class UnreadableUploadError(UnsafeUploadError):
    """An upload of a supported type that could not be read: bad encoding, bad syntax, wrong shape (400)."""

    code = "unreadable_upload"


# --------------------------------------------------------------------------- #
# Policy. These are the guards that keep the system in scope.
# --------------------------------------------------------------------------- #


class PolicyViolationError(DomainError):
    """Base class for a refusal by *us*, never by the origin."""

    code = "policy_violation"


class OutOfScopeUrlError(PolicyViolationError):
    """The URL is not a robots.txt we are allowed to request.

    Raised by ``RetrievalPolicy`` for anything whose path is not exactly
    ``/robots.txt`` (archive endpoints excepted), for a non-http(s) scheme, and
    for a URL carrying userinfo or a query string. Applied to the initial
    request and to every redirect hop.
    """

    code = "out_of_scope_url"

    def __init__(self, url: str, *, reason: str) -> None:
        super().__init__(
            f"Refused to request {url}: {reason}. This system requests only /robots.txt.",
            detail=reason,
        )
        self.url = url
        self.reason = reason


class SsrfBlockedError(PolicyViolationError):
    """The host resolved to an address we refuse to connect to.

    Private, loopback, link-local, CGNAT, multicast, reserved, IPv6 ULA and
    cloud-metadata ranges, including IPv4-mapped IPv6 and decimal or octal
    literal forms. Re-checked at every redirect hop, which is what defeats DNS
    rebinding.
    """

    code = "ssrf_blocked"

    def __init__(self, host: str, address: str, *, reason: str) -> None:
        super().__init__(
            f"Refused to connect to {host} ({address}): {reason}.",
            detail=reason,
        )
        self.host = host
        self.address = address
        self.reason = reason


class HostResolutionError(SsrfBlockedError):
    """The host could not be resolved at all.

    A subclass of :class:`SsrfBlockedError` because the guard's contract is
    "raises when it will not let you connect", and every caller that handles a
    blocked address must handle this too. It carries its own ``code`` because
    the two are not the same fact: an SSRF block means the name resolved to an
    address we refuse, and this means there was no address. Reporting a dead
    domain as a policy violation would send an operator looking for a
    configuration problem that is not there.
    """

    code = "host_resolution_failed"


class TooManyRedirectsError(PolicyViolationError):
    code = "too_many_redirects"

    def __init__(self, url: str, hops: int, limit: int) -> None:
        super().__init__(f"{url} exceeded the redirect limit after {hops} hops (limit {limit}).")
        self.url = url
        self.hops = hops
        self.limit = limit


# --------------------------------------------------------------------------- #
# Diagnostics
# --------------------------------------------------------------------------- #


class ObservationRejectedError(DomainError):
    """A diagnosis was asked to read something it may not read.

    Raised rather than silently repaired. The only rule it enforces today is
    that a cookie *value* may not reach a diagnosis (``docs/AUDIT.md`` CF-40),
    and a value that got this far means redaction failed upstream — which is
    worth a loud failure, because the quiet alternative is a credential in a
    stored finding.
    """

    code = "observation_rejected"

    def __init__(self, url: str, *, reason: str) -> None:
        super().__init__(f"The observation of {url} was refused: {reason}.", detail=reason)
        self.url = url
        self.reason = reason


class FindingSchemaError(DomainError):
    """A diagnostic module produced something that is not a well-formed finding.

    The orchestrator checks every module's output at the boundary (CF-34), so
    a module that drifted from the shared shape fails loudly where it drifted
    rather than confusing the root-cause analysis three steps later.
    """

    code = "finding_schema_violation"

    def __init__(self, module: str, *, reason: str) -> None:
        super().__init__(f"Module {module!r} produced an invalid finding: {reason}.", detail=reason)
        self.module = module
        self.reason = reason


class RefusedProposalError(DomainError):
    """A recovery method or a patch proposal was refused (CF-36, CF-38).

    ``reasons`` names every check that failed — a refused proposal says why.
    """

    code = "proposal_refused"

    def __init__(self, subject: str, *, reasons: tuple[str, ...]) -> None:
        joined = "; ".join(reasons)
        super().__init__(f"{subject} was refused: {joined}.", detail=joined)
        self.subject = subject
        self.reasons = reasons


# --------------------------------------------------------------------------- #
# Configuration and capability
# --------------------------------------------------------------------------- #


class ConfigurationError(DomainError):
    """The configuration cannot be used. Raised at startup, never mid-run."""

    code = "configuration_error"


class AdapterUnavailableError(DomainError):
    """An adapter was requested but is not installed or not healthy.

    Not a failure of the run: the orchestrator records it and moves to the next
    adapter in the ladder, or stops if there is none.
    """

    code = "adapter_unavailable"

    def __init__(self, adapter: str, *, reason: str) -> None:
        super().__init__(f"Adapter {adapter!r} is unavailable: {reason}.", detail=reason)
        self.adapter = adapter
        self.reason = reason


class AdapterLaunchError(AdapterUnavailableError):
    """A browser that is installed did not start.

    Apart from its parent for one reason: a missing install does not appear halfway through a run,
    but a failed launch may be momentary. The adapter keeps the clock for this one
    (``retrieval.browser_launch_retry_seconds``), so the ladder does not remember it as well.
    """


class AdapterSkippedError(DomainError):
    """This rung is skipped for *this request* only; the next origin may use it.

    Unlike ``AdapterUnavailableError``, which the ladder remembers for the rest
    of the run, a skip is per request: a host missing from the browser
    allow-list says nothing about the next host, and one browser crash says
    nothing about the next launch. Raised where nothing the origin said is
    being reported, so the ladder records a skip rather than an attempt.
    """

    code = "adapter_skipped"

    def __init__(self, adapter: str, *, reason: str) -> None:
        super().__init__(f"Adapter {adapter!r} skipped: {reason}.", detail=reason)
        self.adapter = adapter
        self.reason = reason


class HostNotAllowedError(AdapterSkippedError):
    """The host is not on the operator's browser allow-list (CF-28). Nothing was requested."""

    code = "host_not_allowed"


class BrowserCrashedError(AdapterSkippedError):
    """The browser process died mid-attempt (CF-27).

    A fact about the browser, not an answer from the origin. The origin may
    have received the request before the crash, and the reason says so.
    """

    code = "browser_crashed"


class NoUsableAdapterError(AdapterUnavailableError):
    """The whole ladder was unusable, so the origin was never asked.

    Raised rather than reported as a ``RetrievalStatus``, because there is no
    attempt to carry one: nothing reached the network, and recording a failure
    status would put words in an origin's mouth that it never said.
    """

    code = "no_usable_adapter"

    def __init__(self, url: str, *, reason: str) -> None:
        DomainError.__init__(
            self,
            f"No usable retrieval adapter for {url}: {reason}.",
            detail=reason,
        )
        self.adapter = "ladder"
        self.url = url
        self.reason = reason


class ParserProfileError(DomainError):
    code = "unknown_parser_profile"


class UnsupportedRunOptionError(DomainError):
    """A run option this path cannot honour (Stage 9b, ADR 0022).

    Refused rather than ignored: a run that silently skipped the discovery or the
    history the operator asked for would report less than it claims to.
    """

    code = "option_not_supported_on_queued_run"


class EgressNotVerifiedError(DomainError):
    """The required egress region or tunnel is not verified, so nothing is sent (ADR 0030)."""

    code = "egress_not_verified"


class RunStateConflictError(DomainError):
    """The run's state does not allow this action (cancel a closed run, resume a completed one)."""

    code = "run_state_conflict"
