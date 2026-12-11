"""Stage 9b use cases below HTTP: refused options, input limits, upload readers (open issue 30)."""

from __future__ import annotations

import json

import pytest

from robots_intel.application.use_cases.run_control import RunRequest, ValidateInputs, unsupported_options
from robots_intel.domain.errors import UnreadableUploadError, UnsafeUploadError, UnsupportedUploadError
from robots_intel.domain.status import AdapterName
from robots_intel.infrastructure.inputs.upload import MAX_DEPTH, UploadLimits, read_upload

LADDER = (AdapterName.HTTP,)
LIMITS = UploadLimits(max_bytes=100_000, max_rows=10)


def request(**changes: object) -> RunRequest:
    return RunRequest(rows=((1, "https://a.example"),), **changes)  # type: ignore[arg-type]


def test_a_plain_request_is_supported() -> None:
    assert unsupported_options(request(), LADDER) == ()
    assert unsupported_options(request(ignore_cache=True), LADDER) == ()


@pytest.mark.parametrize(
    "flag", ["discover_hosts", "include_http_variant", "include_www_variant", "include_history"]
)
def test_discovery_variants_and_history_run_on_a_queued_run(flag: str) -> None:
    """Open issue 38, resolved (ADR 0029): each runs on the queued path."""
    assert unsupported_options(request(**{flag: True}), LADDER) == ()


def test_a_run_may_choose_any_rungs_in_its_own_order() -> None:
    """Per-run selection (ADR 0029): any non-empty set of rungs, in the order given. The
    configured ladder is only the default; escalation stays ``may_escalate``'s alone."""
    assert unsupported_options(request(adapters=(AdapterName.HTTP, AdapterName.CAMOUFOX)), LADDER) == ()
    assert unsupported_options(request(adapters=(AdapterName.PLAYWRIGHT,)), LADDER) == ()
    assert unsupported_options(request(adapters=(AdapterName.CURL_CFFI, AdapterName.HTTP)), LADDER) == ()


def test_an_empty_or_repeated_rung_list_is_refused() -> None:
    empty = unsupported_options(request(adapters=()), LADDER)
    assert len(empty) == 1
    assert empty[0].startswith("adapters")
    repeated = unsupported_options(request(adapters=(AdapterName.HTTP, AdapterName.HTTP)), LADDER)
    assert len(repeated) == 1
    assert "more than once" in repeated[0]


def test_every_refusal_is_reported_at_once() -> None:
    reasons = unsupported_options(request(discover_hosts=True, adapters=()), LADDER)
    assert len(reasons) == 1


def test_validate_inputs_refuses_rather_than_truncates() -> None:
    validate = ValidateInputs(max_rows=2)
    plan = validate([(1, "https://a.example"), (2, "nonsense value")], source="api")
    assert len(plan.resources) == 1
    assert plan.rejected[0].provenance.row == 2
    with pytest.raises(UnsafeUploadError, match="exceed the limit"):
        validate([(i, f"https://h{i}.example") for i in range(3)], source="api")


# --------------------------------------------------------------------------- #
# Upload readers
# --------------------------------------------------------------------------- #


def test_text_rows_keep_their_line_numbers_and_skip_comments() -> None:
    rows = read_upload("a.txt", "text/plain", b"\xef\xbb\xbf# c\nhttps://a.example\n\n b.example \n", LIMITS)
    assert rows == ((2, "https://a.example"), (4, "b.example"))


def test_csv_picks_the_url_column_by_header() -> None:
    rows = read_upload("a.csv", "text/csv", b"name,Website\nx,a.example\ny,b.example\n", LIMITS)
    assert rows == ((2, "a.example"), (3, "b.example"))


def test_csv_without_a_url_header_uses_the_first_column_including_row_one() -> None:
    rows = read_upload("a.csv", None, b"a.example,1\nb.example,2\n", LIMITS)
    assert rows == ((1, "a.example"), (2, "b.example"))


def test_structured_documents_accept_lists_and_url_mappings() -> None:
    assert read_upload("a.json", None, json.dumps(["a.example"]).encode(), LIMITS) == ((1, "a.example"),)
    items = json.dumps([{"url": "a.example"}, {"other": 1}, None]).encode()
    rows = read_upload("a.json", None, items, LIMITS)
    assert rows[0] == (1, "a.example")
    assert [r for r, _ in rows] == [1, 2, 3], "a non-URL entry is passed on to be rejected, not dropped"


def test_yaml_is_safe_loaded() -> None:
    with pytest.raises(UnreadableUploadError):
        read_upload("a.yaml", None, b"- !!python/object/apply:os.system ['echo']\n", LIMITS)


def test_deep_nesting_is_refused() -> None:
    deep = "[" * (MAX_DEPTH + 2) + "]" * (MAX_DEPTH + 2)
    with pytest.raises(UnsafeUploadError, match="nests deeper"):
        read_upload("a.json", None, deep.encode(), LIMITS)


@pytest.mark.parametrize(
    ("name", "mime", "error"),
    [
        ("a.doc", None, UnsupportedUploadError),
        ("noext", None, UnsupportedUploadError),
        ("a.csv", "image/png", UnsupportedUploadError),
        ("a.xlsm", None, UnsafeUploadError),
        ("a.txt", None, UnreadableUploadError),
    ],
)
def test_types_are_checked_before_content(name: str, mime: str | None, error: type[Exception]) -> None:
    with pytest.raises(error):
        read_upload(name, mime, b"", LIMITS)


def test_a_path_in_the_filename_does_not_change_the_reader() -> None:
    rows = read_upload("..\\..\\evil/../a.txt", "text/plain", b"a.example\n", LIMITS)
    assert rows == ((1, "a.example"),)


def test_size_and_row_limits() -> None:
    with pytest.raises(UnsafeUploadError, match="exceeds"):
        read_upload("a.txt", None, b"a" * (LIMITS.max_bytes + 1), LIMITS)
    many = "\n".join(f"h{i}.example" for i in range(LIMITS.max_rows + 1)).encode()
    with pytest.raises(UnsafeUploadError, match="refused rather than truncated"):
        read_upload("a.txt", None, many, LIMITS)
