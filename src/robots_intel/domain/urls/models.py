"""URL and input value objects. Pure data; no I/O, no network, no DNS."""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["InputProvenance", "NormalizedUrl", "RejectedInput", "percent_encoded_target"]


@dataclass(frozen=True, slots=True)
class InputProvenance:
    """Where one input came from, so any result can be traced to its source row.

    ``source`` is a file name, ``"text"`` for a pasted list, or ``"api"``.
    ``row`` and ``column`` are 1-based and only set for tabular inputs.
    """

    source: str
    original: str
    row: int | None = None
    column: str | None = None

    def describe(self) -> str:
        if self.row is None:
            return f"{self.source}: {self.original!r}"
        where = f"row {self.row}"
        if self.column is not None:
            where = f"{where}, column {self.column}"
        return f"{self.source} ({where}): {self.original!r}"


@dataclass(frozen=True, slots=True)
class NormalizedUrl:
    """A URL after normalisation, with everything needed to display it honestly.

    Normalisation: add a scheme when missing (https first), lower-case the host,
    convert an IDN to punycode while keeping the Unicode form for display, strip
    the fragment and any userinfo, remove a default port, and handle a trailing
    dot on the host.

    ``host`` is always the punycode (ASCII) form, because that is what is sent on
    the wire and what must be compared. ``display_host`` is the Unicode form, for
    the dashboard and reports only.
    """

    scheme: str
    host: str
    port: int | None
    path: str
    query: str
    display_host: str
    had_userinfo: bool = False
    had_fragment: bool = False
    was_idn: bool = False
    had_trailing_dot: bool = False
    default_port_removed: bool = False

    @property
    def is_idn(self) -> bool:
        return self.was_idn

    @property
    def authority(self) -> str:
        return self.host if self.port is None else f"{self.host}:{self.port}"

    @property
    def origin(self) -> str:
        """``scheme://host[:port]`` — the origin triple, as a string."""
        return f"{self.scheme}://{self.authority}"

    @property
    def robots_url(self) -> str:
        """The one URL this system is allowed to request for this origin."""
        return f"{self.origin}/robots.txt"

    def __str__(self) -> str:
        suffix = self.path or "/"
        return f"{self.origin}{suffix}{('?' + self.query) if self.query else ''}"


@dataclass(frozen=True, slots=True)
class RejectedInput:
    """An input that could not be used, kept so the batch can report it.

    Collected rather than raised: a bad row must not abort a run.
    """

    provenance: InputProvenance
    code: str
    reason: str
    notes: tuple[str, ...] = field(default_factory=tuple)


def percent_encoded_target(path: str, query: str) -> str:
    """The comparison target for rule matching: percent-encoded path plus query.

    RFC 9309 section 2.2.2 compares the percent-encoded path, and Google's
    documented behaviour includes the query string. The real implementation
    lands in Stage 5a together with the normalisation rules; the signature is
    fixed here so the matcher and the analysis can be written against it.

    Unlike the legacy system, which normalised in the analysis but not in the
    enforcement parser (``docs/AUDIT.md`` R-05), there is exactly one
    normalisation and both use it.
    """
    raise NotImplementedError("Stage 5a: domain/urls/normalization.py")
