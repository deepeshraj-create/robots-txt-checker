# 0002 — Backup scope, and a two-tier secret-scan policy

- **Status:** accepted
- **Date:** 2026-12-04
- **Deciders:** project owner (backup scope), implementing engineer (scan policy)

## Context

Stage 1 required a complete, verified, immutable snapshot of the legacy project that
contains **no secrets**. Two requirements pull against each other:

1. The backup must be a faithful snapshot — it is the only fallback if the rebuild goes
   wrong, and `dist/cloudflare-master-agent-v3-with-crawler-BACKUP.zip` cannot be
   regenerated because the v3 crawler was removed from the working tree.
2. The backup must not contain credentials.

A naive reading of "scan for secrets and remove them from the copy" resolves that tension
in the wrong direction. The first backup attempt did exactly that and **corrupted the
snapshot**:

- `cloudflare-master-agent/data/robots/*.json` — 136 values rewritten across four files.
  The matches were `"token": "Applebot-Extended"`, `"Mediapartners-Google"`,
  `"Gemini-Deep-Research"` and similar: the robots **product token** field of the legacy
  domain model. A generic `token|secret|key = <16+ chars>` pattern cannot tell a domain
  field named `token` from a credential named `token`.
- `cloudflare-master-agent/src/diagnostics/browser.js` — `document.cookie = 'probe=…;
  SameSite=Lax'`, a bot-detection probe in source code.
- Test fixtures with deliberately fake values (`__cf_bm=…`, `wrong-token-xx`).
- `cloudflare-master-agent/test/fixtures/selfsigned-test.key` — redacted despite being
  explicitly allow-listed, which would silently break the legacy TLS tests if the backup
  were ever restored.
- All four `dist/*.zip` archives rewritten, including the irreplaceable v3-crawler backup.

That attempt was deleted and the scanner reworked.

## Decision

### Backup scope

Include all source, documentation, tests, project assets (`evidence/*.png`),
`cloudflare-master-agent/data/` and `dist/*.zip`. `data/` is retained because
`data/robots/*.json` and `data/diagnostics.json` are the only copies of the legacy
system's historical validation results and are candidate Stage 2 regression fixtures.
`dist/` is retained because the v3-crawler ZIP cannot be regenerated.

Exclude `node_modules/` (93 MB, reinstallable from the committed lockfiles), tool caches,
virtualenvs, browser downloads, runtime logs and databases, and both live `.env` files. For
every excluded `.env`, write a sanitised template preserving key names with `<set-me>`
values. Every exclusion is listed with its reason in `PRE_REBUILD_MANIFEST.md`.

### Two-tier secret scanning

Patterns carry a severity:

- **Redacting** — the pattern identifies a credential *format* precisely:
  `aws_access_key_id`, `aws_secret_access_key`, `github_token`, `google_api_key`,
  `slack_token`, `jwt`, `private_key_block`, `bearer_header`, `authorization_value`,
  `cloudflare_api_token`. A hit rewrites the file, replacing the value with
  `[REDACTED-BY-BACKUP-SECRET-SCAN]`, and the file path (never the value) is recorded.
- **Advisory** — the pattern matches benign content far more often than credentials:
  `cookie_value` and `generic_credential_assignment`. A hit is **reported for human
  review** and the file is left byte-identical.

Supporting rules:

- **Archived ZIPs are never rewritten.** They are scanned and reported. A redacting-tier
  hit inside an archive fails the gate so a human can decide whether to exclude the whole
  archive, rather than silently altering a historical artifact.
- **Test-fixture allow-list.** `cloudflare-master-agent/test/fixtures/selfsigned-test.{crt,key}`
  is a deliberate self-signed fixture committed for TLS tests. It is included verbatim and
  exempt from redaction, both in the tree and inside archives.
- **Heuristic gate** for advisory patterns: placeholder markers, code-identifier shapes,
  URLs/paths, Shannon entropy below 3.2, and hyphenated or underscored word tokens
  (`Applebot-Extended`, `wrong-token-xx`) are all rejected before a value counts as a hit.
- **Copy fidelity is verified and is a gate condition.** Every copied file must be
  byte-identical to its source except files a redaction deliberately rewrote and the
  generated env templates. Anything else fails the gate.

## Review verdict for the delivered backup

The delivered snapshot (`pre_rebuild_20261204_222217`) has **0 redactions** and **30
advisory findings**, all reviewed by hand against the original files:

| Finding group | Count | Verdict |
|---|---:|---|
| `cookie_value` in `src/diagnostics/browser.js` (and its archived copies) | 5 | **Benign.** A `document.cookie` write in the bot-detection probe; the value is a literal in source code, not captured data. |
| `cookie_value` in test fixtures and mock sites (`diagnose.test.js`, `diagnostics.test.js`, `mock_pages_site.js`, `mock_crawl_site.js`, `browser_guard.test.js`, `mock_cloudflare_site.js`, and archived copies) | 20 | **Benign.** Hard-coded fake `__cf_bm`, `datadome` and `session` cookies written as test fixtures. |
| `private_key_block` in `test/fixtures/selfsigned-test.key` (and its archived copies) | 5 | **Benign.** Allow-listed self-signed test fixture, kept verbatim so the legacy TLS tests remain runnable from the backup. |

No live `Set-Cookie` values from real responses were found anywhere in
`cloudflare-master-agent/data/`, so the runtime data store holds no captured session
credentials. Verified: `grep` for `/.env$` across the copied tree and the ZIP returns
nothing, and both live `.env` files are listed as excluded in the manifest.

## Consequences

- The backup is a faithful snapshot: 209 of 209 copied files byte-identical to the source,
  the v3-crawler ZIP confirmed unchanged (sha `e49cbae9500d7397…`).
- Advisory findings require a human verdict each time the script runs. The manifest says
  so explicitly and does not assert that they are benign on its own authority.
- A genuine credential matching only an advisory pattern would be reported rather than
  removed. Accepted: the manifest surfaces it, the gate prints it, and silently corrupting
  the one fallback copy is the worse failure.
- The same two-tier approach should be reused for the Stage 11 release packaging, which has
  the same "must be clean, must be faithful" tension.
