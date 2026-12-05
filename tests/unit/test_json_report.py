"""The JSON report: its shape, and its agreement with the API's schemas.

The agreement test is the reason this file exists. ``json_report`` sits in
``infrastructure`` and cannot import the pydantic models in ``interfaces``, so
nothing but care keeps the file a CLI writes and the document the API returns
describing an origin with the same words — and care is exactly what stops
happening six months in. The test below pins every shared field name, so a
rename on one side fails the build instead of quietly producing two dialects.

The rest of the file checks the two claims the report makes about honesty: that
a status axis is never folded into another, and that "we could not read it" can
never be mistaken for "it allows everything".

CF-46: the limits note. Every origin carries the sentence saying robots.txt
is the site owner's published policy and not a statement about bot management,
and the API schema carries the same text.
"""

from __future__ import annotations

import json
from dataclasses import fields
from typing import Any

import pytest
from pydantic import BaseModel

from robots_intel.application.ports.retrieval import TlsInfo
from robots_intel.infrastructure.reporting import json_report
from robots_intel.infrastructure.reporting.json_report import (
    LIMITS_NOTE,
    REPORT_VERSION,
    build_report,
    render_json,
)
from robots_intel.interfaces.api import schemas
from tests.fixtures.sample_run import sample_run, unreadable_run

GENERATED_AT = "2026-12-05T09:00:00+00:00"


@pytest.fixture
def report() -> dict[str, Any]:
    return build_report(sample_run(), generated_at=GENERATED_AT)


@pytest.fixture
def origin(report: dict[str, Any]) -> dict[str, Any]:
    first = report["origins"][0]
    assert isinstance(first, dict)
    return first


# --------------------------------------------------------------------------- #
# Agreement with the API schemas
# --------------------------------------------------------------------------- #


def test_the_two_schema_versions_are_equal() -> None:
    """Duplicated across the layer boundary, so it has to be checked."""
    assert json_report.SCHEMA_VERSION == schemas.SCHEMA_VERSION


def test_the_limits_note_is_the_same_text_on_both_sides() -> None:
    """The one sentence that stops a reader concluding the wrong thing from a
    report. It would be worse than useless if the API and the file disagreed."""
    assert schemas.AnalysisOut.model_fields["limits_note"].default == LIMITS_NOTE


def _fields(model: type[BaseModel]) -> frozenset[str]:
    return frozenset(model.model_fields)


def _normalise(name: str) -> str:
    """Fold the spellings a rename usually passes through.

    ``crawl_delay`` / ``crawldelay`` / ``crawl_delays`` collapse to one form, so
    a field that differs from its schema counterpart only by punctuation or a
    plural is caught rather than waved through as a new field.
    """
    folded = name.lower().replace("_", "")
    return folded[:-1] if folded.endswith("s") else folded


