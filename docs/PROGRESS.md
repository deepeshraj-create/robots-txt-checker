# PROGRESS

**Read this file first when starting or resuming work on this project.** It is the
source of truth for where the rebuild stands.

- **Project:** Robots.txt Intelligence Platform + Cloudflare Master Agent (rebuild)
- **New source tree:** `<workspace>\robots-intelligence-platform`
- **Legacy tree (read-only reference, never edit):** `<workspace>\cloudflare-master-agent`
  and `<workspace>\robots_checker_web`
- **Current stage:** Stage 1 complete, **stopped at Gate 1 for review**
- **Next step:** await Gate 1 sign-off, then Stage 2 (read-only audit → `docs/AUDIT.md`)

---

## Stage status

| Stage | Work | Status |
|---|---|---|
| 1 | Verified backup | ✅ complete — Gate 1 passed, awaiting review |
| 2 | Audit the existing system | ⬜ not started |
| 3 | Architecture, ADRs, ports as code | ⬜ not started |
| 4 | Foundation (uv, config, DB, CI, fixture server, no-crawl harness) | ⬜ not started |
| 5a | Thin slice | ⬜ not started |
| 5b | Adapters | ⬜ not started |
| 6 | Master Agent | ⬜ not started |
| 7 | Discovery + history | ⬜ not started |
| 8 | Analysis engine | ⬜ not started |
| 9 | Application (API, jobs, dashboard, reports) | ⬜ not started |
| 10 | Validation (benchmarks, security, performance) | ⬜ not started |
| 11 | Release | ⬜ not started |

---

## Completed tasks

### Stage 0 — planning (2026-12-04)

| Task | Verified by |
|---|---|
| Surveyed the legacy project read-only; established it is Node.js, not Python | `find`/`du` over the project root: 2 Express apps, 209 backup-eligible files, 160 MB total of which 93 MB `node_modules` |
| Confirmed toolchain | `node --version` → v22.19.0 · `python --version` → 3.13.7 · `uv --version` → 0.10.6 · `git --version` → 2.47.0.windows.2 |
| Confirmed the legacy tree is not a git repository | `git status` → `fatal: not a git repository` |
| Three blocking decisions resolved with the user | ADR 0001, ADR 0002, and the git decision below |

### Stage 1 — verified backup (2026-12-04)

| Task | Verified by |
|---|---|
| Wrote `scripts/backup_project.py` (stdlib only, `--source`/`--dest`/`--dry-run`/`--zip-name`/`--no-readonly`) | `python -c "import ast; ast.parse(...)"` → `syntax ok`; `--dry-run` → 209 files / 35.0 MiB included, 3 dirs + 2 files excluded |
| Produced the backup | `python robots-intelligence-platform/scripts/backup_project.py --source "<workspace>" --dest "<workspace>\backups"` → exit code **0** |
| ZIP integrity | `ZipFile.testzip()` → no CRC errors; 211 members, 0 duplicates |
| Checksum comparison | per-member SHA-256 of the ZIP vs `PRE_REBUILD_CHECKSUMS.sha256` → **0 mismatches**, 0 missing, 0 unexpected |
| Copy fidelity | 209 of 209 copied files **byte-identical** to the source; 0 redactions; 2 generated files (`*.env.example.sanitized`); 0 unexplained differences |
| Original project untouched | size + SHA-256 of every included source file compared before and after the run → no drift. `dist/cloudflare-master-agent-v3-with-crawler-BACKUP.zip` confirmed byte-identical in source and copy (sha `e49cbae9500d7397…`, 217 members, `testzip` PASS) |
| No secrets in the backup | both live `.env` files excluded; `grep` for `/.env$` in the copy and in the ZIP → empty; sanitised templates written with key names only |
| Independent verification (separate script, does not import `backup_project`) | `python -I <scratchpad>/verify_backup.py` → all checks pass; `Get-FileHash … -Algorithm SHA256` → `81CC9A6D…` matches the script's reported digest |
| Immutability | 211/211 files in the copied tree read-only; ZIP, checksum file and manifest all show PowerShell mode `-ar---` |

**Gate 1 artifacts**

- `<workspace>\backups\Cloudflare_Master_Agent_Pre_Rebuild_20261204_222217.zip`
  — 6,276,039 bytes, SHA-256 `81cc9a6d0a16ddc6dcb627e40e943ca45d6f72a79b1b9363593cae9da2b4c91b`
- `…\backups\pre_rebuild_20261204_222217\` — the copied tree, 211 files
- `…\backups\PRE_REBUILD_MANIFEST.md`
- `…\backups\PRE_REBUILD_CHECKSUMS.sha256`

---

## Decisions

| # | Decision | Record |
|---|---|---|
| 1 | Python 3.12 + uv + FastAPI + SQLAlchemy/Alembic + Jinja2/HTMX; the legacy Node tree is read-only specification material, reimplemented not discarded | [ADR 0001](adr/0001-python-stack-and-legacy-node-as-reference.md) |
| 2 | Two-tier secret scanning; archived ZIPs never rewritten; test-fixture allow-list | [ADR 0002](adr/0002-backup-secret-scan-policy.md) |
| 3 | `git init` inside `robots-intelligence-platform/` only. The legacy tree, its parent and `backups/` stay untracked. Conventional commit after each verified green increment. | this file |
| 4 | Backup includes `cloudflare-master-agent/data/` (historical validation data → Stage 2 fixture source) and `dist/*.zip` (the v3-crawler ZIP cannot be regenerated) | [ADR 0002](adr/0002-backup-secret-scan-policy.md), manifest |

---

## Open issues

1. **Gate 1 awaiting sign-off.** Stage 2 does not start until the user reviews the gate report.
2. **A first backup attempt was discarded.** The initial secret-scan configuration was too
   aggressive and corrupted the snapshot (136 robots product-token values in
   `data/robots/*.json`, the allow-listed `selfsigned-test.key`, and all four `dist/` ZIPs
   rewritten). That attempt was deleted and the scanner reworked — see ADR 0002. The
   delivered backup has 0 redactions and is byte-identical to the source.
3. **`cloudflare-master-agent/data/` is a JSON file store, not SQLite.** It holds scraped
   robots.txt bodies and crawl output. It is in the backup as fixture source material;
   Stage 2 must decide which parts become test fixtures, and no scraped page content may
   enter the new tree.
4. **Legacy test baseline not yet captured.** Stage 2 must run `npm test` in both legacy
   apps once, read-only, and record the real pass/fail counts as the behavioural baseline
   for the Python reimplementation.

---

## Notes for future sessions

- Operating rule: never claim something works without a command run in that session that
  proves it. Record the command and its result here.
- The legacy tree is read-only. Do not edit, move, reformat or delete anything in
  `cloudflare-master-agent/`, `robots_checker_web/`, `dist/`, `evidence/` or `backups/`.
- `backups/` is read-only by design. To make a new snapshot, re-run
  `scripts/backup_project.py`; it writes a new timestamped directory and ZIP rather than
  touching an existing one.
