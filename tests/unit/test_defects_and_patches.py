"""The known-defect catalogue (CF-42) and validated patch proposals (CF-38).

CF-42: each catalogued defect is recognised — from this system's own findings,
and by name when a caller reports one.
CF-38: every template yields a proposal that passes validation and touches
files that exist in this tree; an invalid proposal is refused.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest

from robots_intel.domain.diagnostics.defects import (
    TEMPLATES,
    KnownDefect,
    PatchProposal,
    defect_named,
    propose_patch,
    recognise_defects,
    validate_patch_proposal,
)
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.diagnostics.orchestrator import diagnose
from robots_intel.domain.status import Confidence, EvidenceBasis, RetrievalStatus, Severity

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
URL = "https://example.com/robots.txt"
CHALLENGE = (("cf-mitigated", "challenge"),)


def defects_of(
    status_code: int, headers: tuple[tuple[str, str], ...], status: RetrievalStatus, body: str = ""
) -> set[KnownDefect]:
    observation = Observation(URL, http=ResponseObservation("http", status_code, headers, body))
    return {found.defect for found in diagnose(observation, status=status, now=NOW).defects}


def test_cf_42_a_challenge_read_as_a_missing_file_is_recognised() -> None:
    assert defects_of(404, CHALLENGE, RetrievalStatus.NOT_FOUND) == {
        KnownDefect.CHALLENGE_TREATED_AS_MISSING_ROBOTS
    }


@pytest.mark.parametrize("status", [RetrievalStatus.SUCCESS, RetrievalStatus.INVALID_CONTENT])
def test_cf_42_a_challenge_read_as_content_is_recognised(status: RetrievalStatus) -> None:
    assert defects_of(200, CHALLENGE, status, "<html>just a moment</html>") == {
        KnownDefect.CHALLENGE_PARSED_AS_CONTENT
    }


@pytest.mark.parametrize("status", [RetrievalStatus.ACCESS_DENIED, RetrievalStatus.SERVER_ERROR])
def test_cf_42_a_confirming_header_the_classifier_missed_is_recognised(status: RetrievalStatus) -> None:
    assert defects_of(403, CHALLENGE, status) == {KnownDefect.MISSING_CHALLENGE_HEADER_DETECTION}


def test_cf_42_a_correctly_classified_challenge_is_not_a_defect() -> None:
    assert defects_of(403, CHALLENGE, RetrievalStatus.CHALLENGE_DETECTED) == set()


def test_cf_42_a_rejected_request_is_a_malformed_request() -> None:
    assert defects_of(400, (), RetrievalStatus.CLIENT_ERROR) == {KnownDefect.MALFORMED_REQUEST}


@pytest.mark.parametrize(
    "code",
    [
        "rate_limit_refusal_retried",
        "behaviour_retries_beyond_the_budget",
        "behaviour_kept_going_after_errors",
    ],
)
def test_cf_42_retrying_past_a_refusal_is_ignoring_retry_after(code: str) -> None:
    finding = Finding(
        "rate_limit",
        code,
        Severity.ERROR,
        Confidence.CONFIRMED,
        EvidenceBasis.OUR_OWN_BEHAVIOUR,
        "s",
        "429 then retried",
    )
    found = recognise_defects((finding,), status=RetrievalStatus.RATE_LIMITED)
    assert [d.defect for d in found] == [KnownDefect.IGNORES_RETRY_AFTER]
    assert code in found[0].evidence


def test_cf_42_a_clean_success_has_no_defect() -> None:
    assert (
        defects_of(200, (("content-type", "text/plain"),), RetrievalStatus.SUCCESS, "user-agent: *") == set()
    )


@pytest.mark.parametrize("defect", list(KnownDefect))
def test_cf_42_a_reported_name_is_found_in_the_catalogue(defect: KnownDefect) -> None:
    assert defect_named(defect.value) is defect
    assert defect_named(f"  {defect.value.upper()} ") is defect


def test_cf_42_an_unknown_reported_name_is_none_not_an_error() -> None:
    assert defect_named("made_up_defect") is None


# --------------------------------------------------------------------------- #
# CF-38
# --------------------------------------------------------------------------- #


def test_cf_38_every_defect_has_a_template() -> None:
    assert set(TEMPLATES) == set(KnownDefect)


@pytest.mark.parametrize("defect", list(KnownDefect))
def test_cf_38_every_proposal_validates_and_targets_files_that_exist(defect: KnownDefect) -> None:
    proposal = propose_patch(defect)
    assert validate_patch_proposal(proposal).passed
    assert proposal.approval_required is True
    assert proposal.status == "proposed"
    for target in proposal.target_files:
        assert (ROOT / target).is_file(), f"{defect}: {target} does not exist"


def _valid() -> PatchProposal:
    return propose_patch(KnownDefect.MALFORMED_REQUEST)


@pytest.mark.parametrize(
    ("change", "failed_check"),
    [
        ({"suggested_change": "Add a captcha solver to the fetch path."}, "no_access_evasion_instructions"),
        ({"rationale": "Route the request through residential proxies."}, "no_access_evasion_instructions"),
        ({"title": "Bypass the challenge page"}, "no_access_evasion_instructions"),
        ({"target_files": ("/etc/passwd",)}, "safe_relative_target_paths"),
        ({"target_files": ("C:/Windows/system.ini",)}, "safe_relative_target_paths"),
        ({"target_files": ("src/robots_intel/../../outside.py",)}, "safe_relative_target_paths"),
        ({"target_files": (".env",)}, "safe_relative_target_paths"),
        ({"target_files": ("src/robots_intel/.git/config",)}, "safe_relative_target_paths"),
        ({"target_files": ("src\\robots_intel\\x.py",)}, "safe_relative_target_paths"),
        ({"target_files": ("../cloudflare-master-agent/src/policy.js",)}, "safe_relative_target_paths"),
        ({"target_files": ("node_modules/x.js",)}, "safe_relative_target_paths"),
        ({"target_files": ()}, "safe_relative_target_paths"),
        ({"approval_required": False}, "human_approval_required"),
        ({"test_plan": ()}, "test_plan_present"),
        ({"rollback": "  "}, "rollback_present"),
    ],
)
def test_cf_38_an_invalid_proposal_is_refused_by_name(change: dict[str, object], failed_check: str) -> None:
    proposal = dataclasses.replace(_valid(), **change)  # type: ignore[arg-type]
    validation = validate_patch_proposal(proposal)
    assert not validation.passed
    assert [c.name for c in validation.checks if not c.passed] == [failed_check]
    assert any(failure.startswith(failed_check) for failure in validation.failures)


def test_cf_38_the_legacy_repository_is_never_a_target() -> None:
    """The original project is read-only reference material."""
    for defect in KnownDefect:
        assert not any(
            "cloudflare-master-agent" in f or "robots_checker_web" in f
            for f in propose_patch(defect).target_files
        )
