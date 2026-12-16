# Phase 1 validation record

This file records checks that have actually been run. The original source
inputs remain under `data/` and are not rewritten by the pipeline.

## Checks implemented

- Strict CSV header checks and exact decimal parsing.
- Source row / journal ID lineage and preservation of original row values.
- Debit-positive / credit-negative normalization.
- Raw trial-balance net checks by entity.
- India monthly P&L-to-TB comparison by ledger.
- UK/US/India trade subledger comparisons using mapped group accounts.
- Account-map validation and exact unique-name mapping correction tracking.
- Journal period, balance, line, mapping, duplicate, and review-risk checks.
- Atomic journal posting, adjusted-TB balance validation, and duplicate-posting
  prevention.
- SHA-256 comparison of all original data files in an integration test.

## Independent source checks

- Expected raw trial-balance balances: US USD 0.00; UK GBP 0.00; India INR 0.
- Expected India monthly-to-TB comparison: eight P&L ledger codes match.
- Expected UK trade-control exceptions: AR GBP 45,000 and AP GBP 45,000.
- Expected journal review: 20 dispositions; JE-006 rejected as unbalanced,
  JE-017 rejected as outside FY2024, JE-009 held for a missing reversal source,
  JE-014/JE-019 held as an exact duplicate cluster, and JE-016 held for an
  unmapped account. The eight evidence-described journals are posted after
  deterministic balance, period, entity, and account checks.

## Test execution

- `python -m pip install -e '.[test]'` — succeeded; Python 3.11.9 and pytest
  8.4.2.
- `python -m pytest` — **9 passed**.
- `python -m compileall -q nwg_consolidation tests` — succeeded.
- `python -m nwg_consolidation.pipeline --data data` — exit code 0; loaded
  3 entities and 68 source ledger records; produced 96 adjusted ledger records;
  journal counts were 14 post / 2 reject / 4 hold.
- Pipeline validations: all 3 raw trial balances, all 8 India monthly P&L
  comparisons, and all 3 adjusted trial balances passed. Two UK subledger
  exceptions remain explicit warnings (AR and AP each GBP 45,000); no
  corrective journal was made.
- The integration test compared SHA-256 hashes of every file in `data/` before
  and after pipeline execution; hashes were unchanged.

The initial test run caught an overly broad India monthly reconciliation that
compared balance-sheet accounts with no monthly P&L rows. The check was
narrowed to India P&L accounts, then the complete suite and CLI were rerun
successfully. The first run's failure was a test-code defect, not an input
correction; original data was never changed.

## Phase 2 validation

- `python -m pytest` — **17 passed** after the Phase 2 implementation.
- `python -m compileall -q nwg_consolidation tests` — succeeded.
- `python -m nwg_consolidation.pipeline --phase phase2 --data data` — exit
  code 0; produced 104 consolidated ledger records.
- Verified GBP/INR derived closing, H2 average and spot cross-rates.
- Verified India consideration ties to US account 1610 at the reported two-decimal
  amount and calculated goodwill of INR 147.6m.
- Verified supported India journals reduce closing net assets to INR 710.8m and
  produce provisional closing NCI of INR 142.16m.
- Verified the UK USD payable remeasurement, unmatched US invoice, matched
  intercompany eliminations and SGD missing-closing-rate issue.
- The Phase 2 run leaves UK historical investment elimination indeterminate.

## Phase 3 validation

- `python -m pytest` — **25 passed** after the live/offline agent integration.
- `python -m compileall -q nwg_consolidation tests` — succeeded.
- `python -m nwg_consolidation.pipeline --phase phase3 --data data --output output`
  — exit code 0; wrote all seven mandatory output files.
- The control file uses exactly the 12 appendix keys and marks indeterminate
  figures as `null`. The deterministic fallback agent supplied 15
  non-authorizing recommendations; no live LLM is required.
- A sign-convention review found that the initial `group_revenue` reporter used
  negative UK/India credit balances directly. It was corrected to positive
  revenue presentation and independently retested.
- The live agent is disabled by default. It requires `--live-llm` and an API
  key, sends only issue evidence, validates JSON against the subject issue,
  permits only hold/reject/review, retries malformed JSON once, and falls back
  to deterministic recommendations. Transcript output contains no API key.

## Phase 1 journal correction

A review after the first Phase 1 run found that eight balanced, in-period,
mapped and non-duplicate journals had been held only because their descriptions
contained normal accounting terms. The evidence-term keyword rule was removed;
the journals are now dispositioned from deterministic balance, period, entity,
mapping and duplicate checks.

The correction run produces 14 posts, 2 rejects and 4 holds. It does not change
the source batch or turn missing external documentation into accounting evidence.
