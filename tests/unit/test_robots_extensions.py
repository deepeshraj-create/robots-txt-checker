"""Stage 8: Clean-param, Content-Usage, Request-rate and Visit-time, read (brief §7.5, ADR 0020)."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.robots.extensions import ExtensionReport, read_extensions
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.domain.status import WarningCode


def read(text: str) -> ExtensionReport:
    return read_extensions(parse_robots_text("User-agent: *\n" + text))


def test_clean_param_is_parsed_into_params_and_path_prefix() -> None:
    report = read("Clean-param: ref&utm_source /catalogue/\nClean-param: sid\n")
    first, second = report.clean_params
    assert (first.params, first.path_prefix) == (("ref", "utm_source"), "/catalogue/")
    assert (second.params, second.path_prefix) == (("sid",), None)
    assert report.warnings == ()
    assert not report.empty


@pytest.mark.parametrize(
    ("value", "why"),
    [
        ("", "expected 'param1&param2 [/path]'"),
        ("a b c", "expected 'param1&param2 [/path]'"),
        ("a$b", "parameter names may contain only"),
        ("ref catalogue/", "must start with '/'"),
    ],
)
def test_a_bad_clean_param_is_kept_and_warned_about(value: str, why: str) -> None:
    report = read(f"Clean-param: {value}\n")
    assert report.clean_params == ()
    (warning,) = report.warnings
    assert warning.code is WarningCode.EXTENSION_VALUE_INVALID
    assert why in warning.message


def test_content_usage_is_read_tolerantly_with_an_optional_path() -> None:
    report = read(
        "Content-Usage: train-ai=n, search=y\nContent-Usage: /blog/ train-ai=y\nContent-Usage: Future-Key=x\n"
    )
    whole, blog, future = report.content_usage
    assert (whole.path, whole.preferences) == (None, (("train-ai", "n"), ("search", "y")))
    assert (blog.path, blog.preferences) == ("/blog/", (("train-ai", "y"),))
    assert future.preferences == (("future-key", "x"),)  # unknown keys are kept, not dropped


@pytest.mark.parametrize("value", ["", "/only-a-path", "train-ai", "=n"])
def test_unreadable_content_usage_is_warned_about(value: str) -> None:
    report = read(f"Content-Usage: {value}\n")
    assert report.content_usage == ()
    assert [w.code for w in report.warnings] == [WarningCode.EXTENSION_VALUE_INVALID]


@pytest.mark.parametrize(
    ("value", "requests", "seconds", "window"),
    [
        ("1/10s", 1, 10, None),
        ("1/5", 1, 5, None),
        ("3/1m", 3, 60, None),
        ("10/1h 0600-0845", 10, 3600, ("0600", "0845")),
        ("1/1d", 1, 86400, None),
    ],
)
def test_request_rate(value: str, requests: int, seconds: int, window: tuple[str, str] | None) -> None:
    (rate,) = read(f"Request-rate: {value}\n").request_rates
    assert (rate.requests, rate.per_seconds, rate.window) == (requests, seconds, window)


@pytest.mark.parametrize("value", ["fast", "0/10s", "1/0", "1/10s 2500-0100", "1/10x"])
def test_a_bad_request_rate_is_warned_about(value: str) -> None:
    report = read(f"Request-rate: {value}\n")
    assert report.request_rates == ()
    assert [w.code for w in report.warnings] == [WarningCode.EXTENSION_VALUE_INVALID]


def test_visit_time() -> None:
    (window,) = read("Visit-time: 0100-0459\n").visit_times
    assert (window.start, window.end) == ("0100", "0459")
    bad = read("Visit-time: 1am-5am\nVisit-time: 0160-0200\n")
    assert bad.visit_times == ()
    assert len(bad.warnings) == 2


def test_a_file_without_extensions_reports_none() -> None:
    report = read("Disallow: /\n")
    assert report.empty
    assert report.warnings == ()


@settings(max_examples=300, deadline=None)
@given(st.sampled_from(["Clean-param", "Content-Usage", "Request-rate", "Visit-time"]), st.text(max_size=40))
def test_reading_never_raises_and_every_line_is_read_or_warned(key: str, value: str) -> None:
    value = value.replace("\n", " ").replace("\r", " ").replace("#", "")
    report = read(f"{key}: {value}\n")
    readings = len(report.clean_params) + len(report.content_usage) + len(report.request_rates)
    assert readings + len(report.visit_times) + len(report.warnings) == 1