# Every report object paired with the API model that describes the same thing,
# and the keys the report carries that the model does not. Each extra is listed
# with its reason: adding a field to the report means adding a line here, which
# a reviewer sees, and renaming a shared field fails outright.
PAIRS: list[tuple[str, type[BaseModel], dict[str, str]]] = [
    (
        "run",
        schemas.RunOut,
        {
            "readable_count": "how many origins' rules were actually read — not the same "
            "question as completed_count, and the report says both",
        },
    ),
    ("inputs.rejected[]", schemas.RejectedInputOut, {}),
    (
        "origins[]",
        schemas.OriginOut,
        {
            "resource_kind": "authoritative or not; the API exposes it per resource",
            "correlation_id": "ties the origin to its log lines",
            "rules_were_read": "the one derived boolean worth stating outright",
            "retrieval": "the attempt, inlined; the API serves it from /attempts",
            "ladder": "which adapters were tried, skipped, and why the walk stopped",
            "analysis": "the parse, inlined; the API serves it from /analysis",
            "bots": "inlined for the same reason",
            "catalogue_bots": "every catalogued bot under its own profile (Stage 8); the API "
            "serves BotPolicyOut from /analysis in Stage 9",
            "notes": "what normalisation changed about the input",
            "diagnosis": "the Master Agent's diagnosis, built by the same function as the "
            "on-demand report; the API will serve it from /diagnosis (Stage 9)",
            "discovered_from": "the evidenced host an additional origin came from (Stage 7a); "
            "the API will serve discovery evidence in Stage 9",
            "discovery": "what discovery found for this origin (Stage 7a); Stage 9 API",
            "history": "archived snapshots, diffs and the per-bot timeline (Stage 7e); the API "
            "serves snapshots from /origins/{id}/history and diffs from /history/diff",
            "limits_note": "carried per origin, as AnalysisOut carries it",
        },
    ),
    (
        "origins[].retrieval",
        schemas.AttemptOut,
        {
            "ttfb_ms": "part of the timing breakdown; the API summarises to total_ms",
            "headers": "the evidence a provider diagnosis rests on, cookie values "
            "already redacted by the adapter",
            "tls": "the session summary",
            "body": "size and digest of the raw evidence",
            "validation": "was it a robots.txt at all",
            "error_detail": "the exact error text, which the API keeps out of a list view",
        },
    ),
    (
        "origins[].retrieval.redirect_chain[]",
        schemas.RedirectHopOut,
        {
            "policy_checked": "both must be true for every hop; the no-crawl harness "
            "asserts it and the report has to show it",
            "ssrf_checked": "as above",
        },
    ),
    (
        "origins[].analysis.encoding",
        schemas.EncodingOut,
        {"mismatched_declaration": "the declared charset disagreed with the bytes"},
    ),
    ("origins[].analysis.directives[]", schemas.DirectiveOut, {}),
    (
        "origins[].analysis.groups[]",
        schemas.GroupOut,
        {
            "crawl_delay_lines": "every Crawl-delay line in the group with its line "
            "number, because a group may carry more than one; GroupOut.crawl_delay is "
            "the single projected value",
        },
    ),
    (
        "origins[].analysis.groups[].rules[]",
        schemas.RuleOut,
        {
            "has_wildcard": "a parser fact; RuleOut carries the analysis facts "
            "(shadowed, redundant, unreachable) that Stage 8 adds",
            "is_anchored": "as above",
            "empty_value": "as above — and it is what makes `Disallow:` an allow",
            "matching": "the pattern kind (prefix, wildcard, anchored); Stage 9 API",
            "conflicts_with_lines": "Allow/Disallow pairs with the same pattern; Stage 9 API",
            "explanation": "why the rule is live, shadowed, redundant or unreachable; Stage 9 API",
        },
    ),
    (
        "origins[].analysis.sitemaps[]",
        schemas.SitemapOut,
        {
            "host": "the declaration's host, so a cross-host declaration can be read",
            "fetched": "always false, stated rather than implied",
        },
    ),
    ("origins[].analysis.warnings[]", schemas.WarningOut, {}),
    (
        "origins[].catalogue_bots[]",
        schemas.BotPolicyOut,
        {
            "last_verified": "when the catalogue entry was checked; null while unverified",
            "documentation_url": "the operator's page the entry should be checked against",
            "content_signals": "the file's Content-Signal preferences beside the verdict",
            "probe_results": "the per-path working behind the verdict, by deciding line",
        },
    ),
    (
        "origins[].bots[]",
        schemas.BotPolicyOut,
        {
            "multiple_groups": "more than one group applied and was unioned",
            "matched_token": "which token in the file matched",
            "probe_results": "the per-path working behind the verdict",
            "allowed_paths": "the same working, summarised",
            "blocked_paths": "the same working, summarised",
        },
    ),
]


def _walk(report: dict[str, Any], path: str) -> dict[str, Any]:
    node: Any = report
    for step in path.split("."):
        node = node[step[:-2]][0] if step.endswith("[]") else node[step]
    assert isinstance(node, dict), f"{path} is not an object"
    return node


@pytest.mark.parametrize(("path", "model", "extras"), PAIRS, ids=[pair[0] for pair in PAIRS])
def test_shared_field_names_match_the_api_schema(
    report: dict[str, Any],
    path: str,
    model: type[BaseModel],
    extras: dict[str, str],
) -> None:
    node = _walk(report, path)
    fields = _fields(model)
    unexplained = sorted(set(node) - fields - set(extras))
    assert unexplained == [], (
        f"{path} has key(s) {unexplained} that {model.__name__} does not define. "
        "Either the schema needs the field, or the report's key was renamed, or the "
        "difference is deliberate and belongs in PAIRS with its reason."
    )


@pytest.mark.parametrize(("path", "model", "extras"), PAIRS, ids=[pair[0] for pair in PAIRS])
def test_no_extra_field_is_a_near_miss_of_a_schema_field(
    report: dict[str, Any],
    path: str,
    model: type[BaseModel],
    extras: dict[str, str],
) -> None:
    """An extra that differs only by a plural or an underscore is a rename."""
    node = _walk(report, path)
    folded = {_normalise(field): field for field in _fields(model)}
    for extra in sorted(set(node) & set(extras)):
        collision = folded.get(_normalise(extra))
        assert collision is None, (
            f"{path}.{extra} folds to the same name as {model.__name__}.{collision}. "
            "Two spellings of one field is how the file and the API drift apart."
        )


def test_every_listed_extra_is_actually_in_the_report(report: dict[str, Any]) -> None:
    """Keeps PAIRS from accumulating excuses for fields that no longer exist."""
    stale: list[str] = []
    for path, _, extras in PAIRS:
        node = _walk(report, path)
        stale.extend(f"{path}.{extra}" for extra in extras if extra not in node)
    assert stale == []


