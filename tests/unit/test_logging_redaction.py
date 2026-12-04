"""Logs must not carry credential values or response bodies.

The easiest way to leak a session cookie is a well-meant debug line that dumps
response headers. These tests make that harmless.
"""

from __future__ import annotations

from robots_intel.infrastructure.observability.logging import (
    REDACTED,
    add_context,
    bind_context,
    drop_bodies,
    redact_sensitive,
)


def scrub(**event: object) -> dict[str, object]:
    return dict(redact_sensitive(None, "info", dict(event)))


def test_a_cookie_value_is_removed_but_the_name_survives() -> None:
    """The name is evidence of a provider; the value is a session credential."""
    result = scrub(headers={"set-cookie": "__cf_bm=abc123xyz; Path=/; HttpOnly"})
    assert result == {"headers": {"set-cookie": REDACTED}}


def test_a_cookie_value_nested_in_a_header_tuple_list_is_removed() -> None:
    result = scrub(response=[("server", "cloudflare"), ("cookie", "sid=secret-value")])
    assert result["response"] == [("server", "cloudflare"), ("cookie", REDACTED)]


def test_a_cookie_pair_inside_a_plain_string_is_redacted() -> None:
    result = scrub(note="saw __cf_bm=abc123 and cf_clearance=def456 on the response")
    assert "abc123" not in str(result["note"])
    assert "def456" not in str(result["note"])
    assert "__cf_bm" in str(result["note"])


def test_a_bearer_token_is_redacted_wherever_it_appears() -> None:
    result = scrub(detail="retried with Authorization: Bearer sk-live-01234567890")
    assert "sk-live" not in str(result["detail"])
    assert "Bearer" in str(result["detail"])


def test_an_authorization_key_is_redacted_outright() -> None:
    assert scrub(authorization="Basic dXNlcjpwYXNz") == {"authorization": REDACTED}


def test_a_token_or_password_field_is_redacted() -> None:
    assert scrub(api_key="k" * 40, password="hunter2") == {  # noqa: S106 - the literal is the subject of the test
        "api_key": REDACTED,
        "password": REDACTED,
    }


def test_a_body_is_replaced_by_its_size() -> None:
    """The bytes belong in the content-addressed store, not in a shipped log."""
    event = dict(drop_bodies(None, "info", {"body": b"User-agent: *\nDisallow: /\n"}))
    assert event["body"] == "<26 bytes, not logged>"


def test_an_ordinary_field_is_untouched() -> None:
    assert scrub(origin="https://example.test", status=200) == {
        "origin": "https://example.test",
        "status": 200,
    }


def test_bound_identifiers_are_restored_after_the_block() -> None:
    with bind_context(run_id="run_0001", origin_id="org_0001"):
        with bind_context(attempt_id="att_0001"):
            inner = dict(add_context(None, "info", {}))
        outer = dict(add_context(None, "info", {}))

    assert inner == {"run_id": "run_0001", "origin_id": "org_0001", "attempt_id": "att_0001"}
    assert outer == {"run_id": "run_0001", "origin_id": "org_0001"}
    assert add_context(None, "info", {}) == {}
