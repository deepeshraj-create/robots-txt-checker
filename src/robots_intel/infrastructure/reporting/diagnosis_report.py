"""The Master Agent's diagnosis, as a report object. CF-41 and CF-43.

One function, used twice: inline in the run report (``json_report``) and as
the on-demand diagnosis report (``ReportDiagnosis``), so the two cannot
describe a diagnosis differently.

**Built on demand, never stored** (CF-43, after the legacy ``reports.js``). A
diagnosis is a pure function of the attempts the run stored, so the report is
recomputed from them when asked for, and deleting the run's records deletes
the report with them — there is no second copy to forget. The cost is that a
report built later reflects the *current* diagnostic rules; ``version`` says
which rules drew it.

Every failure carries both halves of CF-41: ``failure.code`` and
``root_cause.cause`` for a machine, ``failure.explanation`` and
``root_cause.explanation`` for a person.
"""

from __future__ import annotations

from typing import Any, Final

from robots_intel.application.use_cases.diagnose_retrieval import RetrievalDiagnosis
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.recovery import Recommendation

__all__ = ["DIAGNOSIS_STATEMENT", "KEY_FINDINGS", "diagnosis_document"]

DIAGNOSIS_STATEMENT: Final = (
    "Diagnosis only. Nothing was solved, bypassed or retried to get past a refusal, and nothing is "
    "claimed about a bot-protection service's internal rules or scores beyond the evidence listed."
)

KEY_FINDINGS: Final = 12
"""How many findings the summary lists, most severe first. All are in ``findings``."""

_SEVERITY_ORDER: Final = {"error": 0, "warning": 1, "info": 2}


def _finding(finding: Finding) -> dict[str, Any]:
    return {
        "module": finding.module,
        "code": finding.code,
        "severity": str(finding.severity),
        "confidence": str(finding.confidence),
        "basis": str(finding.basis),
        "summary": finding.summary,
        "evidence": finding.evidence,
        "remediation": finding.remediation,
    }


def _recommendation(recommendation: Recommendation) -> dict[str, Any]:
    return {
        "action": str(recommendation.action),
        "reason": recommendation.reason,
        "next_step": recommendation.next_step,
        "expected_outcome": recommendation.expected_outcome,
        "evidence": list(recommendation.evidence),
        "required_authorization": recommendation.required_authorization,
        "risk": recommendation.risk,
        "human_approval_required": recommendation.human_approval_required,
        "retry_delay_seconds": recommendation.retry_delay_seconds,
    }


def diagnosis_document(result: RetrievalDiagnosis) -> dict[str, Any]:
    diagnosis = result.diagnosis
    failure = diagnosis.failure
    root = diagnosis.root_cause
    plan = result.plan
    ranked = sorted(diagnosis.findings, key=lambda f: _SEVERITY_ORDER.get(str(f.severity), 3))
    return {
        "version": diagnosis.version,
        "status": str(diagnosis.status),
        "failure": {"code": failure[0], "explanation": failure[1]} if failure else None,
        "provider": {
            "name": str(diagnosis.provider.provider),
            "confidence": str(diagnosis.provider.confidence),
        },
        "challenge": {
            "class": str(diagnosis.challenge.challenge_class),
            "confidence": str(diagnosis.challenge.confidence),
            "confirmed": diagnosis.challenge.is_confirmed,
            "error_code": diagnosis.challenge.error_code,
        },
        "root_cause": (
            {
                "cause": str(root.cause),
                "confidence": root.score,
                "threshold": root.min_confidence,
                "explanation": root.explanation,
                "reason": root.reason or None,
                "supporting": [f"{f.module}: {f.code}: {f.evidence}" for f in root.supporting],
                "contradicting": [f"{f.module}: {f.code}: {f.summary}" for f in root.contradicting],
                "alternatives": [{"cause": str(cause), "score": score} for cause, score in root.alternatives],
            }
            if root is not None
            else None
        ),
        "recovery": (
            {
                "primary_action": str(plan.primary_action),
                "needs_a_person": plan.needs_a_person,
                "recommendations": [_recommendation(r) for r in plan.recommendations],
                "human_task": (
                    {
                        "url": plan.human_task.url,
                        "authorization_reference": plan.human_task.authorization_reference,
                        "instructions": plan.human_task.instructions,
                        "state": plan.human_task.state,
                        "automated": plan.human_task.automated,
                    }
                    if plan.human_task
                    else None
                ),
            }
            if plan is not None
            else None
        ),
        "defects": [{"defect": str(d.defect), "evidence": d.evidence} for d in diagnosis.defects],
        "patch_proposals": [
            {
                "defect": str(p.defect) if p.defect else None,
                "title": p.title,
                "rationale": p.rationale,
                "suggested_change": p.suggested_change,
                "target_files": list(p.target_files),
                "test_plan": list(p.test_plan),
                "rollback": p.rollback,
                "approval_required": p.approval_required,
                "status": p.status,
                "safety_note": p.safety_note,
            }
            for p in result.patches
        ],
        "probe": (
            {
                "ran": True,
                "reached": diagnosis.probe.reached,
                "failure": str(diagnosis.probe.failure) if diagnosis.probe.failure else None,
                "tls_verified": diagnosis.probe.tls_verified,
            }
            if diagnosis.probe is not None
            else {"ran": False}
        ),
        "ip": (
            {
                "ip": result.ip.ip,
                "provider": result.ip.provider,
                "source": result.ip.source or None,
                "lookup_error": result.ip.lookup_error,
                "cached": result.ip.cached,
            }
            if result.ip is not None
            else None
        ),
        "modules_run": list(diagnosis.modules_run),
        "modules_skipped": [{"module": module, "reason": reason} for module, reason in diagnosis.skipped],
        "key_findings": [_finding(f) for f in ranked[:KEY_FINDINGS]],
        "findings": [_finding(f) for f in diagnosis.findings],
        "statement": DIAGNOSIS_STATEMENT,
    }
