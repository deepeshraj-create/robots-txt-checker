"""The §11.1 adapter benchmark (Stage 10 P5, benchmark plan B1; AUDIT R-10).

Every adapter (HTTP, curl_cffi, Playwright, Camoufox) fetches the 13 fixture
scenarios of ``tests/fixtures/server.py`` (A6) from a fresh platform process,
``benchmarks/run_adapter.py``, measured as a process tree (§M):

* **measured run**: one warm-up pass, discarded, then 20 passes (HTTP,
  curl_cffi) or 10 (browsers); success rate, valid-response rate, latency
  (median and p95 primary, p99 exploratory with its n), whole-tree CPU, and the
  tree's peak RSS only when the tree was one process;
* **cold start**: 5 fresh processes per adapter, process start to the first
  completed fetch, no warm-up; median and maximum;
* **install footprint**: on-disk size of each optional extra's own packages,
  plus browser binaries, and the installation steps.

The fixture servers run in this (harness) process, outside the measured tree.
The platform reaches only them: ``FixtureOnlyGuard`` allows their exact
``(127.0.0.1, port)`` pairs. Nothing here makes a live request.

The **value** half of R-10 needs scenarios where a different client could
legitimately succeed (§7.3.5). None exists as a genuine local fixture (see
``VALUE_NOT_MEASURED``), so value is reported as **not measured on fixtures**,
and ``verdict`` will not call a browser justified without it.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Final

from benchmarks.fleet import Endpoint, FleetManifest
from benchmarks.memory import TreeRun, platform_interpreter, run_in_tree
from benchmarks.results import host_metadata, new_run_dir, write_jsonl, write_summary
from benchmarks.timing import summarise

ROOT: Final = Path(__file__).resolve().parents[1]
ADAPTERS: Final = ("http", "curl_cffi", "playwright", "camoufox")
BROWSERS: Final = frozenset({"playwright", "camoufox"})
SUCCESS_STATUSES: Final = frozenset({"success", "redirected_success"})
PASSES: Final = {"http": 20, "curl_cffi": 20, "playwright": 10, "camoufox": 10}
WARMUP_PASSES: Final = 1
COLD_RUNS: Final = 5
CHILD_TIMEOUT_SECONDS: Final = 1800.0
PEAKS_SHOWN: Final = 12

SCENARIOS: Final[tuple[tuple[str, str | None], ...]] = (
    ("valid", None),
    ("redirect_once", "<redirect>"),
    ("not_found_404", "missing"),
    ("forbidden_403", "forbidden"),
    ("rate_limited_429", "ratelimited"),
    ("server_error_5xx", "error"),
    ("challenge", "challenge"),
    ("soft_404", "soft404"),
    ("wrong_type", "wrongtype"),
    ("no_content_type", "notype"),
    ("oversize", "oversize"),
    ("gzipped", "gzip"),
    ("slow", "slow"),
)
"""The 13 A6 scenarios: (report name, ``FixtureServer`` root mode). ``redirect_once``
is a server whose root robots.txt redirects once to the ``valid`` server's."""

VALUE_NOT_MEASURED: Final = (
    "No value scenario exists as a genuine local fixture, so browser value is **not measured on "
    "fixtures** (O2). The two §7.3.5 cases were examined: (1) a protocol or TLS-stack "
    "incompatibility needs an HTTPS fixture whose acceptance depends on the client's TLS stack; "
    "the platform deliberately has no way to add a trust anchor (CF-13), so a local HTTPS fixture "
    "fails certificate validation for every adapter alike and shows nothing about the stack; "
    "(2) a JS-only response that is not a challenge cannot change what a browser rung returns, "
    "because the browser adapter reports the network response body of the robots.txt "
    "(`response.body()`), not a rendered DOM. Gating a fixture on client fingerprints instead "
    "would be a bot-detection simulation, which is the case the stop rule forbids escalating past."
)

INSTALL_STEPS: Final = {
    "http": "none: part of the core install (`uv sync`)",
    "curl_cffi": "`uv sync --extra curl`",
    "playwright": (
        "`uv sync --extra playwright`, then `uv run playwright install chromium` (downloads Chromium)"
    ),
    "camoufox": (
        "`uv sync --extra camoufox`, then `uv run camoufox fetch` (downloads a Firefox build); on this "
        "host it must be fetched and run outside the MSIX-packaged desktop app (LIMITATIONS §2.3)"
    ),
}
EXTRAS: Final = {"http": None, "curl_cffi": "curl", "playwright": "playwright", "camoufox": "camoufox"}


# --------------------------------------------------------------------------- #
# Fixture servers (in this process, outside the measured tree)
# --------------------------------------------------------------------------- #


