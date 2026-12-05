"""Turning a normalised URL into the origin that will be analysed.

Separate from the models so the value objects stay data and the derivation
rules stay testable on their own. One function each, and both pure.
"""

from __future__ import annotations

from robots_intel.domain.origins.models import Origin, RobotsResourceRef
from robots_intel.domain.status import ResourceKind
from robots_intel.domain.urls.models import InputProvenance, NormalizedUrl

__all__ = ["authoritative_resource", "origin_from_url"]


def origin_from_url(url: NormalizedUrl) -> Origin:
    """The (scheme, host, port) triple this URL belongs to.

    Everything below the authority is dropped on purpose. An operator who
    pastes ``https://example.com/products/42?page=3`` is asking about
    ``example.com``, and the only URL that will be requested for it is
    ``https://example.com/robots.txt``. Keeping the path would make the input
    look like a page request, which is the one thing this system never makes.
    """
    return Origin(scheme=url.scheme, host=url.host, port=url.port)


def authoritative_resource(
    url: NormalizedUrl,
    provenance: InputProvenance,
) -> RobotsResourceRef:
    """The origin's own ``/robots.txt`` — the only resource that decides policy.

    The URL is rebuilt from the origin rather than edited from the input, so a
    path, query or fragment in the input cannot survive into the request.
    """
    origin = origin_from_url(url)
    return RobotsResourceRef(
        url=origin.robots_url,
        origin=origin,
        kind=ResourceKind.AUTHORITATIVE,
        provenance=provenance,
    )
