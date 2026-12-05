"""Certificate Transparency and the Common Crawl URL index as ``HostDiscoverySource``s.

Stage 7b, ADR 0016. Both ask about the origin's *site root* (``www.example.com``
is asked about as ``example.com``), both go through ``EvidenceClient`` and its
allow-list, and both turn every failure into ``unavailable_reason`` rather
than an exception. Neither contacts the origin.

The provider shapes were read from recorded answers
(``tests/cassettes/discovery/*.json``), not from documentation alone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from robots_intel.application.ports.sources import DiscoveryResult
from robots_intel.domain.origins.discovery import hosts_from_names, site_root
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import DiscoverySource
from robots_intel.infrastructure.discovery.client import (
    CC_INDEX_HOST,
    CC_ROBOTS_FILTER,
    CRT_SH_HOST,
    EvidenceClient,
    EvidenceResponse,
    is_domain_name,
)

__all__ = ["CertificateTransparencySource", "CommonCrawlIndexSource"]

_NOT_FOUND = 404


def _unavailable(
    source: DiscoverySource, client: EvidenceClient, answer: EvidenceResponse, what: str
) -> DiscoveryResult:
    return DiscoveryResult(
        source=source,
        hosts=(),
        queried_at=client.clock.now(),
        unavailable_reason=f"{what}: {answer.error}",
        rate_limited=answer.rate_limited,
    )


def _not_a_domain(source: DiscoverySource, client: EvidenceClient, root: str) -> DiscoveryResult:
    """An IP address or a single label has no certificate names and no index entries to ask about."""
    return DiscoveryResult(
        source=source,
        hosts=(),
        queried_at=client.clock.now(),
        unavailable_reason=f"{root} is not a domain name, so this source was not asked",
    )


def _capped(names: list[tuple[str, str]], limit: int) -> tuple[list[tuple[str, str]], bool]:
    """One entry per name, sorted so the cut is deterministic, then capped."""
    unique: dict[str, str] = {}
    for name, evidence in names:
        unique.setdefault(name.strip().lower(), evidence)
    ordered = sorted(unique.items())
    return ordered[:limit], len(ordered) > limit


@dataclass(slots=True)
class CertificateTransparencySource:
    """crt.sh, for names in unexpired certificates under the site root."""

    client: EvidenceClient
    source: DiscoverySource = field(default=DiscoverySource.CERTIFICATE_TRANSPARENCY, init=False)

    async def is_configured(self) -> bool:
        return True

    async def discover(self, origin: Origin, *, limit: int = 100) -> DiscoveryResult:
        root = site_root(origin.host)
        if not is_domain_name(root):
            return _not_a_domain(self.source, self.client, root)
        answer = await self.client.get(
            f"https://{CRT_SH_HOST}/", {"q": f"%.{root}", "output": "json", "exclude": "expired"}
        )
        if not answer.ok:
            return _unavailable(self.source, self.client, answer, "crt.sh")
        try:
            raw: Any = json.loads(answer.text)
        except ValueError:
            return _unavailable(
                self.source, self.client, EvidenceResponse(answer.url, error="answer is not JSON"), "crt.sh"
            )
        if not isinstance(raw, list):
            return _unavailable(
                self.source, self.client, EvidenceResponse(answer.url, error="answer is not a list"), "crt.sh"
            )
        names: list[tuple[str, str]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            value = str(entry.get("name_value") or "")
            evidence = (
                f"crt.sh certificate {entry.get('id')} valid {entry.get('not_before')} to "
                f"{entry.get('not_after')}, issued by {entry.get('issuer_name')}"
            )
            names.extend((name, f"{evidence}: {name}") for name in value.split("\n") if name.strip())
        kept, truncated = _capped(names, limit)
        return DiscoveryResult(
            source=self.source,
            hosts=hosts_from_names(kept, origin, source=self.source, now=self.client.clock.now()),
            queried_at=self.client.clock.now(),
            truncated=truncated,
        )


@dataclass(slots=True)
class CommonCrawlIndexSource:
    """The newest Common Crawl index, for hosts under the site root that served a robots.txt.

    The query is restricted to robots.txt captures by the index's own filter,
    and only ``url`` and ``status`` are returned: this source enumerates hosts,
    and never sees, stores or reports any other page of the site.
    """

    client: EvidenceClient
    max_captures: int = 500
    source: DiscoverySource = field(default=DiscoverySource.COMMON_CRAWL_INDEX, init=False)

    async def is_configured(self) -> bool:
        return True

    async def _collection(self) -> tuple[str | None, str | None, EvidenceResponse]:
        answer = await self.client.get(f"https://{CC_INDEX_HOST}/collinfo.json")
        if not answer.ok:
            return None, None, answer
        try:
            raw: Any = json.loads(answer.text)
            newest = raw[0]
            return str(newest["id"]), str(newest["cdx-api"]), answer
        except (ValueError, LookupError, TypeError):
            return None, None, EvidenceResponse(answer.url, error="collection list is not the expected shape")

    async def discover(self, origin: Origin, *, limit: int = 100) -> DiscoveryResult:
        if not is_domain_name(site_root(origin.host)):
            return _not_a_domain(self.source, self.client, site_root(origin.host))
        collection, endpoint, listing = await self._collection()
        if collection is None or endpoint is None:
            return _unavailable(self.source, self.client, listing, "Common Crawl collection list")
        answer = await self.client.get(
            endpoint,
            {
                "url": site_root(origin.host),
                "matchType": "domain",
                "output": "json",
                "fl": "url,status",
                "filter": CC_ROBOTS_FILTER,
                "limit": str(self.max_captures),
            },
        )
        if answer.status == _NOT_FOUND:
            # The index answers 404 when there are no captures: an answer, not a failure.
            return DiscoveryResult(self.source, (), self.client.clock.now())
        if not answer.ok:
            return _unavailable(self.source, self.client, answer, f"Common Crawl {collection}")
        names: list[tuple[str, str]] = []
        for line in answer.text.splitlines():
            try:
                row: Any = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or "url" not in row:
                continue
            url = str(row["url"])
            names.append((url, f"Common Crawl {collection}: {url} (HTTP {row.get('status')})"))
        kept, truncated = _capped(names, limit)
        return DiscoveryResult(
            source=self.source,
            hosts=hosts_from_names(kept, origin, source=self.source, now=self.client.clock.now()),
            queried_at=self.client.clock.now(),
            truncated=truncated,
        )
