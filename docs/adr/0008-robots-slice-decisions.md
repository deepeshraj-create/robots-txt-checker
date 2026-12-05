# 0008 — Decisions taken while building the robots.txt slice

Date: 2026-12-05
Status: Accepted
Stage: 5a

## Context

Stage 5a built the thin slice end to end: URL → normalise → origin → HTTP
adapter → validate → parse → match → persist → JSON report → CLI. Seven
decisions came up that are not obvious from the brief and that later stages
would otherwise relitigate or, worse, silently reverse. Each is recorded here
with the reasoning and the cost, because each one has a defensible alternative.

Three of them were forced by a defect the work exposed, and those are marked.

---

## 1. One percent-encoding regime, in one module (closes AUDIT R-05)

**Decision.** `domain/urls/normalization.py` owns every percent-encoding
decision: `normalize_url` for input, `percent_encoded_target` for the path a
rule is matched against, and `normalize_rule_pattern` for the pattern itself.
Nothing else normalises a URL or a pattern.

**Why.** The legacy system normalised in two places — `analyze.js` for display
and `parser.js` for matching — and they disagreed, which is AUDIT R-05. The
disagreement is not cosmetic: it decides whether a rule matches. RFC 9309
§2.2.2 compares the percent-encoded path, so there is exactly one correct
comparison form and two implementations of it is one too many.

**Cost.** `normalize_rule_pattern` and `percent_encoded_target` differ in two
ways, and the difference has to be understood rather than tidied away:

- A pattern may reach across the `?`, because `Disallow: /*?sort=` is a real
  and useful rule, so `?` stays literal in a pattern. A path and its query are
  normalised separately and rejoined, so the `?` there is a separator.
- A trailing `$` is an anchor, not a character, so it is held back before
  encoding and reattached after.

**Defect this closed.** `Disallow: /*?sort=` matched nothing at all: the
pattern's `?` was being encoded to `%3F` while the target kept a literal `?`
at the join. Found by a unit test written against the rule's documented
meaning, not by reading the code.

---

## 2. A declined or challenged origin is `UNKNOWN`, not `FULL_ALLOW`

**Decision.** `effective_policy` maps 401, 403, 407, 429 and 451 to
`EffectivePolicyStatus.UNKNOWN`. A 404 or 410 maps to `FULL_ALLOW`, and 5xx to
`FULL_DISALLOW`.

**Why.** RFC 9309 §2.3.1.3 says a crawler *may* treat an unavailable
robots.txt as unrestricted. "May" is permission, not instruction, and the
inference is only sound when the absence is *informative*. A 404 says the file
is not there. A 403 says the server declined to answer — which is evidence of
a restriction, not of its absence — and a 429 says ask later. Reading either as
"crawl everything" converts a refusal into consent.

**Cost.** This system reports `unknown` where a permissive reading would report
`full_allow`, so it looks less decisive than a tool that rounds up. That is the
intended trade: an unreadable robots.txt is never reported as permission to
crawl (CLAUDE.md), and `docs/LIMITATIONS.md` records the narrowing explicitly
so nobody mistakes it for an RFC violation.

**Alternative rejected.** Following the RFC's "may" literally, with a flag to
tighten it. Rejected because the dangerous default would then be the default.

---

## 3. Duplicate groups are not merged at parse time

**Decision.** Two `User-agent: *` groups in one file stay two `UserAgentGroup`
records. Each records `merged_from`, naming the other groups that selection
will union with it, and the parse emits a `DUPLICATE_GROUP_MERGED` info
warning. The union happens in `select_group`, at match time.

**Why.** The parse is lossless: `to_text(parse_robots(raw)) == raw` byte for
byte, asserted as a Hypothesis property. Merging at parse time would make that
false, and losslessness is what lets a stored document be re-analysed by a
later parser version without refetching (ADR 0007). RFC 9309 §2.2.1 requires
the union when *selecting* a group, which is a matching concern, not a
representation one.

**Cost.** A reader of `ParseResult.groups` must not assume one group per token.
`merged_from` and the info warning are how the structure says so.

---

## 4. Strict UTF-8 is tried before the declared charset