@contextlib.contextmanager
def fixture_servers() -> Iterator[list[tuple[str, object]]]:
    """Start the 13 scenario servers; yield ``(name, FixtureServer)`` pairs."""
    from tests.fixtures.server import FixtureServer  # noqa: PLC0415 - test-only fixture, harness side

    with contextlib.ExitStack() as stack:
        valid = stack.enter_context(FixtureServer())
        servers: list[tuple[str, object]] = []
        for name, mode in SCENARIOS:
            if mode is None:
                servers.append((name, valid))
            elif mode == "<redirect>":
                target = valid.url("/robots.txt")
                servers.append((name, stack.enter_context(FixtureServer(root_redirect_to=target))))
            else:
                servers.append((name, stack.enter_context(FixtureServer(root_mode=mode))))
        yield servers


def _port(server: object) -> int:
    port = getattr(server, "port", None)
    if not isinstance(port, int):
        raise TypeError(type(server).__name__)
    return port


def _requested_paths(servers: Sequence[tuple[str, object]]) -> list[str]:
    paths: list[str] = []
    for _, server in servers:
        log = getattr(server, "log", None)
        paths.extend(record.path for record in getattr(log, "history", ()))
    return paths


# --------------------------------------------------------------------------- #
# One measured child
# --------------------------------------------------------------------------- #


@dataclass
class ChildRun:
    label: str
    adapter: str
    cold: bool
    tree: TreeRun
    result: dict[str, object] | None

    @property
    def rows(self) -> list[dict[str, object]]:
        rows = (self.result or {}).get("rows", [])
        return [dict(row) for row in rows] if isinstance(rows, list) else []

    @property
    def cold_start_seconds(self) -> float | None:
        value = (self.result or {}).get("cold_start_seconds")
        return float(value) if isinstance(value, int | float) else None


def run_child(
    run_dir: Path,
    *,
    label: str,
    adapter: str,
    manifest_path: Path,
    scenarios_path: Path,
    passes: int,
    warmup: int,
    cold: bool,
) -> ChildRun:
    executable, env = platform_interpreter()
    out = run_dir / f"{label}.json"
    with (
        (run_dir / f"{label}.stdout.txt").open("wb") as stdout,
        (run_dir / f"{label}.stderr.txt").open("wb") as stderr,
    ):
        launched = time.time()
        tree = run_in_tree(
            [
                executable,
                "-m",
                "benchmarks.run_adapter",
                "--manifest",
                str(manifest_path),
                "--adapter",
                adapter,
                "--scenarios",
                str(scenarios_path),
                "--passes",
                str(passes),
                "--warmup",
                str(warmup),
                "--launched-at",
                repr(launched),
                "--work",
                str(run_dir / f"{label}-work"),
                "--out",
                str(out),
            ],
            cwd=ROOT,
            env=env,
            stdout=stdout,
            stderr=stderr,
            timeout=CHILD_TIMEOUT_SECONDS,
        )
    result = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return ChildRun(label, adapter, cold, tree, result)


# --------------------------------------------------------------------------- #
# Summaries
# --------------------------------------------------------------------------- #


