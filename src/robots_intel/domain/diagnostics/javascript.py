"""JavaScript: can our browser run it, and does an answer need it?

``docs/AUDIT.md`` CF-24 and CF-25. Two questions that sound alike and are not:

**CF-24 — the browser's own capability.** The browser self-test loads three
pages from a probe site on 127.0.0.1 that this system serves itself, and reads
back what the page's script could do: run at all, resolve a promise, see
``DOMContentLoaded``, call ``fetch`` on its own origin, use storage and
cookies. ``analyse_capabilities`` turns one such visit into one of the legacy
categories. This is about *our* browser; no origin is involved.

**CF-25 — what an origin's answer needs.** A robots.txt URL sometimes answers
with HTML. That HTML is either a challenge (a gate between us and the file) or
a JavaScript application shell (the site's router answering every path,
``/robots.txt`` included). They look alike — little text, a lot of script —
and they mean different things: a challenge is a refusal and the ladder stops;
an application shell is a soft 404 and the file simply is not there.
``diagnose_javascript`` asks ``challenges.py`` first and only then reads the
page as an application.

The departure from the legacy module is the remediation. ``diagnose/
javascript.js`` answered "the page probably needs JavaScript" with "render it
in a browser for extraction". Whatever a renderer would produce from an
application shell is *site content*, which this system may not read, and it is
never a robots.txt. So the advice here is that there is nothing to render.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum, unique
from typing import Final

from robots_intel.domain.diagnostics.browser import BrowserOutcome
from robots_intel.domain.diagnostics.challenges import classify_challenge
from robots_intel.domain.diagnostics.markup import readable_text
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.status import ChallengeClass, Confidence, EvidenceBasis, Severity

__all__ = [
    "MODULE",
    "CapabilityProbe",
    "JavaScriptDiagnosis",
    "JsCapabilityReport",
    "JsCategory",
    "JsRequirement",
    "JsSignals",
    "ProbeVisit",
    "analyse_capabilities",
    "diagnose_javascript",
    "js_signals",
]

MODULE: Final = "javascript"
EVIDENCE_LIMIT: Final = 200
MAX_LISTED: Final = 5
"""At most this many console errors or failed resources become findings."""

SCAN_LIMIT: Final = 64 * 1024
"""How much of a body the markup scan reads. An application shell declares itself
in its first few kilobytes; the cap keeps a pathological body from costing more."""


@unique
class JsCategory(StrEnum):
    """The browser's JavaScript capability, as one word. The legacy categories."""

    OK = "ok"
    BROWSER_CONFIGURATION_ISSUE = "browser_configuration_issue"
    JAVASCRIPT_EXECUTION_ISSUE = "javascript_execution_issue"
    NETWORK_RESOURCE_FAILURE = "network_resource_failure"
    WEBSITE_CHALLENGE_INDICATOR = "website_challenge_indicator"
    UNKNOWN = "unknown"


@unique
class JsRequirement(StrEnum):
    """Does an HTML answer build its content with JavaScript?"""

    LIKELY = "likely"
    POSSIBLE = "possible"
    UNLIKELY = "unlikely"
    NOT_HTML = "not_html"


# --------------------------------------------------------------------------- #
# CF-24: the browser's capability, from the self-test


def _flag(data: Mapping[str, object], key: str) -> bool | None:
    value = data.get(key)
    return value if isinstance(value, bool) else None


@dataclass(frozen=True, slots=True)
class CapabilityProbe:
    """What the probe page's script recorded. ``None`` means not recorded."""

    js_ran: bool = False
    dom_ready: bool | None = None
    promise: bool | None = None
    fetch: bool | None = None
    fetch_error: str | None = None
    local_storage: bool | None = None
    session_storage: bool | None = None
    cookies: bool | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, object] | None) -> CapabilityProbe | None:
        """Read the page's record. Anything not a boolean is treated as unrecorded."""
        if not data:
            return None
        error = data.get("fetchError")
        return cls(
            js_ran=data.get("js") is True,
            dom_ready=_flag(data, "domReady"),
            promise=_flag(data, "promise"),
            fetch=_flag(data, "fetch"),
            fetch_error=str(error)[:EVIDENCE_LIMIT] if error is not None else None,
            local_storage=_flag(data, "localStorage"),
            session_storage=_flag(data, "sessionStorage"),
            cookies=_flag(data, "cookies"),
        )