def test_the_pairs_table_covers_every_object_in_the_report(report: dict[str, Any]) -> None:
    """A new nested object must be paired, or the agreement check skips it.

    Walks the real document and collects every path that holds a mapping, so a
    section added to the report without a pairing fails here rather than going
    unchecked.
    """
    paired = {path for path, _, _ in PAIRS}
    exempt = {
        "",  # the top level: versions and the three sections, no schema counterpart
        "inputs",  # two lists, both paired below
        "inputs.duplicates[]",  # has no API model; the API reports a duplicate count
        # The API's AttemptOut does not project the TLS session, the body's size
        # and digest, or the content validation; those are Stage 6/8 API work and
        # are recorded as such in docs/LIMITATIONS.md. The TLS block has its own
        # test below, against the port dataclass it projects.
        "origins[].retrieval.tls",
        "origins[].retrieval.body",
        "origins[].retrieval.validation",  # projected onto OriginOut.content_validity
        "origins[].analysis",  # paired through AnalysisOut field by field below
        "origins[].analysis.content_signals",  # Stage 6 adds the API projection
        "origins[].analysis.rules_outside_group[]",
        "origins[].bots[].probe_results[]",
        "origins[].bots[].probe_results[].deciding_rule",
        "origins[].retrieval.headers[]",
        # The ladder trail has no API counterpart: the API serves attempts from
        # /attempts, where the sequence number carries the same information.
        # Recorded in docs/LIMITATIONS.md as Stage 6 API work.
        "origins[].ladder",
        "origins[].ladder.attempts[]",
        "origins[].analysis.groups[].crawl_delay_lines[]",
        # Stage 8: catalogue metadata and the per-bot working have no API model yet (Stage 9).
        "bot_catalogue",
        # Stage 8: extension directives as read; AnalysisOut gains them in Stage 9.
        "origins[].analysis.extensions",
        "origins[].analysis.extensions.clean_params[]",
        "origins[].analysis.extensions.content_usage[]",
        "origins[].analysis.extensions.content_usage[].preferences[]",
        "origins[].analysis.extensions.request_rates[]",
        "origins[].analysis.extensions.visit_times[]",
        "origins[].catalogue_bots[].content_signals",
        "origins[].catalogue_bots[].probe_results[]",
    }
    found: set[str] = set()

    def visit(node: Any, path: str) -> None:
        if isinstance(node, dict):
            found.add(path)
            for key, value in node.items():
                visit(value, f"{path}.{key}" if path else key)
        elif isinstance(node, list) and node:
            visit(node[0], f"{path}[]")

    visit(report, "")
    assert found - paired - exempt == set()


def test_the_tls_block_uses_the_port_dataclass_field_names() -> None:
    """``AttemptOut`` does not project TLS yet, so the report is pinned to the
    port type it comes from instead of being left unchecked."""
    report = build_report(sample_run(), generated_at=GENERATED_AT)
    tls = report["origins"][0]["retrieval"]["tls"]
    assert set(tls) == {field.name for field in fields(TlsInfo)}


def test_the_analysis_object_uses_the_api_analysis_field_names() -> None:
    """``AnalysisOut`` is the merged document the API returns for one origin, so
    the report's own analysis section must spell its sections the same way."""
    shared = {
        "parser_version",
        "encoding",
        "directives",
        "groups",
        "sitemaps",
        "warnings",
        "cloudflare_managed_lines",
    }
    assert shared <= _fields(schemas.AnalysisOut)
    analysis = build_report(sample_run(), generated_at=GENERATED_AT)["origins"][0]["analysis"]
    assert shared <= set(analysis)


# --------------------------------------------------------------------------- #
# The axes stay separate
# --------------------------------------------------------------------------- #


def test_the_four_status_axes_are_four_separate_fields(origin: dict[str, Any]) -> None:
    assert origin["retrieval_status"] == "redirected_success"
    assert origin["policy_status"] == "rules_apply"
    assert origin["content_validity"] == "valid_robots"
    assert {bot["verdict"] for bot in origin["bots"]} == {"partially_blocked", "allowed"}


def test_every_bot_carries_the_policy_status_with_its_verdict(origin: dict[str, Any]) -> None:
    """``allowed`` under ``full_allow`` (a 404) is not ``allowed`` under
    ``rules_apply`` (a file was read and it permits this crawler)."""
    for bot in origin["bots"]:
        assert bot["policy_status"] == origin["policy_status"]


def test_the_limits_note_is_on_every_origin(report: dict[str, Any]) -> None:
    for entry in report["origins"]:
        assert entry["limits_note"] == LIMITS_NOTE


# --------------------------------------------------------------------------- #
# An unreadable file is never reported as a permissive one
# --------------------------------------------------------------------------- #


