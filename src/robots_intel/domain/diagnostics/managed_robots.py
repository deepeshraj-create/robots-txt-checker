"""Telling a provider's prepended robots.txt block from the owner's own file.

A new build, not a port: the legacy agent has nothing like it, confirmed by
searching its ``src/`` for managed-block markers (``docs/PROGRESS.md`` open
issue 6). The brief asks for it because Cloudflare can serve a *managed*
robots.txt block ahead of the origin's own file, and the two are different
kinds of statement:

* the managed block is the **provider's** policy, switched on in a dashboard,
  typically disallowing a list of AI crawlers;
* the rest is the **site owner's** published policy.

Reporting their union as one file is not wrong, exactly — a crawler must obey
the union, and ``domain/robots`` keeps doing that. But "this site disallows
you" and "a checkbox in the site's CDN disallows you" are different answers to
the question an operator actually asked, and only the first is about the site.

**What is proven and what is not.** The split itself is ordinary text handling
and is tested. The *markers* are the unproven part: they come from the
documented shape of the feature, and no managed block appears anywhere in the
legacy capture corpus (``cloudflare-master-agent/data/robots/``, searched).
Until one is seen live, :data:`MARKERS_ARE_UNVERIFIED` says so, the finding says
so, and ``docs/LIMITATIONS.md`` carries the entry.

A deliberate refusal: when a start marker has no matching end marker, this does
**not** guess where the block stops. It reports the block as detected and
undelimited and leaves the file whole. A guessed boundary would attribute the
owner's own rules to their CDN, which is worse than not splitting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.status import (
    Confidence,
    EvidenceBasis,
    ProviderName,
    Severity,
)

__all__ = [
    "END_MARKERS",
    "MARKERS_ARE_UNVERIFIED",
    "MODULE",
    "START_MARKERS",
    "ManagedBlock",
    "split_managed_block",
]

MODULE: Final = "managed_robots"

MARKERS_ARE_UNVERIFIED: Final = (
    "The marker strings below have not been seen on a live managed origin by this system. "
    "No run has reached one, and the legacy capture corpus contains none. Treat a detection "
    "as indicated, never confirmed, and treat a non-detection as no evidence either way."
)

START_MARKERS: Final = (
    "cloudflare-generated robots.txt",
    "cloudflare managed robots.txt",
    "managed-robots-txt",
)
"""Comment text that opens a provider-managed block.

All three are matched inside a comment line only. A ``User-agent`` line that
happens to contain one of these strings is a directive, not a marker, and
treating it as a marker would silently drop a real rule from the analysis.
"""

END_MARKERS: Final = (
    "end of cloudflare-generated robots.txt",
    "end cloudflare managed robots.txt",
    "end of cloudflare managed content",
)


@dataclass(frozen=True, slots=True)
class ManagedBlock:
    """The result of looking for a managed block.

    ``managed`` and ``origin_authored`` are the two halves of the file, both
    kept as text so either can be reparsed on its own by
    ``domain.robots.parser`` without this module knowing anything about
    directives.

    ``delimited`` is the honest flag: false means a start marker was found and
    no end marker was, so ``managed`` is empty and ``origin_authored`` is the
    whole file. The block is reported, not located.
    """

    detected: bool = False
    delimited: bool = False
    provider: ProviderName = ProviderName.NONE
    managed: str = ""
    origin_authored: str = ""
    start_line: int | None = None
    end_line: int | None = None
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    @property
    def is_split(self) -> bool:
        """Was the file actually divided? Only then do the halves mean anything."""
        return self.detected and self.delimited


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith("#")


def _marker_in(line: str, markers: tuple[str, ...]) -> str | None:
    if not _is_comment(line):
        return None
    lowered = line.lower()
    for marker in markers:
        if marker in lowered:
            return marker
    return None


def split_managed_block(text: str) -> ManagedBlock:
    """Split a robots.txt into a provider-managed block and the owner's own file.

    Line endings are preserved by splitting with ``keepends``, so rejoining the
    two halves reproduces the input byte for byte — asserted by a round-trip
    test, the same property ``domain/robots/parser`` holds itself to.
    """
    lines = text.splitlines(keepends=True)

    start_index: int | None = None
    start_marker: str | None = None
    for index, line in enumerate(lines):
        marker = _marker_in(line, START_MARKERS)
        if marker is not None:
            start_index, start_marker = index, marker
            break

    if start_index is None or start_marker is None:
        return ManagedBlock(origin_authored=text)

    end_index: int | None = None
    end_marker: str | None = None
    for index in range(start_index + 1, len(lines)):
        marker = _marker_in(lines[index], END_MARKERS)
        if marker is not None:
            end_index, end_marker = index, marker
            break

    if end_index is None:
        return ManagedBlock(
            detected=True,
            delimited=False,
            provider=ProviderName.CLOUDFLARE,
            origin_authored=text,
            start_line=start_index + 1,
            findings=(
                Finding(
                    module=MODULE,
                    code="managed_block_not_delimited",
                    severity=Severity.WARNING,
                    confidence=Confidence.POSSIBLE,
                    basis=EvidenceBasis.RESPONSE_BODY,
                    summary=(
                        "A provider-managed robots.txt block appears to start here and never "
                        "ends. The file is reported whole rather than split at a guessed "
                        "boundary, which would credit the owner's own rules to their CDN."
                    ),
                    evidence=f"line {start_index + 1} comment contains {start_marker!r}",
                ),
            ),
        )

    managed = "".join(lines[start_index : end_index + 1])
    origin_authored = "".join(lines[:start_index] + lines[end_index + 1 :])
    return ManagedBlock(
        detected=True,
        delimited=True,
        provider=ProviderName.CLOUDFLARE,
        managed=managed,
        origin_authored=origin_authored,
        start_line=start_index + 1,
        end_line=end_index + 1,
        findings=(
            Finding(
                module=MODULE,
                code="managed_block_split",
                severity=Severity.INFO,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_BODY,
                summary=(
                    "Part of this robots.txt is a provider-managed block, not the site owner's "
                    "own policy. Both still apply to a crawler; only the second is the owner's "
                    "statement about their site."
                ),
                evidence=(
                    f"lines {start_index + 1}-{end_index + 1}, opened by {start_marker!r} "
                    f"and closed by {end_marker!r}"
                ),
            ),
        ),
    )
