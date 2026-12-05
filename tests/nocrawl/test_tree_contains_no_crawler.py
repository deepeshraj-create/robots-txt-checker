"""Static proof that there is no crawler in this tree.

The runtime guard says what may be requested *now*. These tests say what may be
*written*, which is the part that stops the scope creeping over months: no HTML
parsing, no link extraction, no URL in the source that is not a robots.txt, and
no function whose name says it downloads a sitemap.

They parse the source rather than grepping it, so a banned import cannot hide
behind an alias or a line break.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.nocrawl

SRC = Path(__file__).resolve().parents[2] / "src" / "robots_intel"

BANNED_IMPORTS: dict[str, str] = {
    "scrapy": "a crawling framework",
    "bs4": "an HTML parser used to extract links and content",
    "lxml": "an HTML/XML parser; sitemap XML is never downloaded or parsed",
    "selenium": "a browser driver without this project's request interception",
    "requests_html": "fetches and renders pages, and extracts links",
    "mechanize": "a stateful browser that follows links",
    "pyppeteer": "an unmaintained browser driver without interception",
    "feedparser": "parses site content feeds",
    "trafilatura": "extracts article text from pages",
    "newspaper": "extracts article text from pages",
    "readability": "extracts article text from pages",
    "html.parser": "HTML parsing is link extraction waiting to happen",
    "html5lib": "an HTML parser",
    "xml.etree": "sitemap XML is parsed nowhere in this system",
    "xml.dom": "sitemap XML is parsed nowhere in this system",
    "xml.sax": "sitemap XML is parsed nowhere in this system",
}

ALLOWED_NAME_SUBSTRINGS: tuple[str, ...] = (
    "crawl_delay",
    "crawldelay",
    "commoncrawl",
)
"""Robots.txt vocabulary that legitimately contains a banned fragment.

``Crawl-delay`` is a real directive, so ``_on_crawl_delay`` and
``crawl_delays`` are the right names for the code that handles it. These
substrings are removed from a name before it is checked, so ``crawl_pages`` is
still caught while ``crawl_delays`` is not.

``commoncrawl`` is the proper name of the archive whose index the brief allows
(Stage 7b, ADR 0016: ``CommonCrawlIndexSource`` reads robots.txt captures from
the index and never fetches a page). ``commoncrawl_pages`` would still be
flagged by a reviewer; ``crawl_pages`` is still caught here.

Short and explicit, like the URL allow-list below: the point of the harness is
that widening it is a visible edit a reviewer sees, not a regex that quietly
stops matching.
"""

BANNED_NAME_FRAGMENTS: tuple[str, ...] = (
    "fetch_sitemap",
    "download_sitemap",
    "get_sitemap",
    "load_sitemap",
    "fetch_homepage",
    "get_homepage",
    "extract_links",
    "follow_links",
    "crawl",
    "spider",
    "scrape",
)
"""Names that would mean the scope had moved, wherever they appeared."""

URL_LITERAL = re.compile(r"https?://[^\s\"'<>)\\]+", re.IGNORECASE)

ALLOWED_URL_LITERALS: dict[str, str] = {
    # The default User-Agent's contact URL (ADR 0003). Advertised, never fetched.
    "https://example.invalid/robots-intelligence-bot": "the default User-Agent's contact URL",
    "https://example.org/bot": "the contact-URL example in the User-Agent validator's message",
    # Documentation examples of an *origin*, which is a value, not an endpoint.
    "https://example.com": "illustrates Origin.key in a docstring",
    "https://example.com:443": "illustrates default-port collapsing in a docstring",
    "http://localhost": "illustrates a refused redirect target in a docstring",
    # Illustrates an archive URL that must be *refused*, in the guard's own docstring.
    "https://example.com/page.html?x=/robots.txt": "a refused archive URL, in the guard's docstring",
    # Examples of operator *input* whose path is dropped, in the docstrings that
    # explain that it is dropped. Each one is a URL this system refuses to
    # request, quoted to say so.
    "https://example.com/": "an input shape that deduplicates to one origin (inputs.py)",
    "https://example.com:443/products": "an input shape that deduplicates to one origin (inputs.py)",
    "http://": "the scheme an operator typed, in a note about the normalised result (inputs.py)",
    "https://example.com/products/42?page=3": (
        "a pasted product URL, in the docstring explaining that its path is dropped (derive.py)"
    ),
}
"""Every URL the source may contain that is not a robots.txt, with its reason.