@dataclass(frozen=True, slots=True)
class ProbeVisit:
    """One self-test page, as the browser saw it."""

    page: str
    outcome: BrowserOutcome
    probe: CapabilityProbe | None = None
    console_errors: tuple[str, ...] = ()
    uncaught_errors: tuple[str, ...] = ()
    failed_resources: tuple[str, ...] = ()
    error: str | None = None
    challenge: str | None = None


@dataclass(frozen=True, slots=True)
class JsCapabilityReport:
    category: JsCategory
    findings: tuple[Finding, ...]


def _clip(text: str) -> str:
    return text if len(text) <= EVIDENCE_LIMIT else text[: EVIDENCE_LIMIT - 1] + "…"


def _ours(
    code: str, summary: str, evidence: str, severity: Severity, remediation: str | None = None
) -> Finding:
    """A finding about our browser. We ran the page, so what it recorded is confirmed."""
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=Confidence.CONFIRMED,
        basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
        summary=summary,
        evidence=_clip(evidence),
        remediation=remediation,
    )


_CONFIG_KEYS: Final = (
    ("local_storage", "localStorage"),
    ("session_storage", "sessionStorage"),
    ("cookies", "cookies"),
)


def analyse_capabilities(visit: ProbeVisit) -> JsCapabilityReport:
    """Classify one self-test visit. The order of the checks is the legacy order.

    Configuration outranks execution, which outranks the network: a browser
    with storage switched off will fail a page's script for that reason, and
    reporting the script failure first would hide the cause.
    """
    where = visit.page
    if visit.outcome is BrowserOutcome.CHALLENGE:
        finding = _ours(
            "js_probe_met_a_challenge",
            "The page was a challenge; the browser stopped without running it.",
            f"{where}: {visit.challenge or 'challenge'}",
            Severity.WARNING,
        )
        return JsCapabilityReport(JsCategory.WEBSITE_CHALLENGE_INDICATOR, (finding,))

    if visit.outcome is not BrowserOutcome.OK:
        finding = _ours(
            "js_probe_could_not_run",
            "The capability probe could not run.",
            f"{where}: {visit.outcome.value}" + (f": {visit.error}" if visit.error else ""),
            Severity.ERROR,
        )
        category = (
            JsCategory.BROWSER_CONFIGURATION_ISSUE
            if visit.outcome is BrowserOutcome.BROWSER_UNAVAILABLE
            else JsCategory.UNKNOWN
        )
        return JsCapabilityReport(category, (finding,))

    probe = visit.probe
    if probe is None or not probe.js_ran:
        finding = _ours(
            "js_did_not_run",
            "JavaScript did not execute in this browser context.",
            f"{where}: the page's script recorded nothing",
            Severity.ERROR,
            "Enable JavaScript for the browser context this rung uses.",
        )
        return JsCapabilityReport(JsCategory.BROWSER_CONFIGURATION_ISSUE, (finding,))

    findings: list[Finding] = []
    config_issues = [label for attribute, label in _CONFIG_KEYS if getattr(probe, attribute) is False]
    findings.extend(
        _ours(
            f"js_{label.lower()}_unavailable",
            f"{label} is not available in this browser context.",
            f"{where}: {label} = false",
            Severity.WARNING,
            f"Allow {label} for the browser context this rung uses.",
        )
        for label in config_issues
    )
    if probe.promise is not True:
        findings.append(
            _ours(
                "js_promise_did_not_resolve",
                "Promises did not resolve.",
                f"{where}: promise = {probe.promise}",
                Severity.ERROR,
            )
        )
    if probe.dom_ready is not True:
        findings.append(
            _ours(
                "js_dom_ready_not_seen",
                "DOMContentLoaded was not observed.",
                f"{where}: domReady = {probe.dom_ready}",
                Severity.WARNING,
            )
        )
    findings.extend(
        _ours(
            "js_uncaught_exception",
            "An uncaught JavaScript exception occurred.",
            f"{where}: {error}",
            Severity.WARNING,
        )
        for error in visit.uncaught_errors[:MAX_LISTED]
    )
    findings.extend(
        _ours("js_console_error", "The page logged a console error.", f"{where}: {error}", Severity.INFO)
        for error in visit.console_errors[:MAX_LISTED]
    )
    if probe.fetch is not True:
        findings.append(
            _ours(
                "js_same_origin_fetch_failed",
                "fetch() to the page's own origin failed.",
                f"{where}: {probe.fetch_error or probe.fetch}",
                Severity.WARNING,
            )
        )
    findings.extend(
        _ours("js_resource_failed", "A page resource failed to load.", f"{where}: {resource}", Severity.INFO)
        for resource in visit.failed_resources[:MAX_LISTED]
    )

    if config_issues:
        category = JsCategory.BROWSER_CONFIGURATION_ISSUE
    elif visit.uncaught_errors or probe.promise is not True:
        category = JsCategory.JAVASCRIPT_EXECUTION_ISSUE
    elif visit.failed_resources or probe.fetch is not True:
        category = JsCategory.NETWORK_RESOURCE_FAILURE
    elif visit.console_errors:
        category = JsCategory.JAVASCRIPT_EXECUTION_ISSUE
    else:
        category = JsCategory.OK
    return JsCapabilityReport(category, tuple(findings))


