# 0014 — Root cause, recovery planning and the wired Master Agent

Date: 2026-12-05
Status: accepted
Stage: 6e

## Context

Stage 6e is the last Master Agent sub-stage. It reimplements the orchestration
and reporting capabilities in `docs/AUDIT.md` §5 and connects the diagnostics
core, built and tested in isolation in 6a–6d, to a run (PROGRESS open issue 24).

| Id | Legacy | New |
|---|---|---|
| CF-32 | `diagnose/index.js` `runDiagnostics` | `domain/diagnostics/orchestrator.py` `diagnose`, `MODULE_ORDER`, `DIAGNOSTIC_VERSION` |
| CF-33 | `diagnose/rootcause.js` | `domain/diagnostics/rootcause.py` `analyse_root_cause` |
| CF-34 | `diagnose/finding.js` shape | `orchestrator.check_findings`, `FindingSchemaError` |
| CF-35 | `recovery/planner.js` | `domain/diagnostics/recovery.py` `plan_recovery` |
| CF-36 | `recovery/methods.js` `ALLOWED_METHODS` | `recovery.check_requested_methods`, `permitted_methods`, `DiagnosticsSettings.recovery_methods` |
| CF-37 | `recovery/human.js` | `recovery.HumanTask` |
| CF-38 | `patches/proposal.js` | `domain/diagnostics/defects.py` `propose_patch`, `validate_patch_proposal` |
| CF-41 | `diagnose/explain.js` | `rootcause.explain_failure`, `CAUSE_EXPLANATIONS`, `FAILURE_EXPLANATIONS` |
| CF-42 | `diagnose/known_defects.js` | `defects.KnownDefect`, `recognise_defects`, `defect_named` |
| CF-43 | `reports.js` | `application/use_cases/report_diagnosis.py` `ReportDiagnosis` |
| CF-44 | `diagnose/ip.js` | `domain/diagnostics/ip.py`, `infrastructure/network/ip_intel.py` |
| CF-45 | `robots/diagnosis.js` `diagnoseRetrieval` | `application/use_cases/diagnose_retrieval.py` `DiagnoseRetrieval` |

## Decisions

1. **Root cause is weighted evidence with explicit contradictions, and
   `UNKNOWN` is a first-class answer.** Each finding code and each failing
   status contributes weight to one cause, scaled by its confidence and
   severity. Contradicting evidence discounts a cause rather than being
   ignored: an HTTP answer arrived, so DNS, TLS and network causes are cut;
   a probe that resolved cuts DNS; a confirmed challenge cuts "not published".
   Confidence is `min(0.95, top/total × min(1, top/6))`. The answer is
   `UNKNOWN`, with the reason, when there is no evidence, the top score is under
   2.5, the runner-up is within 90% of it, or confidence is under 0.6. 0.95 is
   the ceiling because a client cannot confirm a cause behind an origin.

2. **Departures from the legacy scorer (R-08).** The legacy scorer named a cause
   from any non-zero score, so a bare 403 became "WAF". Here a bare 403 is
   `UNKNOWN` with WAF listed as an alternative: nothing but the status code says
   it was a firewall. Two Cloudflare error codes are causes in their own right
   (1009 geographic restriction, 1015 rate limiting) and, when present, discount
   the generic WAF reading. Three causes were added: `GEOGRAPHIC_RESTRICTION`,
   `IP_REPUTATION` and `CLIENT_DEFECT` (our own bug).

3. **The recovery method list is narrower than the legacy one.** Allowed:
   `owner_supplied_copy`, `owner_allow_listing`, `human_verification`
   (these three need an authorisation reference), `backoff` and `stop`. The
   legacy `approved_api`, `approved_feed` and `authorized_browser` are refused as
   unrecognised: each existed to fetch *page content* through another channel,
   and this system fetches one `/robots.txt`. A method that matches the refused
   vocabulary (CAPTCHA solving, bypass, IP rotation, residential relays,
   fingerprint spoofing, cookie replay, evasion) is refused even with a
   reference. Settings validate the configured list at startup, so a bad list
   stops the process rather than a run.

4. **Every plan text is checked against the refused vocabulary in tests**, for
   every cause, every authorisation shape and both attempt counts. A TLS failure
   is never answered with "disable verification"; an access decision without an
   authorisation is `STOP` then `ESCALATE_TO_OWNER`.

5. **Human verification is data, never an action.** `HumanTask` has no methods,
   its `automated` field cannot be set at construction, and it is produced only
   for a `CHALLENGE` cause with `human_verification` authorised. A firewall rule
   or a location restriction is not something a person "completes".

6. **The refused vocabulary lives in one module, exempt from the no-crawl text
   scan.** `domain/diagnostics/safety.py` must spell the words it refuses, so it
   joins `camoufox.py` in the scan's exemption list. A guard test asserts the
   module defines only the vocabulary and the matcher, so the exemption cannot
   become a hiding place for anything that acts.

7. **Patch proposals target this tree only, and need a human.** Every catalogued
   defect has a template whose target files exist here; validation refuses
   evasion text, absolute or drive paths, backslashes, `..`, `.env` and `.git`,
   paths outside `src/robots_intel/`, `tests/`, `docs/`, `alembic/`, a missing
   approval flag, test plan or rollback. Nothing applies a patch.

8. **IP intelligence asks about this system's own configured address, and never
   discovers it.** `diagnostics.egress_ip` is set by the operator. Discovering it
   would mean a request to a third-party "what is my IP" service on every run.
   Providers are `none` (default), `mock` (a JSON file) and `http` (an HTTPS
   template with `{ip}`, no redirects, a TTL cache, every failure an answer). A
   private address is never looked up. Provider assertions are attributed to the
   provider; anything inferred, such as "hosting" from an AS name, is `POSSIBLE`.
   A reputation number is the provider's, never "Cloudflare's score".

9. **The probe runs only after a no-answer status, and the decision is recorded
   both ways.** `DiagnoseRetrieval` asks `should_probe`; after an answer the skip
   reason says the probe would be uninvited traffic. A missing or disabled probe
   is recorded too.

10. **Reports are recomputed on demand (CF-43).** No diagnosis is stored. The
    report rebuilds it from the stored attempts, at the attempt's own time, with
    the probe and the IP lookup recorded as not re-run: opening a report never
    makes a request. Deleting a run cascades to its attempts, so its report is
    gone with it.

11. **The diagnosis never changes the retrieval result.** It runs after the
    ladder, outside the host hold, for every status, and is attached to the
    `OriginAnalysis` and the JSON report's `origins[].diagnosis`.

12. **The limiter's circuit breaker stays unwired (open issue 26, deferred to
    Stage 9).** Runs are sequential with one ladder per origin, so no host can
    accumulate the failures that would trip it, and wiring it needs an "origin
    skipped by the breaker" analysis shape the report does not have. It becomes
    meaningful with the concurrent job worker.

## Consequences

- The capability ledger covers every id but R-10, which is a property of the
  Stage 10 benchmark.
- A diagnosis reads "unknown" more often than the legacy one did. That is the
  intended behaviour: an unsupported cause is worse than none.
- The API endpoints for a diagnosis are still Stage 9 stubs; the report is
  reachable through the JSON report and `ReportDiagnosis`.
