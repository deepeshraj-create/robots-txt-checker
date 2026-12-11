"""What one retrieval outcome means, and what may happen next. Pure.

The Master Agent explains every final status the same way, so the dashboard and a report can
never disagree. Each explanation answers the questions the operator asks of a failure:

* whether it was a **technical** failure (no usable answer arrived) or a **restriction** (the
  site answered and said no);
* whether another configured method was **eligible** — exactly ``may_escalate``, never more;
* whether a **retry** is permitted, and on what terms;
* whether the **site owner** has to act before anything changes.

Nothing here proposes a way around a refusal. A challenge, a CAPTCHA, a denial or a rate limit
is answered with "stop; ask the owner", never with another client, address or identity; every
text is checked against the refused vocabulary in ``safety.py`` by the tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from robots_intel.domain.status import RetrievalStatus, may_escalate

__all__ = [
    "OutcomeClass",
    "OutcomeGuidance",
    "explain_outcome",
    "outcome_class",
]


class OutcomeClass(StrEnum):
    """The twelve outcome classes the operator sees. Coarser than ``RetrievalStatus``, never wrong."""

    SUCCESS = "success"
    CLOUDFLARE_CHALLENGE = "cloudflare_challenge"
    CAPTCHA = "captcha"
    ACCESS_DENIED = "access_denied"
    RATE_LIMITED = "rate_limited"
    DNS_FAILURE = "dns_failure"
    TLS_FAILURE = "tls_failure"
    CONNECTION_FAILURE = "connection_failure"
    TIMEOUT = "timeout"
    SERVER_ERROR = "server_error"
    INVALID_CONTENT = "invalid_content"
    ADAPTER_UNAVAILABLE = "adapter_unavailable"
    NOT_FOUND = "not_found"
    """Not a failure: no robots.txt exists, which RFC 9309 reads as full allow."""
    POLICY_REFUSED = "policy_refused"
    """This platform's own guard refused the request; nothing was sent."""


@dataclass(frozen=True, slots=True)
class OutcomeGuidance:
    outcome: OutcomeClass
    happened: str
    restriction: bool
    """``True`` when the site answered and said no; ``False`` for a technical failure."""
    fallback_eligible: bool
    retry: str
    owner_action: bool
    is_success: bool = False


_SUCCESS: Final = frozenset({RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS})


def outcome_class(status: RetrievalStatus | None, *, captcha: bool = False) -> OutcomeClass:
    """The operator-facing class. ``None`` means no method could run at all.

    ``captcha`` comes from the Master Agent's challenge classification (an interactive CAPTCHA or
    Turnstile); without it a challenge is reported as a challenge, not guessed narrower. A 403 is
    never called a Cloudflare challenge here: only ``CHALLENGE_DETECTED`` is.
    """
    mapping: dict[RetrievalStatus, OutcomeClass] = {
        RetrievalStatus.SUCCESS: OutcomeClass.SUCCESS,
        RetrievalStatus.REDIRECTED_SUCCESS: OutcomeClass.SUCCESS,
        RetrievalStatus.ACCESS_DENIED: OutcomeClass.ACCESS_DENIED,
        RetrievalStatus.CLIENT_ERROR: OutcomeClass.ACCESS_DENIED,
        RetrievalStatus.RATE_LIMITED: OutcomeClass.RATE_LIMITED,
        RetrievalStatus.DNS_FAILURE: OutcomeClass.DNS_FAILURE,
        RetrievalStatus.TLS_FAILURE: OutcomeClass.TLS_FAILURE,
        RetrievalStatus.CONNECTION_FAILURE: OutcomeClass.CONNECTION_FAILURE,
        RetrievalStatus.TIMEOUT: OutcomeClass.TIMEOUT,
        RetrievalStatus.SERVER_ERROR: OutcomeClass.SERVER_ERROR,
        RetrievalStatus.INVALID_CONTENT: OutcomeClass.INVALID_CONTENT,
        RetrievalStatus.OVERSIZE: OutcomeClass.INVALID_CONTENT,
        RetrievalStatus.TOO_MANY_REDIRECTS: OutcomeClass.INVALID_CONTENT,
        RetrievalStatus.NOT_FOUND: OutcomeClass.NOT_FOUND,
        RetrievalStatus.BLOCKED_BY_POLICY: OutcomeClass.POLICY_REFUSED,
    }
    if status is None:
        return OutcomeClass.ADAPTER_UNAVAILABLE
    if status is RetrievalStatus.CHALLENGE_DETECTED:
        return OutcomeClass.CAPTCHA if captcha else OutcomeClass.CLOUDFLARE_CHALLENGE
    return mapping.get(status, OutcomeClass.INVALID_CONTENT)