@dataclass
class AdapterSummary:
    adapter: str
    launched: bool
    """At least one fetch got an HTTP answer."""
    launch_error: str | None = None
    availability: dict[str, object] = field(default_factory=dict)
    n: int = 0
    success: int = 0
    valid: int = 0
    latency: dict[str, object] | None = None
    statuses: dict[str, dict[str, int]] = field(default_factory=dict)
    """Per scenario: retrieval status counts over the measured passes."""
    cpu_seconds: float | None = None
    fetches_in_run: int = 0
    total_processes: int | None = None
    tree_peak_rss_bytes: int | None = None
    tree_peak_rss_status: str = "NOT MEASURED"
    tree_peak_rss_reason: str = ""
    per_process_peaks: list[int | None] = field(default_factory=list)
    job_peak_commit_bytes: int | None = None
    cold_starts: list[float] = field(default_factory=list)
    footprint_bytes: int | None = None
    footprint_note: str = ""

    @property
    def footprint_complete(self) -> bool:
        return "NOT MEASURED" not in self.footprint_note

    @property
    def success_rate(self) -> float | None:
        return None if self.n == 0 else self.success / self.n

    @property
    def valid_rate(self) -> float | None:
        return None if self.n == 0 else self.valid / self.n

    @property
    def cpu_ms_per_fetch(self) -> float | None:
        if self.cpu_seconds is None or self.fetches_in_run == 0:
            return None
        return self.cpu_seconds * 1000 / self.fetches_in_run

    @property
    def median_seconds(self) -> float | None:
        primary = (self.latency or {}).get("primary")
        value = primary.get("median_seconds") if isinstance(primary, dict) else None
        return float(value) if isinstance(value, int | float) else None

    @property
    def cold_median(self) -> float | None:
        return _median(self.cold_starts)


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def summarise_adapter(adapter: str, main: ChildRun | None, colds: Sequence[ChildRun]) -> AdapterSummary:
    all_rows = [row for run in (main, *colds) if run is not None for row in run.rows]
    launched = any(row.get("http_status") is not None for row in all_rows)
    summary = AdapterSummary(adapter=adapter, launched=launched)
    first = next((run for run in (*colds, main) if run is not None and run.result), None)
    if first is not None and isinstance(first.result, dict):
        availability = first.result.get("availability")
        summary.availability = dict(availability) if isinstance(availability, dict) else {}
    if not launched:
        details = [str(row.get("error_detail") or row.get("error_class")) for row in all_rows]
        summary.launch_error = details[0] if details else _stderr_tail(colds or ([main] if main else []))
    summary.cold_starts = [c for c in (run.cold_start_seconds for run in colds) if c is not None]
    if main is None:
        return summary
    measured = [row for row in main.rows if not row.get("warmup")]
    summary.n = len(measured)
    summary.success = sum(1 for row in measured if row.get("status") in SUCCESS_STATUSES)
    summary.valid = sum(1 for row in measured if row.get("validity") == "valid_robots")
    latencies = [float(str(row["total_ms"])) / 1000 for row in measured if row.get("total_ms") is not None]
    summary.latency = summarise(latencies).as_dict() if latencies else None
    per: dict[str, Counter[str]] = {}
    for row in measured:
        per.setdefault(str(row["scenario"]), Counter())[str(row["status"])] += 1
    summary.statuses = {name: dict(counts) for name, counts in per.items()}
    memory = main.tree.memory
    if memory.cpu_user_seconds is not None and memory.cpu_kernel_seconds is not None:
        summary.cpu_seconds = memory.cpu_user_seconds + memory.cpu_kernel_seconds
    summary.fetches_in_run = len(main.rows)
    summary.total_processes = memory.total_processes
    summary.tree_peak_rss_bytes = memory.tree_peak_rss_bytes
    summary.tree_peak_rss_status = memory.tree_peak_rss_status
    summary.tree_peak_rss_reason = memory.tree_peak_rss_reason
    summary.per_process_peaks = [p.peak_working_set_bytes for p in memory.per_process_peaks]
    summary.job_peak_commit_bytes = memory.job_peak_commit_bytes
    return summary


def _stderr_tail(runs: Sequence[ChildRun]) -> str | None:
    for run in runs:
        return f"child exited {run.tree.returncode} without a result"
    return None


# --------------------------------------------------------------------------- #
# Footprint
# --------------------------------------------------------------------------- #


def _requirement_names(dist: metadata.Distribution, extra: str | None) -> list[str]:
    names = []
    for requirement in dist.requires or []:
        spec, _, marker = requirement.partition(";")
        named = re.search(r"extra\s*==\s*['\"]([^'\"]+)['\"]", marker)
        if extra is None and named:
            continue
        if extra is not None and (named is None or named.group(1) != extra):
            continue
        name = re.split(r"[\s\[<>=!~;(]", spec.strip(), maxsplit=1)[0]
        names.append(name)
    return names


def _closure(names: Sequence[str]) -> set[str]:
    seen: set[str] = set()
    pending = list(names)
    while pending:
        name = pending.pop().lower().replace("_", "-")
        if name in seen:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        seen.add(name)
        pending.extend(_requirement_names(dist, None))
    return seen


def _dist_bytes(name: str) -> int:
    dist = metadata.distribution(name)
    total = 0
    for file in dist.files or []:
        if file.size is not None:
            total += int(file.size)
    return total


def _tree_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def footprint(adapter: str, launch_error: str | None = None) -> tuple[int | None, str]:
    """On-disk bytes of what this adapter adds to a core install, and what that covers."""
    project = metadata.distribution("robots-intel")
    core = _closure(_requirement_names(project, None))
    extra = EXTRAS[adapter]
    if extra is None:
        packages = sorted(_closure(["httpx"]))
        return sum(
            _dist_bytes(p) for p in packages
        ), f"core install; httpx and its dependencies ({len(packages)} packages)"
    added = sorted(_closure(_requirement_names(project, extra)) - core)
    total = sum(_dist_bytes(p) for p in added)
    note = f"{len(added)} packages not in the core install: {', '.join(added)}"
    binaries = _browser_binaries(adapter, launch_error)
    if binaries is None:
        return total, note
    size, where = binaries
    if size is None:
        return total, f"{note}; browser binaries NOT MEASURED ({where})"
    return total + size, f"{note}; plus browser binaries {size:,} bytes ({where})"


def _browser_binaries(adapter: str, launch_error: str | None) -> tuple[int | None, str] | None:
    if adapter == "playwright":
        return _chromium_binaries()
    if adapter == "camoufox":
        return _camoufox_binaries(launch_error)
    return None


