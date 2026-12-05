"""Readable text from an HTML answer, in linear time.

Two diagnostics modules need "how much of this page would a person read":
``challenges.py`` (is the page little more than its widget?) and
``javascript.py`` (is it an empty application shell?). Both used to strip
markup with ``<(script|style|…)\\b.*?</\\1>|<[^>]+>``, and that pattern is
quadratic on a body of unclosed ``<script>`` tags: each one starts a lazy scan
to the end of the body before giving up. Measured at Stage 6d,
``gate_page_reason`` took 31 seconds on 280 KB of ``<html><script>`` repeated,
and about two seconds at the 64 KiB excerpt cap — on input an origin chooses.

This walks the body once with ``str.find``, which never moves backwards.

It is not an HTML parser and must not become one: it extracts no element,
attribute or link, only the count of characters between tags. An unclosed
``<script>`` ends the readable text, because everything after it is script.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["readable_text"]

_NAME: Final = re.compile(r"[a-z][a-z0-9-]*")
_WHITESPACE: Final = re.compile(r"\s+")
_OPAQUE: Final = frozenset({"script", "style", "noscript", "template"})
"""Elements whose content is not text a reader sees."""


def readable_text(body: str) -> str:
    """The body with tags and opaque elements removed, whitespace collapsed."""
    lowered = body.lower()
    parts: list[str] = []
    position = 0
    end = len(body)
    while position < end:
        opening = body.find("<", position)
        if opening == -1:
            parts.append(body[position:])
            break
        parts.append(body[position:opening])
        parts.append(" ")
        closing = body.find(">", opening + 1)
        if closing == -1:
            break  # an unterminated tag: the rest is markup
        match = _NAME.match(lowered, opening + 1)
        position = closing + 1
        if match is not None and match.group(0) in _OPAQUE:
            end_tag = lowered.find(f"</{match.group(0)}", position)
            if end_tag == -1:
                break  # an unclosed opaque element: the rest is its content
            after = body.find(">", end_tag)
            position = end if after == -1 else after + 1
    return _WHITESPACE.sub(" ", "".join(parts)).strip()
