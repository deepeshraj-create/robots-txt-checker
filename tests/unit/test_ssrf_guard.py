"""The SSRF guard.

Each test here corresponds to a way the guard could be walked past. The literal
forms matter most: a reviewer reading ``"127.0.0.1" in blocklist`` sees a guard,
while ``http://2130706433/robots.txt`` reaches loopback.

CF-14: the guard refuses private, loopback, link-local, CGNAT, multicast,
reserved, IPv6 ULA and cloud-metadata addresses, at resolution time, and the
pin check refuses an address that appears only in a later resolution — which is
the DNS-rebinding case the legacy ``guardedLookup`` existed for.
"""

from __future__ import annotations

import ipaddress

import pytest

from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.infrastructure.network.ssrf import (
    ALLOWED_PORTS,
    BLOCKED_RANGES,
    SsrfGuard,
    classify_address,
    parse_address,
)


def decide(text: str, *, allow_private: bool = False) -> bool:
    address = parse_address(text)
    assert address is not None, f"{text!r} did not parse as an address"
    return classify_address(address, allow_private=allow_private).allowed


# --------------------------------------------------------------------------- #
# Parsing the forms a resolver accepts
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("2130706433", "127.0.0.1"),
        ("0x7f000001", "127.0.0.1"),
        ("0x7f.0.0.1", "127.0.0.1"),
        ("0177.0.0.1", "127.0.0.1"),
        ("127.1", "127.0.0.1"),
        ("127.0.1", "127.0.0.1"),
        ("192.168.1.1", "192.168.1.1"),
        ("3232235777", "192.168.1.1"),
        ("::1", "::1"),
        ("[::1]", "::1"),
        ("::ffff:127.0.0.1", "::ffff:7f00:1"),
        ("fe80::1%eth0", "fe80::1"),
        ("169.254.169.254", "169.254.169.254"),
    ],
)
def test_every_literal_form_is_parsed(text: str, expected: str) -> None:
    """All of these reach the same host. A string blocklist catches almost none."""
    parsed = parse_address(text)
    assert parsed is not None
    # Compared as addresses: how an IPv4-mapped one is printed depends on the Python release.
    assert parsed == ipaddress.ip_address(expected)


@pytest.mark.parametrize(
    "text",
    ["example.com", "", "   ", "not.an.address", "1.2.3.4.5", "256.1.1.1", "999999999999", "-1"],
)
def test_a_hostname_or_nonsense_does_not_parse_as_an_address(text: str) -> None:
    assert parse_address(text) is None


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "127.0.0.1",
        "127.1",
        "2130706433",
        "0x7f000001",
        "0177.0.0.1",
        "10.0.0.5",
        "10.1",
        "172.16.3.4",
        "192.168.1.1",
        "3232235777",
        "169.254.1.1",
        "169.254.169.254",
        "169.254.170.2",
        "100.64.0.1",
        "100.100.100.200",
        "0.0.0.0",  # noqa: S104 - an address the guard must refuse, not a bind target
        "255.255.255.255",
        "224.0.0.1",
        "240.0.0.1",
        "192.0.2.5",
        "198.51.100.5",
        "203.0.113.5",
        "198.18.0.1",
        "::",
        "::1",
        "fc00::1",
        "fd00::1",
        "fd00:ec2::254",
        "fe80::1",
        "ff02::1",
        "2001:db8::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "2002:7f00:0001::",
    ],
)
def test_everything_private_or_unroutable_is_refused(text: str) -> None:
    assert decide(text) is False


@pytest.mark.parametrize("text", ["1.1.1.1", "8.8.8.8", "93.184.216.34", "2606:4700::1111"])
def test_a_public_address_is_allowed(text: str) -> None:
    assert decide(text) is True


def test_an_ipv4_mapped_private_address_is_refused_through_the_mapping() -> None:
    """``::ffff:10.0.0.1`` is RFC 1918 wearing an IPv6 costume."""
    decision = classify_address(ipaddress.ip_address("::ffff:10.0.0.1"))
    assert decision.allowed is False
    assert "IPv4-mapped" in decision.reason


def test_a_6to4_address_embedding_loopback_is_refused() -> None:
    decision = classify_address(ipaddress.ip_address("2002:7f00:0001::"))
    assert decision.allowed is False


def test_the_metadata_endpoint_is_named_in_the_reason() -> None:
    """So the log says what it was, not just "link-local"."""
    decision = classify_address(ipaddress.ip_address("169.254.169.254"))
    assert decision.allowed is False
    assert "metadata" in decision.reason


@pytest.mark.parametrize("text", ["169.254.169.254", "169.254.170.2", "100.100.100.200", "fd00:ec2::254"])
def test_the_metadata_endpoint_is_refused_even_with_private_addresses_allowed(text: str) -> None:
    """A fixture server never needs the metadata endpoint. An attacker always does."""
    assert decide(text, allow_private=True) is False


@pytest.mark.parametrize("text", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "::1"])
def test_private_addresses_are_allowed_only_when_the_switch_is_set(text: str) -> None:
    assert decide(text) is False
    assert decide(text, allow_private=True) is True


@pytest.mark.parametrize(
    "text",
    ["224.0.0.1", "255.255.255.255", "240.0.0.1", "0.0.0.0", "ff02::1"],  # noqa: S104
)
def test_the_private_switch_does_not_open_multicast_broadcast_or_reserved(text: str) -> None:
    """If the test switch is ever left on in production, it must still not be an exploit."""
    assert decide(text, allow_private=True) is False


def test_the_blocked_ranges_all_parse_and_each_carries_a_reason() -> None:
    for cidr, reason in BLOCKED_RANGES:
        ipaddress.ip_network(cidr)
        assert reason, f"{cidr} has no reason recorded"