def _chromium_binaries() -> tuple[int | None, str]:
    """The Chromium build the installed Playwright uses (its ``browsers.json``), not every build on disk."""
    import playwright  # noqa: PLC0415

    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    base = Path(override) if override else Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    shown = "PLAYWRIGHT_BROWSERS_PATH" if override else r"%LOCALAPPDATA%\ms-playwright"
    manifest = Path(playwright.__file__).parent / "driver" / "package" / "browsers.json"
    revisions = {
        b["name"]: b["revision"] for b in json.loads(manifest.read_text(encoding="utf-8"))["browsers"]
    }
    wanted = [
        f"{name.replace('-', '_')}-{revisions[name]}"
        for name in ("chromium", "chromium-headless-shell", "ffmpeg", "winldd")
        if name in revisions
    ]
    dirs = [base / name for name in wanted if (base / name).is_dir()]
    if not any(d.name.startswith("chromium-") for d in dirs):
        return None, f"the Chromium build Playwright uses was not found under {shown}"
    return sum(_tree_bytes(d) for d in dirs), f"{shown}: {', '.join(d.name for d in dirs)}"


def _camoufox_binaries(launch_error: str | None) -> tuple[int | None, str]:
    """The one build Camoufox tried to launch (named in its launch error), plus its GeoIP data."""
    try:
        from camoufox.pkgman import INSTALL_DIR  # noqa: PLC0415
    except ImportError:
        return None, "camoufox not importable"
    root = Path(str(INSTALL_DIR))
    match = re.search(r"browsers[\\/]([^\\/]+)[\\/]([^\\/]+)[\\/]camoufox\.exe", launch_error or "")
    if match is None:
        builds = [d for d in (root / "browsers").glob("*/*") if d.is_dir()]
        return None, f"{len(builds)} builds on disk and the one in use is not known"
    build = root / "browsers" / match.group(1) / match.group(2)
    if not build.is_dir():
        return None, "the build named in the launch error is not visible from this process"
    geoip = root / "geoip"
    size = _tree_bytes(build) + (_tree_bytes(geoip) if geoip.is_dir() else 0)
    return size, f"the camoufox build {match.group(2)} and its GeoIP data, in camoufox's cache directory"


# --------------------------------------------------------------------------- #
# The verdict (R-10)
# --------------------------------------------------------------------------- #


def verdict(
    http: AdapterSummary, browser: AdapterSummary, *, value_measured: bool
) -> tuple[bool | None, str]:
    """Whether a browser rung justifies its cost, derived from the measured figures only.

    Never ``True`` without value data for the browser and the HTTP baseline,
    and never at all when the browser did not launch: a cost with no measured
    benefit cannot be called justified, and a browser is not assumed better.
    """
    name = browser.adapter
    if not browser.launched or browser.n == 0:
        return None, (
            f"{name}: no verdict. It did not launch on this host ({browser.launch_error}), so neither its "
            "cost nor its value was measured."
        )
    if http.n == 0 or http.median_seconds is None or browser.median_seconds is None:
        return None, f"{name}: no verdict; the HTTP baseline or the browser figures are missing."
    cost = _cost_text(http, browser)
    same = _outcomes_by_scenario(http) == _outcomes_by_scenario(browser)
    gain = (browser.success_rate or 0.0) - (http.success_rate or 0.0)
    standard = (
        f"on the 13 fixture scenarios it succeeded on {browser.success}/{browser.n} fetches against HTTP's "
        f"{http.success}/{http.n}, with {'the same' if same else 'a different'} outcome per scenario"
    )
    if not value_measured:
        return False, (
            f"{name}: **not justified on this evidence.** It costs {cost}; {standard}. Its value on the "
            "cases where a browser could legitimately help (§7.3.5) was not measured on fixtures, and a "
            "benefit that was not measured is not assumed."
        )
    if gain <= 0:
        return False, f"{name}: **not justified on this evidence.** It costs {cost}; {standard}."
    return True, f"{name}: justified where it adds value: it costs {cost}; {standard}."


def _outcomes_by_scenario(summary: AdapterSummary) -> dict[str, frozenset[str]]:
    """Which statuses each scenario ended in, ignoring how many passes saw them."""
    return {name: frozenset(counts) for name, counts in summary.statuses.items()}


def _ratio(a: float | None, b: float | None) -> str:
    if a is None or b is None or b <= 0:
        return "n/a"
    return f"{a / b:.1f}x"


def _cost_text(http: AdapterSummary, browser: AdapterSummary) -> str:
    return (
        f"{_ratio(browser.median_seconds, http.median_seconds)} HTTP's median latency "
        f"({_ms(browser.median_seconds)} vs {_ms(http.median_seconds)}), "
        f"{_ratio(browser.cpu_ms_per_fetch, http.cpu_ms_per_fetch)} its CPU per fetch, "
        f"{_ratio(browser.cold_median, http.cold_median)} its cold start "
        f"({_s(browser.cold_median)} vs {_s(http.cold_median)}) and "
        f"{_mb(browser.footprint_bytes)}{'' if browser.footprint_complete else ' (packages only)'} on disk "
        "beyond the core install"
    )