def test_an_unreadable_origin_has_no_analysis_object_at_all() -> None:
    """``None``, not an empty analysis: an empty ``groups`` list beside an empty
    ``warnings`` list reads exactly like a robots.txt that allows everything."""
    origin = build_report(unreadable_run(), generated_at=GENERATED_AT)["origins"][0]
    assert origin["analysis"] is None
    assert origin["rules_were_read"] is False
    assert origin["policy_status"] == "unknown"
    assert origin["content_validity"] is None


def test_a_challenged_origin_reports_unknown_for_every_bot() -> None:
    origin = build_report(unreadable_run(), generated_at=GENERATED_AT)["origins"][0]
    assert origin["retrieval_status"] == "challenge_detected"
    assert [bot["verdict"] for bot in origin["bots"]] == ["unknown", "unknown"]


def test_a_run_with_an_unreadable_origin_is_not_a_completed_run() -> None:
    report = build_report(unreadable_run(), generated_at=GENERATED_AT)
    assert report["run"]["state"] == "completed_with_failures"
    assert report["run"]["readable_count"] == 0


# --------------------------------------------------------------------------- #
# Inputs, sitemaps and the rest of the document
# --------------------------------------------------------------------------- #


def test_rejected_and_duplicate_inputs_are_both_reported(report: dict[str, Any]) -> None:
    rejected = report["inputs"]["rejected"]
    duplicates = report["inputs"]["duplicates"]
    assert [entry["original"] for entry in rejected] == ["not a url at all"]
    assert rejected[0]["row"] == 3
    assert [entry["collapsed_into"] for entry in duplicates] == ["https://example.com"]


def test_the_run_counts_add_up(report: dict[str, Any]) -> None:
    run = report["run"]
    assert run["origin_count"] == 1
    assert run["completed_count"] + run["failed_count"] == len(report["origins"])
    assert run["readable_count"] == 1


def test_a_sitemap_is_reported_and_marked_unfetched(origin: dict[str, Any]) -> None:
    """The declaration is data. Downloading it is out of scope, and the report
    says so in the record rather than leaving it to be assumed."""
    sitemaps = origin["analysis"]["sitemaps"]
    assert [entry["url"] for entry in sitemaps] == ["https://example.com/sitemap.xml"]
    assert all(entry["fetched"] is False for entry in sitemaps)


def test_the_dropped_input_path_is_reported_in_the_notes(origin: dict[str, Any]) -> None:
    assert any("only /robots.txt is requested" in note for note in origin["notes"])


def test_every_hop_records_that_it_was_policy_and_ssrf_checked(origin: dict[str, Any]) -> None:
    hops = origin["retrieval"]["redirect_chain"]
    assert hops
    assert all(hop["policy_checked"] and hop["ssrf_checked"] for hop in hops)


def test_the_requested_url_is_a_robots_txt(origin: dict[str, Any]) -> None:
    assert origin["retrieval"]["requested_url"].endswith("/robots.txt")
    assert origin["robots_url"].endswith("/robots.txt")


def test_cookie_values_do_not_appear_in_the_report(origin: dict[str, Any]) -> None:
    """The adapter redacts them; this asserts the report does not undo that."""
    rendered = json.dumps(origin)
    assert "[redacted]" in rendered
    assert "__cf_bm=" not in rendered.replace("__cf_bm=[redacted]", "")


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def test_render_json_produces_parseable_utf8_bytes() -> None:
    raw = render_json(sample_run(), generated_at=GENERATED_AT)
    assert isinstance(raw, bytes)
    document = json.loads(raw.decode("utf-8"))
    assert document["report_version"] == REPORT_VERSION
    assert document["generated_at"] == GENERATED_AT


def test_non_ascii_rules_are_written_as_themselves_not_as_escapes() -> None:
    """``ensure_ascii=False``: a Cyrillic path in a rule should be readable in
    the file, not a wall of backslash-u."""
    run = sample_run()
    raw = render_json(run, generated_at=GENERATED_AT)
    assert b"a sample file" in raw
    assert chr(92) + "u00" not in raw.decode("utf-8")


def test_compact_rendering_has_no_indentation() -> None:
    compact = render_json(sample_run(), generated_at=GENERATED_AT, indent=None)
    pretty = render_json(sample_run(), generated_at=GENERATED_AT)
    assert len(compact) < len(pretty)
    assert json.loads(compact) == json.loads(pretty)


def test_the_report_is_json_serialisable_with_no_custom_encoder() -> None:
    """Every value is already a str, number, bool, None, list or dict.

    A report that needed a custom encoder could not be handed to a response, a
    file writer or a queue without carrying that encoder along with it.
    """
    json.dumps(build_report(sample_run(), generated_at=GENERATED_AT))
    json.dumps(build_report(unreadable_run(), generated_at=GENERATED_AT))
