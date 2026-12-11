# ADR 0032 — Automatic retrieval, no manual method selection in the UI

- Status: accepted
- Date: 2026-12-10
- Supersedes the dashboard half of [ADR 0029](0029-per-run-retrieval-methods.md); the
  application/API override it introduced is kept as a legacy programmatic capability.

## Context

ADR 0029 let a run choose which of the four retrieval methods (`http`, `curl_cffi`,
`playwright`, `camoufox`) it used and in what order, exposed on the New Analysis page as four
checkboxes and an "Order" field. The product direction changed: the user should submit URLs,
review, and press Start, with the platform choosing the method automatically. Manual selection
is to leave the user interface, while all four adapters remain in the backend.

The backend already had the one authoritative orchestrator this needs. `AdapterLadder`
(`application/use_cases/retrieve_robots.py`) walks the configured rungs in a fixed order —
`http → curl_cffi → playwright → camoufox` — stops on the first conclusive answer, records every
attempt and every skipped rung with its reason, and takes the next rung **only** on a no-answer
status (`may_escalate`: `TIMEOUT`, `CONNECTION_FAILURE`, `TLS_FAILURE`). When `RunRequest.adapters`
is `None`, `StartRun` already uses `configured_adapters()` — the full ladder. So "automatic" is
the ladder with no per-run override.

## Decision

1. **The dashboard offers no method selection.** The New Analysis page's "Retrieval methods"
   fieldset (four checkboxes + "Order") is replaced by a read-only "Automatic retrieval" panel
   that shows the sequence and explains the fallback policy. The route no longer reads
   `adapters`/`adapter_order` from the form; a stale or tampered form that still submits them is
   ignored, never honoured (`_options`, `_run_request` sets `adapters=None`). This is a backend
   change, not a hidden control: the automatic sequence is the only path the UI can take.

2. **The automatic sequence is authoritative and single-sourced.** It is
   `Container.configured_adapters()` — `http` plus each enabled optional rung in fixed order —
   consumed by the one `AdapterLadder`. Synchronous (CLI) and queued (dashboard/API) runs both go
   through the same `AnalyseOrigin → AdapterLadder`, so they decide identically.

3. **The escalation policy is unchanged.** A challenge or an explicit refusal still stops that
   origin and is recorded; only a no-answer status escalates. See the deviation below.

4. **The ADR 0029 override stays as legacy.** The application `RunRequest.adapters` and the API
   `adapters` field remain, documented as a programmatic/legacy override, not surfaced in the UI.
   Historical runs created with a manual selection keep their recorded `adapters` and stay
   readable; the run page relabels the recorded value "automatic retrieval sequence".

## The one deviation from the task spec

The master prompt's PART 3/PART 4A asked that a **detected Cloudflare challenge** trigger the
browser sequence (`curl_cffi → playwright → camoufox`) to obtain the robots.txt anyway. This was
**not implemented**, because it is challenge circumvention / WAF bypass:

- it contradicts the same prompt's PART 9 ("Never introduce ... Cloudflare challenge
  circumvention, WAF bypass ... If a challenge remains, report it accurately");
- it contradicts the project's non-negotiable rule in `CLAUDE.md` ("When a challenge or an
  explicit refusal is detected, the orchestrator **stops** ... escalate on `TIMEOUT`,
  `CONNECTION_FAILURE` and `TLS_FAILURE` only");
- it is enforced against: `tests/unit/test_escalation.py` (CF-31) asserts that after a refusal
  escalation is impossible, over the whole status enum and on the ladder.

`curl_cffi` runs one fixed documented profile as a compatibility client for no-answer cases, not
as a response to a challenge; the browsers pass through the same leash. Using any of them
*because* a challenge was seen would make the ladder a retry loop that tries harder when the
server says no — the one thing this system does not do. A challenge is therefore recorded and
reported, never bypassed. This is a deliberate, documented departure, confirmed with the owner.

## Consequences

- The user experience is: enter/upload → review → Start. No method configuration.
- On a protected origin the platform stops at the challenge and reports it; it looks *less*
  successful than a bypassing tool, which is correct behaviour.
- All four adapters remain implemented, availability-checked and individually testable; Camoufox
  still launches only by its configured executable path (ADR 0031).
- The per-origin Retrieval tab and the run page show the real execution: methods attempted, the
  one that answered, skipped methods with reasons, per-attempt timing, final status.
- The ADR 0029 override is still exercised by API/application tests, so the backend capability is
  not lost; it is simply not reachable from the UI.
