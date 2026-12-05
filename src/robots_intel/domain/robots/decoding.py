"""Turning raw bytes into text, and saying honestly what was lost.

A robots.txt is specified as UTF-8, and plenty of them are not. The ones that
are not are usually windows-1251, Shift-JIS, GBK or ISO-8859-1, served with no
charset at all or with a charset that contradicts the bytes. Guessing silently
is the wrong answer in both directions: decoding with ``errors="replace"`` turns
a Cyrillic path into question marks that then fail to match, and refusing to
decode reports "unreadable" for a file a real crawler reads fine.

So the pipeline below is ordered by how much each step actually knows, every
step is recorded on the :class:`EncodingReport`, and anything lossy becomes a
warning rather than a silent substitution.

Pure computation on a byte string: no I/O, and nothing here reads a file.
"""

from __future__ import annotations

import codecs
from typing import Final

from charset_normalizer import from_bytes

from robots_intel.domain.robots.models import MAX_ROBOTS_BYTES, EncodingReport
from robots_intel.domain.status import EolStyle

__all__ = ["BOMS", "DecodedDocument", "decode_robots_bytes", "detect_eol_style"]

BOMS: Final[tuple[tuple[bytes, str], ...]] = (
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xfe\xff", "utf-16-be"),
    (b"\xff\xfe", "utf-16-le"),
)
"""Longest first: ``\\xff\\xfe\\x00\\x00`` starts with the UTF-16-LE BOM, and
checking the short one first would decode a UTF-32 file as UTF-16."""

_DETECTION_FLOOR: Final = 0.3
"""Below this the detector's own guess is not worth preferring to latin-1,
which at least never fails and never substitutes a character."""

_CERTAIN: Final = 1.0
_DECLARED_CONFIDENCE: Final = 0.9
"""A charset the server declared and that decodes cleanly. Not 1.0: servers
declare ISO-8859-1 by template default on bytes that are plainly UTF-8."""


class DecodedDocument:
    """The decoded text next to the report of how it was decoded.

    A small class rather than a tuple because both halves travel together
    everywhere and a bare ``tuple[str, EncodingReport]`` at five call sites is
    how the two get swapped.
    """

    __slots__ = ("report", "text")

    def __init__(self, text: str, report: EncodingReport) -> None:
        self.text = text
        self.report = report

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"DecodedDocument(encoding={self.report.encoding!r}, chars={len(self.text)})"


def decode_robots_bytes(
    raw: bytes,
    *,
    declared_charset: str | None = None,
    truncated: bool = False,
    parse_limit: int = MAX_ROBOTS_BYTES,
) -> DecodedDocument:
    """Decode ``raw`` and report what happened.

    ``parse_limit`` is RFC 9309 section 2.5: a crawler must parse at least the
    first 500 KiB. Bytes past the limit are **not** parsed, and the fact that
    there were some is reported, so an operator can see that the file's tail is
    not being enforced by anyone.

    ``truncated`` says the retrieval itself cut the body off at the adapter's
    cap. It is carried through rather than recomputed, because only the adapter
    knows whether more bytes existed on the wire.
    """
    byte_length = len(raw)
    body = raw[:parse_limit]

    bom_encoding = _bom_encoding(body)
    if bom_encoding is not None:
        text, lossy = _decode_with(body, bom_encoding)
        return _document(
            text,
            encoding=bom_encoding.removesuffix("-sig"),
            confidence=_CERTAIN,
            had_bom=True,
            declared_charset=declared_charset,
            lossy=lossy,
            byte_length=byte_length,
            truncated=truncated,
        )

    # Strict UTF-8 is tried **before** the declared charset, which is the
    # opposite of what the header deserves on its face. The reason is a failure
    # found while testing: a single-byte charset such as ISO-8859-1 decodes any
    # byte string without error, so trusting the declaration first meant a
    # server that declares ISO-8859-1 by template default — which is most of
    # them — had its genuinely UTF-8 file read as mojibake, with no mismatch
    # reported because the declaration had been obeyed. RFC 9309 specifies
    # UTF-8, and a byte string that forms valid multi-byte UTF-8 is UTF-8 and
    # not a coincidence.
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        pass
    else:
        return _document(
            text,
            encoding=_name_for_utf8_body(body, text, declared_charset),
            confidence=_CERTAIN,
            had_bom=False,
            declared_charset=declared_charset,
            lossy=False,
            byte_length=byte_length,
            truncated=truncated,
        )

    if declared_charset:
        candidate = _canonical(declared_charset)
        if candidate is not None:
            text, lossy = _decode_with(body, candidate)
            if not lossy:
                return _document(
                    text,
                    encoding=candidate,
                    confidence=_DECLARED_CONFIDENCE,
                    had_bom=False,
                    declared_charset=declared_charset,
                    lossy=False,
                    byte_length=byte_length,
                    truncated=truncated,
                )

    detected = _detect(body)
    if detected is not None:
        encoding, confidence = detected
        text, lossy = _decode_with(body, encoding)
        return _document(
            text,
            encoding=encoding,
            confidence=confidence,
            had_bom=False,
            declared_charset=declared_charset,
            lossy=lossy,
            byte_length=byte_length,
            truncated=truncated,
        )

    # Last resort. latin-1 maps every byte to a code point, so this never
    # raises and never substitutes: the bytes are preserved and recoverable
    # even where they are not meaningful text. ``lossy`` says so.
    return _document(
        body.decode("latin-1"),
        encoding="latin-1",
        confidence=0.0,
        had_bom=False,
        declared_charset=declared_charset,
        lossy=True,
        byte_length=byte_length,
        truncated=truncated,
    )