**Decision.** `decode_robots_bytes` tries, in order: a BOM, strict UTF-8, the
declared charset, `charset-normalizer`, then latin-1 as a last resort that
cannot fail.

**Why — and the defect that forced it.** The obvious order is to believe the
`Content-Type` charset first. It is wrong, because a single-byte charset
decodes *any* byte sequence without error. A server sending genuine UTF-8 under
a template-default `charset=iso-8859-1` — common, because the default outlives
the content — produced mojibake, and because `iso-8859-1` never raises, nothing
reported a mismatch. Trying strict UTF-8 first makes the bytes the evidence and
the declaration a claim.

**Cost.** A genuine iso-8859-1 file whose bytes happen to be valid UTF-8 would
be decoded as UTF-8. Such a file is almost always pure ASCII, where the two
agree, so the risk is theoretical; `_name_for_utf8_body` keeps the declared
name for a pure-ASCII body precisely so that case reports no spurious mismatch.

---

## 5. `charset-normalizer` is used inside the domain

**Decision.** `domain/robots/decoding.py` imports `charset_normalizer`. The
layering rule forbids I/O and frameworks in the domain, not every third-party
library.

**Why.** Encoding detection is a pure function of bytes: no I/O, no clock, no
network, no global state. Pushing it into `infrastructure` would split the
decode across two layers and leave the domain unable to state the one thing a
report needs — which encoding was used, with what confidence. The alternative,
reimplementing detection in the domain, would be a worse detector maintained
here for a rule that was about side effects, not dependencies.

**Cost.** One dependency reachable from the domain. The import-linter contract
that bans crawling and HTML-parsing libraries still applies, and
`tests/nocrawl/` enforces it; this is a narrowing of the layering rule to its
actual purpose, written down here so it is not read as an exception anyone may
claim next time.

---

## 6. `UNPRIVILEGED_PORT_FLOOR`, and only with `allow_private`

**Decision.** The SSRF guard allows ports 80, 443, 8080 and 8443 always, and
additionally any port at or above 1024 when `allow_private_addresses` is set.
Privileged ports stay restricted to the four in both modes.

**Why — and the defect that forced it.** The guard refused the test fixture
server's ephemeral port, so nothing could be tested end to end against it: the
entire slice was unverifiable. Widening the port list unconditionally would
have been the easy fix and the wrong one — it is the port check that stops a
redirect reaching an internal service on a high port. Tying the widening to
`allow_private_addresses`, which `Settings` already refuses outside a test
environment and warns about at startup, keeps production behaviour unchanged.

**Cost.** Two switches now move together. The guard's error message says which
mode it is in and what that permits, so a refusal explains itself.

---

## 7. `HostResolutionError`, a distinguishable `SsrfBlockedError`

**Decision.** A host that does not resolve raises `HostResolutionError`
(`code = "host_resolution_failed"`), a subclass of `SsrfBlockedError`, and the
adapter maps it to `RetrievalStatus.DNS_FAILURE` rather than
`BLOCKED_BY_POLICY`.

**Why.** "We refused to reach this address" and "this name does not exist" are
different facts with different remedies — one is our policy, the other is the
operator's typo or a dead domain — and reporting a typo as a policy refusal
sends the reader looking in the wrong place. The subclass relationship is kept
so that any existing handler of `SsrfBlockedError` still catches it: nothing
becomes reachable that was not reachable before.

**Cost.** One more error type. It earns its place by changing what the report
says.

---

## Consequences

- `docs/LIMITATIONS.md` records decision 2 as a deliberate narrowing of RFC
  9309 §2.3.1.3, so it is not mistaken for a bug.
- Decision 1 means any future normalisation belongs in
  `domain/urls/normalization.py` or nowhere. A second regime is a regression,
  and the matcher tests pin the comparison form.
- Decision 3 means Stage 6's rule analysis reads groups through
  `select_group`, never by iterating `ParseResult.groups` directly.
- Decision 5 is a narrowing of the layering rule, not a licence: the domain
  still may not import `httpx`, `sqlalchemy`, `pathlib`, `socket` or `asyncio`,
  and `lint-imports` enforces it.
