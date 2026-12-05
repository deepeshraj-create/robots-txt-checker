"""Input planning: the stage an operator's pasted list meets.

Two properties matter more than the rest. Nothing raises — one bad row in 500
must not end the run — and nothing is silently dropped, because an operator who
pastes 500 rows and gets 480 results has to be able to see which 20 failed and
why. Duplicates are reported rather than analysed twice, so one answer costs one
request to somebody else's server.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from robots_intel.application.inputs import InputPlan, plan_origins
from robots_intel.domain.status import ResourceKind


def test_a_bare_domain_becomes_an_https_origin() -> None:
    plan = plan_origins(["example.com"])
    assert plan.origin_count == 1
    resource = plan.resources[0]
    assert resource.url == "https://example.com/robots.txt"
    assert resource.kind is ResourceKind.AUTHORITATIVE
    assert plan.rejected == ()


def test_the_default_scheme_can_be_overridden() -> None:
    plan = plan_origins(["example.com"], default_scheme="http")
    assert plan.resources[0].url == "http://example.com/robots.txt"


def test_a_pasted_product_url_is_reduced_to_its_origin() -> None:
    plan = plan_origins(["https://example.com/products/42?page=3"])
    assert plan.resources[0].url == "https://example.com/robots.txt"


def test_the_dropped_path_is_said_out_loud_in_the_notes() -> None:
    """Silence here would look like the system had requested the page."""
    plan = plan_origins(["https://example.com/products/42?page=3"])
    notes = " ".join(plan.resources[0].notes)
    assert "only /robots.txt is requested" in notes
    assert "/products/42?page=3" in notes


def test_the_row_number_and_original_text_are_kept() -> None:
    plan = plan_origins(["", "  ", "example.com"])
    provenance = plan.resources[0].provenance
    assert provenance is not None
    assert provenance.row == 3
    assert provenance.original == "example.com"
    assert provenance.source == "text"


def test_the_source_label_is_carried_through() -> None:
    plan = plan_origins(["example.com"], source="origins.txt")
    provenance = plan.resources[0].provenance
    assert provenance is not None
    assert provenance.source == "origins.txt"


# --------------------------------------------------------------------------- #
# deduplication
# --------------------------------------------------------------------------- #


def test_the_three_shapes_of_one_origin_collapse_to_one_request() -> None:
    plan = plan_origins(
        [
            "example.com",
            "https://example.com/",
            "https://example.com:443/products",
        ]
    )
    assert plan.origin_count == 1
    assert len(plan.duplicates) == 2
    assert [provenance.row for provenance, _ in plan.duplicates] == [2, 3]
    assert all(origin.key == "https://example.com" for _, origin in plan.duplicates)


def test_a_duplicate_is_not_a_rejection() -> None:
    """Repeating an origin is a fact about the input, not an operator error."""
    plan = plan_origins(["example.com", "example.com"])
    assert plan.rejected == ()
    assert len(plan.duplicates) == 1


def test_http_and_https_are_two_origins() -> None:
    plan = plan_origins(["http://example.com", "https://example.com"])
    assert plan.origin_count == 2
    assert plan.duplicates == ()


def test_apex_and_www_are_two_origins() -> None:
    """They can serve different robots.txt files, and often do."""
    plan = plan_origins(["https://example.com", "https://www.example.com"])
    assert plan.origin_count == 2


def test_a_non_default_port_is_its_own_origin() -> None:
    plan = plan_origins(["https://example.com", "https://example.com:8443"])
    assert plan.origin_count == 2


def test_the_first_row_keeps_its_provenance() -> None:
    plan = plan_origins(["https://example.com/a", "example.com"])
    provenance = plan.resources[0].provenance
    assert provenance is not None
    assert provenance.row == 1


# --------------------------------------------------------------------------- #
# what is skipped and what is rejected
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("value", ["", "   ", "\t", "\n", "# a comment", "   # indented"])
def test_blanks_and_comments_are_skipped_without_a_rejection(value: str) -> None:
    """How people space out and annotate a list, not mistakes."""
    plan = plan_origins([value])
    assert plan.resources == ()
    assert plan.rejected == ()


@pytest.mark.parametrize(
    "value",
    [
        "not a url at all",
        "someone@example.com",
        "ftp://example.com",
        "javascript:alert(1)",
        "data:text/plain,hello",
        "file:///etc/passwd",
        "http://",
        "https://.",
        "Origin",
        "https://exa mple.com",
    ],
)
def test_an_unusable_row_is_rejected_with_a_code_and_a_reason(value: str) -> None:
    plan = plan_origins([value])
    assert plan.resources == ()
    assert len(plan.rejected) == 1
    rejected = plan.rejected[0]
    assert rejected.code
    assert rejected.reason
    assert rejected.provenance.original == value
    assert rejected.provenance.row == 1


def test_one_bad_row_does_not_stop_the_rest() -> None:
    plan = plan_origins(["example.com", "not a url at all", "example.net"])
    assert [resource.origin.host for resource in plan.resources] == ["example.com", "example.net"]
    assert len(plan.rejected) == 1
    assert plan.rejected[0].provenance.row == 2


def test_a_spreadsheet_header_row_is_rejected_not_analysed() -> None:
    plan = plan_origins(["Domain", "example.com"])
    assert plan.origin_count == 1
    assert len(plan.rejected) == 1


# --------------------------------------------------------------------------- #
# notes about what normalisation changed
# --------------------------------------------------------------------------- #


def test_credentials_in_the_input_are_removed_and_reported() -> None:
    plan = plan_origins(["https://user:secret@example.com/"])
    notes = " ".join(plan.resources[0].notes)
    assert "credentials in the input were removed and never sent" in notes
    assert "secret" not in plan.resources[0].url
    assert "secret" not in notes


def test_a_fragment_is_removed_and_reported() -> None:
    plan = plan_origins(["https://example.com/#section"])
    assert any("fragment" in note for note in plan.resources[0].notes)


def test_an_internationalised_host_is_punycoded_and_reported() -> None:
    plan = plan_origins(["https://b\u00fccher.example"])
    resource = plan.resources[0]
    assert resource.origin.host == "xn--bcher-kva.example"
    assert any("internationalised host" in note for note in resource.notes)


def test_a_trailing_dot_is_removed_and_reported() -> None:
    plan = plan_origins(["https://example.com./"])
    resource = plan.resources[0]
    assert resource.origin.host == "example.com"
    assert any("trailing dot" in note for note in resource.notes)


def test_a_default_port_is_removed_and_reported() -> None:
    plan = plan_origins(["https://example.com:443/"])
    resource = plan.resources[0]
    assert resource.origin.port is None
    assert any("default port" in note for note in resource.notes)


def test_a_plain_origin_gets_no_notes() -> None:
    """Notes mean "something changed". An empty tuple is the honest answer."""
    assert plan_origins(["https://example.com/"]).resources[0].notes == ()


# --------------------------------------------------------------------------- #
# the summary line
# --------------------------------------------------------------------------- #


def test_describe_counts_origins_duplicates_and_rejections() -> None:
    plan = plan_origins(["example.com", "example.com", "not a url at all"])
    described = plan.describe()
    assert "1 origin(s)" in described
    assert "1 duplicate(s) collapsed" in described
    assert "1 input(s) rejected" in described


def test_describe_mentions_only_what_happened() -> None:
    described = plan_origins(["example.com"]).describe()
    assert described == "1 origin(s)"


def test_an_empty_input_is_an_empty_plan() -> None:
    plan = plan_origins([])
    assert plan == InputPlan(resources=(), rejected=(), duplicates=())
    assert plan.origin_count == 0


# --------------------------------------------------------------------------- #
# properties
# --------------------------------------------------------------------------- #


@given(st.lists(st.text(max_size=60), max_size=12))
def test_planning_never_raises_and_accounts_for_every_usable_row(values: list[str]) -> None:
    plan = plan_origins(values)
    skipped = sum(1 for value in values if not value.strip() or value.strip().startswith("#"))
    accounted = plan.origin_count + len(plan.rejected) + len(plan.duplicates) + skipped
    assert accounted == len(values)


@given(st.lists(st.text(max_size=60), max_size=12))
def test_every_planned_resource_is_a_root_robots_txt(values: list[str]) -> None:
    for resource in plan_origins(values).resources:
        assert resource.url.endswith("/robots.txt")
        assert resource.url == f"{resource.origin.key}/robots.txt"


@given(st.lists(st.text(max_size=60), max_size=12))
def test_origins_are_unique_within_a_plan(values: list[str]) -> None:
    keys = [resource.origin.key for resource in plan_origins(values).resources]
    assert len(keys) == len(set(keys))
