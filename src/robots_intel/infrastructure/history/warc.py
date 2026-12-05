"""Read one robots.txt response out of one gzip-compressed WARC record. Stage 7c.

Common Crawl stores each record as its own gzip member, so a byte range from
the index is one complete member. This reads only what is needed and bounds
every step: the decompressed size, the WARC block, the HTTP body. It is not a
general WARC library and refuses anything that is not a ``response`` record
for the expected robots.txt URL.

Common Crawl writes the HTTP payload already decoded, and renames the original
``Content-Encoding`` and ``Transfer-Encoding`` headers with an ``X-Crawler-``
prefix to say so. If a record nevertheless carries an unprefixed chunked or
gzip encoding, it is decoded here, within the same bounds.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Final

__all__ = ["WarcError", "WarcResponse", "read_robots_record"]

_SEPARATOR: Final = b"\r\n\r\n"
_HEADROOM: Final = 64 * 1024
"""Room for WARC and HTTP headers beyond the body cap."""


class WarcError(ValueError):
    """The record is not what the index said it was."""


@dataclass(frozen=True, slots=True)
class WarcResponse:
    target_uri: str
    http_status: int
    body: bytes
    truncated: bool
    declared_length: int | None


def _gunzip(data: bytes, limit: int) -> bytes:
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = inflater.decompress(data, limit)
    except zlib.error as error:
        msg = f"not a gzip member: {error}"
        raise WarcError(msg) from error
    return out


def _headers(block: bytes) -> tuple[str, dict[str, str]]:
    lines = block.decode("latin-1").split("\r\n")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            fields[name.strip().lower()] = value.strip()
    return lines[0], fields


def _dechunk(body: bytes, limit: int) -> bytes:
    out = bytearray()
    rest = body
    while rest and len(out) <= limit:
        size_line, sep, rest = rest.partition(b"\r\n")
        if not sep:
            break
        try:
            size = int(size_line.split(b";", 1)[0].strip() or b"0", 16)
        except ValueError as error:
            msg = "malformed chunked body"
            raise WarcError(msg) from error
        if size == 0:
            break
        out.extend(rest[:size])
        rest = rest[size + 2 :]
    return bytes(out)


def read_robots_record(compressed: bytes, *, max_body: int) -> WarcResponse:
    """The HTTP response inside one compressed WARC record, its body capped at ``max_body``."""
    data = _gunzip(compressed, max_body + _HEADROOM)
    warc_head, sep, rest = data.partition(_SEPARATOR)
    if not sep:
        msg = "no WARC header block"
        raise WarcError(msg)
    version, warc = _headers(warc_head)
    if not version.startswith("WARC/"):
        msg = f"not a WARC record: {version[:20]!r}"
        raise WarcError(msg)
    if warc.get("warc-type") != "response":
        msg = f"WARC-Type is {warc.get('warc-type')!r}, not 'response'"
        raise WarcError(msg)
    target = warc.get("warc-target-uri", "")
    block_length = warc.get("content-length", "")
    if block_length.isdigit():
        # The block is followed by two CRLFs that are not part of the response.
        rest = rest[: int(block_length)]

    http_head, sep, body = rest.partition(_SEPARATOR)
    if not sep:
        msg = "no HTTP header block"
        raise WarcError(msg)
    status_line, http = _headers(http_head)
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/") or not parts[1].isdigit():  # noqa: PLR2004
        msg = f"not an HTTP status line: {status_line[:40]!r}"
        raise WarcError(msg)

    if "chunked" in http.get("transfer-encoding", "").lower():
        body = _dechunk(body, max_body)
    if http.get("content-encoding", "").lower() in {"gzip", "x-gzip"}:
        body = _gunzip(body, max_body + 1)

    declared = http.get("content-length")
    return WarcResponse(
        target_uri=target,
        http_status=int(parts[1]),
        body=body[:max_body],
        truncated=len(body) > max_body,
        declared_length=int(declared) if declared and declared.isdigit() else None,
    )
