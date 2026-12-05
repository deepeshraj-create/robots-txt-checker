"""``readable_text``: what a reader would see, in one pass over the body."""

from __future__ import annotations

import time

import pytest

from robots_intel.domain.diagnostics.markup import readable_text


@pytest.mark.parametrize(
    ("body", "text"),
    [
        ("plain text, no markup", "plain text, no markup"),
        ("<p>Hello</p>  <b>world</b>", "Hello world"),
        ("<p>kept</p><script>var hidden = 1;</script><p>also kept</p>", "kept also kept"),
        ("<STYLE>p { x: 1 }</STYLE>visible", "visible"),
        ("<noscript>enable javascript</noscript>after", "after"),
        ("before<script>never closed", "before"),
        ("before <p unterminated", "before"),
        ("a<script>x</script", "a"),
        ("<scripts>is not a script</scripts>", "is not a script"),
    ],
)
def test_readable_text(body: str, text: str) -> None:
    assert readable_text(body) == text


@pytest.mark.parametrize("unit", ["<html><script>", "<style>", "<", "<p", "<script>" + "x" * 50])
def test_readable_text_is_linear_on_hostile_bodies(unit: str) -> None:
    body = unit * (300_000 // len(unit))
    started = time.perf_counter()
    readable_text(body)
    assert time.perf_counter() - started < 1.0
