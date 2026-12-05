"""Known defects in a robots.txt client, and the patches that fix them.

CF-42 and CF-38 in ``docs/AUDIT.md``, reimplemented from
``cloudflare-master-agent/src/detector.js`` (``KNOWN_DEFECTS``) and
``patches.js`` (``TEMPLATES``, ``proposePatch``, ``validatePatchProposal``).

**Whose defects.** The legacy agent served other crawlers, which *reported*
a defect name with each failure. Here the client is this system's own, so a
defect is *recognised* from its findings as well — a ``cf-mitigated:
challenge`` on an attempt the adapter did not classify as a challenge is the
first defect in the catalogue, observed rather than reported. A reported name
is still accepted (``defect_named``), for a caller describing another client.

**What a patch is.** A proposal for a human: a title, the reasoning, the files
of *this* tree it would touch, a test plan and a rollback. Nothing here writes
a file, opens a branch or applies anything, and every proposal says it needs
approval. A proposal that describes a way around an access decision, or
targets a path outside the tree, is refused (``validate_patch_proposal``).

Pure: no I/O. The target paths are strings; a test checks each exists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.safety import circumvention_terms
from robots_intel.domain.errors import RefusedProposalError
from robots_intel.domain.status import RetrievalStatus

__all__ = [
    "TEMPLATES",
    "DefectEvidence",
    "KnownDefect",
    "PatchCheck",
    "PatchProposal",
    "PatchTemplate",
    "PatchValidation",
    "defect_named",
    "propose_patch",
    "recognise_defects",
    "validate_patch_proposal",
]


@unique
class KnownDefect(StrEnum):
    """The legacy catalogue, names unchanged so a reported name still matches."""

    MISSING_CHALLENGE_HEADER_DETECTION = "missing_cf_header_detection"
    CHALLENGE_PARSED_AS_CONTENT = "challenge_parsed_as_empty"
    CHALLENGE_TREATED_AS_MISSING_ROBOTS = "challenge_treated_as_missing_robots"
    IGNORES_RETRY_AFTER = "ignores_retry_after"
    MALFORMED_REQUEST = "malformed_request"


@dataclass(frozen=True, slots=True)
class DefectEvidence:
    """A defect, and the finding or status that shows it."""

    defect: KnownDefect
    evidence: str


_CONFIRMED_CHALLENGE: Final = "challenge_confirmed"
_PARSED_STATUSES: Final = frozenset(
    {RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS, RetrievalStatus.INVALID_CONTENT}
)
_IGNORED_RETRY_AFTER: Final = frozenset(
    {"rate_limit_refusal_retried", "behaviour_retries_beyond_the_budget", "behaviour_kept_going_after_errors"}
)
_MALFORMED: Final = frozenset({"http_request_rejected_as_malformed"})


def recognise_defects(
    findings: tuple[Finding, ...], *, status: RetrievalStatus
) -> tuple[DefectEvidence, ...]:
    """Every catalogued defect these findings show, in catalogue order.

    The three challenge defects are one fact read three ways: a confirmed
    challenge whose attempt ended with a status other than
    ``CHALLENGE_DETECTED``. Which status it ended with says which mistake the
    client made with it.
    """
    found: dict[KnownDefect, str] = {}
    confirmed = next((f for f in findings if f.code == _CONFIRMED_CHALLENGE), None)
    if confirmed is not None and status is not RetrievalStatus.CHALLENGE_DETECTED:
        if status is RetrievalStatus.NOT_FOUND:
            defect = KnownDefect.CHALLENGE_TREATED_AS_MISSING_ROBOTS
        elif status in _PARSED_STATUSES:
            defect = KnownDefect.CHALLENGE_PARSED_AS_CONTENT
        else:
            defect = KnownDefect.MISSING_CHALLENGE_HEADER_DETECTION
        found[defect] = f"{confirmed.evidence}; attempt ended as {status.value}"
    for finding in findings:
        if finding.code in _IGNORED_RETRY_AFTER:
            found.setdefault(KnownDefect.IGNORES_RETRY_AFTER, f"{finding.code}: {finding.evidence}")
        if finding.code in _MALFORMED:
            found.setdefault(KnownDefect.MALFORMED_REQUEST, f"{finding.code}: {finding.evidence}")
    return tuple(DefectEvidence(defect, found[defect]) for defect in KnownDefect if defect in found)


def defect_named(name: str) -> KnownDefect | None:
    """A reported defect name, looked up in the catalogue. Unknown is ``None``, not an error."""
    try:
        return KnownDefect(name.strip().lower())
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# patches
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class PatchTemplate:
    title: str
    rationale: str
    suggested_change: str
    target_files: tuple[str, ...]
    tests: tuple[str, ...]


TEMPLATES: Final[dict[KnownDefect, PatchTemplate]] = {
    KnownDefect.MISSING_CHALLENGE_HEADER_DETECTION: PatchTemplate(
        title="Classify cf-mitigated: challenge before any status-based classification",
        rationale=(
            "The confirming header was present but the attempt was classified by its status code. "
            "A challenge is the site's access decision and must stop the ladder as one."
        ),
        suggested_change=(
            "In the shared evidence helper, test the cf-mitigated header (any case, any of several "
            "values) before mapping the status code, and return CHALLENGE_DETECTED when it is present."
        ),
        target_files=(
            "src/robots_intel/infrastructure/retrieval/evidence.py",
            "tests/unit/test_challenge_classification.py",
        ),
        tests=(
            "403 with cf-mitigated: challenge is CHALLENGE_DETECTED",
            "403 without cf-mitigated stays ACCESS_DENIED",
            "200 without the header is unchanged",
        ),
    ),
    KnownDefect.CHALLENGE_PARSED_AS_CONTENT: PatchTemplate(
        title="Never parse a challenge page as a robots.txt",
        rationale=(
            "A challenge document is an access outcome, not a file. Parsing it yields rules the site "
            "never published."
        ),
        suggested_change=(
            "Return the challenge status before content validation, so no parse is attempted and the "
            "policy stays unknown."
        ),
        target_files=(
            "src/robots_intel/infrastructure/retrieval/evidence.py",
            "src/robots_intel/application/use_cases/analyse_origin.py",
        ),
        tests=(
            "a 200 challenge page yields CHALLENGE_DETECTED and no ParseResult",
            "an ordinary robots.txt is still parsed",
        ),
    ),
    KnownDefect.CHALLENGE_TREATED_AS_MISSING_ROBOTS: PatchTemplate(
        title="Do not read a challenged robots.txt as an absent one",
        rationale=(
            "A 404 that carries a confirmed challenge says nothing about the rules. Reading it as "
            "'no robots.txt' would turn a refusal into full permission."
        ),
        suggested_change=(
            "Check for the confirming challenge header before mapping 404 or 410 to NOT_FOUND, so the "
            "policy is unknown rather than full allow."
        ),
        target_files=("src/robots_intel/infrastructure/retrieval/evidence.py",),
        tests=(
            "404 with cf-mitigated: challenge is CHALLENGE_DETECTED and the verdict is unknown",
            "404 without the header is still NOT_FOUND",
        ),
    ),
    KnownDefect.IGNORES_RETRY_AFTER: PatchTemplate(
        title="Honour Retry-After and stop after the retry budget",
        rationale="Retrying past a refusal or a server-given wait is impolite and earns a longer one.",
        suggested_change=(
            "Feed Retry-After to the run's one rate limiter, cap the wait by policy, and stop the host "
            "once the retry budget is spent. Same client, same profile, later."
        ),
        target_files=(
            "src/robots_intel/infrastructure/system.py",
            "src/robots_intel/application/use_cases/retrieve_robots.py",
        ),
        tests=(
            "429 with Retry-After: 7 waits at least 7 s before one more request",
            "a Retry-After above the cap is capped, then the host stops",
            "after the budget no further request is made",
        ),
    ),
    KnownDefect.MALFORMED_REQUEST: PatchTemplate(
        title="Fix the malformed request this client sends",
        rationale="400, 405, 411, 413, 414, 415 and 431 usually mean the request itself was invalid.",
        suggested_change=(
            "Record the request line and header names (never values) for the failing URL, validate the "
            "URL before sending, and add a test that reproduces the rejected request."
        ),
        target_files=(
            "src/robots_intel/infrastructure/retrieval/http.py",
            "src/robots_intel/infrastructure/retrieval/curl.py",
        ),
        tests=(
            "the rejected request is reproduced in a unit test",
            "an invalid URL is refused before sending",
        ),
    ),
}
"""One template per catalogued defect; a test asserts none is missing and that
every target file exists in this tree."""


@dataclass(frozen=True, slots=True)
class PatchProposal:
    """A proposed change for a human to review. Never applied by this system."""

    defect: KnownDefect | None
    title: str
    rationale: str
    suggested_change: str
    target_files: tuple[str, ...]
    test_plan: tuple[str, ...]
    rollback: str
    approval_required: bool = True
    status: str = "proposed"
    safety_note: str = "Proposal only. No file is modified and no access decision is worked against."


@dataclass(frozen=True, slots=True)
class PatchCheck:
    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True, slots=True)
class PatchValidation:
    checks: tuple[PatchCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> tuple[str, ...]:
        return tuple(
            f"{check.name}: {check.detail}" if check.detail else check.name
            for check in self.checks
            if not check.passed
        )


_DRIVE: Final = re.compile(r"^[A-Za-z]:")
_SECRET_OR_VCS: Final = re.compile(r"(?:^|/)\.(?:env|git)(?:[./]|$)")
_ALLOWED_ROOTS: Final = ("src/robots_intel/", "tests/", "docs/", "alembic/")


def _safe_path(path: str) -> bool:
    return (
        bool(path)
        and not path.startswith("/")
        and not _DRIVE.match(path)
        and "\\" not in path
        and ".." not in path.split("/")
        and not _SECRET_OR_VCS.search(path)
        and path.startswith(_ALLOWED_ROOTS)
    )


def validate_patch_proposal(proposal: PatchProposal) -> PatchValidation:
    """The legacy three checks, plus a test plan and a rollback being present."""
    text = f"{proposal.title} {proposal.rationale} {proposal.suggested_change}"
    refused = circumvention_terms(text)
    unsafe = tuple(path for path in proposal.target_files if not _safe_path(path))
    return PatchValidation(
        (
            PatchCheck("no_access_evasion_instructions", not refused, ", ".join(refused)),
            PatchCheck(
                "safe_relative_target_paths",
                bool(proposal.target_files) and not unsafe,
                ", ".join(unsafe) if unsafe else ("no target files" if not proposal.target_files else ""),
            ),
            PatchCheck("human_approval_required", proposal.approval_required is True),
            PatchCheck("test_plan_present", bool(proposal.test_plan)),
            PatchCheck("rollback_present", bool(proposal.rollback.strip())),
        )
    )


def propose_patch(defect: KnownDefect) -> PatchProposal:
    """The template for ``defect``, as a proposal — validated before it is returned."""
    template = TEMPLATES[defect]
    files = ", ".join(template.target_files)
    proposal = PatchProposal(
        defect=defect,
        title=template.title,
        rationale=template.rationale,
        suggested_change=template.suggested_change,
        target_files=template.target_files,
        test_plan=(*template.tests, "run the full gate (pytest, mypy, ruff, lint-imports) before merging"),
        rollback=(
            f"The change is limited to {files}. Roll back by reverting its commit; no data migration "
            "is involved. Re-run the gate after the revert."
        ),
    )
    validation = validate_patch_proposal(proposal)
    if not validation.passed:  # pragma: no cover - a template that fails is a bug, caught by tests
        raise RefusedProposalError(f"patch for {defect.value}", reasons=validation.failures)
    return proposal