def detect_eol_style(text: str) -> EolStyle:
    """Which line terminator the file uses, or that it mixes them.

    Reported because a file with mixed terminators has usually been edited by
    two different tools, which is a useful thing to know when its content looks
    like it was concatenated — a Cloudflare-managed block prepended to an
    origin-authored file, for instance.
    """
    crlf = text.count("\r\n")
    cr = text.count("\r") - crlf
    lf = text.count("\n") - crlf
    present = [
        style for style, count in ((EolStyle.CRLF, crlf), (EolStyle.CR, cr), (EolStyle.LF, lf)) if count
    ]
    if not present:
        return EolStyle.NONE
    if len(present) > 1:
        return EolStyle.MIXED
    return present[0]


# --------------------------------------------------------------------------- #


def _document(
    text: str,
    *,
    encoding: str,
    confidence: float,
    had_bom: bool,
    declared_charset: str | None,
    lossy: bool,
    byte_length: int,
    truncated: bool,
) -> DecodedDocument:
    return DecodedDocument(
        text,
        EncodingReport(
            encoding=encoding,
            confidence=confidence,
            had_bom=had_bom,
            declared_charset=declared_charset,
            lossy=lossy,
            eol_style=detect_eol_style(text),
            byte_length=byte_length,
            truncated=truncated,
        ),
    )


def _bom_encoding(body: bytes) -> str | None:
    for marker, encoding in BOMS:
        if body.startswith(marker):
            return encoding
    return None


def _name_for_utf8_body(body: bytes, text: str, declared: str | None) -> str:
    """What to call the encoding of a body that decoded as strict UTF-8.

    For a body with any multi-byte sequence the answer is ``utf-8``, so a
    contradicting declaration is reported as a mismatch.

    For a **pure ASCII** body the declaration is kept instead, when decoding
    with it produces the same text. Every ASCII-compatible charset gives an
    identical result there, so ``utf-8`` would be no more true than
    ``windows-1251`` and would raise a mismatch warning about a file where
    nothing is wrong. Noise in a warning list is not free: it is what teaches
    an operator to stop reading the list.
    """
    if not body.isascii() or declared is None:
        return "utf-8"
    candidate = _canonical(declared)
    if candidate is None:
        return "utf-8"
    decoded, lossy = _decode_with(body, candidate)
    return candidate if not lossy and decoded == text else "utf-8"


def _canonical(declared: str) -> str | None:
    """Is this charset name one Python can decode with? ``None`` if not.

    ``codecs.lookup`` rather than ``b"".decode(name)``: decoding an empty byte
    string does not always reach the codec registry, so a junk charset name
    passed this check and then raised ``LookupError`` further down the
    pipeline. An unknown or junk charset is not an error — the server said
    something wrong and the next step deals with the bytes — so it must be
    detected here rather than thrown later.
    """
    name = declared.strip().strip("\"'").lower()
    if not name:
        return None
    try:
        codecs.lookup(name)
    except LookupError:
        return None
    return name


def _decode_with(body: bytes, encoding: str) -> tuple[str, bool]:
    """Decode, reporting whether characters had to be replaced.

    The encoding name is always one ``_canonical`` or a BOM or the detector
    supplied, so it is known to the codec registry; only a decode *error* is
    handled here.
    """
    try:
        return body.decode(encoding), False
    except UnicodeDecodeError:
        return body.decode(encoding, errors="replace"), True


def _detect(body: bytes) -> tuple[str, float] | None:
    matches = from_bytes(body)
    best = matches.best()
    if best is None or best.encoding is None:
        return None
    confidence = max(0.0, min(1.0, 1.0 - best.chaos))
    if confidence < _DETECTION_FLOOR:
        return None
    return best.encoding, confidence