Short and explicit on purpose: adding an endpoint to the source means adding a
line here, which a reviewer sees.
"""

ARCHIVE_URL_PREFIXES: tuple[str, ...] = (
    "https://web.archive.org/",
    "https://index.commoncrawl.org/",
    "https://data.commoncrawl.org/",
)


def source_files() -> list[Path]:
    return sorted(path for path in SRC.rglob("*.py") if path.name != "__init__.py")


def test_there_are_source_files_to_check() -> None:
    """Guards against the suite silently passing because the glob broke."""
    assert len(source_files()) >= 10


@pytest.mark.parametrize("path", source_files(), ids=lambda path: path.name)
def test_no_module_imports_a_crawling_or_html_parsing_library(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    for name in sorted(imported):
        for banned, why in BANNED_IMPORTS.items():
            top = name.split(".")[0]
            is_banned = name == banned or name.startswith(f"{banned}.") or top == banned
            assert not is_banned, f"{path.relative_to(SRC.parent.parent)} imports {name!r}: {why}"


@pytest.mark.parametrize("path", source_files(), ids=lambda path: path.name)
def test_no_function_or_class_is_named_after_crawling(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        lowered = node.name.lower()
        for allowed in ALLOWED_NAME_SUBSTRINGS:
            lowered = lowered.replace(allowed, "")
        for fragment in BANNED_NAME_FRAGMENTS:
            assert fragment not in lowered, (
                f"{path.relative_to(SRC.parent.parent)} defines {node.name!r}, "
                f"which contains {fragment!r}. This system does not crawl."
            )


@pytest.mark.parametrize("path", source_files(), ids=lambda path: path.name)
def test_every_url_in_the_source_is_a_robots_txt_or_an_approved_archive(path: Path) -> None:
    """A URL in the code is a URL something might request.

    Docstrings are included on purpose: an endpoint that appears in a docstring
    is an endpoint somebody will wire up. The allow-list is short, explicit and
    each entry says why it is there.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    offenders: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        for found in URL_LITERAL.findall(node.value):
            url = found.rstrip(".,;:`*_)")
            if url in ALLOWED_URL_LITERALS:
                continue
            if url.startswith(ARCHIVE_URL_PREFIXES):
                continue
            if url.rstrip("/").endswith("/robots.txt"):
                continue
            offenders.append(url)

    assert offenders == [], (
        f"{path.relative_to(SRC.parent.parent)} contains URL(s) that are not a robots.txt: "
        f"{sorted(set(offenders))}"
    )


def test_the_banned_import_list_covers_what_the_import_contracts_ban() -> None:
    """Keeps this suite and the import-linter contracts from drifting apart."""
    pyproject = SRC.parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    contracts = data["tool"]["importlinter"]["contracts"]
    crawler_contract = next(contract for contract in contracts if "crawling library" in contract["name"])
    for module in crawler_contract["forbidden_modules"]:
        top = module.split(".")[0]
        assert top in BANNED_IMPORTS, f"{module} is banned by import-linter but not here"


def test_no_module_calls_a_browser_navigation_api_outside_the_retrieval_adapters() -> None:
    """``page.goto`` belongs only where request interception is set up.

    A browser told to navigate without interception loads a page and everything
    on it, which is the exact failure this project must not have.
    """
    allowed = SRC / "infrastructure" / "retrieval"
    offenders: list[str] = []
    for path in source_files():
        if allowed in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        for needle in (".goto(", ".new_page(", ".screenshot(", "page.content("):
            if needle in text:
                offenders.append(f"{path.relative_to(SRC.parent.parent)}: {needle}")
    assert offenders == [], offenders