# --------------------------------------------------------------------------- #
# CF-25: does an HTML answer need JavaScript, and is it a challenge instead?


_HTML: Final = re.compile(r"<(?:!doctype\s+html|html|head|body|script|div)\b", re.IGNORECASE)
_SCRIPT_TAG: Final = re.compile(r"<script\b", re.IGNORECASE)
_EMPTY_ROOT: Final = re.compile(
    r"""<(div|main|section)\b[^>]*\bid=["'](?:root|app|__next|__nuxt|svelte)["'][^>]*>\s*</\1>""",
    re.IGNORECASE,
)
_NOSCRIPT_ASKS_JS: Final = re.compile(
    r"<noscript\b[^>]*>[^<]{0,400}?(?:enable javascript|javascript is (?:required|disabled)"
    r"|requires javascript|turn on javascript|needs? javascript)",
    re.IGNORECASE,
)
_INLINE_DATA: Final = re.compile(
    r"<script\b[^>]*>[^<]{0,200}?\b(?:var|let|const)\s+\w+\s*=\s*[\[{]", re.IGNORECASE
)
_FRAMEWORKS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("Next.js", re.compile(r"__NEXT_DATA__|/_next/static/", re.IGNORECASE)),
    ("Nuxt", re.compile(r"window\.__NUXT__|/_nuxt/", re.IGNORECASE)),
    ("React", re.compile(r"data-reactroot|react-dom", re.IGNORECASE)),
    ("Angular", re.compile(r"\bng-version=|<app-root\b", re.IGNORECASE)),
    ("Vue", re.compile(r"data-v-[0-9a-f]{6,}|data-server-rendered", re.IGNORECASE)),
    ("Svelte", re.compile(r"svelte-[a-z0-9]{5,}", re.IGNORECASE)),
)
_LITTLE_TEXT: Final = 300
_SHELL_TEXT: Final = 800


@dataclass(frozen=True, slots=True)
class JsSignals:
    """What the markup of one HTML answer says about needing JavaScript."""

    requirement: JsRequirement
    text_length: int = 0
    scripts: int = 0
    empty_root: bool = False
    noscript_asks_js: bool = False
    inline_data: bool = False
    frameworks: tuple[str, ...] = ()
    markers: tuple[str, ...] = ()


def js_signals(body: str) -> JsSignals:
    """Read one body's markup. Text that is not HTML is ``NOT_HTML``.

    The legacy thresholds, kept: an empty application root or a ``<noscript>``
    asking for JavaScript with under 800 characters of readable text is
    ``LIKELY``; any script with under 300 characters is ``LIKELY``; a framework
    marker or inline page data is ``POSSIBLE``.
    """
    head = body[:SCAN_LIMIT]
    if not _HTML.search(head):
        return JsSignals(JsRequirement.NOT_HTML)
    text = readable_text(head)
    scripts = len(_SCRIPT_TAG.findall(head))
    empty_root = bool(_EMPTY_ROOT.search(head))
    noscript = bool(_NOSCRIPT_ASKS_JS.search(head))
    inline = bool(_INLINE_DATA.search(head))
    frameworks = tuple(name for name, pattern in _FRAMEWORKS if pattern.search(head))

    markers: list[str] = []
    if empty_root:
        markers.append("empty application root element")
    if noscript:
        markers.append("<noscript> asks for JavaScript")
    if inline:
        markers.append("inline script assigns page data")
    if scripts and len(text) < _LITTLE_TEXT:
        markers.append(f"{len(text)} characters of readable text with {scripts} script(s)")

    if ((empty_root or noscript) and len(text) < _SHELL_TEXT) or (scripts and len(text) < _LITTLE_TEXT):
        requirement = JsRequirement.LIKELY
    elif frameworks or inline:
        requirement = JsRequirement.POSSIBLE
    else:
        requirement = JsRequirement.UNLIKELY
    return JsSignals(
        requirement=requirement,
        text_length=len(text),
        scripts=scripts,
        empty_root=empty_root,
        noscript_asks_js=noscript,
        inline_data=inline,
        frameworks=frameworks,
        markers=tuple(markers),
    )


