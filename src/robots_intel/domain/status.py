"""The status taxonomy.

Separate axes, never merged into one field. Collapsing them is what made the
legacy system's three-valued ``policy`` lossy (see ``docs/AUDIT.md`` section 6.7):
it reported a 404, a 500 and a Cloudflare challenge all as ``UNKNOWN``, although
RFC 9309 section 2.3.1 requires a compliant crawler to treat the first as "allow
everything" and the second as "allow nothing".

Every value is a ``StrEnum`` so it serialises to a stable string in JSON, in the
database and in reports. Renaming a member is a breaking change to the report
schema and needs a schema version bump.
"""

from __future__ import annotations

from enum import StrEnum, unique
from typing import Final

__all__ = [
    "ESCALATABLE_STATUSES",
    "REFUSAL_STATUSES",
    "TRANSIENT_STATUSES",
    "AdapterName",
    "BotPurpose",
    "BotVerdict",
    "ChallengeClass",
    "Confidence",
    "ContentSignalValue",
    "ContentValidity",
    "DirectiveClass",
    "DirectiveStanding",
    "DiscoverySource",
    "DiscoveryStatus",
    "EffectivePolicyStatus",
    "EolStyle",
    "EvidenceBasis",
    "HistoricalStatus",
    "NetworkFailureClass",
    "ParserProfile",
    "ProviderName",
    "ResourceKind",
    "RetrievalStatus",
    "RootCause",
    "RunState",
    "Severity",
    "WarningCode",
    "may_escalate",
]


@unique
class RetrievalStatus(StrEnum):
    """What happened on the wire for one retrieval attempt."""

    SUCCESS = "success"
    REDIRECTED_SUCCESS = "redirected_success"
    NOT_FOUND = "not_found"
    CLIENT_ERROR = "client_error"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    DNS_FAILURE = "dns_failure"
    TLS_FAILURE = "tls_failure"
    CONNECTION_FAILURE = "connection_failure"
    BLOCKED_BY_POLICY = "blocked_by_policy"
    """Refused by us, not by the origin: an SSRF guard hit or an out-of-scope URL."""
    CHALLENGE_DETECTED = "challenge_detected"
    ACCESS_DENIED = "access_denied"
    INVALID_CONTENT = "invalid_content"
    TOO_MANY_REDIRECTS = "too_many_redirects"
    OVERSIZE = "oversize"

    # No ``is_refusal`` / ``may_escalate`` property here, deliberately.
    #
    # There used to be both: three properties backed by their own frozensets,
    # next to the module-level ``REFUSAL_STATUSES`` / ``ESCALATABLE_STATUSES``
    # below. The two copies disagreed — the property's set also held
    # ``INVALID_CONTENT``, which the documented rule rules out (decision 24,
    # ``docs/LIMITATIONS.md`` section 3.4) — and only the module-level sets were
    # tested or called. ``status.may_escalate`` is the spelling a reader would
    # reach for, and it gave the more permissive answer.
    #
    # One mechanism: the sets below, and ``may_escalate(status)``.


@unique
class EffectivePolicyStatus(StrEnum):
    """What a compliant crawler must assume, per RFC 9309 section 2.3.1."""

    RULES_APPLY = "rules_apply"
    FULL_ALLOW = "full_allow"
    """"Unavailable": 4xx other than 429. The crawler may access the whole site."""
    FULL_DISALLOW = "full_disallow"
    """"Unreachable": 5xx, or no answer at all. The crawler must access nothing."""
    UNKNOWN = "unknown"
    """Nothing justifies any of the above, e.g. a challenge or an explicit refusal.

    Never to be presented as permission to crawl.
    """


@unique
class ContentValidity(StrEnum):
    """What the retrieved bytes actually were."""

    VALID_ROBOTS = "valid_robots"
    EMPTY = "empty"
    HTML_SOFT_404 = "html_soft_404"
    WRONG_CONTENT_TYPE_BUT_PARSEABLE = "wrong_content_type_but_parseable"
    BINARY = "binary"
    NOT_ROBOTS = "not_robots"


