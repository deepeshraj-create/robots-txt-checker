"""Load ``bots.yaml`` into a :class:`BotCatalogue`. Stage 8, ADR 0020.

Strict: an unknown key, a missing field, a bad purpose or profile, or a
duplicated token refuses to load with :class:`ConfigurationError`, at startup.
A catalogue that loaded half its entries would report "not named in the file"
for a bot it silently dropped, which is a wrong answer that looks right.

``yaml.safe_load`` only: the file is data and may never construct objects.
"""

from __future__ import annotations

from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any, Final

import yaml

from robots_intel.domain.bots.models import BotCatalogue, BotDefinition
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import BotPurpose, ParserProfile

__all__ = ["PACKAGED_CATALOGUE", "load_catalogue", "parse_catalogue"]

PACKAGED_CATALOGUE: Final = "robots_intel.domain.bots/bots.yaml"
"""Where the shipped catalogue lives, as ``package/resource``."""

_REQUIRED: Final = frozenset({"token", "operator", "purpose"})
_ALLOWED: Final = _REQUIRED | {
    "name",
    "documentation_url",
    "profile",
    "honours_crawl_delay",
    "verified",
    "last_verified",
    "aliases",
    "notes",
}


def _refuse(source: str, message: str) -> ConfigurationError:
    return ConfigurationError(f"bot catalogue {source}: {message}")


def _entry(raw: Any, index: int, source: str) -> BotDefinition:
    if not isinstance(raw, dict):
        raise _refuse(source, f"entry {index} is not a mapping")
    keys = set(raw)
    if missing := _REQUIRED - keys:
        raise _refuse(source, f"entry {index} lacks {', '.join(sorted(missing))}")
    if unknown := keys - _ALLOWED:
        raise _refuse(source, f"entry {index} has unknown key(s) {', '.join(sorted(unknown))}")
    token = str(raw["token"]).strip()
    try:
        purpose = BotPurpose(raw["purpose"])
        profile = ParserProfile(raw.get("profile") or ParserProfile.RFC9309)
    except ValueError as error:
        raise _refuse(source, f"entry {token!r}: {error}") from error
    last = raw.get("last_verified")
    if last is not None and not isinstance(last, date):
        raise _refuse(source, f"entry {token!r}: last_verified must be a date or null")
    honours = raw.get("honours_crawl_delay")
    if honours is not None and not isinstance(honours, bool):
        raise _refuse(source, f"entry {token!r}: honours_crawl_delay must be true, false or null")
    verified = raw.get("verified", False)
    if not isinstance(verified, bool):
        raise _refuse(source, f"entry {token!r}: verified must be true or false")
    if verified and last is None:
        raise _refuse(source, f"entry {token!r}: a verified entry needs its last_verified date")
    if not token or any(ch.isspace() for ch in token):
        raise _refuse(source, f"entry {index}: {token!r} is not a product token")
    return BotDefinition(
        token=token,
        name=str(raw.get("name") or token),
        operator=str(raw["operator"]),
        purpose=purpose,
        documentation_url=raw.get("documentation_url"),
        last_verified=last,
        profile=profile,
        verified=verified,
        aliases=tuple(str(alias) for alias in raw.get("aliases") or ()),
        notes=str(raw.get("notes") or ""),
        honours_crawl_delay=honours,
    )


def parse_catalogue(text: str, *, source: str) -> BotCatalogue:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise _refuse(source, f"not valid YAML: {error}") from error
    if not isinstance(document, dict) or not isinstance(document.get("bots"), list):
        raise _refuse(source, "expected a mapping with a 'bots' list")
    version = document.get("version")
    if not isinstance(version, str) or not version:
        raise _refuse(source, "a 'version' string is required")
    entries = tuple(_entry(raw, index, source) for index, raw in enumerate(document["bots"]))
    seen: set[str] = set()
    for entry in entries:
        names = {entry.match_token, *(alias.lower() for alias in entry.aliases)}
        if clash := names & seen:
            raise _refuse(source, f"token {', '.join(sorted(clash))} appears twice")
        seen |= names
    return BotCatalogue(entries=entries, source=source, version=version)


def load_catalogue(path: str | Path | None = None) -> BotCatalogue:
    """From ``path`` when it exists, otherwise the packaged file.

    The configured default is a repository-relative path, so a run from another
    working directory, or an installed wheel, falls back to the packaged copy of
    the same file. An explicit path that does not exist is refused rather than
    silently replaced.
    """
    if path is not None and Path(path).is_file():
        return parse_catalogue(Path(path).read_text(encoding="utf-8"), source=str(path))
    if path is not None and Path(path).as_posix() != "src/robots_intel/domain/bots/bots.yaml":
        raise _refuse(str(path), "no such file")
    package, _, name = PACKAGED_CATALOGUE.partition("/")
    return parse_catalogue(
        files(package).joinpath(name).read_text(encoding="utf-8"), source=PACKAGED_CATALOGUE
    )
