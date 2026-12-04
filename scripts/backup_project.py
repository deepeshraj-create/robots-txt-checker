#!/usr/bin/env python3
"""Verified, immutable pre-rebuild backup of a project tree.

Written for Stage 1 of the Robots.txt Intelligence Platform rebuild. Standard
library only, so it runs before the uv project exists. Cross-platform, with
Windows long-path and read-only-attribute handling.

Pipeline
--------
1. Inventory the source tree, applying the include/exclude rules.
2. Fingerprint the source (path, size, sha256) so we can prove afterwards that
   the original project was not modified.
3. Copy the included files into ``<dest>/pre_rebuild_<timestamp>/``.
4. Write a sanitised ``.env.example.sanitized`` for every excluded ``.env``.
5. Scan the copy for secrets and redact anything found (including inside the
   archived ZIPs that are carried over). Values are never logged.
6. Hash every copied file, build the ZIP, then reopen the ZIP, run an integrity
   test and compare the member list and per-member SHA-256 against the copy.
7. Write the manifest and the checksum file; make the backup read-only.

Any mismatch at step 6 is fatal: the script prints every discrepancy and exits
with a non-zero status.

Usage
-----
    python backup_project.py --source <dir> --dest <dir> [--dry-run]
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TypedDict

# --------------------------------------------------------------------------- #
# Include / exclude rules
# --------------------------------------------------------------------------- #

#: Directory names pruned anywhere in the tree, mapped to the reason recorded
#: in the manifest.
EXCLUDE_DIR_NAMES: dict[str, str] = {
    "node_modules": "reinstallable from the committed package-lock.json files (93 MB)",
    ".git": "version-control metadata, not source",
    "__pycache__": "regenerable Python bytecode cache",
    ".pytest_cache": "regenerable test cache",
    ".mypy_cache": "regenerable type-check cache",
    ".ruff_cache": "regenerable lint cache",
    ".hypothesis": "regenerable property-test database",
    ".venv": "virtualenv, reinstallable from dependency manifests",
    "venv": "virtualenv, reinstallable from dependency manifests",
    "ms-playwright": "downloaded browser binaries, reinstallable",
    "playwright-browsers": "downloaded browser binaries, reinstallable",
    ".camoufox": "downloaded browser binaries, reinstallable",
    ".cache": "transient cache",
    ".idea": "editor state",
    ".vscode": "editor state",
}

#: Directory names excluded only at the root of the source tree.
EXCLUDE_ROOT_DIR_NAMES: dict[str, str] = {
    "backups": "the backup destination itself",
    "robots-intelligence-platform": "the new source tree, not part of the legacy project",
}

#: Exact file names that are always excluded.
EXCLUDE_FILE_NAMES: dict[str, str] = {
    ".DS_Store": "OS metadata",
    "Thumbs.db": "OS metadata",
    "desktop.ini": "OS metadata",
    "cookies.json": "cookie jar, may contain session credentials",
    "credentials.json": "credential file",
}

#: File suffixes that are always excluded.
EXCLUDE_FILE_SUFFIXES: dict[str, str] = {
    ".pem": "private key / certificate material",
    ".p12": "private key material",
    ".pfx": "private key material",
    ".log": "runtime log, regenerable and may contain request data",
    ".tmp": "temporary file",
    ".temp": "temporary file",
    ".swp": "editor swap file",
    ".sqlite": "runtime database containing scraped or live data",
    ".sqlite3": "runtime database containing scraped or live data",
    ".db": "runtime database containing scraped or live data",
    ".db-wal": "runtime database write-ahead log",
    ".db-shm": "runtime database shared memory file",
}

#: Suffixes excluded unless the path is an allow-listed test fixture.
SENSITIVE_SUFFIXES: dict[str, str] = {
    ".key": "private key material",
    ".crt": "certificate material",
}

#: Relative POSIX paths that override SENSITIVE_SUFFIXES. These are deliberate,
#: self-signed test fixtures committed by the legacy project for TLS tests.
_FIXTURE_DIR = "cloudflare-master-agent/test/fixtures"
FIXTURE_ALLOWLIST: dict[str, str] = {
    f"{_FIXTURE_DIR}/selfsigned-test.crt": "self-signed TLS *test fixture*, not a credential",
    f"{_FIXTURE_DIR}/selfsigned-test.key": (
        "self-signed TLS *test fixture* private key for the fixture cert above, not a credential"
    ),
}

#: ``.env`` variants kept as-is (templates, no real values expected; still scanned).
ENV_TEMPLATE_NAMES = {".env.example", ".env.sample", ".env.template", ".env.dist"}

#: Maximum size of a file we will scan for secrets.
MAX_SCAN_BYTES = 64 * 1024 * 1024

#: Maximum size of a ZIP member we will scan for secrets.
MAX_ZIP_MEMBER_SCAN_BYTES = 8 * 1024 * 1024

REDACTION = "[REDACTED-BY-BACKUP-SECRET-SCAN]"

# --------------------------------------------------------------------------- #
# Secret patterns
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SecretPattern:
    name: str
    regex: re.Pattern[str]
    #: Index of the capture group holding the value to redact. 0 = whole match.
    group: int = 0
    #: When True the matched value is checked for entropy and placeholder-ness
    #: before it is treated as a finding.
    heuristic: bool = False
    #: ``"redact"`` patterns identify a credential format precisely enough to
    #: rewrite the file. ``"report"`` patterns are advisory: they match things
    #: that are *usually* benign (a cookie set by a bot-detection probe, a
    #: field literally named ``token`` in a domain model) and would corrupt the
    #: snapshot if rewritten, so they are listed for human review instead.
    severity: str = "redact"


SECRET_PATTERNS: tuple[SecretPattern, ...] = (
    SecretPattern("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    SecretPattern(
        "aws_secret_access_key",
        re.compile(r"(?i)aws_secret_access_key\s*[:=]\s*[\"']?([A-Za-z0-9/+=]{40})"),
        group=1,
    ),
    SecretPattern("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,255}\b")),
    SecretPattern("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    SecretPattern("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}")),
    SecretPattern(
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    ),
    SecretPattern(
        "private_key_block",
        re.compile(
            r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----[\s\S]{0,8192}?-----END (?:[A-Z]+ )?PRIVATE KEY-----"
        ),
    ),
    SecretPattern(
        "bearer_header",
        re.compile(r"(?i)bearer\s+([A-Za-z0-9._\-=+/]{20,})"),
        group=1,
    ),
    SecretPattern(
        "authorization_value",
        re.compile(r"(?i)\bauthorization[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9._\-=+/ ]{20,})"),
        group=1,
        heuristic=True,
    ),
    SecretPattern(
        "cookie_value",
        re.compile(r"(?i)\b(?:set-cookie|cookie)[\"']?\s*[:=]\s*[\"']([^\"'\r\n]{8,})"),
        group=1,
        heuristic=True,
        severity="report",
    ),
    SecretPattern(
        "cloudflare_api_token",
        re.compile(
            r"(?i)\b(?:cf|cloudflare)[_\-]?api[_\-]?(?:token|key)[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_\-]{20,})"
        ),
        group=1,
    ),
    SecretPattern(
        "generic_credential_assignment",
        re.compile(
            r"(?i)\b(?:api[_\-]?key|apikey|secret|token|password|passwd|pwd|"
            r"access[_\-]?token|auth[_\-]?token|client[_\-]?secret)\b[\"']?\s*[:=]\s*"
            r"[\"']?([A-Za-z0-9_\-+/=.]{16,})"
        ),
        group=1,
        heuristic=True,
        severity="report",
    ),
)

#: Values shaped like hyphenated or underscored words — ``Applebot-Extended``,
#: ``wrong-token-xx``, ``Mediapartners-Google``. These are identifiers from a
#: domain model or a test fixture, never credentials.
WORDY_TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*$")

#: Substrings that mark a matched value as an obvious placeholder.
PLACEHOLDER_MARKERS = (
    "example",
    "your",
    "placeholder",
    "changeme",
    "change-me",
    "replace",
    "xxxx",
    "redacted",
    "dummy",
    "sample",
    "insert",
    "todo",
    "fixme",
    "process.env",
    "os.environ",
    "localhost",
    "127.0.0.1",
    "undefined",
    "null",
    "none",
    "empty",
    "<",
    ">",
    "${",
    "{{",
)

#: Values that look like code identifiers rather than credentials.
IDENTIFIER_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*$")

#: Extensions we treat as text for scanning purposes. Everything else is
#: sniffed for NUL bytes instead.
BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".bmp",
    ".pdf",
    ".docx",
    ".xlsx",
    ".pptx",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
    ".mp4",
    ".mp3",
    ".wav",
    ".gz",
    ".tgz",
    ".bz2",
    ".xz",
    ".7z",
    ".rar",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".node",
    ".wasm",
    ".pyc",
}


def shannon_entropy(value: str) -> float:
    """Bits of entropy per character."""
    if not value:
        return 0.0
    counts = Counter(value)
    length = len(value)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


MIN_SECRET_LENGTH = 16
"""Anything shorter is not a credential format worth the false positives."""

MIN_SECRET_ENTROPY = 3.2
"""Shannon bits per character. Prose and identifiers fall well below this."""


def looks_like_placeholder(value: str) -> bool:
    low = value.lower()
    return any(marker in low for marker in PLACEHOLDER_MARKERS)


def is_credible_secret(value: str) -> bool:
    """Heuristic gate for the low-confidence patterns."""
    value = value.strip().strip("'\"")
    if len(value) < MIN_SECRET_LENGTH:
        return False
    if looks_like_placeholder(value):
        return False
    if IDENTIFIER_RE.match(value):
        return False
    if value.startswith(("http://", "https://", "/", "./", "../", "\\")):
        return False
    if ("-" in value or "_" in value) and WORDY_TOKEN_RE.match(value):
        # Hyphenated / underscored word tokens: product tokens, bot names,
        # fixture values. Real credential formats have their own patterns.
        return False
    return shannon_entropy(value) >= MIN_SECRET_ENTROPY


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #


@dataclass
class Finding:
    """A secret-scan hit. The value is deliberately never stored."""

    relpath: str
    pattern: str
    count: int
    inside_archive: str | None = None
    severity: str = "redact"
    redacted: bool = False

    def describe(self) -> str:
        where = self.relpath
        if self.inside_archive:
            where = f"{self.relpath} (archive member: {self.inside_archive})"
        state = "REDACTED" if self.redacted else "reported only"
        return f"{where} :: {self.pattern} x{self.count} [{state}]"


@dataclass
class Exclusion:
    relpath: str
    reason: str
    size: int = 0
    is_dir: bool = False


@dataclass
class Inventory:
    files: list[tuple[str, int]] = field(default_factory=list)
    exclusions: list[Exclusion] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(size for _, size in self.files)


# --------------------------------------------------------------------------- #
# Path helpers (Windows long paths)
# --------------------------------------------------------------------------- #

_IS_WINDOWS = os.name == "nt"


def longpath(path: Path) -> str:
    """Return a path string safe for very long Windows paths."""
    text = str(path)
    if not _IS_WINDOWS:
        return text
    if text.startswith("\\\\?\\"):
        return text
    absolute = str(Path(text).absolute())
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC" + absolute[1:]
    return "\\\\?\\" + absolute


def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(longpath(path)).open("rb") as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# Stage 1a: inventory
# --------------------------------------------------------------------------- #


def classify_file(relpath: PurePosixPath, name: str) -> str | None:
    """Return the exclusion reason for a file, or None to include it."""
    key = str(relpath)
    if key in FIXTURE_ALLOWLIST:
        return None
    if name in EXCLUDE_FILE_NAMES:
        return EXCLUDE_FILE_NAMES[name]
    suffix = Path(name).suffix.lower()
    if suffix in EXCLUDE_FILE_SUFFIXES:
        return EXCLUDE_FILE_SUFFIXES[suffix]
    if suffix in SENSITIVE_SUFFIXES:
        return SENSITIVE_SUFFIXES[suffix]
    if name.startswith(".env"):
        if name in ENV_TEMPLATE_NAMES:
            return None
        return "environment file with live values; replaced by a sanitised template"
    if re.match(r"(?i)^(service-account|client_secret).*\.json$", name):
        return "credential file"
    if re.match(r"(?i)^cookie.*\.jar$", name):
        return "cookie jar, may contain session credentials"
    return None


def build_inventory(source: Path) -> Inventory:
    inventory = Inventory()
    source = source.resolve()

    for dirpath, dirnames, filenames in os.walk(longpath(source)):
        current = Path(dirpath)
        try:
            rel_dir = current.relative_to(Path(longpath(source)))
        except ValueError:
            rel_dir = Path()
        rel_dir_posix = PurePosixPath(*rel_dir.parts) if rel_dir.parts else PurePosixPath(".")
        at_root = rel_dir.parts == ()

        keep: list[str] = []
        for name in sorted(dirnames):
            reason = EXCLUDE_DIR_NAMES.get(name)
            if reason is None and at_root:
                reason = EXCLUDE_ROOT_DIR_NAMES.get(name)
            if reason is None and name.startswith("camoufox-"):
                reason = "downloaded browser binaries, reinstallable"
            if reason is not None:
                rel = name if at_root else str(rel_dir_posix / name)
                inventory.exclusions.append(
                    Exclusion(relpath=rel.replace("\\", "/") + "/", reason=reason, is_dir=True)
                )
                continue
            keep.append(name)
        dirnames[:] = keep

        for name in sorted(filenames):
            raw_rel = PurePosixPath(name) if at_root else rel_dir_posix / name
            file_rel = PurePosixPath(str(raw_rel).replace("\\", "/"))
            full = current / name
            try:
                size = Path(longpath(full)).stat().st_size
            except OSError:
                size = 0
            reason = classify_file(file_rel, name)
            if reason is not None:
                inventory.exclusions.append(Exclusion(relpath=str(file_rel), reason=reason, size=size))
                continue
            inventory.files.append((str(file_rel), size))

    inventory.files.sort()
    inventory.exclusions.sort(key=lambda item: item.relpath)
    return inventory


def fingerprint_source(source: Path, inventory: Inventory) -> dict[str, tuple[int, str]]:
    """path -> (size, sha256) for every included source file."""
    prints: dict[str, tuple[int, str]] = {}
    for rel, size in inventory.files:
        full = source / rel
        prints[rel] = (size, sha256_file(full))
    return prints


# --------------------------------------------------------------------------- #
# Stage 1b: copy
# --------------------------------------------------------------------------- #


def copy_tree(source: Path, target: Path, inventory: Inventory) -> None:
    for rel, _size in inventory.files:
        src = source / rel
        dst = target / rel
        Path(longpath(dst.parent)).mkdir(parents=True, exist_ok=True)
        with Path(longpath(src)).open("rb") as reader, Path(longpath(dst)).open("wb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
        shutil.copystat(longpath(src), longpath(dst), follow_symlinks=False)


# --------------------------------------------------------------------------- #
# Stage 1c: sanitised env templates
# --------------------------------------------------------------------------- #

ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def sanitise_env_files(source: Path, target: Path, inventory: Inventory) -> list[str]:
    """Write ``<dir>/.env.example.sanitized`` for every excluded ``.env``."""
    written: list[str] = []
    for exclusion in inventory.exclusions:
        name = PurePosixPath(exclusion.relpath).name
        if not name.startswith(".env") or exclusion.is_dir:
            continue
        if name in ENV_TEMPLATE_NAMES:
            continue
        src = source / exclusion.relpath
        if not src.exists():
            continue
        keys: list[str] = []
        with Path(longpath(src)).open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                match = ENV_LINE_RE.match(line)
                if match:
                    keys.append(match.group(1))
        rel_parent = PurePosixPath(exclusion.relpath).parent
        template_name = f"{name}.example.sanitized"
        out_rel = rel_parent / template_name if str(rel_parent) != "." else PurePosixPath(template_name)
        out_path = target / out_rel
        Path(longpath(out_path.parent)).mkdir(parents=True, exist_ok=True)
        lines = [
            f"# Sanitised template generated by backup_project.py from {exclusion.relpath}.",
            "# Key names preserved; every value replaced with a placeholder.",
            "# The real file was EXCLUDED from this backup because it held live values.",
            "",
        ]
        lines.extend(f"{key}=<set-me>" for key in keys)
        with Path(longpath(out_path)).open("w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
        written.append(str(out_rel))
    return written


# --------------------------------------------------------------------------- #
# Stage 1d: secret scan and redaction
# --------------------------------------------------------------------------- #


def looks_binary(path: Path) -> bool:
    if path.suffix.lower() in BINARY_SUFFIXES:
        return True
    try:
        with Path(longpath(path)).open("rb") as handle:
            return b"\0" in handle.read(8192)
    except OSError:
        return True


def redact_text(
    text: str,
    relpath: str,
    archive_member: str | None = None,
    *,
    allow_redaction: bool = True,
) -> tuple[str, list[Finding]]:
    """Scan ``text``; redact only high-confidence hits.

    ``allow_redaction=False`` turns the whole pass into report-only, which is
    what archived ZIPs and allow-listed test fixtures get: their bytes must
    stay identical to the source.
    """
    findings: list[Finding] = []
    for pattern in SECRET_PATTERNS:
        hits = 0
        rewrite = allow_redaction and pattern.severity == "redact"

        def replace(
            match: re.Match[str],
            pattern: SecretPattern = pattern,
            rewrite: bool = rewrite,
        ) -> str:
            nonlocal hits
            value = match.group(pattern.group) if pattern.group else match.group(0)
            if value is None:
                return match.group(0)
            if pattern.heuristic and not is_credible_secret(value):
                return match.group(0)
            hits += 1
            if not rewrite:
                return match.group(0)
            if pattern.group == 0:
                return REDACTION
            start, end = match.span(pattern.group)
            offset = match.start()
            return match.group(0)[: start - offset] + REDACTION + match.group(0)[end - offset :]

        text = pattern.regex.sub(replace, text)
        if hits:
            findings.append(
                Finding(
                    relpath=relpath,
                    pattern=pattern.name,
                    count=hits,
                    inside_archive=archive_member,
                    severity=pattern.severity,
                    redacted=rewrite,
                )
            )
    return text, findings


def scan_and_redact_file(path: Path, relpath: str) -> list[Finding]:
    try:
        size = Path(longpath(path)).stat().st_size
    except OSError:
        return []
    if size == 0 or size > MAX_SCAN_BYTES or looks_binary(path):
        return []
    with Path(longpath(path)).open("rb") as handle:
        raw = handle.read()
    text = raw.decode("utf-8", "surrogateescape")
    # Allow-listed fixtures keep their exact bytes: a redacted test key would
    # silently break the legacy TLS tests if the backup were ever restored.
    allow_redaction = relpath not in FIXTURE_ALLOWLIST
    new_text, findings = redact_text(text, relpath, allow_redaction=allow_redaction)
    if not allow_redaction:
        for finding in findings:
            finding.severity = "allowlisted"
    if any(finding.redacted for finding in findings):
        with Path(longpath(path)).open("wb") as handle:
            handle.write(new_text.encode("utf-8", "surrogateescape"))
    return findings


def scan_zip(path: Path, relpath: str) -> list[Finding]:
    """Scan the text members of an archived ZIP without ever rewriting it.

    These archives are historical artifacts — ``dist/*-v3-with-crawler-BACKUP.zip``
    cannot be regenerated — so the file stays byte-identical to the source. A
    high-confidence finding inside an archive is escalated as a blocking
    problem for a human to decide on, rather than silently rewritten.
    """
    findings: list[Finding] = []
    try:
        with zipfile.ZipFile(longpath(path)) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                member_path = PurePosixPath(info.filename)
                member_name = member_path.name
                if member_name.startswith(".env") and member_name not in ENV_TEMPLATE_NAMES:
                    findings.append(
                        Finding(
                            relpath=relpath,
                            pattern="archived .env file (may hold live values)",
                            count=1,
                            inside_archive=info.filename,
                            severity="redact",
                        )
                    )
                    continue
                if info.file_size > MAX_ZIP_MEMBER_SCAN_BYTES:
                    continue
                if member_path.suffix.lower() in BINARY_SUFFIXES:
                    continue
                data = archive.read(info)
                if b"\0" in data[:8192]:
                    continue
                text = data.decode("utf-8", "surrogateescape")
                _unused, member_findings = redact_text(
                    text, relpath, archive_member=info.filename, allow_redaction=False
                )
                if info.filename in FIXTURE_ALLOWLIST:
                    # Same allow-list as the live tree: the archived copy of a
                    # deliberate test fixture is not a leaked credential.
                    for finding in member_findings:
                        finding.severity = "allowlisted"
                findings.extend(member_findings)
    except zipfile.BadZipFile:
        return [Finding(relpath=relpath, pattern="unreadable zip (not scanned)", count=1, severity="report")]
    return findings


def scan_copy(target: Path) -> list[Finding]:
    findings: list[Finding] = []
    for dirpath, _dirnames, filenames in os.walk(longpath(target)):
        current = Path(dirpath)
        for name in sorted(filenames):
            full = current / name
            rel = str(full.relative_to(Path(longpath(target)))).replace("\\", "/")
            if name.lower().endswith(".zip"):
                findings.extend(scan_zip(full, rel))
            else:
                findings.extend(scan_and_redact_file(full, rel))
    return findings


# --------------------------------------------------------------------------- #
# Stage 1e: checksums, archive, verification
# --------------------------------------------------------------------------- #


def hash_tree(root: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    for dirpath, _dirnames, filenames in os.walk(longpath(root)):
        current = Path(dirpath)
        for name in sorted(filenames):
            full = current / name
            rel = str(full.relative_to(Path(longpath(root)))).replace("\\", "/")
            digests[rel] = sha256_file(full)
    return dict(sorted(digests.items()))


class Fidelity(TypedDict):
    """The result of the copy-fidelity comparison.

    ``unexpected_modified``, ``missing`` and ``unexpected_extra`` must all be
    empty: anything in them is a faithfulness bug and blocks the gate.
    """

    identical: int
    source_total: int
    modified: list[str]
    missing: list[str]
    generated: list[str]
    unexpected_extra: list[str]
    unexpected_modified: list[str]


def copy_fidelity(
    source_prints: dict[str, tuple[int, str]],
    copy_digests: dict[str, str],
    generated: list[str],
    redacted: set[str],
) -> Fidelity:
    """Prove the copy is a faithful snapshot.

    Every copied file must be byte-identical to its source, except the files a
    redaction deliberately rewrote and the generated sanitised env templates.
    Anything else is a bug and blocks the gate.
    """
    generated_set = set(generated)
    identical: list[str] = []
    modified: list[str] = []
    missing: list[str] = []

    for rel, (_size, digest) in source_prints.items():
        copy_digest = copy_digests.get(rel)
        if copy_digest is None:
            missing.append(rel)
        elif copy_digest == digest:
            identical.append(rel)
        else:
            modified.append(rel)

    extra = sorted(set(copy_digests) - set(source_prints) - generated_set)
    unexpected = sorted(set(modified) - redacted)

    return Fidelity(
        identical=len(identical),
        source_total=len(source_prints),
        modified=sorted(modified),
        missing=sorted(missing),
        generated=sorted(generated_set),
        unexpected_extra=extra,
        unexpected_modified=unexpected,
    )


def build_zip(copy_root: Path, zip_path: Path, digests: dict[str, str]) -> None:
    with zipfile.ZipFile(
        longpath(zip_path), "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
    ) as archive:
        for rel in digests:
            archive.write(longpath(copy_root / rel), arcname=rel)


def verify_zip(zip_path: Path, digests: dict[str, str]) -> list[str]:
    """Return a list of problems. Empty list means the archive verified."""
    problems: list[str] = []
    with zipfile.ZipFile(longpath(zip_path)) as archive:
        bad = archive.testzip()
        if bad is not None:
            problems.append(f"CRC failure on member: {bad}")
        members = [info.filename for info in archive.infolist() if not info.is_dir()]
        member_set = set(members)
        expected_set = set(digests)
        for missing in sorted(expected_set - member_set):
            problems.append(f"missing from zip: {missing}")
        for extra in sorted(member_set - expected_set):
            problems.append(f"unexpected zip member: {extra}")
        if len(members) != len(member_set):
            problems.append("duplicate members present in zip")
        for rel in sorted(expected_set & member_set):
            digest = hashlib.sha256()
            with archive.open(rel) as handle:
                while block := handle.read(1024 * 1024):
                    digest.update(block)
            if digest.hexdigest() != digests[rel]:
                problems.append(f"sha256 mismatch: {rel}")
    return problems


def write_checksums(path: Path, digests: dict[str, str]) -> None:
    with Path(longpath(path)).open("w", encoding="utf-8", newline="\n") as handle:
        for rel, digest in digests.items():
            handle.write(f"{digest}  {rel}\n")


def make_read_only(root: Path) -> int:
    count = 0
    for dirpath, _dirnames, filenames in os.walk(longpath(root)):
        for name in filenames:
            full = Path(dirpath) / name
            try:
                Path(longpath(full)).chmod(stat.S_IREAD)
                count += 1
            except OSError:
                pass
    return count


# --------------------------------------------------------------------------- #
# Manifest
# --------------------------------------------------------------------------- #


def git_info(source: Path) -> dict[str, str]:
    def run(*args: str) -> str | None:
        try:
            result = subprocess.run(  # noqa: S603 - fixed argv, no shell, no user input
                ["git", *args],  # noqa: S607 - git is resolved from PATH by design
                cwd=str(source),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    inside = run("rev-parse", "--is-inside-work-tree")
    if inside != "true":
        return {"repository": "none (not a git repository)"}
    status = run("status", "--porcelain") or ""
    return {
        "repository": "yes",
        "commit": run("rev-parse", "HEAD") or "unknown",
        "branch": run("rev-parse", "--abbrev-ref", "HEAD") or "unknown",
        "uncommitted_changes": str(len([line for line in status.splitlines() if line.strip()])),
        "uncommitted_detail": status,
    }


def project_versions(source: Path, inventory: Inventory) -> list[str]:
    versions: list[str] = []
    for rel, _size in inventory.files:
        if PurePosixPath(rel).name != "package.json":
            continue
        if "/" in rel and PurePosixPath(rel).parent.name in {"node_modules"}:
            continue
        try:
            with Path(longpath(source / rel)).open(encoding="utf-8", errors="replace") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        name = data.get("name", "?")
        version = data.get("version", "?")
        versions.append(f"{rel}: {name}@{version}")
    return sorted(versions)


def write_manifest(
    *,
    path: Path,
    timestamp: str,
    source: Path,
    copy_root: Path,
    zip_path: Path,
    zip_sha: str,
    zip_size: int,
    digests: dict[str, str],
    inventory: Inventory,
    env_templates: list[str],
    findings: list[Finding],
    problems: list[str],
    archive_problems: list[str],
    git: dict[str, str],
    versions: list[str],
    fidelity: Fidelity,
    source_untouched: bool,
    source_drift: list[str],
    readonly_count: int,
) -> None:
    dir_exclusions = [item for item in inventory.exclusions if item.is_dir]
    file_exclusions = [item for item in inventory.exclusions if not item.is_dir]

    lines: list[str] = []
    add = lines.append

    add("# Pre-rebuild backup manifest")
    add("")
    add(f"- **Created (UTC):** {datetime.now(tz=UTC).isoformat(timespec='seconds')}")
    add(f"- **Backup id:** `pre_rebuild_{timestamp}`")
    add(f"- **Original location:** `{source}`")
    add(f"- **Copied tree:** `{copy_root}`")
    add(f"- **ZIP path:** `{zip_path}`")
    add(f"- **ZIP size:** {zip_size:,} bytes ({zip_size / 1_048_576:.2f} MiB)")
    add(f"- **ZIP SHA-256:** `{zip_sha}`")
    add(f"- **Files in backup:** {len(digests):,}")
    add(f"- **Bytes copied from source:** {inventory.total_bytes:,}")
    add(f"- **Read-only files set:** {readonly_count:,}")
    add("")

    add("## Verification")
    add("")
    add(f"**{'PASSED' if not problems else 'FAILED'}**")
    add("")
    if archive_problems:
        add(f"Archive verification found {len(archive_problems)} problem(s):")
        add("")
        for problem in archive_problems:
            add(f"- {problem}")
    else:
        add("- `ZipFile.testzip()` reported no CRC errors.")
        add(
            f"- ZIP member list matches the copied tree exactly "
            f"({len(digests):,} files, 0 missing, 0 unexpected)."
        )
        add("- Per-member SHA-256 compared against the copied tree: **0 mismatches**.")
    policy_problems = [item for item in problems if item not in archive_problems]
    if policy_problems:
        add("")
        add(f"Policy problems ({len(policy_problems)}):")
        add("")
        for problem in policy_problems:
            add(f"- {problem}")
    add("")
    add(
        f"- Original project unmodified: **{'yes' if source_untouched else 'NO'}** "
        "(size + SHA-256 of every included source file compared before and after the run)."
    )
    if source_drift:
        for item in source_drift:
            add(f"  - drift: {item}")
    add("")
    add("### Copy fidelity")
    add("")
    add(
        f"- Byte-identical to the source: **{fidelity['identical']:,} of "
        f"{fidelity['source_total']:,}** copied files."
    )
    modified = fidelity["modified"]
    generated = fidelity["generated"]
    if modified:
        add(f"- Deliberately rewritten by a redaction ({len(modified)}):")
        for item in modified:
            add(f"  - `{item}`")
    else:
        add("- Files rewritten by a redaction: **0**.")
    add(
        f"- Files generated by this script (no source counterpart): {len(generated)}"
        + (": " + ", ".join(f"`{name}`" for name in generated) if generated else "")
    )
    unexplained = (
        len(fidelity["unexpected_modified"]) + len(fidelity["missing"]) + len(fidelity["unexpected_extra"])
    )
    add(f"- Unexplained differences: **{unexplained}**.")
    add("")

    add("## Source project state")
    add("")
    add(f"- **Git:** {git.get('repository')}")
    if git.get("repository") == "yes":
        add(f"- **Commit:** `{git.get('commit')}`")
        add(f"- **Branch:** `{git.get('branch')}`")
        add(f"- **Uncommitted changes:** {git.get('uncommitted_changes')} entries")
        detail = git.get("uncommitted_detail") or ""
        if detail.strip():
            add("")
            add("```")
            for line in detail.splitlines():
                add(line)
            add("```")
    else:
        add(
            "- No commit hash, branch or uncommitted-changes summary is available: "
            "the original project is not under version control. Nothing was committed or "
            "stashed on the user's behalf."
        )
    add("")
    if versions:
        add("- **Project versions found:**")
        for version in versions:
            add(f"  - `{version}`")
    add("")

    add("## Secret scan")
    add("")
    redact_patterns = [p.name for p in SECRET_PATTERNS if p.severity == "redact"]
    report_patterns = [p.name for p in SECRET_PATTERNS if p.severity == "report"]
    add(
        "Scope: every text file in the copied tree, plus the text members of the "
        "archived ZIPs carried over from `dist/`. Values are never logged, stored or "
        "reproduced anywhere — only file paths and pattern names."
    )
    add("")
    add(
        f"- **Redacting patterns** (a hit rewrites the file, replacing the value with "
        f"`{REDACTION}`): {', '.join(f'`{name}`' for name in redact_patterns)}"
    )
    add(
        f"- **Advisory patterns** (a hit is reported for human review and the file is left "
        f"byte-identical, because these match benign content far more often than credentials — "
        f"a field literally named `token` in a domain model, a cookie set by a bot-detection "
        f"probe, a deliberately fake test fixture): {', '.join(f'`{name}`' for name in report_patterns)}"
    )
    add(
        "- Archived ZIPs are **never rewritten**: `dist/cloudflare-master-agent-v3-with-crawler-BACKUP.zip` "
        "cannot be regenerated, so a redacting hit inside an archive fails the gate for a human "
        "decision instead of silently altering the artifact."
    )
    add("")

    redacted = [item for item in findings if item.redacted]
    advisory = [item for item in findings if not item.redacted]

    add(f"**Redacted: {len(redacted)}.**")
    add("")
    if redacted:
        for finding in redacted:
            add(
                f"- `{finding.relpath}`"
                + (f" → archive member `{finding.inside_archive}`" if finding.inside_archive else "")
                + f" — {finding.pattern} ({finding.count} occurrence(s))"
            )
    else:
        add("- No high-confidence credential format was found anywhere in the copied tree.")
    add("")
    add(f"**Advisory, left intact: {len(advisory)}.**")
    add("")
    add(
        "Each row below must be reviewed by a human and the verdict recorded in "
        "`robots-intelligence-platform/docs/adr/0002-backup-secret-scan-policy.md`. "
        "This script does not assert that they are benign."
    )
    add("")
    if advisory:
        add("| Path | Archive member | Pattern | Hits |")
        add("|---|---|---|---:|")
        for finding in advisory:
            add(
                f"| `{finding.relpath}` | "
                + (f"`{finding.inside_archive}`" if finding.inside_archive else "—")
                + f" | {finding.pattern} | {finding.count} |"
            )
    else:
        add("- None.")
    add("")

    add("## Sanitised environment templates")
    add("")
    if env_templates:
        add(
            "Written into the backup in place of the excluded live `.env` files "
            "(key names preserved, every value replaced with `<set-me>`):"
        )
        add("")
        for item in env_templates:
            add(f"- `{item}`")
    else:
        add("- None required.")
    add("")

    add("## Included")
    add("")
    top_level: dict[str, list[int]] = {}
    for rel, size in inventory.files:
        head = rel.split("/", 1)[0] if "/" in rel else "(root files)"
        bucket = top_level.setdefault(head, [0, 0])
        bucket[0] += 1
        bucket[1] += size
    add("| Path | Files | Bytes |")
    add("|---|---:|---:|")
    for head in sorted(top_level):
        count, size = top_level[head]
        add(f"| `{head}` | {count:,} | {size:,} |")
    add("")
    add("Allow-listed despite matching a sensitive-suffix rule:")
    add("")
    for rel, reason in FIXTURE_ALLOWLIST.items():
        add(f"- `{rel}` — {reason}")
    add("")

    add("## Excluded directories")
    add("")
    add("| Path | Reason |")
    add("|---|---|")
    for excluded_dir in dir_exclusions:
        add(f"| `{excluded_dir.relpath}` | {excluded_dir.reason} |")
    add("")

    add("## Excluded files")
    add("")
    if file_exclusions:
        add("| Path | Bytes | Reason |")
        add("|---|---:|---|")
        for excluded_file in file_exclusions:
            add(f"| `{excluded_file.relpath}` | {excluded_file.size:,} | {excluded_file.reason} |")
    else:
        add("- None.")
    add("")

    add("## Immutability")
    add("")
    add("- Every file under the backup directory has the read-only attribute set.")
    add(
        "- This backup must never be modified again. Re-run `scripts/backup_project.py` "
        "to produce a new, independently timestamped snapshot instead."
    )
    add("")

    with Path(longpath(path)).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


BYTES_PER_UNIT = 1024


def human(size: int) -> str:
    units = ["B", "KiB", "MiB", "GiB"]
    value = float(size)
    for unit in units:
        if value < BYTES_PER_UNIT or unit == units[-1]:
            return f"{value:,.1f} {unit}"
        value /= BYTES_PER_UNIT
    return f"{size} B"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a verified, immutable backup of a project tree.")
    parser.add_argument("--source", required=True, type=Path, help="project root to back up")
    parser.add_argument("--dest", required=True, type=Path, help="directory to write the backup into")
    parser.add_argument("--dry-run", action="store_true", help="plan only; write nothing")
    parser.add_argument("--zip-name", default=None, help="override the ZIP file name")
    parser.add_argument("--no-readonly", action="store_true", help="skip setting the read-only attribute")
    args = parser.parse_args(argv)

    source: Path = args.source.resolve()
    dest: Path = args.dest.resolve()

    if not source.is_dir():
        print(f"error: source is not a directory: {source}", file=sys.stderr)
        return 2
    if dest == source:
        print("error: --dest must not be the source root itself", file=sys.stderr)
        return 2

    print(f"source : {source}")
    print(f"dest   : {dest}")
    print("inventorying...")
    inventory = build_inventory(source)
    print(f"  include : {len(inventory.files):,} files, {human(inventory.total_bytes)}")
    print(
        f"  exclude : {len(inventory.exclusions):,} rules matched "
        f"({sum(1 for item in inventory.exclusions if item.is_dir)} dirs, "
        f"{sum(1 for item in inventory.exclusions if not item.is_dir)} files)"
    )

    if args.dry_run:
        print("\n--- excluded directories ---")
        for item in inventory.exclusions:
            if item.is_dir:
                print(f"  {item.relpath:<60} {item.reason}")
        print("\n--- excluded files ---")
        for item in inventory.exclusions:
            if not item.is_dir:
                print(f"  {item.relpath:<60} {human(item.size):>12}  {item.reason}")
        print("\n--- included, by top-level path ---")
        buckets: dict[str, list[int]] = {}
        for rel, size in inventory.files:
            head = rel.split("/", 1)[0] if "/" in rel else "(root files)"
            bucket = buckets.setdefault(head, [0, 0])
            bucket[0] += 1
            bucket[1] += size
        for head in sorted(buckets):
            count, size = buckets[head]
            print(f"  {head:<40} {count:>6,} files  {human(size):>12}")
        print("\ndry run: nothing written.")
        return 0

    timestamp = datetime.now(tz=UTC).astimezone().strftime("%Y%m%d_%H%M%S")
    copy_root = dest / f"pre_rebuild_{timestamp}"
    zip_name = args.zip_name or f"Cloudflare_Master_Agent_Pre_Rebuild_{timestamp}.zip"
    zip_path = dest / zip_name
    manifest_path = dest / "PRE_REBUILD_MANIFEST.md"
    checksums_path = dest / "PRE_REBUILD_CHECKSUMS.sha256"

    if copy_root.exists():
        print(f"error: {copy_root} already exists", file=sys.stderr)
        return 2

    print("fingerprinting source (for the untouched-original proof)...")
    before = fingerprint_source(source, inventory)

    Path(longpath(dest)).mkdir(parents=True, exist_ok=True)
    print(f"copying -> {copy_root}")
    copy_tree(source, copy_root, inventory)

    print("writing sanitised env templates...")
    env_templates = sanitise_env_files(source, copy_root, inventory)
    for template in env_templates:
        print(f"  {template}")

    print("scanning the copy for secrets...")
    findings = scan_copy(copy_root)
    redacted_findings = [item for item in findings if item.redacted]
    advisory_findings = [item for item in findings if not item.redacted]
    if findings:
        print(
            f"  {len(redacted_findings)} redacted, "
            f"{len(advisory_findings)} advisory (reported, not rewritten):"
        )
        for finding in findings:
            print(f"    {finding.describe()}")
    else:
        print("  no secret-shaped content found")

    print("hashing the copied tree...")
    digests = hash_tree(copy_root)
    print(f"  {len(digests):,} files hashed")

    print("checking copy fidelity against the source...")
    fidelity = copy_fidelity(before, digests, env_templates, {item.relpath for item in redacted_findings})
    print(f"  byte-identical: {fidelity['identical']:,}/{fidelity['source_total']:,}")
    print(f"  redacted       : {len(fidelity['modified'])}")
    print(f"  generated      : {len(fidelity['generated'])}")

    print(f"building {zip_path.name}...")
    build_zip(copy_root, zip_path, digests)
    zip_size = Path(longpath(zip_path)).stat().st_size

    print("verifying the archive (integrity test + per-member SHA-256)...")
    archive_problems = verify_zip(zip_path, digests)
    problems = list(archive_problems)
    zip_sha = sha256_file(zip_path)

    for rel in fidelity["unexpected_modified"]:
        problems.append(f"copy differs from source without a redaction: {rel}")
    for rel in fidelity["missing"]:
        problems.append(f"source file missing from the copy: {rel}")
    for rel in fidelity["unexpected_extra"]:
        problems.append(f"file in the copy with no source counterpart: {rel}")
    for finding in findings:
        if finding.inside_archive and finding.severity == "redact":
            problems.append(
                "high-confidence secret inside an archived ZIP, which is never rewritten: "
                f"{finding.relpath} -> {finding.inside_archive} ({finding.pattern}). "
                "Decide manually whether to exclude the archive."
            )

    print("re-fingerprinting source...")
    after = fingerprint_source(source, inventory)
    drift: list[str] = []
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) != after.get(rel):
            drift.append(rel)
    source_untouched = not drift

    write_checksums(checksums_path, digests)

    readonly_count = 0
    if problems:
        print(f"\nVERIFICATION FAILED with {len(problems)} problem(s):", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
    elif not args.no_readonly:
        print("setting read-only attributes...")
        readonly_count = make_read_only(copy_root)
        for extra in (zip_path, checksums_path):
            try:
                Path(longpath(extra)).chmod(stat.S_IREAD)
                readonly_count += 1
            except OSError:
                pass

    write_manifest(
        path=manifest_path,
        timestamp=timestamp,
        source=source,
        copy_root=copy_root,
        zip_path=zip_path,
        zip_sha=zip_sha,
        zip_size=zip_size,
        digests=digests,
        inventory=inventory,
        env_templates=env_templates,
        findings=findings,
        problems=problems,
        archive_problems=archive_problems,
        git=git_info(source),
        versions=project_versions(source, inventory),
        fidelity=fidelity,
        source_untouched=source_untouched,
        source_drift=drift,
        readonly_count=readonly_count,
    )

    if not problems and not args.no_readonly:
        # The manifest is written last, so it misses the read-only sweep above.
        with contextlib.suppress(OSError):
            Path(longpath(manifest_path)).chmod(stat.S_IREAD)

    print("\n" + "=" * 72)
    print("GATE 1 SUMMARY")
    print("=" * 72)
    print(f"zip              : {zip_path}")
    print(f"zip size         : {zip_size:,} bytes ({human(zip_size)})")
    print(f"zip sha256       : {zip_sha}")
    print(f"files in backup  : {len(digests):,}")
    print(f"integrity test   : {'PASS' if not archive_problems else f'FAIL ({len(archive_problems)})'}")
    compare = "0 mismatches" if not archive_problems else f"{len(archive_problems)} problem(s)"
    print(f"checksum compare : {compare}")
    print(f"policy problems  : {len(problems) - len(archive_problems)}")
    print(f"secrets redacted : {len(redacted_findings)}")
    print(f"advisory findings: {len(advisory_findings)} (reported for review, files left intact)")
    unexplained = (
        len(fidelity["unexpected_modified"]) + len(fidelity["missing"]) + len(fidelity["unexpected_extra"])
    )
    print(
        f"copy fidelity    : {fidelity['identical']:,}/{fidelity['source_total']:,} "
        f"byte-identical to source, {unexplained} unexplained"
    )
    print(f"source untouched : {'yes' if source_untouched else 'NO — ' + ', '.join(drift[:5])}")
    print(f"manifest         : {manifest_path}")
    print(f"checksums        : {checksums_path}")
    print("=" * 72)

    if problems or not source_untouched:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