def _ms(seconds: float | None) -> str:
    return "n/a" if seconds is None else f"{seconds * 1000:.1f} ms"


def _s(seconds: float | None) -> str:
    return "n/a" if seconds is None else f"{seconds:.2f} s"


def _mb(value: int | None) -> str:
    return "NOT MEASURED" if value is None else f"{value / 1e6:.1f} MB"


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #


def run_adapter_benchmark(
    *,
    out: Path | None,
    report: Path | None,
    evidence: Path | None,
    command: Sequence[str],
    adapters: Sequence[str] = ADAPTERS,
    passes: Mapping[str, int] = PASSES,
    cold_runs: int = COLD_RUNS,
) -> tuple[Path, dict[str, object]]:
    run_dir = new_run_dir(out or ROOT / "var" / "bench", "adapters")
    children: list[ChildRun] = []
    with fixture_servers() as servers:
        manifest = FleetManifest(
            tuple(
                Endpoint(address="127.0.0.1", port=port)
                for port in dict.fromkeys(_port(server) for _, server in servers)
            )
        )
        manifest_path = run_dir / "fixture_manifest.json"
        manifest.write(manifest_path)
        scenarios = [
            {"name": name, "origin": f"http://127.0.0.1:{_port(server)}"} for name, server in servers
        ]
        scenarios_path = run_dir / "scenarios.json"
        scenarios_path.write_text(json.dumps(scenarios, indent=2), encoding="utf-8")
        cold_path = run_dir / "scenarios_cold.json"
        cold_path.write_text(json.dumps(scenarios[:1], indent=2), encoding="utf-8")

        def child(label: str, adapter: str, *, cold: bool) -> ChildRun:
            run = run_child(
                run_dir,
                label=label,
                adapter=adapter,
                manifest_path=manifest_path,
                scenarios_path=cold_path if cold else scenarios_path,
                passes=1 if cold else passes[adapter],
                warmup=0 if cold else WARMUP_PASSES,
                cold=cold,
            )
            children.append(run)
            print(f"  {label}: exit {run.tree.returncode}, {len(run.rows)} fetches", flush=True)
            return run

        summaries: dict[str, AdapterSummary] = {}
        for adapter in adapters:
            colds = [child(f"{adapter}-cold-{i + 1}", adapter, cold=True) for i in range(1)]
            first_launched = any(row.get("http_status") is not None for row in colds[0].rows)
            main: ChildRun | None = None
            if first_launched:
                colds += [child(f"{adapter}-cold-{i + 1}", adapter, cold=True) for i in range(1, cold_runs)]
                main = child(f"{adapter}-measured", adapter, cold=False)
            summary = summarise_adapter(adapter, main, colds)
            summary.footprint_bytes, summary.footprint_note = footprint(adapter, summary.launch_error)
            summaries[adapter] = summary
        paths = _requested_paths(servers)

    return _finish(
        run_dir,
        report=report,
        evidence=evidence,
        command=command,
        children=children,
        summaries=summaries,
        paths=paths,
    )


