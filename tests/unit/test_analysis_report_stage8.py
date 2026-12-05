"""Stage 8 in the report and the CLI: per-rule analysis and the catalogued bots (ADR 0020).

Built through ``interpret_execution``, the function the live path uses, from
constructed evidence (labelled: no request is made).
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import replace
from typing import Any

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RawBody
from robots_intel.application.use_cases.analyse_origin import OriginAnalysis, interpret_execution
from robots_intel.domain.status import BotVerdict, WarningCode
from robots_intel.infrastructure.reporting.json_report import REPORT_VERSION, build_report
from robots_intel.interfaces.cli.main import _print_catalogue
from tests.fixtures.sample_run import sample_execution, sample_options, sample_run, unreadable_run

GENERATED_AT = "2026-12-05T00:00:00+00:00"

SHADOWING = b"""User-agent: *
Disallow: /folder
Allow: /folder
Disallow: /a
Disallow: /a

User-agent: GPTBot
Disallow: /
"""


def analysis_of(content: bytes) -> OriginAnalysis:
    execution = sample_execution(with_redirect=False)
    body = RawBody(
        content, hashlib.sha256(content).hexdigest(), truncated=False, declared_length=len(content)
    )
    plan = plan_origins(["https://example.com"])
    return interpret_execution(plan.resources[0], replace(execution, body=body), sample_options())


def test_each_rule_in_the_report_carries_its_analysis() -> None:
    origin = build_report(sample_run(), generated_at=GENERATED_AT)["origins"][0]
    rules: list[dict[str, Any]] = [r for g in origin["analysis"]["groups"] for r in g["rules"]]
    admin = next(r for r in rules if r["pattern"] == "/admin")
    assert admin["meaning"] == "Blocks every path that starts with '/admin'."
    assert admin["matching"] == "prefix"
    assert admin["applies_to"] == ["*"]
    assert admin["beaten_by_line"] is None
    empty = next(r for r in rules if r["empty_value"])
    assert empty["meaning"].startswith("Allows everything")


def test_dead_rules_are_flagged_and_warned_about() -> None:
    analysis = analysis_of(SHADOWING)
    codes = [w.code for w in analysis.warnings]
    assert WarningCode.SHADOWED_RULE in codes
    assert WarningCode.REDUNDANT_RULE in codes
    assert analysis.rules is not None
    shadowed = analysis.rules.for_line(2)
    assert shadowed is not None
    assert shadowed.shadowed
    assert shadowed.beaten_by is not None
    assert shadowed.beaten_by.line == 3


def test_every_catalogued_bot_is_judged_and_the_catalogue_says_it_is_unverified() -> None:
    report = build_report(sample_run(), generated_at=GENERATED_AT)
    assert report["report_version"] == REPORT_VERSION == "1.1.0"
    catalogue = report["bot_catalogue"]
    assert catalogue["entries"] == 20
    assert len(catalogue["unverified"]) == 20
    bots = report["origins"][0]["catalogue_bots"]
    assert len(bots) == 20
    googlebot = next(b for b in bots if b["token"] == "Googlebot")
    assert googlebot["profile_used"] == "google"
    assert googlebot["named_in_file"] is True
    assert googlebot["verdict"] == "allowed"  # its own group has an empty Disallow
    gptbot = next(b for b in bots if b["token"] == "GPTBot")
    assert gptbot["verdict"] == "partially_blocked"  # falls back to the * group
    assert gptbot["verified"] is False
    assert gptbot["last_verified"] is None


def test_unread_rules_give_unknown_for_every_bot_never_allowed() -> None:
    (origin,) = build_report(unreadable_run(), generated_at=GENERATED_AT)["origins"]
    assert {b["verdict"] for b in origin["catalogue_bots"]} == {"unknown"}
    assert origin["analysis"] is None


def test_without_a_catalogue_there_is_no_catalogue_section() -> None:
    run = replace(sample_run(), catalogue=None)
    assert build_report(run, generated_at=GENERATED_AT)["bot_catalogue"] is None


def test_the_cli_names_restricted_bots_and_counts_the_rest() -> None:
    analysis = analysis_of(SHADOWING)
    blocked = {p.bot.token for p in analysis.bots if p.verdict is BotVerdict.FULLY_BLOCKED}
    assert blocked == {"GPTBot"}
    stream = io.StringIO()
    _print_catalogue(analysis, stream)
    line = stream.getvalue()
    assert "catalogue (20 bots, 20 entries unverified)" in line
    assert "fully_blocked: GPTBot" in line
    assert "partially_blocked: " in line
    empty = io.StringIO()
    _print_catalogue(replace(analysis, bots=()), empty)
    assert empty.getvalue() == ""