# --------------------------------------------------------------------------- #
# No circumvention, asserted on the source
# --------------------------------------------------------------------------- #

CIRCUMVENTION_APIS: dict[str, str] = {
    "humanize=True": "simulated human input, which exists to defeat behavioural detection",
    "generate_fingerprint(": "a fresh identity per call; the one identity comes from fixed_fingerprint()",
    "randbits": "randomness in an identity is rotation",
    "fingerprint_preset": "a sampled real-device preset is still a per-launch identity",
    "navigator.webdriver": "overriding the automation flag is lying about being automated",
    "solve_captcha": "CAPTCHA solving",
    "proxy=": "proxy rotation",
    "residential": "residential proxies",
    "stealth": "a stealth plugin is fingerprint spoofing by another name",
}
"""Fragments that would mean the no-circumvention rule had been broken.

Text fragments rather than an AST walk, deliberately: these are keyword
arguments, dotted attribute strings and library entry points, and the thing
worth catching is any of them appearing at all. ADR 0003 section 4 promises a
test for this; this is it.
"""

CIRCUMVENTION_EXEMPT: frozenset[str] = frozenset(
    {
        "infrastructure/retrieval/camoufox.py",
        "domain/diagnostics/safety.py",
    }
)
"""The two modules allowed to name them, because they are where they are refused.

``camoufox.py`` passes ``humanize=False`` and calls ``generate_fingerprint``
once under a committed seed. Its own tests assert both, which is a stronger
check than absence of the words would be.

``safety.py`` is the refusal vocabulary for recovery plans and patch proposals
(CF-35, CF-38): it must name a technique to recognise a request for it.
``test_the_refusal_vocabulary_only_refuses`` holds it to that.
"""


@pytest.mark.parametrize("path", source_files(), ids=lambda path: str(path.name))
def test_no_module_reaches_for_a_circumvention_api(path: Path) -> None:
    relative = path.relative_to(SRC).as_posix()
    if f"infrastructure/{relative}" in CIRCUMVENTION_EXEMPT or relative in CIRCUMVENTION_EXEMPT:
        pytest.skip(f"{relative} is where these are refused; its own tests assert that")
    text = path.read_text(encoding="utf-8")
    found = [f"{needle} ({why})" for needle, why in CIRCUMVENTION_APIS.items() if needle in text]
    assert found == [], f"{relative}: {found}"


def test_the_exempt_module_refuses_rather_than_uses_them() -> None:
    """The exemption is not a hole: what it names, it names in order to say no.

    ``humanize`` appears only as ``False``, the fingerprint only under the
    committed seed, and ``geoip`` only as off. Asserted here so a future edit
    to the exempt module cannot turn the exemption into permission.
    """
    text = (SRC / "infrastructure" / "retrieval" / "camoufox.py").read_text(encoding="utf-8")
    assert '"humanize": False' in text
    assert "humanize=True" not in text
    assert '"geoip": False' in text
    assert '"fingerprint": fixed_fingerprint()' in text
    assert "random.seed(FIXED_FINGERPRINT_SEED)" in text
    assert "fingerprint_preset" not in text


def test_the_refusal_vocabulary_only_refuses() -> None:
    """``safety.py`` may name the techniques only inside its refusal list.

    Everything after the list is the one function that applies it. No other
    definition, no import beyond ``re`` and ``typing``: a module that grew a
    second use for these words would no longer be a refusal list.
    """
    text = (SRC / "domain" / "diagnostics" / "safety.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    imported = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    } | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported <= {"re", "typing", "__future__"}, imported
    functions = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    assert functions == ["circumvention_terms"]
    body = text.split("def circumvention_terms", 1)[1]
    found = [needle for needle in CIRCUMVENTION_APIS if needle in body]
    assert found == []