@unique
class ProviderName(StrEnum):
    """A CDN, WAF or bot-management provider detected in front of an origin.

    ``AWS_WAF`` is separate from ``AWS_CLOUDFRONT`` on purpose: the CDN and the
    firewall are different products with different signals, and a CloudFront
    distribution with no WAF in front of it is a different fact.
    """

    CLOUDFLARE = "cloudflare"
    AKAMAI = "akamai"
    FASTLY = "fastly"
    IMPERVA = "imperva"
    AWS_CLOUDFRONT = "aws_cloudfront"
    AWS_WAF = "aws_waf"
    SUCURI = "sucuri"
    DATADOME = "datadome"
    PERIMETERX = "perimeterx"
    KASADA = "kasada"
    OTHER = "other"
    NONE = "none"


@unique
class ChallengeClass(StrEnum):
    """The kind of interstitial or refusal page served instead of robots.txt.

    Classified and reported. Never solved, waited out, clicked or worked around.

    ``UNSPECIFIED`` is the honest answer when a challenge is *confirmed* by its
    header but the body carries no marker saying which kind it is. Guessing a
    kind there would put a specific claim on general evidence, and ``NONE``
    would deny the challenge outright; both are worse than saying so.
    """

    MANAGED_CHALLENGE = "managed_challenge"
    JS_CHALLENGE = "js_challenge"
    TURNSTILE = "turnstile"
    INTERACTIVE_CAPTCHA = "interactive_captcha"
    BLOCK_PAGE = "block_page"
    RATE_LIMIT_PAGE = "rate_limit_page"
    UNSPECIFIED = "unspecified"
    NONE = "none"


@unique
class Confidence(StrEnum):
    """How strongly the evidence supports a conclusion.

    ``CONFIRMED`` is reserved for a signal that can only mean one thing, such as
    a ``cf-mitigated: challenge`` response header. A provider name in a ``server``
    header, a bare 403 or challenge-looking HTML are ``INDICATED`` at most. This
    discipline is inherited from the legacy agent (``docs/AUDIT.md`` CF-01).
    """

    CONFIRMED = "confirmed"
    INDICATED = "indicated"
    POSSIBLE = "possible"
    UNKNOWN = "unknown"


@unique
class EvidenceBasis(StrEnum):
    """Where a finding's evidence came from."""

    RESPONSE_HEADER = "response_header"
    RESPONSE_BODY = "response_body"
    STATUS_CODE = "status_code"
    COOKIE_NAME = "cookie_name"
    """Cookie *names* only. Values never enter a finding."""
    TLS_CERTIFICATE = "tls_certificate"
    IP_RANGE = "ip_range"
    DNS = "dns"
    TIMING = "timing"
    ADAPTER_ERROR = "adapter_error"
    OUR_OWN_BEHAVIOUR = "our_own_behaviour"
    IP_INTELLIGENCE = "ip_intelligence"
    """Asserted by an IP-information provider about our own address, and attributed to it."""


@unique
class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@unique
class NetworkFailureClass(StrEnum):
    """Why no HTTP answer arrived, finer than ``RetrievalStatus``.

    ``RetrievalStatus`` is what the ladder acts on, and it collapses every
    connection problem into ``CONNECTION_FAILURE`` because the escalation rule
    does not care which one it was. Whoever has to *fix* one cares a great
    deal: a refused port, a reset mid-stream and an unreachable network have
    different causes and different answers.

    Every member maps to exactly one ``RetrievalStatus``
    (``RETRIEVAL_STATUS_FOR_NETWORK_FAILURE``), so the fine classification can
    never contradict the coarse one.
    """

    DNS_FAILURE = "dns_failure"
    """The name did not resolve. Nothing reached the origin, or its provider."""
    TLS_FAILURE = "tls_failure"
    """A certificate or handshake problem. The connection opened; TLS refused."""
    CONNECT_TIMEOUT = "connect_timeout"
    CONNECTION_REFUSED = "connection_refused"
    """Something answered the TCP SYN with a refusal: nothing listens there."""
    CONNECTION_RESET = "connection_reset"
    """The peer, or a middlebox, dropped an established connection."""
    NETWORK_UNREACHABLE = "network_unreachable"
    """No route. Usually local, and usually not about the origin at all."""
    MALFORMED_RESPONSE = "malformed_response"
    """Bytes arrived that are not HTTP. A gateway bug, not a decision."""
    UNCLASSIFIED = "unclassified"
    """It failed and the evidence does not say how.

    A real answer, kept distinct from the specific ones so that a report can
    say "the error text did not identify the cause" rather than naming the
    nearest-looking category.
    """


