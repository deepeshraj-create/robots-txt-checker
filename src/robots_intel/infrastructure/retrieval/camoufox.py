"""The Camoufox engine: the last rung, and the most carefully fenced.

Camoufox is a patched Firefox whose purpose is to present a *generated device
identity* — navigator, screen, canvas, fonts, WebGL. That is fingerprint
spoofing, and the brief forbids it. So why is it here at all, and what is left
of it once the forbidden parts are removed?

What is kept is a **third browser engine**. Chromium and Python's TLS stack
between them do not cover every origin: a Gecko TLS handshake and HTTP/2
settings differ from Chromium's, and an origin whose edge rejects both of the
other two may answer Gecko. That is reach, and reach is a legitimate reason to
have another rung.

What is removed, by ADR 0003 and enforced below:

* ``humanize`` is off. Simulated human mouse movement exists to defeat
  behavioural detection, which is circumvention by definition.
* **One fixed fingerprint**, derived from a committed seed and named in the
  profile string that every execution records. Camoufox's default really is
  rotation — ``identity_salt()`` returns ``secrets.randbits(64)`` when the
  caller pins nothing, and two calls to ``launch_options`` with identical
  arguments were measured to produce different configurations. Pinning the
  User-Agent in ``config`` is not enough either; it fixes the identity-derived
  draws and leaves fpgen generating a fresh navigator and screen. Seeding the
  generator and passing the resulting fingerprint is what actually fixes it,
  measured as three identical configurations in a row, and a test asserts it.
* The **honest User-Agent** is what goes on the wire, as on every other rung.
  Setting it on the context is not enough here: Camoufox applies it to
  ``navigator.userAgent`` but builds the request with its generated identity's
  Firefox User-Agent. The shared leash therefore sends every hop with our
  header forced in (``browser.honest_request_headers``; open issue 35, found by
  the first real launch on 2026-12-06), and
  ``test_the_user_agent_on_the_wire_is_ours_not_the_generated_identitys`` is
  the proof.
* Everything else is the shared browser adapter: the same leash, the same hop
  loop, the same aborting of anything that is not the target robots.txt.

**Launching on the development host.** Camoufox does not start when it was
fetched from inside the Claude desktop app: that app is MSIX-packaged, its
``%LOCALAPPDATA%`` writes are redirected into the package store, and Windows
resolves ``camoufox.exe``'s private ``mozglue`` assembly outside the
redirection, so the launch fails with ``spawn UNKNOWN`` ("side-by-side
configuration is incorrect"). The same build launched by its real path starts
(``docs/REVIEW_GATES_6_7_8.md`` §1). Re-measured 2026-12-10: from inside the
app the launch still fails with ``spawn UNKNOWN``; from an ordinary PowerShell,
the same binary named by its real path (under
``%LOCALAPPDATA%/Packages/<app>/LocalCache/Local/camoufox``) launched
158.0.1-beta.41, fetched a loopback ``/robots.txt`` and closed.
``retrieval.camoufox_executable`` names that real path (ADR 0031).
``availability()`` launches nothing and ``health()`` reports the launch error
verbatim, with ``camoufox_launch_hint`` naming the real path when one exists; the Camoufox tests
are marked ``camoufox`` and skip with that reason printed.

**Nothing is downloaded or deleted (ADR 0034).** The camoufox package's own path lookup
(``pkgman.camoufox_path``, reached through ``get_path``, ``installed_verstr`` and a launch with no
``executable_path``) downloads a browser build when none is found, and first runs
``remove_incompatible_data``, which deletes the whole cache directory when a flag file is
missing. This engine never calls it: the installed build is found with the read-only
``multiversion.get_active_path``, and every launch names its executable explicitly.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from robots_intel.application.ports.retrieval import AdapterAvailability
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import AdapterName
from robots_intel.infrastructure.observability.logging import get_logger
from robots_intel.infrastructure.retrieval.browser import close_browser

if TYPE_CHECKING:
    from playwright.async_api import Browser, Playwright

__all__ = [
    "ALLOWED_LAUNCH_OPTIONS",
    "FIXED_FINGERPRINT_SEED",
    "FIXED_OS",
    "FORBIDDEN_LAUNCH_OPTIONS",
    "CamoufoxEngine",
    "camoufox_availability",
    "camoufox_launch_hint",
    "check_camoufox_options",
    "fixed_fingerprint",
    "msix_real_path",
]

_IMPORT_HINT: Final = (
    "install the 'camoufox' extra and the browser: uv sync --extra camoufox; uv run camoufox fetch"
)

FIXED_FINGERPRINT_SEED: Final = 20261204
"""The one seed, committed, so the identity is the same on every launch.