def _finish(
    run_dir: Path,
    *,
    report: Path | None,
    evidence: Path | None,
    command: Sequence[str],
    children: Sequence[ChildRun],
    summaries: Mapping[str, AdapterSummary],
    paths: Sequence[str],
) -> tuple[Path, dict[str, object]]:
    rows = [{**row, "run": run.label, "cold": run.cold} for run in children for row in run.rows]
    write_jsonl(run_dir / "fetches.jsonl", rows)
    out_of_scope = sorted({p for p in paths if p.split("?", 1)[0] != "/robots.txt"})
    http = summaries.get("http")
    verdicts = {
        name: verdict(http, s, value_measured=False)
        for name, s in summaries.items()
        if name in BROWSERS and http is not None
    }
    checks = {
        "every_launched_adapter_has_a_measured_run": all(s.n > 0 for s in summaries.values() if s.launched),
        "http_baseline_measured": http is not None and http.n > 0,
        "fixture_servers_saw_only_robots_txt": not out_of_scope and bool(paths),
        "every_child_exited_cleanly": all(run.tree.returncode == 0 for run in children),
        "no_browser_tree_peak_rss_claimed_for_a_multi_process_tree": all(
            s.tree_peak_rss_status == "NOT MEASURED" or s.total_processes == 1 for s in summaries.values()
        ),
    }
    summary: dict[str, object] = {
        "result_class": "fixture",
        "metadata": host_metadata(list(command)),
        "date_utc": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "adapters": {name: _public(s) for name, s in summaries.items()},
        "verdicts": {name: {"justified": v[0], "statement": v[1]} for name, v in verdicts.items()},
        "value_measured_on_fixtures": False,
        "fixture_requests": dict(Counter(p.split("?", 1)[0] for p in paths)),
        "out_of_scope_requests": out_of_scope,
        "checks": checks,
        "passed": all(checks.values()),
    }
    write_summary(run_dir / "summary.json", summary)
    markdown = render_markdown(summary, summaries, verdicts, run_dir)
    (run_dir / "ADAPTER_BENCHMARK.md").write_text(markdown, encoding="utf-8", newline="\n")
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown, encoding="utf-8", newline="\n")
    if evidence is not None:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        write_jsonl(evidence, [_scrub_row(row) for row in rows])
        trees = [
            {
                "run": run.label,
                "adapter": run.adapter,
                "cold": run.cold,
                "returncode": run.tree.returncode,
                "wall_seconds": run.tree.wall_seconds,
                "memory": _memory_public(run.tree),
            }
            for run in children
        ]
        evidence.with_name(evidence.stem.replace("fetches", "trees") + ".json").write_text(
            json.dumps(trees, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    return run_dir, summary


def scrub(text: str) -> str:
    """Remove the user's home directory from published text."""
    home = str(Path.home())
    for variant in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = text.replace(variant, "%USERPROFILE%")
    return text


def _scrub_row(row: Mapping[str, object]) -> dict[str, object]:
    return {k: scrub(v) if isinstance(v, str) else v for k, v in row.items()}


def _memory_public(tree: TreeRun) -> dict[str, object]:
    data = tree.memory.as_dict()
    data.pop("samples", None)
    data["samples_count"] = len(tree.memory.samples)
    return data


def _public(s: AdapterSummary) -> dict[str, object]:
    return {
        "launched": s.launched,
        "launch_error": scrub(s.launch_error) if s.launch_error else None,
        "availability": {k: scrub(v) if isinstance(v, str) else v for k, v in s.availability.items()},
        "n": s.n,
        "success": s.success,
        "valid": s.valid,
        "latency": s.latency,
        "statuses": s.statuses,
        "cpu_seconds": s.cpu_seconds,
        "fetches_in_run": s.fetches_in_run,
        "cpu_ms_per_fetch": s.cpu_ms_per_fetch,
        "total_processes": s.total_processes,
        "tree_peak_rss_bytes": s.tree_peak_rss_bytes,
        "tree_peak_rss_status": s.tree_peak_rss_status,
        "tree_peak_rss_reason": s.tree_peak_rss_reason,
        "per_process_peaks_bytes": s.per_process_peaks,
        "job_peak_commit_bytes": s.job_peak_commit_bytes,
        "cold_starts_seconds": s.cold_starts,
        "footprint_bytes": s.footprint_bytes,
        "footprint_note": scrub(s.footprint_note),
    }


# --------------------------------------------------------------------------- #
# The report
# --------------------------------------------------------------------------- #


def render_markdown(
    summary: Mapping[str, object],
    summaries: Mapping[str, AdapterSummary],
    verdicts: Mapping[str, tuple[bool | None, str]],
    run_dir: Path,
) -> str:
    out: list[str] = []
    add = out.append
    _head(summary, verdicts, add)
    _run_section(summary, run_dir, add)
    _main_table(summaries, add)
    _memory_table(summaries, add)
    _cold_and_footprint(summaries, add)
    _outcomes(summaries, add)
    _value(add)
    _limits(add)
    return "\n".join(out)


def _head(
    summary: Mapping[str, object], verdicts: Mapping[str, tuple[bool | None, str]], add: Callable[[str], None]
) -> None:
    checks = summary["checks"]
    if not isinstance(checks, dict):
        raise TypeError("checks")
    add("# Adapter benchmark report (§11.1)")
    add("")
    add("Generated by `python -m benchmarks adapters` from a real run. **Result class: fixture.** Every")
    add("fetch went to a loopback fixture server in the harness process; no live site was contacted.")
    add("**Live rows: NOT EXECUTED** (no live validation was approved: P7a, P7b, P7c).")
    add("")
    add("No numeric threshold applies (A9 T4): every figure is reported only.")
    add("")
    add("## Do browser adapters justify their cost?")
    add("")
    for _, (_, statement) in verdicts.items():
        add(f"- {statement}")
    add("")
    add("The statements are generated from the figures below by `benchmarks/adapters.py` `verdict`,")
    add("which never calls a browser justified without measured value for it and for HTTP.")
    add("")
    add("| Check | Result |")
    add("|---|---|")
    for name, ok in checks.items():
        add(f"| `{name}` | {'PASS' if ok else 'FAIL'} |")
    add("")


def _run_section(summary: Mapping[str, object], run_dir: Path, add: Callable[[str], None]) -> None:
    meta = summary["metadata"]
    if not isinstance(meta, dict):
        raise TypeError("metadata")
    try:
        where = run_dir.relative_to(ROOT).as_posix()
    except ValueError:
        where = run_dir.name
    add("## Run")
    add("")
    add(f"- Commit: `{meta.get('commit')}` (working tree clean: {meta.get('working_tree_clean')})")
    add(f"- Date (UTC): {meta.get('date_utc')}")
    host = meta.get("host")
    if isinstance(host, dict):
        add(f"- Host: {', '.join(f'{k}={v}' for k, v in host.items())}")
    add(f"- Evidence: `{where}` (git-ignored); per-fetch rows `docs/reports/evidence/adapter_fetches.jsonl`,")
    add("  per-process trees `docs/reports/evidence/adapter_trees.json`.")
    add("- Dataset (A6): the 13 scenarios of `tests/fixtures/server.py`, one fixture server each, all on")
    add(f"  127.0.0.1: {', '.join(name for name, _ in SCENARIOS)}.")
    passes = ", ".join(f"{name} {count}" for name, count in PASSES.items())
    add(f"- Measured passes over the 13 scenarios: {passes}, after {WARMUP_PASSES} discarded warm-up pass.")
    add(f"  Cold start: {COLD_RUNS} fresh processes per adapter, one fetch of `valid` each, no warm-up.")
    add("  Order: per adapter, cold starts first, then the measured process; adapters in the order")
    add("  http, curl_cffi, playwright, camoufox. A launch failure stops that adapter after one attempt.")
    add("- Each adapter in its own fresh platform process (`benchmarks/run_adapter.py`), the production")
    add("  adapter from `Container.all_adapters` through `BenchmarkContainer` (`FixtureOnlyGuard`).")
    add("- Politeness: the default 1 request/second per host is unchanged. The fetches are sequential and")
    add("  paced at one start per 1.1 s on the host, and never sooner than a `Retry-After` allows, so the")
    add("  rate limiter does not wait inside a timed fetch, except between the two hops of `redirect_once`")
    add("  (same host), which therefore includes about one second of politeness wait.")
    add("- Latency is the adapter's own `timing.total_ms` per fetch.")
    add("")


def _main_table(summaries: Mapping[str, AdapterSummary], add: Callable[[str], None]) -> None:
    add("## Results per adapter (measured passes only)")
    add("")
    add(
        "| Adapter | Launched | n | Success | Valid response | Median | p95 | p99 (exploratory) | CPU per fetch |"  # noqa: E501 - one table row
    )
    add("|---|---|---|---|---|---|---|---|---|")
    for name, s in summaries.items():
        if not s.launched:
            add(
                f"| {name} | **no** | 0 | NOT MEASURED | NOT MEASURED | NOT MEASURED | NOT MEASURED | NOT MEASURED | NOT MEASURED |"  # noqa: E501 - one table row
            )
            continue
        lat = s.latency or {}
        primary = lat.get("primary") if isinstance(lat.get("primary"), dict) else {}
        p95 = primary.get("p95_seconds") if isinstance(primary, dict) else None
        p99 = lat.get("p99_seconds")
        add(
            f"| {name} | yes | {s.n} | {s.success}/{s.n} ({_pct(s.success_rate)}) | "
            f"{s.valid}/{s.n} ({_pct(s.valid_rate)}) | {_ms(s.median_seconds)} | "
            f"{_ms(float(p95) if isinstance(p95, int | float) else None)} | "
            f"{_ms(float(p99) if isinstance(p99, int | float) else None)} (n={s.n}) | "
            f"{_cpu(s.cpu_ms_per_fetch)} |"
        )
    add("")
    add("Success = retrieval status `success` or `redirected_success`; valid response = content validity")
    add("`valid_robots`. Of the 13 scenarios, only some are meant to succeed (a 403, a 429 and a")
    add("challenge are correct non-successes), so the rates compare adapters with each other, not with 100%.")
    add("CPU per fetch = the whole tree's user + kernel CPU for the measured process (Job Object")
    add(
        "accounting: interpreter start, imports and the warm-up pass included) divided by every fetch it made."  # noqa: E501 - one table row
    )
    add("")
    for name, s in summaries.items():
        if not s.launched:
            add(
                f"**{name} did not launch.** Exact error from the fetch: `{scrub(s.launch_error or 'unknown')}`."  # noqa: E501 - one table row
            )
            add(
                f"Availability: `{json.dumps({k: scrub(v) if isinstance(v, str) else v for k, v in s.availability.items()})}`."  # noqa: E501 - one table row
            )
            add("")


def _memory_table(summaries: Mapping[str, AdapterSummary], add: Callable[[str], None]) -> None:
    add("## Memory (§M)")
    add("")
    add(
        "| Adapter | Processes ever in the tree | Tree peak RSS | Per-process peaks (never summed) | Job peak commit (not RSS) |"  # noqa: E501 - one table row
    )
    add("|---|---|---|---|---|")
    for name, s in summaries.items():
        if s.fetches_in_run == 0:
            add(f"| {name} | n/a | NOT MEASURED (no measured run) | n/a | n/a |")
            continue
        if s.tree_peak_rss_status == "MEASURED" and s.tree_peak_rss_bytes is not None:
            rss = f"**{s.tree_peak_rss_bytes:,} bytes**"
        else:
            rss = f"NOT MEASURED ({s.tree_peak_rss_reason})"
        peaks = ", ".join(f"{p:,}" if p is not None else "unread" for p in s.per_process_peaks[:PEAKS_SHOWN])
        more = (
            f" (+{len(s.per_process_peaks) - PEAKS_SHOWN} more)"
            if len(s.per_process_peaks) > PEAKS_SHOWN
            else ""
        )
        commit = f"{s.job_peak_commit_bytes:,}" if s.job_peak_commit_bytes is not None else "n/a"
        add(f"| {name} | {s.total_processes} | {rss} | {peaks}{more} | {commit} |")
    add("")
    add("On Windows, RSS means the working set (`PeakWorkingSetSize`, OS-tracked, not sampled). A tree of")
    add("more than one process has no defensible peak RSS by this method, so browser trees read NOT")
    add("MEASURED (§M.3). The 500 MB target (§8) applies to the HTTP performance run (P6), not here.")
    add("")


def _cold_and_footprint(summaries: Mapping[str, AdapterSummary], add: Callable[[str], None]) -> None:
    add("## Cold start and install footprint")
    add("")
    add("| Adapter | Cold starts (s) | Median | Max | Footprint | Covers | Installation |")
    add("|---|---|---|---|---|---|---|")
    for name, s in summaries.items():
        runs = ", ".join(f"{c:.2f}" for c in s.cold_starts) or "none"
        top = f"{max(s.cold_starts):.2f} s" if s.cold_starts else "NOT MEASURED"
        med = _s(s.cold_median) if s.cold_starts else "NOT MEASURED"
        add(
            f"| {name} | {runs} | {med} | {top} | {_mb(s.footprint_bytes)}{'' if s.footprint_complete else ' (packages only)'} | {scrub(s.footprint_note)} | {INSTALL_STEPS[name]} |"  # noqa: E501 - one table row
        )
    add("")
    add("Cold start = from the harness starting the process to the first completed fetch of `valid`,")
    add("with no warm-up: interpreter start, imports, the container and (for browsers) the browser launch.")
    add("Footprint = installed files of the extra's own packages (from their RECORD), plus browser binaries.")
    add("The first process of a run also pays for a cold OS file cache, so the first cold start of the")
    add("first adapter can be the slowest figure in the table; every raw value is shown.")
    add("")


def _outcomes(summaries: Mapping[str, AdapterSummary], add: Callable[[str], None]) -> None:
    launched = [name for name, s in summaries.items() if s.launched and s.n]
    add("## Outcome per scenario (retrieval status over the measured passes)")
    add("")
    add("| Scenario | " + " | ".join(launched) + " |")
    add("|---|" + "---|" * len(launched))
    for name, _ in SCENARIOS:
        cells = []
        for adapter in launched:
            counts = summaries[adapter].statuses.get(name, {})
            cells.append(", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "-")
        add(f"| {name} | " + " | ".join(cells) + " |")
    add("")
    http = summaries.get("http")
    if http is None:
        return
    baseline = _outcomes_by_scenario(http)
    differences = [
        (adapter, name, sorted(outcomes), sorted(baseline.get(name, frozenset())))
        for adapter in launched
        if adapter != "http"
        for name, outcomes in _outcomes_by_scenario(summaries[adapter]).items()
        if outcomes != baseline.get(name)
    ]
    add("**Where an adapter's outcome differs from HTTP's** (findings; a fix to an adapter is a")
    add("production change, proposed separately):")
    add("")
    for adapter, name, outcome, base in differences:
        add(f"- `{adapter}` on `{name}`: {', '.join(outcome)} (HTTP: {', '.join(base)})")
    if not differences:
        add("- none")
    add("")


def _value(add: Callable[[str], None]) -> None:
    add("## Value scenarios (§7.3.5)")
    add("")
    add(VALUE_NOT_MEASURED)
    add("")


def _limits(add: Callable[[str], None]) -> None:
    add("## Limitations")
    add("")
    add("- Fixture-only: loopback latency says nothing about real networks. Live rows NOT EXECUTED.")
    add("- One host, one run per adapter; antivirus, the OS file cache and disk state affect browser")
    add("  figures in particular.")
    add("- Windows only: Linux memory measurement is designed and UNVERIFIED (§M.5).")
    add("- Camoufox has never run against a real site (R-10), and on this host does not launch from inside")
    add("  the packaged desktop app (LIMITATIONS §2.3, issue 19).")
    add("- AUDIT R-10 stays in `NOT_YET` in `tests/unit/test_capability_matrix.py`: changing that ledger is")
    add("  a test-file change that needs separate approval (O10).")
    add("")


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _cpu(value: float | None) -> str:
    return "NOT MEASURED" if value is None else f"{value:.1f} ms"