@unique
class RootCause(StrEnum):
    """Why a retrieval failed. ``UNKNOWN`` when no cause clearly wins."""

    ROBOTS_NOT_PUBLISHED = "robots_not_published"
    CHALLENGE = "challenge"
    ACCESS_DENIED_BY_WAF = "access_denied_by_waf"
    RATE_LIMITED = "rate_limited"
    DNS_PROBLEM = "dns_problem"
    TLS_PROBLEM = "tls_problem"
    NETWORK_PROBLEM = "network_problem"
    ORIGIN_ERROR = "origin_error"
    REDIRECT_PROBLEM = "redirect_problem"
    CONTENT_NOT_ROBOTS = "content_not_robots"
    BLOCKED_BY_OUR_POLICY = "blocked_by_our_policy"
    GEOGRAPHIC_RESTRICTION = "geographic_restriction"
    """The origin restricts by location. Never answered with a location change."""
    IP_REPUTATION = "ip_reputation"
    """The refusal correlates with what an IP-information provider says about
    our address. Only ever a correlation: no origin says why it refused."""
    CLIENT_DEFECT = "client_defect"
    """A defect in this system's own request, client or conduct — ours to fix."""
    UNKNOWN = "unknown"


@unique
class ResourceKind(StrEnum):
    """Why a particular robots.txt URL is in the database."""

    AUTHORITATIVE = "authoritative"
    """The origin's own ``/robots.txt``. The only kind that decides policy."""
    ADDITIONAL = "additional"
    """A variant or discovered host's ``/robots.txt``."""
    HISTORICAL = "historical"
    NON_STANDARD_CANDIDATE = "non_standard_candidate"
    """Mentioned in evidence, e.g. ``/shop/robots.txt``.

    Never fetched by default and never authoritative.
    """


@unique
class DirectiveClass(StrEnum):
    """What a parsed line is, syntactically."""

    STANDARD = "standard"
    """``User-agent``, ``Allow``, ``Disallow`` (RFC 9309 section 2.2)."""
    EXTENSION = "extension"
    UNKNOWN = "unknown"
    INVALID = "invalid"
    COMMENT = "comment"
    BLANK = "blank"


@unique
class DirectiveStanding(StrEnum):
    """How much weight real crawlers give a directive."""

    RECORD = "record"
    """File-scoped record, e.g. ``Sitemap``."""
    EXTENSION = "extension"
    UNSUPPORTED = "unsupported"
    MISSPELLING = "misspelling"
    UNKNOWN = "unknown"


@unique
class ContentSignalValue(StrEnum):
    """A Content-Signal preference. ``UNSET`` is not the same as ``NO``."""

    YES = "yes"
    NO = "no"
    UNSET = "unset"


@unique
class EolStyle(StrEnum):
    LF = "lf"
    CRLF = "crlf"
    CR = "cr"
    MIXED = "mixed"
    NONE = "none"


@unique
class ParserProfile(StrEnum):
    """Which crawler's documented interpretation to apply.

    Profiles exist because real crawlers differ: Google's specialised crawlers
    fall back to the ``Googlebot`` group, Yandex reads ``Host`` and
    ``Clean-param``, and the 1994 draft used first-match rather than
    longest-match. The legacy system modelled none of this
    (``docs/AUDIT.md`` R-07).
    """

    RFC9309 = "rfc9309"
    GOOGLE = "google"
    BING = "bing"
    YANDEX = "yandex"
    LEGACY_1994 = "legacy_1994"


@unique
class BotVerdict(StrEnum):
    """What a bot may do, across the probe paths it was tested against."""

    ALLOWED = "allowed"
    PARTIALLY_BLOCKED = "partially_blocked"
    FULLY_BLOCKED = "fully_blocked"
    UNKNOWN = "unknown"
    """No robots.txt could be read. Never to be presented as ``ALLOWED``."""


