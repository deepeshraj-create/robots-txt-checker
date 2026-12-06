"""The JSON Schema of the JSON report (Stage 9c, brief §7.7 "JSON Schema committed").

Generated from code so the enums cannot drift from the domain, and committed
as ``docs/api/report.schema.json`` by ``scripts/export_report_schema.py``
(``--check`` in the gate). One schema describes both producers: the CLI's
in-memory report (``build_report``) and the streamed export, which adds an
``export`` block and writes ``run`` last.

Scope, said plainly: the top level, every per-origin field and the blocks a
consumer filters on (retrieval, bots, catalogue bots, rules) are typed field
by field; the deeper evidence blocks (diagnosis, discovery, history, the
parse's directives) are typed as objects with their required keys. ``null``
is allowed wherever the report writes "not known".
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Final

from robots_intel.domain.status import (
    BotVerdict,
    ContentValidity,
    DiscoveryStatus,
    EffectivePolicyStatus,
    HistoricalStatus,
    RetrievalStatus,
    RunState,
)
from robots_intel.infrastructure.reporting.json_report import SCHEMA_VERSION

__all__ = ["REPORT_SCHEMA_ID", "report_schema"]

REPORT_SCHEMA_ID: Final = f"urn:robots-intel:report-schema:{SCHEMA_VERSION}"
"""A URN, not a URL: the no-crawl harness allows no URL in the source that is not a robots.txt,
and a schema id is a name, never something to fetch."""


def _enum(kind: type[StrEnum], *, nullable: bool = False) -> dict[str, Any]:
    values: list[Any] = [member.value for member in kind]
    if nullable:
        values.append(None)
    return {"enum": values}


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


STR: Final = {"type": "string"}
INT: Final = {"type": "integer"}
NUM: Final = {"type": "number"}
BOOL: Final = {"type": "boolean"}
OBJ: Final = {"type": "object"}


def _object(required: dict[str, Any], optional: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "required": sorted(required),
        "properties": {**required, **(optional or {})},
    }


def _array(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


def report_schema() -> dict[str, Any]:
    probe = _object({"path": STR, "allowed": BOOL})
    rule = _object(
        {
            "line": INT,
            "allow": BOOL,
            "pattern": STR,
            "normalized_pattern": STR,
            "specificity": INT,
            "shadowed": BOOL,
            "redundant": BOOL,
            "unreachable": BOOL,
        }
    )
    group = _object({"index": INT, "start_line": INT, "tokens": _array(STR), "rules": _array(rule)})
    analysis = _object(
        {
            "parser_version": STR,
            "encoding": OBJ,
            "line_count": INT,
            "directives": _array(OBJ),
            "groups": _array(group),
            "sitemaps": _array(_object({"line": INT, "url": STR, "fetched": {"const": False}})),
            "content_signals": OBJ,
            "warnings": _array(_object({"code": STR, "severity": STR, "message": STR})),
            "cloudflare_managed_lines": _array(INT),
        }
    )
    retrieval = _object(
        {
            "adapter": STR,
            "status": _enum(RetrievalStatus),
            "http_status": _nullable(INT),
            "requested_url": STR,
            "final_url": STR,
            "started_at": STR,
            "finished_at": STR,
            "headers": _array(_object({"name": STR, "value": STR})),
            "redirect_chain": _array(
                _object(
                    {"index": INT, "url": STR, "status": INT, "policy_checked": BOOL, "ssrf_checked": BOOL}
                )
            ),
        }
    )
    bot = _object(
        {
            "token": STR,
            "verdict": _enum(BotVerdict),
            "policy_status": _enum(EffectivePolicyStatus),
            "named_in_file": BOOL,
            "probe_results": _array(probe),
        }
    )
    catalogue_bot = _object(
        {
            "token": STR,
            "name": STR,
            "operator": STR,
            "purpose": STR,
            "verified": BOOL,
            "verdict": _enum(BotVerdict),
            "policy_status": _enum(EffectivePolicyStatus),
            "named_in_file": BOOL,
            "profile_used": STR,
            "probe_results": _array(_object({"path": STR, "allowed": BOOL})),
        }
    )
    origin = _object(
        {
            "origin_id": STR,
            "origin": STR,
            "robots_url": STR,
            "retrieval_status": _enum(RetrievalStatus),
            "policy_status": _enum(EffectivePolicyStatus),
            "content_validity": _enum(ContentValidity, nullable=True),
            "rules_were_read": BOOL,
            "retrieval": retrieval,
            "ladder": _object({"escalated": BOOL, "stop_reason": STR, "attempts": _array(OBJ)}),
            "analysis": _nullable(analysis),
            "bots": _array(bot),
            "catalogue_bots": _array(catalogue_bot),
            "notes": _array(STR),
            "diagnosis": _nullable(_object({"version": STR, "status": STR, "provider": OBJ})),
            "discovery": _nullable(_object({"status": _enum(DiscoveryStatus), "hosts": _array(OBJ)})),
            "history": _nullable(_object({"status": _enum(HistoricalStatus)})),
            "limits_note": STR,
        }
    )
    rejected = _object({"source": STR, "row": _nullable(INT), "original": STR, "code": STR, "reason": STR})
    return {
        "$id": REPORT_SCHEMA_ID,
        "title": "robots-intel report",
        "description": (
            "JSON Schema draft 2020-12 (validators default to it). "
            "The JSON report of one run: CLI report and API export alike. "
            "An unreadable robots.txt is policy_status 'unknown', never permission to crawl. "
            "A sitemap is declared, never fetched (fetched is always false)."
        ),
        **_object(
            {
                "schema_version": {"const": SCHEMA_VERSION},
                "report_version": STR,
                "generated_at": STR,
                "run": _object(
                    {
                        "run_id": STR,
                        "state": _enum(RunState),
                        "origin_count": INT,
                        "completed_count": INT,
                        "failed_count": INT,
                        "readable_count": INT,
                    }
                ),
                "inputs": _object({"rejected": _array(rejected), "duplicates": _array(OBJ)}),
                "bot_catalogue": _nullable(OBJ),
                "origins": _array(origin),
            },
            {"export": _object({"export_id": STR, "options": OBJ})},
        ),
    }