def test_a_decision_reads_as_a_sentence() -> None:
    decision = classify_address(ipaddress.ip_address("10.0.0.1"))
    assert str(decision) == "10.0.0.1 blocked: private (RFC 1918)"


# --------------------------------------------------------------------------- #
# The guard
# --------------------------------------------------------------------------- #


def test_a_literal_is_approved_and_pinned() -> None:
    guard = SsrfGuard()
    assert guard.check_literal("93.184.216.34") == ("93.184.216.34",)
    assert guard.decisions[-1].allowed is True


def test_a_private_literal_is_refused_with_the_host_and_reason() -> None:
    guard = SsrfGuard()
    with pytest.raises(SsrfBlockedError) as caught:
        guard.check_literal("127.0.0.1")
    assert caught.value.host == "127.0.0.1"
    assert caught.value.code == "ssrf_blocked"
    assert "loopback" in str(caught.value)


def test_a_hostname_passed_to_check_literal_is_refused_not_resolved() -> None:
    """The caller must not be able to fall back to resolving by accident."""
    guard = SsrfGuard()
    with pytest.raises(SsrfBlockedError, match="not an IP address"):
        guard.check_literal("example.com")


def test_resolution_happens_once_and_the_result_is_returned_for_pinning() -> None:
    calls: list[str] = []

    def resolver(host: str, port: int | None) -> list[str]:
        calls.append(host)
        return ["93.184.216.34", "2606:2800:220:1::1"]

    guard = SsrfGuard(resolver=resolver)
    pinned = guard.resolve_and_check("example.com", port=443)

    assert calls == ["example.com"]
    assert pinned == ("93.184.216.34", "2606:2800:220:1::1")


def test_a_name_resolving_to_anything_private_is_refused_even_if_one_address_is_public() -> None:
    """A split answer is a rebinding attempt; taking the public one makes it work."""
    guard = SsrfGuard(resolver=lambda _host, _port: ["93.184.216.34", "127.0.0.1"])
    with pytest.raises(SsrfBlockedError, match="loopback"):
        guard.resolve_and_check("rebind.example")


def test_a_name_that_resolves_to_nothing_is_refused() -> None:
    guard = SsrfGuard(resolver=lambda _host, _port: [])
    with pytest.raises(SsrfBlockedError, match="did not resolve"):
        guard.resolve_and_check("void.example")


def test_duplicate_addresses_are_collapsed() -> None:
    guard = SsrfGuard(resolver=lambda _host, _port: ["1.1.1.1", "1.1.1.1", "8.8.8.8"])
    assert guard.resolve_and_check("dupe.example") == ("1.1.1.1", "8.8.8.8")


def test_a_literal_host_is_not_sent_to_the_resolver() -> None:
    def resolver(host: str, port: int | None) -> list[str]:
        msg = "the resolver must not be called for a literal"
        raise AssertionError(msg)

    guard = SsrfGuard(resolver=resolver)
    assert guard.resolve_and_check("8.8.8.8") == ("8.8.8.8",)


@pytest.mark.parametrize("port", [22, 25, 3306, 5432, 6379, 9200, 11211])
def test_a_non_http_port_is_refused(port: int) -> None:
    """A robots.txt does not live on the SSH or Redis port."""
    guard = SsrfGuard()
    with pytest.raises(SsrfBlockedError, match="not an HTTP"):
        guard.check_literal("93.184.216.34", port=port)


@pytest.mark.parametrize("port", sorted(ALLOWED_PORTS))
def test_the_http_ports_are_allowed(port: int) -> None:
    assert SsrfGuard().check_literal("93.184.216.34", port=port) == ("93.184.216.34",)


def test_connecting_to_an_address_the_guard_never_approved_is_refused() -> None:
    """The pin check: if an adapter is about to connect somewhere unapproved,
    that is a bug in the adapter and it stops before the network."""
    guard = SsrfGuard(resolver=lambda _host, _port: ["93.184.216.34"])
    guard.resolve_and_check("example.com")

    guard.check_pinned("example.com", ["93.184.216.34"])

    with pytest.raises(SsrfBlockedError, match="never approved"):
        guard.check_pinned("example.com", ["127.0.0.1"])


def test_the_pin_check_refuses_an_address_from_a_later_resolution() -> None:
    """This is the DNS-rebinding case stated as a test.

    The name resolved to a public address and was approved. A second resolution
    at connect time returns loopback. Because the adapter connects to the pinned
    address and the pin is re-asserted, the new answer never gets used.
    """
    guard = SsrfGuard(resolver=lambda _host, _port: ["93.184.216.34"])
    pinned = guard.resolve_and_check("rebind.example")
    assert pinned == ("93.184.216.34",)

    with pytest.raises(SsrfBlockedError, match="never approved"):
        guard.check_pinned("rebind.example", ["127.0.0.1"])


def test_the_guard_records_every_decision_for_the_evidence_record() -> None:
    guard = SsrfGuard(resolver=lambda _host, _port: ["1.1.1.1", "8.8.8.8"])
    guard.resolve_and_check("example.com")
    assert [decision.address for decision in guard.decisions] == ["1.1.1.1", "8.8.8.8"]
    assert all(decision.allowed for decision in guard.decisions)


def test_a_real_resolution_of_localhost_is_refused() -> None:
    """No injected resolver: the default path through ``socket`` must be guarded too."""
    with pytest.raises(SsrfBlockedError):
        SsrfGuard().resolve_and_check("localhost", port=80)


def test_a_real_resolution_of_localhost_is_allowed_for_a_fixture_server() -> None:
    assert SsrfGuard(allow_private=True).resolve_and_check("localhost", port=80)
