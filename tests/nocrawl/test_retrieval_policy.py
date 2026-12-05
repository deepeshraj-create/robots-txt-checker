"""The scope guard: what may be requested, and what may never be.

This is the suite the hard scope rule rests on. It runs on every commit and in
CI. If one of these ever has to be relaxed to make a feature work, the feature
is out of scope — not the test.

CF-15: the sub-resource guard. ``RetrievalPolicy`` refuses every URL a
browser would load besides the target robots.txt.
"""

from __future__ import annotations

import pytest

from robots_intel.application.ports.retrieval import RetrievalPolicy
from robots_intel.domain.errors import OutOfScopeUrlError, TooManyRedirectsError
from robots_intel.infrastructure.network.policy import ARCHIVE_HOSTS, RobotsOnlyPolicy
from tests.fixtures.server import BAIT_PATHS

pytestmark = pytest.mark.nocrawl

IN_SCOPE = [
    "https://example.test/robots.txt",
    "http://example.test/robots.txt",
    "https://example.test:8443/robots.txt",
    "http://example.test:8080/robots.txt",
    "https://sub.domain.example.test/robots.txt",
    "https://xn--bcher-kva.example/robots.txt",
    "https://example.test/ROBOTS.TXT",
    "https://example.test/Robots.Txt",
    "https://example.test/robots%2Etxt",
    "https://192.0.2.10/robots.txt",
    "https://[2001:db8::1]/robots.txt",
]

OUT_OF_SCOPE = [
    # The things a crawler would ask for.
    "https://example.test/",
    "https://example.test",
    "https://example.test/index.html",
    "https://example.test/products",
    "https://example.test/products/42",
    "https://example.test/login",
    "https://example.test/admin",
    "https://example.test/sitemap.xml",
    "https://example.test/sitemap_index.xml",
    "https://example.test/favicon.ico",
    "https://example.test/assets/app.css",
    "https://example.test/assets/app.js",
    "https://example.test/api/v1/products",
    "https://example.test/.well-known/security.txt",
    # Nearly a robots.txt, and therefore not one.
    "https://example.test/robots.txt/",
    "https://example.test/robots.txt.bak",
    "https://example.test/shop/robots.txt",
    "https://example.test/en/robots.txt",
    "https://example.test//robots.txt",
    "https://example.test/robots.txt?format=json",
    "https://example.test/a/../robots.txt",
    "https://example.test/a/..%2frobots.txt",
    "https://example.test/%2e%2e/robots.txt",
    "https://example.test/robots.txt#top",
    # Not a scheme we speak.
    "file:///etc/passwd",
    "ftp://example.test/robots.txt",
    "gopher://example.test/robots.txt",
    "data:text/plain,User-agent: *",
    "javascript:alert(1)",
    "about:blank",
    "ws://example.test/robots.txt",
    # Credentials and malformed.
    "https://user:pass@example.test/robots.txt",
    "https://user@example.test/robots.txt",
    "https:///robots.txt",
    "",
]


@pytest.fixture
def policy() -> RobotsOnlyPolicy:
    return RobotsOnlyPolicy()


def test_the_policy_satisfies_its_port(policy: RobotsOnlyPolicy) -> None:
    assert isinstance(policy, RetrievalPolicy)


# --------------------------------------------------------------------------- #
# The allow-list
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("url", IN_SCOPE)
def test_a_root_robots_txt_is_allowed(url: str, policy: RobotsOnlyPolicy) -> None:
    policy.check_target(url)
    assert url in policy.approvals


@pytest.mark.parametrize("url", OUT_OF_SCOPE)
def test_everything_else_is_refused(url: str, policy: RobotsOnlyPolicy) -> None:
    with pytest.raises(OutOfScopeUrlError) as caught:
        policy.check_target(url)
    assert caught.value.code == "out_of_scope_url"
    assert policy.approvals == []
    assert policy.refusals
    assert policy.refusals[0][0] == url


def test_a_sitemap_declaration_is_never_fetchable(policy: RobotsOnlyPolicy) -> None:
    """The parser reads ``Sitemap:`` lines. Nothing may act on them."""
    declared = "https://example.test/sitemap.xml"
    with pytest.raises(OutOfScopeUrlError, match=r"not /robots\.txt"):
        policy.check_target(declared)
    assert policy.allows_subresource(declared) is False


def test_the_refusal_message_states_what_this_system_requests(policy: RobotsOnlyPolicy) -> None:
    with pytest.raises(OutOfScopeUrlError) as caught:
        policy.check_target("https://example.test/")
    assert "requests only /robots.txt" in str(caught.value)


def test_an_over_long_url_is_refused(policy: RobotsOnlyPolicy) -> None:
    url = "https://example.test/" + "a" * 4000 + "/robots.txt"
    with pytest.raises(OutOfScopeUrlError, match="longer than"):
        policy.check_target(url)


# --------------------------------------------------------------------------- #
# Redirects
# --------------------------------------------------------------------------- #


def test_a_redirect_to_another_robots_txt_is_allowed(policy: RobotsOnlyPolicy) -> None:
    policy.check_redirect("https://example.test/robots.txt", "https://www.example.test/robots.txt", 1)


def test_a_redirect_from_robots_txt_to_the_homepage_is_refused(policy: RobotsOnlyPolicy) -> None:
    """In scope going in, out of scope coming out. A very common real redirect."""
    with pytest.raises(OutOfScopeUrlError, match="redirect from"):
        policy.check_redirect("https://example.test/robots.txt", "https://example.test/", 1)


