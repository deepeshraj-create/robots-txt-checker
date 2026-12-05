"""URL normalisation, and the one percent-encoding regime.

The percent-encoding tests carry most of the weight here. ``docs/AUDIT.md`` R-05
records that the legacy system normalised in the analysis and compared raw bytes
in the matcher, so a rule could be explained one way and enforced another. These
tests pin the single regime both now use, including the property that makes it a
normalisation at all: applying it twice changes nothing.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from robots_intel.domain.errors import (
    BareLabelInputError,
    EmailAddressInputError,
    InputRejectedError,
    UrlNormalizationError,
)
from robots_intel.domain.origins.derive import authoritative_resource, origin_from_url
from robots_intel.domain.status import ResourceKind
from robots_intel.domain.urls.models import InputProvenance
from robots_intel.domain.urls.normalization import (
    MAX_URL_LENGTH,
    normalize_percent_encoding,
    normalize_url,
    percent_encoded_target,
)

PROVENANCE = InputProvenance(source="test", original="x")


# --------------------------------------------------------------------------- #
# scheme
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.com", "https"),
        ("https://example.com", "https"),
        ("HTTPS://example.com", "https"),
        ("http://example.com", "http"),
        ("HtTp://Example.Com", "http"),
        ("example.com:8080", "https"),
    ],
)
def test_the_scheme_is_resolved_and_lower_cased(raw: str, expected: str) -> None:
    assert normalize_url(raw).scheme == expected


def test_a_bare_host_with_a_port_is_not_read_as_a_scheme() -> None:
    """``example.com`` is a syntactically valid scheme under RFC 3986.

    A permissive parser reads ``example.com:8080/x`` as the scheme
    ``example.com``, which is how a host quietly becomes unreachable.
    """
    url = normalize_url("example.com:8080/products")
    assert (url.scheme, url.host, url.port) == ("https", "example.com", 8080)


@pytest.mark.parametrize(
    "raw",
    [
        "ftp://example.com/robots.txt",
        "gopher://example.com",
        "ws://example.com",
        "file:///etc/passwd",
        "data:text/plain,User-agent: *",
        "javascript:alert(1)",
        "about:blank",
        "mailto:someone@example.com",
        "blob:https://example.com/abc",
    ],
)
def test_a_scheme_this_system_does_not_speak_is_refused(raw: str) -> None:
    with pytest.raises(UrlNormalizationError):
        normalize_url(raw)


def test_a_refused_scheme_is_named_in_the_message() -> None:
    with pytest.raises(UrlNormalizationError, match="ftp"):
        normalize_url("ftp://example.com")


def test_http_without_a_double_slash_is_refused() -> None:
    with pytest.raises(UrlNormalizationError, match="followed by //"):
        normalize_url("https:example.com")


def test_an_unknown_scheme_like_token_is_refused_by_name() -> None:
    with pytest.raises(UrlNormalizationError, match="neither a supported scheme"):
        normalize_url("weird:thing")


# --------------------------------------------------------------------------- #
# host
# --------------------------------------------------------------------------- #


def test_the_host_is_lower_cased() -> None:
    assert normalize_url("https://EXAMPLE.COM/x").host == "example.com"


def test_a_trailing_dot_is_removed_and_recorded() -> None:
    url = normalize_url("https://example.com./x")
    assert url.host == "example.com"
    assert url.had_trailing_dot is True


def test_an_idn_host_becomes_punycode_and_keeps_its_display_form() -> None:
    url = normalize_url("https://bücher.example/x")
    assert url.host == "xn--bcher-kva.example"
    assert url.display_host == "bücher.example"
    assert url.was_idn is True
    assert url.is_idn is True


def test_an_ascii_host_is_not_marked_as_an_idn() -> None:
    url = normalize_url("https://example.com")
    assert url.was_idn is False
    assert url.display_host == "example.com"


def test_an_already_punycode_host_is_left_alone() -> None:
    url = normalize_url("https://xn--bcher-kva.example")
    assert url.host == "xn--bcher-kva.example"
    assert url.was_idn is False


def test_the_host_goes_on_the_wire_in_punycode() -> None:
    """The robots URL must be the ASCII form, which is what is sent."""
    url = normalize_url("https://例え.テスト")
    assert url.robots_url.isascii()
    assert url.robots_url.endswith("/robots.txt")


@pytest.mark.parametrize(
    "raw",
    [
        "https://",
        "https:///robots.txt",
        "https://exa mple.com",
        "https://exa\\mple.com",
        "https://exam|ple.com",
        'https://exa"mple.com',
        "https://example..com",
        "https://.",
    ],
)
def test_a_host_that_is_not_a_host_is_refused(raw: str) -> None:
    with pytest.raises(UrlNormalizationError):
        normalize_url(raw)


def test_an_over_long_host_label_is_refused() -> None:
    with pytest.raises(UrlNormalizationError, match="longer than the 63"):
        normalize_url(f"https://{'a' * 64}.example")


def test_an_over_long_host_is_refused() -> None:
    host = ".".join(["abcdefghij"] * 24)
    with pytest.raises(UrlNormalizationError, match="longer than the 253"):
        normalize_url(f"https://{host}")


def test_an_ipv4_literal_is_kept() -> None:
    assert normalize_url("https://192.0.2.10/x").host == "192.0.2.10"


def test_an_ipv6_literal_keeps_its_brackets() -> None:
    url = normalize_url("https://[2001:DB8::1]:8443/x")
    assert url.host == "[2001:db8::1]"
    assert url.port == 8443
    assert url.robots_url == "https://[2001:db8::1]:8443/robots.txt"


@pytest.mark.parametrize("raw", ["https://[2001:db8::1", "https://[]", "https://[zz::1]"])
def test_a_malformed_ipv6_literal_is_refused(raw: str) -> None:
    with pytest.raises(UrlNormalizationError):
        normalize_url(raw)


def test_text_after_a_closed_ipv6_literal_is_refused() -> None:
    with pytest.raises(UrlNormalizationError, match="after the IPv6 literal"):
        normalize_url("https://[2001:db8::1]junk")


# --------------------------------------------------------------------------- #
# port
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "port", "removed"),
    [
        ("https://example.com:443/x", None, True),
        ("http://example.com:80/x", None, True),
        ("https://example.com:80/x", 80, False),
        ("http://example.com:443/x", 443, False),
        ("https://example.com:8443/x", 8443, False),
        ("https://example.com/x", None, False),
    ],
)
def test_a_default_port_is_removed_so_one_origin_is_one_record(
    raw: str, port: int | None, removed: bool
) -> None:
    url = normalize_url(raw)
    assert url.port == port
    assert url.default_port_removed is removed


def test_the_default_port_and_no_port_give_the_same_origin() -> None:
    assert normalize_url("https://example.com").origin == normalize_url("https://example.com:443").origin


@pytest.mark.parametrize(
    "raw", ["https://example.com:abc", "https://example.com:0", "https://example.com:70000"]
)
def test_a_port_that_is_not_a_port_is_refused(raw: str) -> None:
    with pytest.raises(UrlNormalizationError):
        normalize_url(raw)


# --------------------------------------------------------------------------- #
# userinfo, fragments, whitespace
# --------------------------------------------------------------------------- #


def test_credentials_are_stripped_and_recorded() -> None:
    url = normalize_url("https://user:secret@example.com/x")
    assert url.host == "example.com"
    assert url.had_userinfo is True
    assert "secret" not in str(url)
    assert "secret" not in url.robots_url


def test_a_fragment_is_stripped_and_recorded() -> None:
    url = normalize_url("https://example.com/x#top")
    assert url.path == "/x"
    assert url.had_fragment is True


@pytest.mark.parametrize(
    "raw",
    ["  https://example.com  ", "https://exa\tmple.com", "https://exam\nple.com", "https://ex\rample.com"],
)
def test_transport_whitespace_is_removed_rather_than_encoded(raw: str) -> None:
    """Tabs and newlines arrive from wrapped text and spreadsheet cells.

    Percent-encoding them would turn a recoverable paste into a URL that
    cannot resolve.
    """
    assert normalize_url(raw).host == "example.com"


@pytest.mark.parametrize("raw", ["", "   ", "\t\n"])
def test_an_empty_input_is_refused(raw: str) -> None:
    with pytest.raises(UrlNormalizationError, match="empty"):
        normalize_url(raw)


def test_an_over_long_url_is_refused() -> None:
    with pytest.raises(UrlNormalizationError, match="longer than"):
        normalize_url("https://example.com/" + "a" * MAX_URL_LENGTH)


# --------------------------------------------------------------------------- #
# percent-encoding: RFC 9309 section 2.2.2
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # an escape of an unreserved character is decoded
        ("/%7Euser", "/~user"),
        ("/%41%42", "/AB"),
        ("/%2d%2e%5f%7e", "/-._~"),
        # any other escape keeps its escape, hex upper-cased
        ("/a%2fb", "/a%2Fb"),
        ("/a%2Fb", "/a%2Fb"),
        ("/%3f", "/%3F"),
        ("/%20x", "/%20x"),
        # characters that may not appear literally are encoded
        ("/a b", "/a%20b"),
        ("/café", "/caf%C3%A9"),
        ("/例", "/%E4%BE%8B"),
        ("/a<b>c", "/a%3Cb%3Ec"),
        ("/a\\b", "/a%5Cb"),
        ("/a^b`c{d}e|f", "/a%5Eb%60c%7Bd%7De%7Cf"),
        ('/a"b', "/a%22b"),
        # sub-delimiters stay literal, which is what keeps * and $ working
        ("/a*b$c", "/a*b$c"),
        ("/a!b'c(d)e,f;g=h&i+j", "/a!b'c(d)e,f;g=h&i+j"),
        # a lone percent becomes %25, so the result is idempotent
        ("/100%", "/100%25"),
        ("/%zz", "/%25zz"),
        ("/%2", "/%252"),
        # already-normalised input is unchanged
        ("/admin/public", "/admin/public"),
        ("", ""),
    ],
)
def test_percent_encoding_is_normalised(raw: str, expected: str) -> None:
    assert normalize_percent_encoding(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["/%7Euser", "/a%2fb", "/café", "/100%", "/%2", "/a b", "/例/%41", "/a*b$"],
)
def test_normalising_twice_changes_nothing(raw: str) -> None:
    """The defining property. Without it ``%2`` and ``%252`` converge."""
    once = normalize_percent_encoding(raw)
    assert normalize_percent_encoding(once) == once


@given(st.text(max_size=120))
def test_normalisation_is_idempotent_for_any_text(raw: str) -> None:
    once = normalize_percent_encoding(raw)
    assert normalize_percent_encoding(once) == once


@given(st.text(max_size=120))
def test_normalised_text_is_always_ascii(raw: str) -> None:
    """A comparison target that is not ASCII has not been encoded."""
    assert normalize_percent_encoding(raw).isascii()


# --------------------------------------------------------------------------- #
# the matching target
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("path", "query", "expected"),
    [
        ("/admin", "", "/admin"),
        ("", "", "/"),
        ("admin", "", "/admin"),
        ("/search", "q=a b", "/search?q=a%20b"),
        ("/search", "sort=asc&page=2", "/search?sort=asc&page=2"),
        ("/café", "x=é", "/caf%C3%A9?x=%C3%A9"),
        ("/%7Euser", "", "/~user"),
    ],
)
def test_the_matching_target_includes_the_query(path: str, query: str, expected: str) -> None:
    """RFC 9309 compares the path; every real crawler includes the query.

    It is also the only reading under which ``Disallow: /*?sort=`` means
    anything at all.
    """
    assert percent_encoded_target(path, query) == expected


def test_a_target_always_starts_with_a_slash() -> None:
    assert percent_encoded_target("", "").startswith("/")
    assert percent_encoded_target("admin", "").startswith("/")


# --------------------------------------------------------------------------- #
# origin derivation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw",
    [
        "https://example.com",
        "https://example.com/",
        "https://example.com/products/42",
        "https://example.com/products/42?page=3#reviews",
        "https://example.com:443/login",
        "https://user:pw@example.com/admin",
    ],
)
def test_every_shape_of_input_yields_the_same_origin(raw: str) -> None:
    """The path is dropped on purpose.

    An operator pasting a product URL is asking about the site, and the only
    URL that will be requested is its root robots.txt.
    """
    origin = origin_from_url(normalize_url(raw))
    assert origin.key == "https://example.com"
    assert origin.robots_url == "https://example.com/robots.txt"


def test_the_authoritative_resource_is_built_from_the_origin_not_the_input() -> None:
    resource = authoritative_resource(
        normalize_url("https://user:pw@example.com/products/42?page=3#top"), PROVENANCE
    )
    assert resource.url == "https://example.com/robots.txt"
    assert resource.kind is ResourceKind.AUTHORITATIVE
    assert resource.provenance is PROVENANCE
    assert "pw" not in resource.url
    assert "products" not in resource.url


def test_http_and_https_are_different_origins() -> None:
    assert origin_from_url(normalize_url("http://example.com")) != origin_from_url(
        normalize_url("https://example.com")
    )


# --------------------------------------------------------------------------- #
# Inputs that are words, not URLs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "value",
    ["someone@example.com", "first.last@example.co.uk", "a@b.test"],
)
def test_an_email_address_with_no_scheme_is_refused_as_one(value: str) -> None:
    """Its local part is not userinfo, and ``example.com`` is not what was meant.

    Accepting it would silently analyse the mail domain of every contact in a
    pasted spreadsheet column.
    """
    with pytest.raises(EmailAddressInputError) as caught:
        normalize_url(value)
    assert caught.value.code == "input_looks_like_an_email_address"
    assert "email address" in caught.value.message


def test_a_url_that_really_does_carry_credentials_is_still_accepted() -> None:
    """With the scheme written down the input is a URL, so it is taken at its
    word — and the credentials are dropped and reported, never sent."""
    url = normalize_url("https://user:secret@example.com/")
    assert url.host == "example.com"
    assert url.had_userinfo is True


@pytest.mark.parametrize("value", ["Domain", "Origin", "Status", "hostname", "URL"])
def test_a_bare_dotless_label_is_refused(value: str) -> None:
    """A spreadsheet heading row, not an origin."""
    with pytest.raises(BareLabelInputError) as caught:
        normalize_url(value)
    assert caught.value.code == "input_looks_like_a_label"
    assert "no dot" in caught.value.message


@pytest.mark.parametrize("value", ["https://intranet", "http://intranet:8080/", "https://wiki"])
def test_a_dotless_host_with_an_explicit_scheme_is_accepted(value: str) -> None:
    """``https://intranet`` is a real origin on a corporate network."""
    assert normalize_url(value).host in ("intranet", "wiki")


@pytest.mark.parametrize("value", ["localhost", "localhost:8080", "localhost."])
def test_localhost_needs_no_scheme(value: str) -> None:
    """Reserved, and what the fixture server runs on."""
    assert normalize_url(value).host == "localhost"


def test_a_bracketed_ipv6_literal_needs_no_scheme() -> None:
    assert normalize_url("[::1]").host == "[::1]"


def test_a_dotted_host_still_needs_no_scheme() -> None:
    assert normalize_url("example.com").scheme == "https"


def test_both_label_rejections_are_input_rejections() -> None:
    """So a batch collects them instead of aborting on them."""
    assert issubclass(EmailAddressInputError, InputRejectedError)
    assert issubclass(BareLabelInputError, InputRejectedError)