@dataclass(frozen=True, slots=True)
class JavaScriptDiagnosis:
    """The answer to CF-25 for one observation.

    ``challenge`` is what ``challenges.py`` said. When it is anything but
    ``NONE``, ``requirement`` is not evaluated: a challenge page needs
    JavaScript by design, and calling it a JavaScript-only site would turn a
    refusal into a rendering problem.
    """

    requirement: JsRequirement
    challenge: ChallengeClass
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    @property
    def is_application_shell(self) -> bool:
        return self.challenge is ChallengeClass.NONE and self.requirement is JsRequirement.LIKELY


NOTHING_TO_RENDER: Final = (
    "Nothing to retry and nothing to render: whatever a renderer would produce here is site content, "
    "not a robots.txt. Treat the file as unavailable."
)


def _diagnose_one(url: str, response: ResponseObservation) -> JavaScriptDiagnosis:
    signals = js_signals(response.body)
    if signals.requirement is JsRequirement.NOT_HTML:
        return JavaScriptDiagnosis(JsRequirement.NOT_HTML, ChallengeClass.NONE)

    challenge = classify_challenge(Observation(url=url, http=response))
    if challenge.challenge_class is not ChallengeClass.NONE:
        finding = Finding(
            module=MODULE,
            code="script_page_is_a_challenge",
            severity=Severity.INFO,
            confidence=challenge.confidence,
            basis=EvidenceBasis.RESPONSE_BODY,
            summary="The scripted page is a challenge, not a JavaScript application; see challenge findings.",
            evidence=_clip(f"{response.source}: {challenge.challenge_class.value}"),
        )
        return JavaScriptDiagnosis(signals.requirement, challenge.challenge_class, (finding,))

    if signals.requirement is JsRequirement.LIKELY:
        finding = Finding(
            module=MODULE,
            code="robots_txt_answered_by_a_javascript_application",
            severity=Severity.WARNING,
            confidence=Confidence.INDICATED,
            basis=EvidenceBasis.RESPONSE_BODY,
            summary="The robots.txt URL answered with a JavaScript application shell, not a file.",
            evidence=_clip(f"{response.source}: {'; '.join(signals.markers)}"),
            remediation=NOTHING_TO_RENDER,
        )
        return JavaScriptDiagnosis(signals.requirement, ChallengeClass.NONE, (finding,))

    if signals.requirement is JsRequirement.POSSIBLE:
        finding = Finding(
            module=MODULE,
            code="javascript_framework_markers",
            severity=Severity.INFO,
            confidence=Confidence.POSSIBLE,
            basis=EvidenceBasis.RESPONSE_BODY,
            summary="The HTML answer carries front-end framework markers.",
            evidence=_clip(f"{response.source}: {', '.join(signals.frameworks) or 'inline page data'}"),
        )
        return JavaScriptDiagnosis(signals.requirement, ChallengeClass.NONE, (finding,))

    return JavaScriptDiagnosis(signals.requirement, ChallengeClass.NONE)


_REQUIREMENT_RANK: Final = {
    JsRequirement.LIKELY: 0,
    JsRequirement.POSSIBLE: 1,
    JsRequirement.UNLIKELY: 2,
    JsRequirement.NOT_HTML: 3,
}


def diagnose_javascript(observation: Observation) -> JavaScriptDiagnosis:
    """Across every response observed: a challenge in either wins, then the strongest requirement."""
    diagnoses = [_diagnose_one(observation.url, response) for response in observation.responses]
    if not diagnoses:
        return JavaScriptDiagnosis(JsRequirement.NOT_HTML, ChallengeClass.NONE)
    findings = tuple(finding for diagnosis in diagnoses for finding in diagnosis.findings)
    challenged = next((d for d in diagnoses if d.challenge is not ChallengeClass.NONE), None)
    if challenged is not None:
        return JavaScriptDiagnosis(challenged.requirement, challenged.challenge, findings)
    best = min(diagnoses, key=lambda diagnosis: _REQUIREMENT_RANK[diagnosis.requirement])
    return JavaScriptDiagnosis(best.requirement, ChallengeClass.NONE, findings)
