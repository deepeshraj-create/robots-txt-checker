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
* The **honest User-Agent** is set on the context, as on every other rung, so
  the identity Camoufox assembles does not get to speak for us.
* Everything else is the shared browser adapter: the same leash, the same hop
  loop, the same aborting of anything that is not the target robots.txt.

**This engine is unverified on the development host.** Camoufox will not start
here, and the cause is in the Camoufox build rather than in this code:

    >>> node -e "require('child_process').spawnSync(EXE, ['-version'])"
    spawn UNKNOWN   (errno -4094)
    # with shell: true, the real message appears —
    "The application has failed to start because its side-by-side
     configuration is incorrect."

The Windows Application log names the dependency: ``Activation context
generation failed ... Dependent Assembly mozglue, type="win32",
version="1.0.0.0" could not be found``. ``mozglue.dll`` is present and carries
that assembly manifest as a resource, and the failure is identical on all three
builds installed here (135.0.1-beta.24, the paired 158.0.1-beta.41 and
159.0-beta.42), so it is not a bad download. Supplying the private assembly
manifest on disk, in both documented probing locations, did not change it.
``availability()`` therefore launches nothing and ``health()`` reports the
launch error verbatim, the Camoufox tests are marked ``camoufox`` and skip with
that reason printed, and ``docs/LIMITATIONS.md`` records the adapter as
implemented and unproven. It is not claimed to work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from robots_intel.application.ports.retrieval import AdapterAvailability
from robots_intel.domain.status import AdapterName

if TYPE_CHECKING:
    from playwright.async_api import Browser, Playwright

__all__ = [
    "FIXED_FINGERPRINT_SEED",
    "FIXED_OS",
    "CamoufoxEngine",
    "camoufox_availability",
    "fixed_fingerprint",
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

FIXED_OS: Final = "windows"
"""One declared platform, not sampled per launch, for the same reason."""


def camoufox_availability(adapter: AdapterName = AdapterName.CAMOUFOX) -> AdapterAvailability:
    """Is the Camoufox library importable, and is a browser build fetched?

    Nothing is launched, which on this host is the difference between "looks
    fine" and the truth — see the module docstring. ``health()`` is where the
    launch failure surfaces.
    """
    try:
        from camoufox.pkgman import get_path, installed_verstr  # noqa: PLC0415 - optional dependency
    except ImportError as error:
        return AdapterAvailability(
            adapter=adapter,
            installed=False,
            reason=f"camoufox is not importable: {error}",
            install_hint=_IMPORT_HINT,
        )

    from pathlib import Path  # noqa: PLC0415 - one path only

    version: str | None = None
    path: str | None = None
    reason: str | None = None
    try:
        version = str(installed_verstr())
        candidate = Path(str(get_path("camoufox.exe")))
        if not candidate.exists():
            candidate = Path(str(get_path("camoufox")))
        path = str(candidate) if candidate.exists() else None
    except Exception as error:
        reason = f"no Camoufox build is installed: {type(error).__name__}: {error}"

    if path is None and reason is None:
        reason = "a Camoufox build is recorded but its executable is not on disk"
    return AdapterAvailability(
        adapter=adapter,
        installed=True,
        version=version,
        browser_present=path is not None,
        browser_path=path,
        reason=reason,
        install_hint=None if path else _IMPORT_HINT,
    )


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
    adapter: AdapterName = AdapterName.CAMOUFOX

    _driver: Playwright | None = field(default=None, init=False, repr=False)
    _browser: Browser | None = field(default=None, init=False, repr=False)

    @property
    def profile(self) -> str:
        mode = "headless" if self.headless else "headed"
        return f"camoufox-{FIXED_OS}-seed{FIXED_FINGERPRINT_SEED}-{mode}"

    async def availability(self) -> AdapterAvailability:
        return camoufox_availability(self.adapter)

    def launch_options(self) -> dict[str, Any]:
        """The fixed launch options, as a value so a test can assert on them.

        Returned rather than inlined because "no rotation, no humanisation, no
        geolocation lookup" is a claim worth checking by inspection rather than
        by reading a call site: a test reads this dictionary and fails if
        ``humanize`` ever becomes truthy or the fingerprint stops being pinned.

        ``block_images`` and ``enable_cache`` are scope, not stealth: there are
        no images to want and nothing to cache between attempts.
        """
        return {
            "headless": self.headless,
            "humanize": False,
            "os": FIXED_OS,
            "fingerprint": fixed_fingerprint(),
            "block_images": True,
            "enable_cache": False,
            "geoip": False,
            "i_know_what_im_doing": True,
        }

    async def launch(self) -> Browser:
        """Start Camoufox through Playwright, with the fixed options.

        ``AsyncCamoufox`` is not used: it is a context manager that owns the
        Playwright session, and this engine's lifetime is the adapter's rather
        than one ``async with``. ``AsyncNewBrowser`` is the same launch without
        that ownership.
        """
        if self._browser is not None and self._browser.is_connected():
            return self._browser

        from camoufox.async_api import AsyncNewBrowser  # noqa: PLC0415 - optional dependency
        from playwright.async_api import async_playwright  # noqa: PLC0415 - optional dependency

        if self._driver is None:
            self._driver = await async_playwright().start()
        browser: Browser = await AsyncNewBrowser(self._driver, **self.launch_options())
        self._browser = browser
        return browser

    async def aclose(self) -> None:
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._driver is not None:
            await self._driver.stop()
            self._driver = None
