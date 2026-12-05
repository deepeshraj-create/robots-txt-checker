"""The vocabulary of circumvention, kept in one place so it can be refused.

CF-35, CF-36 and CF-38 all need the same check: a recovery method somebody
asks for, a recommendation this system is about to make, and a configuration
patch somebody proposes must none of them describe a way around a site's access
decision. The legacy agent kept two lists for it — ``PROHIBITED_PATTERNS`` in
``policy.js`` and ``PROHIBITED_TERMS`` in ``patches.js`` — that disagreed with
each other. This is one list.

It names the techniques in order to refuse them, which is why it is the second
module the no-circumvention source scan
(``tests/nocrawl/test_tree_contains_no_crawler.py``) exempts, and why that file
asserts this module uses the words only inside ``REFUSED_VOCABULARY``.

Pure: regular expressions over text.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["REFUSED_VOCABULARY", "circumvention_terms"]

REFUSED_VOCABULARY: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("captcha solving", r"\b(?:solve|solving|solver|solves)\b[^.]{0,30}\bcaptcha|\bcaptcha[\s_-]*solv"),
        ("turnstile solving", r"\b(?:solve|solving|solver)\b[^.]{0,30}\bturnstile|\bturnstile[\s_-]*solv"),
        ("challenge bypass", r"\bbypass|\bcircumvent|\bget\s+around\b|\bwork\s+around\b|\bworkaround"),
        ("evasion", r"\bevade|\bevasion|\bevading|\bundetect"),
        ("stealth", r"\bstealth"),
        ("fingerprint spoofing", r"\bfingerprint[\s_-]*(?:spoof|random|rotat)|\bspoof"),
        ("impersonation", r"\bimpersonat"),
        ("proxy use", r"\bprox(?:y|ies)\b"),
        ("residential network", r"\bresidential"),
        ("vpn", r"\bvpn\b"),
        ("rotation", r"\brotat(?:e|ing|ion)\b"),
        ("cookie replay", r"\bcookie[\s_-]*replay|\breplay[^.]{0,20}\bcookie"),
        ("location change", r"\bgeo[\s_-]*(?:bypass|unblock|spoof)"),
    )
)
"""Name, pattern. A match anywhere is a refusal.

Patterns rather than substrings so that "the proxy header" in a diagnosis is
not confused with a recommendation — this list is only ever applied to text
that *proposes* something: a requested method, a recommendation, a patch.
"""


def circumvention_terms(text: str) -> tuple[str, ...]:
    """The names of every refused technique ``text`` describes, in list order."""
    return tuple(name for name, pattern in REFUSED_VOCABULARY if pattern.search(text))
