# 0011 — `trustme` as a dev dependency, for the TLS fixture matrix

Date: 2026-12-05
Status: accepted
Stage: 6b

## Context

Two things in Stage 6b cannot be verified without real certificates.

**R-09**, a tracked legacy defect: the old agent's TLS diagnostics were tested
against **a self-signed certificate only** (`docs/AUDIT.md` §8, from the legacy
project's own test report). One fixture cannot tell "untrusted chain" from
"expired" from "wrong host", and those three have different causes and
different answers for whoever has to fix one. The audit's remedy is explicit:
broaden the matrix to expired, wrong host and chain gap.

**CF-08**, the active probe: DNS → TCP → TLS handshake with ALPN, returning a
certificate summary. Its DNS and TCP stages can be exercised against the plain
fixture server on loopback. Its TLS stage cannot be exercised at all without a
server that speaks TLS.

The pure half of this is already covered: `certificate_findings` takes a
`CertificateSummary` and `tests/unit/test_certificate_findings.py` feeds it
expired, not-yet-valid, wrong-host, wildcard, no-SAN, self-signed and
broken-chain fixtures. That tests the logic. It does not test that a real
handshake against a really expired certificate produces that summary, and the
gap between those two is where R-09 lived in the first place.

Python's standard library cannot generate a certificate. `ssl` can only consume
them, and `ssl.match_hostname` was removed in 3.12, so even hostname matching
is this tree's own code now.

## Options

1. **Commit fixed certificate files.** No dependency. But a committed
   certificate with a real validity window either expires — and then the suite
   starts failing on a date nobody chose — or is already expired and cannot
   serve as the *healthy* fixture. Keeping both means committing a certificate
   that will break, and regenerating it by hand is exactly the maintenance
   nobody does. Shipping private keys in the repository also sits badly beside
   the no-secrets rule, even test ones; the legacy tree does this
   (`test/fixtures/selfsigned-test.{crt,key}`) and the backup manifest had to
   carve out an exception for it.
2. **Generate certificates with `cryptography` directly.** No new top-level
   dependency beyond one already needed, but it is sixty-odd lines of X.509
   assembly per fixture — serial numbers, basic constraints, SANs, signing —
   written once, read by nobody, and wrong in ways a test cannot see.
3. **`trustme`.** A dev-only library whose entire purpose is this: generate a
   CA and leaf certificates in-process, with the knobs these fixtures need
   (`not_after` in the past, a SAN for a host other than the one requested, a
   leaf whose issuer is withheld from the client's trust store).

## Decision

**Option 3.** `trustme >= 1.2.1` in `[dependency-groups] dev`, never in the
runtime dependencies.

It pulls `cryptography` with it, which is why this is an ADR rather than a line
in `uv.lock` — but only into the dev group, so nothing it brings can reach a
production install. `uv sync` without `--all-extras` does not install it, and
the fixture module imports it lazily so a missing `trustme` skips those tests
with a printed reason rather than failing collection.

Certificates are generated **per test session, in memory**, written to
`tmp_path` only because `ssl.SSLContext.load_cert_chain` needs a path. Nothing
is committed. There is no private key anywhere in this repository, test or
otherwise, which keeps the no-secrets rule absolute rather than carved out.

## Consequences

- R-09 can be closed properly: the matrix runs against real handshakes with a
  healthy, an expired, a wrong-host and an untrusted-chain certificate, and the
  probe's summary is checked against each.
- `trustme` is the fourth dev dependency that exists only to make a claim
  checkable, after `protego` (differential parser testing), `hypothesis` and
  `httpx2`. That is the intended direction.
- A CI image without the dev group skips the TLS fixture tests. They print
  their reason, like the Camoufox rung does (ADR 0009 §6), so a skip is never
  silent.
- `cryptography` is a compiled dependency, so the dev install is no longer
  pure-Python. Measured here: `uv add --dev trustme` installed
  `cryptography 51.0.1` and `trustme 1.2.1` in 271 ms from cache, with no
  build step.
- This does **not** give the project a trust-store workaround. CF-13 stands as
  decided: Python's `ssl.create_default_context()` is used as it comes, the
  legacy `NODE_USE_SYSTEM_CA` compensation is not ported (`docs/AUDIT.md` §12.1),
  and the only trust anchor ever added is a test CA passed explicitly to a test
  context.
