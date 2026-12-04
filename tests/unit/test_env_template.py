"""``.env.example`` is documentation, and documentation drifts.

These tests make it drift-proof in both directions: a key in the template that
is not a settings field would mislead whoever copies it, and a settings field
missing from the template is an undocumented knob. Both are cheap to check and
expensive to find out about later.
"""

from __future__ import annotations

import pathlib

import pytest
from pydantic import BaseModel

from robots_intel.config import Settings

TEMPLATE = pathlib.Path(__file__).resolve().parents[2] / ".env.example"
PREFIX = "ROBOTS_INTEL__"

SECRET_FIELDS = frozenset({"server.api_key", "discovery.passive_dns_api_key"})
"""Commented out in the template on purpose: a placeholder here would be a
value somebody deploys. The config validator refuses placeholder secrets."""


def template_keys() -> dict[str, str | None]:
    """Every ``ROBOTS_INTEL__`` key in the template, commented ones included."""
    keys: dict[str, str | None] = {}
    for raw in TEMPLATE.read_text(encoding="utf-8").splitlines():
        line = raw.strip().removeprefix("#").strip()
        if not line.startswith(PREFIX) or "=" not in line:
            continue
        key, _, value = line.partition("=")
        keys[key.strip()] = value.split("#")[0].strip() or None
    return keys


def settings_paths(model: BaseModel, prefix: str = "") -> list[str]:
    """Dotted paths of every leaf field, e.g. ``retrieval.user_agent``."""
    paths: list[str] = []
    for name in type(model).model_fields:
        value = getattr(model, name)
        path = f"{prefix}{name}"
        if isinstance(value, BaseModel):
            paths.extend(settings_paths(value, f"{path}."))
        else:
            paths.append(path)
    return paths


def test_the_template_exists_and_is_not_empty() -> None:
    assert TEMPLATE.is_file()
    assert template_keys(), "no ROBOTS_INTEL__ keys found: the parser or the file broke"


@pytest.mark.parametrize("key", sorted(template_keys()))
def test_every_template_key_is_a_real_settings_field(key: str) -> None:
    target: object = Settings()
    for part in key.removeprefix(PREFIX).lower().split("__"):
        assert hasattr(target, part), f"{key} is not a settings field (stopped at {part!r})"
        target = getattr(target, part)


def test_every_settings_field_is_documented_in_the_template() -> None:
    documented = {key.removeprefix(PREFIX).lower().replace("__", ".") for key in template_keys()}
    undocumented = sorted(set(settings_paths(Settings())) - documented)
    assert undocumented == [], f"undocumented settings: {undocumented}"


@pytest.mark.parametrize("field", sorted(SECRET_FIELDS))
def test_a_secret_field_is_present_but_has_no_value(field: str) -> None:
    """Commented out, so copying the template cannot deploy a placeholder key."""
    key = PREFIX + field.replace(".", "__").upper()
    keys = template_keys()
    assert key in keys, f"{field} should appear in the template, commented, for discoverability"
    assert keys[key] is None, f"{field} must not carry a value in the template"


def test_no_credential_field_in_the_template_carries_a_value() -> None:
    """A real token pasted into the template would be committed.

    Checked by field name rather than by entropy: a long value is usually a
    path or a database URL, and a short token would slip past an entropy rule
    anyway. The field names are the reliable signal.
    """
    credential_words = ("key", "token", "secret", "password", "credential", "cookie")
    offenders = [
        f"{key}={value}"
        for key, value in template_keys().items()
        if value and any(word in key.lower() for word in credential_words)
    ]
    assert offenders == [], offenders