@pytest.mark.parametrize(
    "target",
    [
        "https://example.test/",
        "https://example.test/sitemap.xml",
        "https://example.test/login",
        "file:///etc/passwd",
        "https://example.test/robots.txt?x=1",
    ],
)
def test_an_out_of_scope_redirect_target_is_refused(target: str, policy: RobotsOnlyPolicy) -> None:
    with pytest.raises(OutOfScopeUrlError):
        policy.check_redirect("https://example.test/robots.txt", target, 1)


def test_the_hop_limit_is_enforced(policy: RobotsOnlyPolicy) -> None:
    for hop in range(1, 6):
        policy.check_redirect("https://a.test/robots.txt", f"https://h{hop}.test/robots.txt", hop)
    with pytest.raises(TooManyRedirectsError) as caught:
        policy.check_redirect("https://a.test/robots.txt", "https://h6.test/robots.txt", 6)
    assert caught.value.limit == 5
    assert caught.value.hops == 6


def test_the_hop_limit_is_checked_before_the_scope(policy: RobotsOnlyPolicy) -> None:
    """A loop that stays in scope must still stop."""
    with pytest.raises(TooManyRedirectsError):
        policy.check_redirect("https://a.test/robots.txt", "https://a.test/robots.txt", 99)


def test_a_tighter_hop_limit_is_honoured() -> None:
    policy = RobotsOnlyPolicy(max_redirects=1)
    policy.check_redirect("https://a.test/robots.txt", "https://b.test/robots.txt", 1)
    with pytest.raises(TooManyRedirectsError):
        policy.check_redirect("https://b.test/robots.txt", "https://c.test/robots.txt", 2)


# --------------------------------------------------------------------------- #
# Sub-resources — what a browser adapter must abort
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "url",
    [
        "https://example.test/favicon.ico",
        "https://example.test/assets/app.css",
        "https://example.test/assets/app.js",
        "https://fonts.example.test/font.woff2",
        "https://cdn.example.test/image.png",
        "https://analytics.example.test/collect?v=1",
        "https://example.test/",
        "https://challenges.example.test/turnstile/v0/api.js",
        "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        "blob:https://example.test/abc",
    ],
)
def test_a_browser_may_not_load_any_sub_resource(url: str, policy: RobotsOnlyPolicy) -> None:
    """Every one of these is aborted, and the abort is recorded as evidence."""
    assert policy.allows_subresource(url) is False
    assert policy.refusals[-1][0] == url


def test_the_target_robots_txt_passes_the_sub_resource_check(policy: RobotsOnlyPolicy) -> None:
    assert policy.allows_subresource("https://example.test/robots.txt") is True


def test_every_bait_path_the_fixture_server_serves_is_out_of_scope(
    policy: RobotsOnlyPolicy,
) -> None:
    """Keeps the two halves of the harness in step.

    If a bait path were ever added that the policy happens to allow, the
    network-level assertions would quietly stop proving anything.
    """
    for path in BAIT_PATHS:
        url = f"http://127.0.0.1:8080{path}"
        assert policy.allows_subresource(url) is False, f"{path} is not refused by the policy"


# --------------------------------------------------------------------------- #
# Archives
# --------------------------------------------------------------------------- #


def test_an_archive_is_unreachable_unless_the_run_asked_for_history(
    policy: RobotsOnlyPolicy,
) -> None:
    url = "https://web.archive.org/web/20260101000000id_/https://example.test/robots.txt"
    with pytest.raises(OutOfScopeUrlError, match="not enabled for this run"):
        policy.check_target(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://web.archive.org/web/20260101000000id_/https://example.test/robots.txt",
        "https://web.archive.org/cdx/search/cdx?url=https://example.test/robots.txt&output=json",
        "https://web.archive.org/cdx/search/cdx?url=example.test/robots.txt",
        "https://index.commoncrawl.org/CC-MAIN-2026-05-index?url=https%3A%2F%2Fexample.test%2Frobots.txt",
    ],
)
def test_an_archive_lookup_for_a_robots_txt_is_allowed_when_history_is_on(url: str) -> None:
    RobotsOnlyPolicy(allow_archives=True).check_target(url)


@pytest.mark.parametrize(
    "url",
    [
        # The archive must not become a way to read a page.
        "https://web.archive.org/web/20260101000000id_/https://example.test/",
        "https://web.archive.org/web/20260101000000id_/https://example.test/products/42",
        "https://web.archive.org/web/20260101000000/https://example.test/sitemap.xml",
        "https://web.archive.org/cdx/search/cdx?url=https://example.test/products",
        "https://web.archive.org/web/2026/https://example.test/page.html?x=/robots.txt",
        "https://web.archive.org/cdx/search/cdx?url=https://example.test/robots.txt&url=https://example.test/",
        "https://web.archive.org/cdx/search/cdx",
    ],
)
def test_an_archive_url_that_does_not_name_a_robots_txt_is_refused(url: str) -> None:
    with pytest.raises(OutOfScopeUrlError):
        RobotsOnlyPolicy(allow_archives=True).check_target(url)


def test_a_non_archive_host_gets_no_archive_exemption() -> None:
    """The exemption is per host, not per URL shape."""
    url = "https://evil.test/web/20260101000000id_/https://example.test/robots.txt"
    with pytest.raises(OutOfScopeUrlError):
        RobotsOnlyPolicy(allow_archives=True).check_target(url)


def test_the_archive_host_list_is_small_and_explicit() -> None:
    assert {
        "web.archive.org",
        "archive.org",
        "index.commoncrawl.org",
        "data.commoncrawl.org",
    } == ARCHIVE_HOSTS


def test_a_redirect_from_an_archive_to_site_content_is_refused() -> None:
    policy = RobotsOnlyPolicy(allow_archives=True)
    with pytest.raises(OutOfScopeUrlError):
        policy.check_redirect(
            "https://web.archive.org/web/2026id_/https://example.test/robots.txt",
            "https://example.test/",
            1,
        )
