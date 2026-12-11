# ADR 0030: An optional egress-region check, for regional availability testing

Status: proposed (awaiting review)

## Context

The product owner asked on 2026-12-10 for "US-region access" using Turbo VPN, for
legitimate regional availability testing: to see what an origin's robots.txt says to a
client in the United States. The same instruction says: do not install VPN software, do
not invent Turbo VPN APIs, do not rotate proxies, do not evade restrictions, and do not
block the project on it.

Findings on this host (read-only, 2026-12-10): TurboVPN 3.8.0.0 is installed under
`C:\Program Files (x86)\TurboVPN` (a GUI, `turbo_vpn-service.exe`, a TAP-Windows V9 adapter
named "Local Area Connection", and bundled OpenVPN/xray/tun2socks engines). There is no
documented command line. Nothing was launched or configured.

This system's own rules constrain the answer:

- ADR 0014: the egress IP is operator-configured and **never discovered**;
- ADR 0010: a geographic block is answered with `NO_LOCATION_WORKAROUND`; no remediation
  ever proposes a location change, and the ladder stops on a refusal.

## Options

1. Drive Turbo VPN from the application. Rejected: no documented interface, and the
   application must not change network-wide settings.
2. Discover the egress address through a "what is my IP" service and geolocate it.
   Rejected for now: it contradicts ADR 0014. It is listed as a decision for the product
   owner below.
3. Detection and reporting only. The operator connects the VPN by hand. The system checks
   what it can without discovering anything, records the verdict with each run, and fails
   closed when a requirement is not met.

## Decision

Option 3. It is off by default (`egress.required_country=None`, `egress.require_tunnel=false`).

- `domain/egress.py` `assess_egress` is a pure decision table over these facts: whether
  the required tunnel is up, the configured `diagnostics.egress_ip`, and the country the
  IP provider gives for it. The verdicts are `not_checked`, `verified`, `mismatch`,
  `unknown` and `disconnected`. Only `not_checked` and `verified` allow requests.
- `infrastructure/network/interfaces.py` reads the tunnel adapters from Windows' own
  `Get-NetAdapter`. It uses a fixed command with no external input, and it reads only. TAP,
  Wintun, WireGuard, OpenVPN, tun2socks and "VPN" adapters count as tunnels. Teredo,
  ISATAP, 6to4 and IP-HTTPS are excluded. On other platforms the answer is "cannot tell",
  and a required tunnel is then not verified.
- The country comes from the existing IP-information provider (`none`/`mock`/`http`,
  CF-44), asked about the configured address only. `egress.required_country` without
  `diagnostics.egress_ip` and a provider refuses to boot.
- Enforcement has three parts:
  - **Before a run.** `StartRun` asks for a fresh check. A run that is not verified is
    refused: `409 egress_not_verified`, with nothing queued or sent.
  - **Each queued origin.** It is checked again, with the result cached for
    `egress.check_cache_seconds`. If the tunnel dropped or the region changed, the job
    waits `egress.retry_seconds` and sends nothing. The operator can cancel the run.
  - **Recording.** The run records the verdict it started with (`options.egress`: status,
    reason, required and observed country, provider, tunnel up). The address itself is not
    recorded.
- `robots-intel egress` prints the check. It exits 1 when a requirement is not verified.
  The dashboard's System page shows it.

A region requirement is never a reaction to a refusal. It is set by the operator before
a run. A geographic block met under it is still classified and stops the ladder, with
`NO_LOCATION_WORKAROUND`.

## Consequences

- The country check verifies the address the operator *says* is in use, not the live
  path. If the VPN reconnects through another country while the tunnel adapter stays up,
  the configured address still reads "US". The tunnel check catches a full disconnection,
  not an exit-country change. This is recorded in `docs/LIMITATIONS.md`.
- **Decision for the product owner:** whether to allow option 2, an operator-named
  "what is my address" endpoint, asked once before a run. That would amend ADR 0014.
- Tests use fakes only: `tests/unit/test_egress.py`, `tests/unit/test_cli_egress.py`, and
  the `egress` tests in `tests/integration/test_api_runs.py`. No VPN is connected, and no
  real website is contacted.
- Manual steps for an operator: `docs/REGIONAL_TESTING.md`.
