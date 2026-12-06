"""Turning a list of strings into origins, and keeping what could not be used.

A run's input is a file or a pasted list written by a person, so some of it is
wrong: a bare domain, a full product URL, a spreadsheet header row, an email
address, a blank line. None of those may end the run, and none may be silently
dropped either — an operator who pastes 500 rows and gets 480 results must be
able to see which 20 failed and why.

So nothing raises here. Every input becomes either a :class:`RobotsResourceRef`
or a :class:`RejectedInput` carrying its row number, its original text, a stable
code and a readable reason.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from robots_intel.domain.errors import InputRejectedError
from robots_intel.domain.origins.derive import authoritative_resource
from robots_intel.domain.origins.models import Origin, RobotsResourceRef
from robots_intel.domain.urls.models import InputProvenance, NormalizedUrl, RejectedInput
from robots_intel.domain.urls.normalization import normalize_url

__all__ = ["InputPlan", "plan_numbered", "plan_origins"]


@dataclass(frozen=True, slots=True)
class InputPlan:
    """What a run will analyse, and what it will not.

    ``duplicates`` is kept separate from ``rejected``: a repeated origin is not
    an error, it is a fact about the input worth reporting, and a run that
    quietly analysed ``example.com`` three times would bill three requests to
    somebody's server for one answer.
    """

    resources: tuple[RobotsResourceRef, ...]
    rejected: tuple[RejectedInput, ...]
    duplicates: tuple[tuple[InputProvenance, Origin], ...] = field(default_factory=tuple)

    @property
    def origin_count(self) -> int:
        return len(self.resources)

    def describe(self) -> str:
        parts = [f"{self.origin_count} origin(s)"]
        if self.duplicates:
            parts.append(f"{len(self.duplicates)} duplicate(s) collapsed")
        if self.rejected:
            parts.append(f"{len(self.rejected)} input(s) rejected")
        return ", ".join(parts)


def plan_origins(
    values: Iterable[str],
    *,
    source: str = "text",
    default_scheme: str = "https",
) -> InputPlan:
    """Normalise ``values`` into the origins a run will analyse.

    Deduplicated on :attr:`Origin.key`, so ``example.com``,
    ``https://example.com/`` and ``https://example.com:443/products`` are one
    origin and one request. The first row that produced an origin keeps its
    provenance; later rows are recorded as duplicates of it.

    Blank lines and lines beginning with ``#`` are skipped without a rejection:
    they are how people comment and space out a list, not mistakes.
    """
    return plan_numbered(enumerate(values, start=1), source=source, default_scheme=default_scheme)


def plan_numbered(
    rows: Iterable[tuple[int, str]],
    *,
    source: str = "text",
    default_scheme: str = "https",
) -> InputPlan:
    """:func:`plan_origins` for rows that carry their own row number.

    An uploaded file's row numbers are the file's (a CSV header is row 1), so a
    rejection points at the line the operator will find in their own file.
    """
    resources: list[RobotsResourceRef] = []
    rejected: list[RejectedInput] = []
    duplicates: list[tuple[InputProvenance, Origin]] = []
    seen: dict[str, RobotsResourceRef] = {}

    for row, value in rows:
        text = value.strip()
        if not text or text.startswith("#"):
            continue
        provenance = InputProvenance(source=source, original=value, row=row)
        try:
            url = normalize_url(text, default_scheme=default_scheme)
        except InputRejectedError as error:
            rejected.append(
                RejectedInput(
                    provenance=provenance,
                    code=error.code,
                    reason=error.message,
                )
            )
            continue

        resource = authoritative_resource(url, provenance)
        existing = seen.get(resource.origin.key)
        if existing is not None:
            duplicates.append((provenance, resource.origin))
            continue
        seen[resource.origin.key] = resource
        resources.append(_with_notes(resource, url))

    return InputPlan(
        resources=tuple(resources),
        rejected=tuple(rejected),
        duplicates=tuple(duplicates),
    )


def _with_notes(resource: RobotsResourceRef, url: NormalizedUrl) -> RobotsResourceRef:
    """Attach what normalisation changed, so a report can say it out loud.

    An operator who typed ``http://`` and sees an https result, or who pasted a
    URL with credentials in it, should be told rather than left to notice.
    """
    notes: list[str] = []
    if url.had_userinfo:
        notes.append("credentials in the input were removed and never sent")
    if url.had_fragment:
        notes.append("the fragment was removed; it is never sent to a server")
    if url.was_idn:
        notes.append(f"the internationalised host {url.display_host!r} was encoded as {url.host!r}")
    if url.had_trailing_dot:
        notes.append("a trailing dot on the host was removed")
    if url.default_port_removed:
        notes.append("the scheme's default port was removed, so this is one origin, not two")
    if url.path not in ("", "/") or url.query:
        notes.append(
            f"the input named {url.path or '/'}{'?' + url.query if url.query else ''}; "
            "only /robots.txt is requested"
        )
    if not notes:
        return resource
    return replace(resource, notes=tuple(notes))