@unique
class BotPurpose(StrEnum):
    SEARCH = "search"
    AI_TRAINING = "ai-training"
    AI_ASSISTANT = "ai-assistant"
    AI_SEARCH = "ai-search"
    ARCHIVE = "archive"
    SEO = "seo"
    OTHER = "other"


@unique
class AdapterName(StrEnum):
    """The retrieval adapters, in escalation order."""

    HTTP = "http"
    CURL_CFFI = "curl_cffi"
    PLAYWRIGHT = "playwright"
    CAMOUFOX = "camoufox"


@unique
class DiscoveryStatus(StrEnum):
    NOT_REQUESTED = "not_requested"
    NO_EVIDENCE = "no_evidence"
    FOUND = "found"
    SOURCE_UNAVAILABLE = "source_unavailable"
    RATE_LIMITED = "rate_limited"


@unique
class DiscoverySource(StrEnum):
    """Where an additional host came from. Subdomains are never brute-forced."""

    CERTIFICATE_TRANSPARENCY = "certificate_transparency"
    PASSIVE_DNS = "passive_dns"
    COMMON_CRAWL_INDEX = "common_crawl_index"
    SITEMAP_DIRECTIVE = "sitemap_directive"
    HOST_DIRECTIVE = "host_directive"
    REDIRECT_TARGET = "redirect_target"
    INPUT = "input"
    VARIANT = "variant"


@unique
class HistoricalStatus(StrEnum):
    NOT_REQUESTED = "not_requested"
    NO_SNAPSHOTS = "no_snapshots"
    SNAPSHOTS_FOUND = "snapshots_found"
    SOURCE_UNAVAILABLE = "source_unavailable"


@unique
class RunState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    COMPLETED_WITH_FAILURES = "completed_with_failures"
    CANCELLED = "cancelled"
    FAILED = "failed"


@unique
class WarningCode(StrEnum):
    """Machine-readable anomaly codes.

    Every warning carries one of these alongside its human-readable explanation,
    so reports can be filtered and regressions asserted on a stable key rather
    than on wording. Seeded from the legacy warning catalogue
    (``docs/AUDIT.md`` section 6.5) plus the anomalies the brief adds.
    """

    NOT_A_NAME_VALUE_LINE = "not_a_name_value_line"
    MISSING_COLON = "missing_colon"
    FULL_WIDTH_COLON = "full_width_colon"
    ZERO_WIDTH_CHARACTER = "zero_width_character"
    USER_AGENT_EMPTY = "user_agent_empty"
    USER_AGENT_NOT_A_TOKEN = "user_agent_not_a_token"  # noqa: S105 # nosec B105 - a code, not a credential
    RULE_BEFORE_ANY_USER_AGENT = "rule_before_any_user_agent"
    PATH_MISSING_LEADING_SLASH = "path_missing_leading_slash"
    FULL_URL_IN_PATH_FIELD = "full_url_in_path_field"
    MISSPELLED_DIRECTIVE = "misspelled_directive"
    SITEMAP_NOT_ABSOLUTE_URL = "sitemap_not_absolute_url"
    SITEMAP_CROSS_HOST = "sitemap_cross_host"
    CRAWL_DELAY_NOT_NUMERIC = "crawl_delay_not_numeric"
    CRAWL_DELAY_OUTSIDE_GROUP = "crawl_delay_outside_group"
    CRAWL_DELAY_DUPLICATE = "crawl_delay_duplicate"
    DUPLICATE_GROUP_MERGED = "duplicate_group_merged"
    CONFLICTING_ALLOW_DISALLOW = "conflicting_allow_disallow"
    SHADOWED_RULE = "shadowed_rule"
    REDUNDANT_RULE = "redundant_rule"
    UNREACHABLE_RULE = "unreachable_rule"
    EMPTY_DISALLOW = "empty_disallow"
    BLANKET_DISALLOW_WITH_SITEMAPS = "blanket_disallow_with_sitemaps"
    DUPLICATE_HOST_DIRECTIVE = "duplicate_host_directive"
    UNSUPPORTED_DIRECTIVE = "unsupported_directive"
    UNKNOWN_DIRECTIVE = "unknown_directive"
    INVALID_UTF8 = "invalid_utf8"
    ENCODING_LOSSY = "encoding_lossy"
    ENCODING_MISMATCH = "encoding_mismatch"
    OVERSIZE_TRUNCATED = "oversize_truncated"
    CONTENT_AFTER_LIMIT = "content_after_limit"
    HTML_SERVED_AS_ROBOTS = "html_served_as_robots"
    EXCESSIVE_COMMENTS = "excessive_comments"
    NON_ASCII_UNENCODED_PATH = "non_ascii_unencoded_path"
    CLOUDFLARE_MANAGED_SECTION = "cloudflare_managed_section"
    PROFILE_DISAGREEMENT = "profile_disagreement"
    EXTENSION_VALUE_INVALID = "extension_value_invalid"