A constant changed by a code review, not by a runtime decision (ADR 0003 §2).
Camoufox's generator draws from ``random``, so seeding it makes the fingerprint
reproducible without committing the 390 KB the fingerprint itself serialises
to. A dependency upgrade can still change what that seed produces, which is why
the profile string names the seed and the evidence records the profile: the
identity is then traceable to a commit and a lockfile rather than to chance.
"""

_logger = get_logger(__name__)

FIXED_OS: Final = "windows"
"""One declared platform, not sampled per launch, for the same reason."""

ALLOWED_LAUNCH_OPTIONS: Final = frozenset(
    {
        "headless",
        "humanize",
        "os",
        "fingerprint",
        "block_images",
        "enable_cache",
        "geoip",
        "i_know_what_im_doing",
        "executable_path",
        "timeout",
    }
)
"""Every option this engine may pass. Anything else is refused (CF-29).

An allow-list, where the legacy adapter kept a deny-list: Camoufox grows
options release by release, and a deny-list says yes to each new one until
someone remembers to add it. ``fingerprint`` and ``i_know_what_im_doing`` are on
the legacy deny-list and on this allow-list, deliberately: the legacy agent
let Camoufox rotate its identity per launch, and this engine pins one, which
needs both (ADR 0003 §2, ADR 0013). ``executable_path`` says where the one
build is, never which identity it presents (ADR 0031). ``timeout`` bounds the launch and is
Playwright's own launch option (ADR 0034).
"""

FORBIDDEN_LAUNCH_OPTIONS: Final[dict[str, str]] = {
    "proxy": "proxy routing changes who appears to ask",
    "geoip_db": "a location lookup exists to make the identity match a proxy's address",
    "disable_coop": "disables a browser isolation protection",
    "ff_version": "spoofs the browser version",
    "addons": "an extension can do anything a page cannot",
    "firefox_user_prefs": "arbitrary preferences reopen everything this list closes",
    "args": "arbitrary command-line flags reopen everything this list closes",
    "config": "a raw identity override",
    "webgl_config": "a spoofed GPU identity",
    "main_world_eval": "evaluates scripts in the page's own world",
    "window": "a chosen window size is part of a chosen identity",
    "locale": "a chosen locale is part of a chosen identity",
    "block_webrtc": "an identity-lab setting with no place in a robots.txt fetch",
}
"""The legacy ``FORBIDDEN_OPTIONS``, each with the reason, kept so each one has a
named test. The allow-list already refuses them; this list is what the refusal
message cites."""

_MUST_BE_FALSE: Final = ("humanize", "geoip")

_NOT_INSTALLED: Final = (
    "no Camoufox build is installed; nothing is downloaded automatically. Fetch one deliberately "
    "(uv run camoufox fetch) or name an existing build with retrieval.camoufox_executable"
)
_EXECUTABLE_NAMES: Final = ("camoufox.exe", "camoufox")
_SPAWN_FAILURES: Final = ("spawn unknown", "side-by-side")


def check_camoufox_options(options: Mapping[str, Any]) -> None:
    """Refuse a launch configuration outside the fixed one, before anything starts.

    Raised as ``ConfigurationError`` — the configuration is wrong, not the
    origin — and checked inside ``launch_options`` so no code path can launch
    with options this function has not seen.
    """
    problems: list[str] = []
    for name in sorted(options):
        if name in FORBIDDEN_LAUNCH_OPTIONS:
            problems.append(f"{name!r} is never used: {FORBIDDEN_LAUNCH_OPTIONS[name]}")
        elif name not in ALLOWED_LAUNCH_OPTIONS:
            problems.append(f"{name!r} is not an option this engine passes")
    problems.extend(
        f"{name!r} must be False" for name in _MUST_BE_FALSE if options.get(name, False) is not False
    )
    if "fingerprint" not in options:
        problems.append(
            "the fingerprint must be pinned; without one Camoufox rotates its identity per launch"
        )
    if problems:
        raise ConfigurationError("Camoufox launch options refused (CF-29): " + "; ".join(problems))


def camoufox_availability(
    adapter: AdapterName = AdapterName.CAMOUFOX, executable: str | None = None
) -> AdapterAvailability:
    """Is the Camoufox library importable, and is a browser build fetched?

    Nothing is launched, which on this host is the difference between "looks
    fine" and the truth — see the module docstring. ``health()`` is where the
    launch failure surfaces.
    """
    try:
        from camoufox import multiversion  # noqa: PLC0415 - optional dependency
    except ImportError as error:
        return AdapterAvailability(
            adapter=adapter,
            installed=False,
            reason=f"camoufox is not importable: {error}",
            install_hint=_IMPORT_HINT,
        )

    if executable is not None:
        return _configured_availability(adapter, Path(executable))
    try:
        # Read-only: never ``camoufox_path``, which downloads and may delete (module docstring).
        active = multiversion.get_active_path()
    except Exception as error:
        return _absent(adapter, f"{_NOT_INSTALLED} ({type(error).__name__}: {error})")
    if active is None:
        return _absent(adapter, _NOT_INSTALLED)
    for name in _EXECUTABLE_NAMES:
        candidate = Path(active) / name
        if candidate.exists():
            return _configured_availability(adapter, candidate)
    return _absent(adapter, f"the active Camoufox build at {active} has no executable; {_NOT_INSTALLED}")


def _absent(adapter: AdapterName, reason: str) -> AdapterAvailability:
    return AdapterAvailability(
        adapter=adapter,
        installed=True,
        browser_present=False,
        reason=reason,
        install_hint=_IMPORT_HINT,
    )


def _configured_availability(adapter: AdapterName, executable: Path) -> AdapterAvailability:
    """Availability of a build named by ``retrieval.camoufox_executable``.

    The version is read from the ``version.json`` Camoufox ships beside the
    binary; launching nothing, as for the default location.
    """
    import json  # noqa: PLC0415 - one path only

    if not executable.exists():
        return AdapterAvailability(
            adapter=adapter,
            installed=True,
            browser_present=False,
            reason=f"retrieval.camoufox_executable names {executable}, which is not on disk",
            install_hint=_IMPORT_HINT,
        )
    version: str | None = None
    try:
        recorded = json.loads((executable.parent / "version.json").read_text(encoding="utf-8"))
        version = f"{recorded['version']}-{recorded['build']}"
    except (OSError, ValueError, KeyError, TypeError):
        version = None
    return AdapterAvailability(
        adapter=adapter,
        installed=True,
        version=version,
        browser_present=True,
        browser_path=str(executable),
    )


def msix_real_path(path: Path) -> tuple[Path, ...]:
    """Where an MSIX-redirected ``%LOCALAPPDATA%`` file really is, if it exists there.

    A packaged app (the Claude desktop app) sees ``.../AppData/Local/<rest>`` while the bytes live
    in ``.../AppData/Local/Packages/<package>/LocalCache/Local/<rest>``, and Windows resolves the
    binary's private assemblies against the real location only (ADR 0031). Pure path arithmetic
    plus ``exists``; nothing is launched, read or changed.
    """
    parts = path.parts
    lowered = [part.lower() for part in parts]
    for index in reversed(range(len(parts) - 1)):  # the innermost AppData/Local is the one
        if lowered[index] == "appdata" and lowered[index + 1] == "local":
            local = Path(*parts[: index + 2])
            rest = parts[index + 2 :]
            if not rest or rest[0].lower() == "packages":
                return ()
            packages = local / "Packages"
            if not packages.is_dir():
                return ()
            return tuple(
                sorted(
                    candidate
                    for package in packages.iterdir()
                    if (candidate := package / "LocalCache" / "Local" / Path(*rest)).exists()
                )
            )
    return ()


def camoufox_launch_hint(detail: str, browser_path: str | None) -> str | None:
    """What to configure when a launch fails the way an MSIX-fetched build fails, else ``None``."""
    if not any(marker in detail.lower() for marker in _SPAWN_FAILURES):
        return None
    hint = (
        "This build cannot start from this process, which is what a build fetched inside an "
        "MSIX-packaged app (such as the Claude desktop app) does. Set "
        "ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE to the binary's real path (ADR 0031)"
    )
    candidates = msix_real_path(Path(browser_path)) if browser_path else ()
    if candidates:
        hint += "; found: " + ", ".join(str(c) for c in candidates)
    return hint + "."


def fixed_fingerprint() -> dict[str, Any]:
    """The one identity, derived from the committed seed.

    Camoufox's generator draws from the ``random`` module, so the seed is set
    around the call and the caller's random state is put back afterwards —
    leaving a seeded global RNG behind would make unrelated code reproducible
    by accident, which is its own kind of bug.
    """
    import random  # noqa: PLC0415 - one path only

    from camoufox.fingerprints import generate_fingerprint  # noqa: PLC0415 - optional dependency

    state = random.getstate()
    try:
        random.seed(FIXED_FINGERPRINT_SEED)
        return generate_fingerprint(os=FIXED_OS)
    finally:
        random.setstate(state)


@dataclass(slots=True)
class CamoufoxEngine:
    """Camoufox, launched once, with one fixed identity and no humanisation."""

    headless: bool = True
    """``retrieval.browser_headless``. A display mode for local diagnosis, recorded in the profile;
    it never changes the pinned identity (ADR 0034)."""
    adapter: AdapterName = AdapterName.CAMOUFOX
    executable: str | None = None
    """``retrieval.camoufox_executable``: the build's real path, or the installed build."""
    launch_timeout_seconds: float = 30.0
    """``retrieval.browser_launch_timeout_seconds``: Playwright's own bound on starting."""

    _driver: Playwright | None = field(default=None, init=False, repr=False)
    _browser: Browser | None = field(default=None, init=False, repr=False)

    @property
    def profile(self) -> str:
        mode = "headless" if self.headless else "headed"
        return f"camoufox-{FIXED_OS}-seed{FIXED_FINGERPRINT_SEED}-{mode}"

    async def availability(self) -> AdapterAvailability:
        return camoufox_availability(self.adapter, self.executable)

    def launch_options(self, executable: str | None = None) -> dict[str, Any]:
        """The fixed launch options, as a value so a test can assert on them.

        Returned rather than inlined because "no rotation, no humanisation, no
        geolocation lookup" is a claim worth checking by inspection rather than
        by reading a call site: a test reads this dictionary and fails if
        ``humanize`` ever becomes truthy or the fingerprint stops being pinned.

        ``block_images`` and ``enable_cache`` are scope, not stealth: there are
        no images to want and nothing to cache between attempts.
        """
        options = {
            "headless": self.headless,
            "humanize": False,
            "os": FIXED_OS,
            "fingerprint": fixed_fingerprint(),
            "block_images": True,
            "enable_cache": False,
            "geoip": False,
            "i_know_what_im_doing": True,
            "timeout": self.launch_timeout_seconds * 1000,
        }
        path = executable or self.executable
        if path is not None:
            options["executable_path"] = path
        check_camoufox_options(options)
        return options

    async def launch(self) -> Browser:
        """Start Camoufox through Playwright, with the fixed options.

        ``AsyncCamoufox`` is not used: it is a context manager that owns the
        Playwright session, and this engine's lifetime is the adapter's rather
        than one ``async with``. ``AsyncNewBrowser`` is the same launch without
        that ownership.
        """
        if self._browser is not None and self._browser.is_connected():
            return self._browser

        # Resolved before anything starts, and always passed explicitly, so the camoufox package
        # never falls back to its downloading lookup (module docstring, ADR 0034).
        availability = camoufox_availability(self.adapter, self.executable)
        if not availability.browser_present or availability.browser_path is None:
            raise RuntimeError(availability.reason or _NOT_INSTALLED)
        options = self.launch_options(availability.browser_path)

        from camoufox.async_api import AsyncNewBrowser  # noqa: PLC0415 - optional dependency
        from playwright.async_api import async_playwright  # noqa: PLC0415 - optional dependency

        if self._driver is None:
            self._driver = await async_playwright().start()
        try:
            browser: Browser = await AsyncNewBrowser(self._driver, **options)
        except BaseException:
            # A launch that failed leaves no node driver behind for the next attempt to inherit.
            await self.aclose()
            raise
        self._browser = browser
        return browser

    def launch_hint(self, detail: str) -> str | None:
        """The configuration that fixes a failed launch, when one is known."""
        return camoufox_launch_hint(detail, camoufox_availability(self.adapter, self.executable).browser_path)

    async def aclose(self) -> None:
        browser, driver = self._browser, self._driver
        self._browser = None
        self._driver = None
        for problem in await close_browser(browser, driver):
            _logger.warning("browser_close_failed", adapter=self.adapter.value, detail=problem)
