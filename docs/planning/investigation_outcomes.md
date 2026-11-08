# Investigation outcome contract

Accepted implementation boundary: temporary, de-identified portfolio records. This does not replace business-owner approval of a pilot outcome definition.

## Record and compare

- Start from a captured finding and an already recorded human action. Preserve both; an observation is a new immutable value linked to the exact action ordinal.
- Initially support only the canonical binary `defaulted` flag, using the same 0/1 validity rule as portfolio outcome metrics. Do not infer repayment, loan closure, cure, improvement or causal impact from a flag change.
- Require an original `transaction_id` that was unique in the original source, and exactly one matching transaction in the follow-up source. Do not fall back to customer ID, source row number, first duplicate or fuzzy matching. Identical content is permitted for an explicitly attested unchanged observation; a hash alone does not prove source freshness.
- Require the reviewer to confirm that the identifier denotes the same record and that the flag definition is comparable in both sources. Capture their explicit outcome definition and follow-up source observation date. The observation date is attested, not inferred from a transaction date or upload time.
- Require a user-declared minimum follow-up window of 0–3650 calendar days after the linked action's UTC recorded date. Zero permits an explicitly same-day check; it does not establish long-term maturity. Reject future observation dates and windows that have not elapsed. Dates and definitions remain user attestations, not independently verified source guarantees.
- Reject invalid/missing binary values, missing/duplicate matches, and missing action references. Do not fabricate a zero or empty success. Each error explains what to correct.
- Capture the new source fingerprint, matching row number, privacy-filtered row snapshot and checksum, observed flag, original flag, observation date, window, linked action ordinal, definition, reason and capture time. Deduplicate an identical source/action/date/window/definition request; reject attempts to change its reason without a new observation.
- Source fingerprints cover normalized dataframe JSON (column/row order, ISO dates and 15-decimal float serialization), not original uploaded-file bytes. Preserve this distinction when comparing references from other ingestion or metric contracts.
- Keep all observations append-only, including after reopening or changing the active dataset. Do not rewrite an older comparison or risk flag. Bound a temporary investigation to 100 observations, the UI workspace to 100 observations total, and each privacy-filtered row snapshot to 64 KiB.

## Presentation and reports

The Investigations page offers a Follow-up outcomes tab with explicit unavailable states, a form, exact-value table and interactive comparison chart. Names are local labels. No connector, notification or durable storage is implied.

Include original evidence, action history and all observations in JSON downloads and an accessible investigation HTML report. Portfolio HTML/PDF reports may explicitly include an investigation appendix, labelled as snapshots from their own source versions; no assumption that their dataset fingerprints equal the current portfolio report. Escape all user-controlled values. Checksums identify values but do not establish independent authenticity or a signed audit trail.

## Acceptance

Exercise a representative finding → action → new source → matched observation → chart/table → report flow; verify maturity, duplicate/missing identity, binary validity, explicit attestation, monotonic capture time, idempotency, privacy, source changes, and report escaping. Temporary functionality does not close durable tenant authorization, concurrent edits, independently secured audit history, pilot outcome validation or operational acceptance.