# --------------------------------------------------------------------------- #
# when another adapter may be tried
# --------------------------------------------------------------------------- #
# A pure rule over RetrievalStatus, here rather than in the ladder that applies
# it, because it is the single place where "we do not escalate past a refusal"
# is either true or false. ADR 0003 section 3.

REFUSAL_STATUSES: Final[frozenset[RetrievalStatus]] = frozenset(
    {
        RetrievalStatus.CHALLENGE_DETECTED,
        RetrievalStatus.ACCESS_DENIED,
        RetrievalStatus.RATE_LIMITED,
    }
)
"""The origin answered, and the answer was no.

These have no outgoing edge in the adapter ladder. Trying a different client
after one of them is not a compatibility retry, it is an attempt to get a
different answer to a question already answered — which is the thing this
system does not do. AUDIT.md CF-31.
"""

ESCALATABLE_STATUSES: Final[frozenset[RetrievalStatus]] = frozenset(
    {
        RetrievalStatus.TIMEOUT,
        RetrievalStatus.CONNECTION_FAILURE,
        RetrievalStatus.TLS_FAILURE,
    }
)
"""The server gave no answer at all, and a different client might get one.

Exactly the legacy ``EDGE_ELIGIBLE`` set in spirit (``src/robots/fetch.js``:
``ETIMEDOUT``, ``ECONNRESET``, ``EPROTO``, ``ERR_SSL_*``,
``UNABLE_TO_VERIFY_LEAF_SIGNATURE``), and it keeps that list's deliberate
exclusions: a DNS failure, a blocked address, a redirect limit and a cancelled
attempt are not things a second TLS stack can fix.

Three absences are worth naming, because each is a judgement rather than an
oversight:

``DNS_FAILURE`` — the name does not resolve. Every adapter asks the same
resolver, so a second attempt is a second identical failure.

``SERVER_ERROR`` — a 500 is an answer. The origin was reached and its server
failed; another client reaches the same server.

``INVALID_CONTENT`` — an HTML body served for ``/robots.txt``. ADR 0003 allows
escalating "a JS-only response that is not a challenge", and a browser is
exactly what would render one. But the browser adapter classifies the bytes it
captured *before* rendering, so it would reach the same verdict from the same
bytes: escalation cannot change this one as the system is built.
Rendering-dependent retrieval is recorded as a gap in docs/LIMITATIONS.md
rather than implemented as an escalation that could not help.
"""


TRANSIENT_STATUSES: Final[frozenset[RetrievalStatus]] = frozenset(
    {
        RetrievalStatus.TIMEOUT,
        RetrievalStatus.CONNECTION_FAILURE,
        RetrievalStatus.SERVER_ERROR,
    }
)
"""Failures a later run may legitimately retry, with bounded backoff.

Not the same question as escalation, and not a superset of it: ``SERVER_ERROR``
is worth asking again tomorrow but not worth asking again now with a different
client, and ``TLS_FAILURE`` is the reverse — another TLS stack may succeed
immediately, while a repeat of the same handshake will not.

``RATE_LIMITED`` is excluded on purpose. It is a refusal, honoured by not
asking again in this run and respecting ``Retry-After``, never by retrying.
"""


def may_escalate(status: RetrievalStatus) -> bool:
    """Is this a failure a different client could legitimately fix?

    Allow-list, not deny-list, and deliberately so: a new ``RetrievalStatus``
    is non-escalatable until somebody argues otherwise in a commit, which is
    the safe direction for a rule about not pushing past refusals.
    """
    return status in ESCALATABLE_STATUSES
