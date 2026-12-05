# 0010 — Diagnostic confidence, and the Cloudflare-managed robots.txt block

Date: 2026-12-05
Status: accepted
Stage: 6a

## Context

Stage 6 reimplements the Cloudflare Master Agent's 46 catalogued capabilities
(`docs/AUDIT.md` §5). Stage 6a builds the part of it that has no I/O at all: a
pure `domain/diagnostics/` core that takes an `Observation` — what a response
looked like — and returns what can be said about it.

Reading the legacy implementation (`cloudflare-master-agent/src/detector.js`,
`src/diagnostics/challenge.js`, `src/diagnostics/headers.js`) raised three
questions the port cannot dodge.

**1. What counts as proof that Cloudflare is in front of an origin?**
The legacy detector treats `server: cloudflare` as a positive identification
and reports it as such. Every signal available to a client, though, is a
response header, a cookie name or page text — all of them chosen by whoever is
answering. An origin can send `server: cloudflare` with nothing of the sort in
front of it; an nginx in front of Cloudflare can strip the header off a
response that did pass through it.

**2. What counts as proof of a challenge?**
The legacy code reaches `challenge_detected` from a 403, from challenge-looking
HTML, and from `cf-mitigated`, with no distinction between them. A 403 is also
what a plain firewall rule, an origin's own authorization check and a
misconfigured path return.

**3. A robots.txt may not be one document.** Cloudflare can prepend a managed
block of AI-crawler rules to an origin's own robots.txt. A reader asking "what
does this site allow?" gets a different answer from "what did this site's owner
say?". The legacy system has no notion of this at all
(`docs/PROGRESS.md` open issue 6); `ParseResult.cloudflare_managed_lines` was
reserved for it in Stage 4 and has been unused since.

## Options

### On confidence

- **(a) Port the legacy behaviour.** Treat a `server` header as identification.
  Comparable output to the old system, and the same overstatement.
- **(b) Grade the signals, keep `CONFIRMED` for the one unforgeable case.**
  Needs a judgement about which case that is.
- **(c) Grade the signals, and never reach `CONFIRMED` for a provider at all.**

### On the managed block

- **(d) Leave it alone**, report the union, as the legacy system does.
- **(e) Split on documented delimiter comments**, and guess a boundary when the
  end marker is missing (at the next blank line, or the next group).
- **(f) Split only when both markers are present**, and otherwise report the
  detection without locating the block.

## Decision

**(c) and (f).**

`Confidence.CONFIRMED` is never returned by provider detection. The reason is
in `domain/diagnostics/providers.py` as `WHY_NEVER_CONFIRMED`, and a test
asserts no entry in the signal table can produce it. `INDICATED` is the ceiling
for a provider, and the finding names the signal it rests on, so a reader can
weigh it themselves.

Challenge classification keeps one confirming signal: `cf-mitigated: challenge`
(`CONFIRMING_HEADER` / `CONFIRMING_VALUE`). It is a response header like any
other and so is forgeable too — but a forged one can only cause this system to
*stop*, which is the safe direction. Everything else is graded below it, and
the branch order in `_classify_one` *is* the discipline: the confirming header
first, then catalogued Cloudflare error codes, then gate-page text, then a bare
refusal status. A 403 alone yields `ChallengeClass.ACCESS_DENIED` at
`INDICATED`, never a challenge.

For the managed block, `split_managed_block` matches markers **inside a comment
line only** — a `User-agent:` line containing the marker string is a directive,
and reading it as a marker would drop a real rule from the analysis. With a
start marker and no end marker it reports `delimited=False`, leaves the file
whole, and records `managed_block_not_delimited` at `POSSIBLE`. A guessed
boundary would credit the site owner's own rules to their CDN, or the reverse;
both are worse than not splitting.

The marker strings themselves are recorded as unverified
(`MARKERS_ARE_UNVERIFIED`). They come from the documented shape of the feature.
No run of this system has reached a managed origin, and no managed block
appears anywhere in the legacy capture corpus
(`cloudflare-master-agent/data/robots/`, searched). A non-detection is
therefore no evidence either way.

## Consequences

- On protected origins this system reports less than the legacy one did: an
  `INDICATED` provider where the old output said Cloudflare flatly. That is the
  intended trade and it belongs in every report that shows a provider.
- `docs/AUDIT.md` CF-04 and CF-07 are covered by tests that assert the *opposite*
  of the legacy behaviour on confidence. `docs/REUSED_COMPONENTS.md` records
  both as reimplemented-with-a-departure, not ported.
- A real managed block, once one is observed, may show the markers to be wrong.
  The failure mode is a missed split, not a wrong one, and
  `docs/LIMITATIONS.md` carries the entry until a live observation removes it.
- `ParseResult.cloudflare_managed_lines` is still unwired. `split_managed_block`
  works on text and returns text, so either half goes through the real parser
  untouched; connecting the two is Stage 6e's reporting work.
- `ProviderName.AWS_WAF` and `ProviderName.KASADA` were added to the taxonomy,
  along with `ChallengeClass.UNSPECIFIED` for a refusal that is real but
  unclassifiable. All three reach the API immediately — the schemas project the
  enums themselves — so `docs/api/openapi.json` was regenerated;
  `test_committed_openapi_matches_the_code` caught it.
- Provider token matching reads *every* value of a header, not the first.
  `ResponseObservation.header_values` exists because a Stage 6a demonstration
  against real adapter output found `server` arriving twice, origin's first and
  `cloudflare` second, with CF-07 silently not firing. Constructed tests had all
  passed; see `test_a_second_server_header_is_read_too`.
