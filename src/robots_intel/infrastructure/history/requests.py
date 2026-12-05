"""The exact archive requests history may make (Stage 7c, ADR 0017).

Every request is checked twice. First by ``RobotsOnlyPolicy`` with archives
on — the one scope guard, which requires an archive URL to *name* a
robots.txt. Then by the shapes below, which pin each endpoint to the
parameters this system actually sends, so a widened query cannot ride through
on a robots.txt ``url`` parameter:

* Wayback CDX: ``/cdx/search/cdx`` with exactly the fields this system reads,
  ``output=json``, optionally ``filter=statuscode:200`` and ``collapse=digest``;
* Wayback raw replay: ``/web/<14 digits>id_/<robots.txt URL>``;
* the Common Crawl collection list, and one collection's index for one
  robots.txt URL with the fields this system reads. The collection list is the
  one archive request that names no robots.txt — it is the archive's own list
  of its indexes, fixed and site-independent — so it is matched exactly here,
  before the policy, rather than by widening the policy;
* one record of a Common Crawl ``robotstxt`` WARC file, by a byte range of at
  most ``MAX_SNAPSHOT_RANGE_BYTES``. The range is required: without it the
  request is for a whole WARC file of other sites' robots.txt files.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final
from urllib.parse import parse_qs, urlsplit

from robots_intel.domain.errors import OutOfScopeUrlError
from robots_intel.domain.history.snapshots import MAX_SNAPSHOT_RANGE_BYTES
from robots_intel.infrastructure.network.policy import CC_DATA_HOST, RobotsOnlyPolicy

__all__ = [
    "CC_HISTORY_FIELDS",
    "CC_INDEX_HOST",
    "COLLECTION_LIST",
    "WAYBACK_CDX_FIELDS",
    "WAYBACK_HOST",
    "check_archive_request",
]

WAYBACK_HOST: Final = "web.archive.org"
CC_INDEX_HOST: Final = "index.commoncrawl.org"
WAYBACK_CDX_FIELDS: Final = "timestamp,original,statuscode,digest,length"
CC_HISTORY_FIELDS: Final = "timestamp,url,status,digest,length,offset,filename"
COLLECTION_LIST: Final = f"https://{CC_INDEX_HOST}/collinfo.json"

_WAYBACK_REPLAY: Final = re.compile(r"^/web/\d{14}id_/https?://[^/]+/robots\.txt$", re.IGNORECASE)
_CC_COLLECTION_PATH: Final = re.compile(r"^/CC-MAIN-\d{4}-\d{2}-index$")


def _one(query: Mapping[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    return values[0] if values is not None and len(values) == 1 else None


def _policy_refusal(url: str) -> str | None:
    try:
        RobotsOnlyPolicy(allow_archives=True).check_target(url)
    except OutOfScopeUrlError as refused:
        return str(refused.detail)
    return None


def _wayback(path: str, query: dict[str, list[str]]) -> str | None:
    if _WAYBACK_REPLAY.match(path):
        return None if not query else "a raw replay URL takes no query"
    if path != "/cdx/search/cdx":
        return f"Wayback path {path!r} is neither the CDX API nor a raw replay"
    if set(query) - {"url", "output", "fl", "filter", "collapse", "limit"}:
        return "Wayback CDX query has parameters outside the allowed set"
    if (
        _one(query, "url") is None
        or _one(query, "output") != "json"
        or _one(query, "fl") != WAYBACK_CDX_FIELDS
        or query.get("filter", ["statuscode:200"]) != ["statuscode:200"]
        or query.get("collapse", ["digest"]) != ["digest"]
    ):
        return "Wayback CDX query is not an exact robots.txt capture listing"
    return None


def _cc_index_shape(path: str, query: dict[str, list[str]]) -> str | None:
    if not _CC_COLLECTION_PATH.match(path):
        return f"Common Crawl path {path!r} is not a collection index"
    if set(query) - {"url", "output", "fl", "limit"}:
        return "Common Crawl query has parameters outside the allowed set"
    if (
        _one(query, "url") is None
        or _one(query, "output") != "json"
        or _one(query, "fl") != CC_HISTORY_FIELDS
    ):
        return "Common Crawl query is not an exact robots.txt capture listing"
    return None


def _byte_range(byte_range: tuple[int, int] | None) -> str | None:
    if byte_range is None:
        return "a Common Crawl WARC file is read one record at a time, by byte range"
    first, last = byte_range
    if first < 0 or last < first or last - first + 1 > MAX_SNAPSHOT_RANGE_BYTES:
        return f"byte range {first}-{last} is not one record of at most {MAX_SNAPSHOT_RANGE_BYTES} bytes"
    return None


def check_archive_request(url: str, byte_range: tuple[int, int] | None = None) -> str | None:  # noqa: PLR0911
    """``None`` when this is one of the allowed archive requests, else why it is not."""
    if url == COLLECTION_LIST:
        return None if byte_range is None else f"{CC_INDEX_HOST} is not asked for a byte range"
    refused = _policy_refusal(url)
    if refused is not None:
        return refused
    parts = urlsplit(url)
    if parts.scheme != "https":
        return "archives are asked over https only"
    if parts.port is not None:
        return "an explicit port in an archive URL"
    host = (parts.hostname or "").lower()
    query = parse_qs(parts.query, keep_blank_values=True)
    if host == CC_DATA_HOST:
        return _byte_range(byte_range)
    if byte_range is not None:
        return f"{host} is not asked for a byte range"
    if host == WAYBACK_HOST:
        return _wayback(parts.path, query)
    if host == CC_INDEX_HOST:
        return _cc_index_shape(parts.path, query)
    return f"{host} is not an archive history reads"