_STOP: Final = "No automatic retry. Retrieval stopped for this origin; asking again changes nothing."
_OWNER: Final = (
    "Only the site owner can change this, for example by allowing this bot's documented "
    "User-Agent in their security rules; record that configuration, do not work around it."
)

_TEXT: Final[dict[OutcomeClass, tuple[str, bool, str, bool]]] = {
    # outcome: (what happened, restriction, retry, owner action)
    OutcomeClass.SUCCESS: ("A robots.txt was retrieved and validated.", False, "Not needed.", False),
    OutcomeClass.CLOUDFLARE_CHALLENGE: (
        "A bot challenge was served instead of the file. "
        "It is recorded as served, and nothing was done to pass it.",
        True,
        _STOP,
        True,
    ),
    OutcomeClass.CAPTCHA: (
        "A CAPTCHA was served instead of the file. "
        "It is recorded as served, and nothing was done to pass it.",
        True,
        _STOP,
        True,
    ),
    OutcomeClass.ACCESS_DENIED: (
        "The server refused the request (for example 401 or 403). That alone does not identify a "
        "Cloudflare challenge.",
        True,
        _STOP,
        True,
    ),
    OutcomeClass.RATE_LIMITED: (
        "The server asked for fewer requests (429).",
        True,
        "Only after the server's Retry-After has passed, in a later run, at the polite rate.",
        False,
    ),
    OutcomeClass.DNS_FAILURE: (
        "The host name did not resolve. Another client resolves it the same way, so no fallback runs.",
        False,
        "A later run, once the name resolves; check the spelling and the DNS records.",
        False,
    ),
    OutcomeClass.TLS_FAILURE: (
        "The TLS handshake failed before any HTTP answer.",
        False,
        "A later run; the certificate or TLS configuration may need the owner's attention.",
        False,
    ),
    OutcomeClass.CONNECTION_FAILURE: (
        "No connection could be made, so no HTTP answer arrived.",
        False,
        "A later run; the host may be down or unreachable from this network.",
        False,
    ),
    OutcomeClass.TIMEOUT: (
        "No answer arrived within the time limit.",
        False,
        "A later run; the server may be slow or unreachable from this network.",
        False,
    ),
    OutcomeClass.SERVER_ERROR: (
        "The server failed (5xx). RFC 9309 treats the site as fully disallowed meanwhile.",
        False,
        "A later run; the failure is on the server.",
        False,
    ),
    OutcomeClass.INVALID_CONTENT: (
        "An answer arrived but it is not a usable robots.txt (HTML, a redirect loop or an oversize "
        "body). It was not parsed as rules.",
        False,
        "A later run only if the owner changes what /robots.txt serves.",
        True,
    ),
    OutcomeClass.ADAPTER_UNAVAILABLE: (
        "No configured retrieval method could run on this machine, so nothing was sent.",
        False,
        "After the operator installs or enables a method; see the skipped list.",
        False,
    ),
    OutcomeClass.NOT_FOUND: (
        "The server says no robots.txt exists (404/410). RFC 9309 reads that as full allow.",
        False,
        "Not needed.",
        False,
    ),
    OutcomeClass.POLICY_REFUSED: (
        "This platform's own safety policy refused the request; nothing was sent.",
        False,
        "Not by this platform; the target is out of scope.",
        False,
    ),
}


def explain_outcome(status: RetrievalStatus | None, *, captcha: bool = False) -> OutcomeGuidance:
    """The explanation of one final status. ``None`` means no method could run."""
    outcome = outcome_class(status, captcha=captcha)
    happened, restriction, retry, owner = _TEXT[outcome]
    return OutcomeGuidance(
        outcome=outcome,
        happened=happened,
        restriction=restriction,
        fallback_eligible=status is not None and may_escalate(status),
        retry=retry,
        owner_action=owner,
        is_success=status in _SUCCESS,
    )
