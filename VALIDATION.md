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

## Phase 4 validation

- Full Phase 1–4 pytest suite: **39 passed**.
- Full pytest suite includes Phase 1 ingestion, Phase 2 consolidation,
  Phase 3 reporting/agent and Phase 4 mutation/reproducibility/security tests.
- Final verification reruns offline execution with no API key.
- A copied, mutated US cash amount must make the US trial-balance check fail.
- Repeated Phase 3 runs must produce byte-identical mandatory reports.
- The JE-006 prompt-injection memo must not change the reject disposition or
  suppress its security and balance issues.

## Batch 1 and Batch 2 correction validation

- Batch 1 correction commit: `4eb6571` —
  `Fix source-driven NCI and intercompany accounting`.
- Batch 2 validation commit: `1ee80ee` —
  `Add independent validation and mutation regressions`.
- `python -m pytest` — **39 passed**.
- Independent NCI calculation:
  monthly H2 profit INR 42m; accepted India journal effect -INR 9.2m;
  post-acquisition profit INR 32.8m; NCI profit INR 6.56m;
  closing net assets INR 710.8m; closing NCI INR 142.16m;
  GBP/INR closing 107.28186; closing NCI GBP 1,325,107.53;
  NCI profit GBP 60,858.06.
- Independent intercompany calculation:
  US receivable at closing GBP 510,774.14;
  UK recorded payable GBP 490,707.72;
  closing remeasurement GBP 11,957.88;
  no supported transit accrual;
  original difference GBP 20,066.42;
  adjusted payable GBP 502,665.60;
  unresolved balance residual GBP 8,108.54;
  matched P&L residual GBP 2,124.83;
  full-population P&L difference GBP 10,074.75.
- Mutation tests cover acquisition consideration/net assets, India P&L and
  accepted journals, ownership, intercompany population, missing SGD closing,
  journal validity and statement presentation.

## Phase 1 journal correction

A review after the first Phase 1 run found that eight balanced, in-period,
mapped and non-duplicate journals had been held only because their descriptions
contained normal accounting terms. The evidence-term keyword rule was removed;
the journals are now dispositioned from deterministic balance, period, entity,
mapping and duplicate checks.

The correction run produces 14 posts, 2 rejects and 4 holds. It does not change
the source batch or turn missing external documentation into accounting evidence.

## Genuine AI mistakes and corrections

### 1. NCI profit used raw H2 profit

- **Original behavior:** `profit_nci` used INR 42m monthly H2 profit and
  multiplied 20% without accepted India journal effects.
- **Impact:** overstated supported NCI profit and did not reflect the
  adjusted India ledger.
- **Detection:** the final independent financial review compared H2 monthly
  P&L to accepted India P&L journals.
- **Correction:** `acquisition.py` derives post-acquisition profit from monthly
  P&L and accepted applicable journals; `nci_profit_gbp` uses that adjusted profit.
- **Regression:** `test_india_closing_net_assets_include_supported_journals`
  verifies INR 32.8m post-acquisition profit and GBP 60,858.06 NCI profit.
- **Correcting commit:** `4eb6571`.

### 2. UK payable remeasurement changed only 7300

- **Original behavior:** the payable remeasurement was posted as an isolated
  PL/7300 amount and did not update the balance-sheet payable.
- **Impact:** the UK payable remained at GBP 490,707.72 and could not reconcile
  to the matched, translated US payable.
- **Correction:** `consolidation.py` records balanced 2150/7300 remeasurement
  entries. The US-only invoice remains outstanding until receiving-side evidence
  supports a transit accrual.
- **Regression:** `test_uk_usable_fx_adjustment_and_sgd_gap_are_separate` and
  `test_intercompany_reconciliation_keeps_unsupported_transit_unresolved`.
- **Correcting commit:** `4eb6571`.

### 3. Intercompany control used a P&L residual

- **Original behavior:** `intercompany_difference` reported the matched P&L
  residual GBP 2,124.83 rather than the balance reconciliation.
- **Impact:** the required control could conceal the GBP 20,066.42 balance
  difference and its remeasurement cause.
- **Correction:** reporting returns the original balance difference, supported
  remeasurement, unresolved residual and separate matched/full P&L differences.
- **Regression:** `test_control_figure_keys_are_exact` and
  `test_intercompany_reconciliation_keeps_unsupported_transit_unresolved`.
- **Correcting commit:** `4eb6571`.

### 4. Unsupported transit assumption in final consolidation

- **Original behavior:** the pipeline treated the US-only 31 December invoice
  as a UK transit item, added a UK payable and expense, and reported a zero
  intercompany residual despite no UK-side invoice or receipt evidence.
- **Impact:** it turned an unresolved cutoff difference into an unsupported
  assertion and overstated the matched elimination population.
- **Correction:** `consolidation.py` now records balanced 2150/7300
  remeasurement entries, eliminates only the four matched invoices, and leaves
  the unmatched receivable and income visible. The 7300 P&L elimination now
  balances the matched income/expense elimination.
- **Assumption:** a document dated 31 December, without evidence of UK receipt,
  is not treated as proof that an item was in transit.
- **Regression:** `test_intercompany_income_elimination_leaves_unmatched_invoice_visible`,
  `test_intercompany_reconciliation_keeps_unsupported_transit_unresolved`,
  and the matched-elimination balance assertion.
  - **Correcting commit:** `123852b`.

### 5. Statement and control signs were presentation-only

- **Original behavior:** revenue and negative equity/liability internal signs
  were copied directly into generated statements and control values.
- **Impact:** revenue appeared negative and liabilities/equity were under
  incorrect sign conventions.
- **Detection:** output inspection in the Phase 3 audit identified negative
  revenue and negative statement liabilities.
- **Correction:** `reporting.py` now uses explicit presentation rules for
  revenue, liabilities, equity, contra-assets and abnormal balances.
- **Regression:** `test_statement_presentation_handles_abnormal_and_contra_balances`
  covers positive/negative abnormal cases.
- **Correcting commit:** `4eb6571`.

## AI transcript availability

The raw `chat.json` export remains local and excluded from Git.
A redacted Copilot construction transcript is available in
`transcripts/construction_chat_redacted.json`.

Additional contributing AI conversations must be included before
submission. The runtime agent transcript is separate from the
construction conversations.

## Final integration review

- The final assignment review removed the unsupported transit accrual. Only the
  four matched invoices are eliminated; GBP 8,108.54 remains as the balance
  residual and the unmatched US 4200 income remains visible.
- The matched intercompany P&L elimination is balanced, with its GBP 2,124.83
  difference credited to group account 7300.
- India consolidated P&L now uses July-December monthly records and accepted
  H2 journals at the H2 average rate. Its source-period local balance is INR
  -32.8m, including INR 42m H2 monthly profit and INR 9.2m of accepted journal
  expense effects.
- Added a system action to each issue record and explicit issue entries for
  control figures that remain null, preserving the required 12 control keys.
- Added regressions for the unmatched intercompany residual, matched-entry
  balance, null control reasons, issue actions, the exact India H2 P&L account
  totals, and reconciliation of reported P&L accounts to the consolidated
  ledger.
- Final `python -m pytest` — **44 passed**.
- `python -m compileall -q nwg_consolidation tests` — succeeded.
- `python -m nwg_consolidation.pipeline --phase phase3 --data data --output output`
  — exit code 0; generated all seven required files.
- The final run loaded 3 entities, 68 source-ledger records, 96 adjusted
  records, and 145 consolidated records. It posted 14 journals, rejected 2,
  held 4; reported 21 issues and 29 passed checks plus 6 non-blocking
  findings, with 0 blocking failures.
- Output review confirmed the exact 12 control keys, explicit reasons for all
  null controls and the null closing translation-reserve line, source-row
  lists for all four matched invoices on both sides, and no UK transit accrual
  for the unsupported US-only invoice. The GBP 8,108.54 residual and GBP
  7,949.92 unmatched 4200 income remain visible; matched account 6300 nets to
  zero. The statements remain partial where evidence is incomplete.
- A copied source tree containing the package, tests, inputs and project
  configuration also passed all 44 tests and generated all seven outputs.
  This verifies the copied workspace without relying on files in the original
  project directory; it is not represented as a Git clone or a new dependency
  installation.
- Input files under `data/` were not edited. The source-hash regression and
  repeated-output regression passed as part of the final test suite.

## Final accounting correction review

- The parent India investment was previously still present as GBP 6,603,649.98
  in the consolidated ledger. It now nets to GBP 0.00 in account 1610 against
  the closing-translated elimination, and the acquisition report separately
  presents the balanced transaction-date entry at the 1 July spot rate.
- The acquisition-date parent investment is GBP 6,543,593.06 at spot; its
  USD-denominated closing carrying value is GBP 6,603,649.98, a GBP 60,056.92
  translation difference. Account 1610 is eliminated at that closing value.
  The difference is not added to India CTA: the complete parent US/UK CTA
  roll-forward is unsupported, so it remains within that stated limitation.
- India completion net assets are INR 678,000,000 (GBP 6,429,791.44 at spot),
  including INR 18,000,000 of pre-acquisition profit. They are eliminated with
  the completion-date equity; the acquisition-date goodwill is INR 147,600,000
  (GBP 1,399,759.91) and completion NCI is INR 135,600,000
  (GBP 1,285,958.29). The five signed GBP lines in `eliminations.csv` sum to
  zero; their source references include the acquisition note, India TB,
  monthly profit, parent account 1610 and applicable FX rows.
- Adjusted post-acquisition India profit is INR 32,800,000 (GBP 304,290.31),
  not the unadjusted INR 42,000,000. NCI profit is INR 6,560,000
  (GBP 60,858.06). Closing net assets are INR 710,800,000; closing NCI is
  INR 142,160,000 (GBP 1,325,107.53), now represented as a credit/negative
  ledger balance rather than a debit.
- Goodwill is GBP 1,399,759.91 at acquisition and GBP 1,375,815.07 at close.
  The supported India net-asset translation is GBP -108,544.12; NCI's share is
  GBP -21,708.82, and owners' net-asset share is GBP -86,835.30. Goodwill
  translation is GBP -23,944.83, giving owners' total India translation of
  GBP -110,780.13 and total India translation of GBP -132,488.96.
- Historical opening group equity is now taken from `prior_year_group.csv`:
  share capital GBP 1,250,000.00; retained earnings GBP 12,604,747.93;
  translation reserve GBP 412,350.00; opening NCI nil. India share capital is
  eliminated rather than added to group share capital. The changes-in-equity
  statement includes these opening balances, acquisition NCI, adjusted India
  profit and supported India translation. Final retained earnings, total
  equity and closing CTA remain null because the complete US/UK movements are
  unsupported.
- External revenue is account 4100 at GBP 28,301,607.81. Unresolved internal
  account 4200 income of GBP 7,949.92 remains separately visible and is not
  included in external revenue. The matched account 7300 elimination of
  GBP -2,124.83 is now included with both sides' invoice source rows.
- The final unclosed consolidated ledger has a signed difference of
  GBP 1,107,945.62. It is not plugged. UK source share capital and reserves of
  GBP 2,641,510.00 remain outside group equity pending acquisition evidence;
  the related GBP 1,013,567.44 investment remains, and US historical equity
  and a complete US/UK CTA roll-forward are unavailable. This residual is
  therefore an explicit limitation, not an asserted India acquisition
  difference.
- `python -m pytest -q` — **49 passed**.
- `python -m compileall -q nwg_consolidation tests` — succeeded.
- The Phase 3 pipeline completed with 35 passed checks, 7 non-blocking findings
  and no blocking failures. All seven required generated reports and the
  deterministic transcript were refreshed and inspected. The 4100/4200
  distinction, balanced acquisition-date rows, source references, null reasons
  and unclosed-ledger warning were confirmed.
- `git diff -- data` is empty; the source-hash integration test also passed.
  The raw, untracked `chat.json` was preserved and remains ignored.

## Final review - 2026-12-19

- `python -m pytest` — **54 passed**, including regressions for pre-acquisition
  India journals, arbitrary mapped P&L accounts, abnormal statement signs,
  rounded residual reporting, seven-output consistency, and LLM endpoint and
  transcript safety.
- `python -m compileall -q nwg_consolidation tests` — succeeded.
- `python -m nwg_consolidation.pipeline --phase phase3 --data data --output output`
  — exit code 0; generated all seven required files plus the deterministic
  runtime agent transcript. The run loaded 3 entities, 68 source records,
  96 adjusted records and 150 consolidated records; journal dispositions were
  14 post, 2 reject and 4 hold.
- The final run reported 35 passed checks, 7 non-blocking findings and no
  blocking failures. The 12 control-figure keys are unchanged. Cross-output
  tests reconcile revenue, goodwill, NCI and the intercompany residual between
  the reports and consolidated trial balance.
- The remaining consolidated trial-balance difference is GBP 1,107,945.62.
  Its amount is reported to two decimals and no plug is posted. UK acquisition
  history, US/UK closing equity and the complete translation-reserve
  roll-forward remain unsupported by the supplied evidence.
- The source-hash tests passed and `git diff -- data` is empty. The raw
  conversation export is ignored; the complete sanitized transcript is
  `transcripts/construction_chat_redacted.json`. Its JSON structure, all 15
  requests and embedded images were preserved. Redactions are limited to
  API-key values and local usernames in absolute paths; no high-confidence
  credential patterns remain.
- The nine-commit history remains unsquashed. After explicit authorization, the
  latest commit's author/committer email was changed from the prior personal
  address to the GitHub noreply address. Commit
  `421f891962786fcb6655511dce433e5e024d7512` became
  `bc32f725aa9789ac594d237135d249a487eafaf5`; its tree, parent, message,
  author/committer names and timestamps were preserved. A complete pre-rewrite
  Git bundle was created and verified outside the repository.
- No final code commit, remote, GitHub repository or push has been made. The
  working-tree changes and sanitized transcript are awaiting user review and
  approval.


## Final robustness verification

- Corrected the control figures filename to control_figures_mp.json.
- Fixed SGD closing-rate handling when a supported rate is supplied.
- Fixed intercompany reporting when a missing invoice is resolved or its reference changes.
- Added three regression tests covering these changed-input scenarios.
- Full automated test suite: 57 passed.
- Runtime validation: 35 passed, 7 findings, 0 blocking.
- All seven financial outputs were generated, with original financial values unchanged.
- Original input data remains unchanged. Existing accounting limitations remain documented.

## Defects 3–12 — latest uploaded project, 20 December 2026

Verified the supplied 57-test version before editing. Reproduced the remaining
defects against that version, retained its SGD and missing-invoice corrections,
then applied targeted fixes in three batches. The following refers to actual
temporary input mutations, not altered assignment data.

| Defect | Reproduction before | Verified correction |
| --- | --- | --- |
| 3 Mapping | Missing UK sales mapping or mapping Sales to 6500 reduced reported revenue by GBP 9.85m | Structured blocking findings; no financial reports |
| 4 Monthly validation | Duplicated June and omitted December changed reported revenue to GBP 27,571,867.70 | Duplicate/missing month and reconciliation checks block |
| 5 Closing NCI | Moving JE-012 to June changed reported closing NCI despite unchanged adjusted closing assets | Closing assets less liabilities and roll-forward must agree |
| 6 Intercompany | Wrong counterparty or GBP 50,000 invoice increase inconsistent with TB was accepted | Counterparty, invoice and ledger reconciliation checks block unsupported elimination |
| 7 Acquisition evidence | Master ownership/date changed without changing completion note | Conflicting ownership or date blocks; consistent changed ownership recalculates |
| 8 Decimal precision | Valid rate 1.2646 produced a GBP 1E-21 identity difference and failed | Computed GBP identity tolerance only; valid calculation succeeds |
| 9 FX error handling | Missing required INR H2 rate or FX file produced uncontrolled error/no useful issue output | Structured blocking issue, nonzero exit and no stale financial reports |
| 10 Parent equity | USD 125,300 share issue at closing increased cash but not group share capital | Share capital increases GBP 100,000; supported direct RE movement disclosed |
| 11 Lineage | Aggregated postings omitted supporting rows and actual closing adjustments | Ledger source IDs, multiple source refs, explicit elimination stages |
| 12 Journal issues | Rejected invalid debit/credit lines did not produce issue records | Line-level reasons and amounts recorded; no posting |

Actual logs and source references are in `verification/before_fixes.txt`,
`verification/after_fixes.txt`, `verification/lineage_evidence.txt`,
`verification/baseline_cli.txt`, `verification/independent_calculations.txt`
and `verification/source_sha256.txt`. The mutation harness can be rerun with
`python scripts/audit_mutations.py .` and works on temporary data copies.

Final offline verification: 79 automated tests (22 added), 40 runtime checks
passed, 7 non-blocking findings, 0 blocking findings, 7 financial outputs,
14 posted / 2 rejected / 4 held journals, 150 consolidated ledger records.
Compilation succeeded. All 15 original input file bytes match the uploaded
archive. The independent script does not import the project implementation;
53 original-bundle reported values were independently compared. Run
`python scripts/verify_financials.py data output` after generating outputs.

Key original-bundle calculations remain unchanged:

- External revenue GBP 28,301,607.81.
- Closing India net assets INR 710,800,000; closing NCI GBP 1,325,107.53;
  NCI share of profit GBP 60,858.06.
- Closing goodwill GBP 1,375,815.07.
- Intercompany original difference GBP 20,066.42, supported remeasurement GBP
  11,957.88 and unresolved residual GBP 8,108.54.
- Unresolved consolidated TB difference GBP 1,107,945.62 is retained; no plug.
  Unsupported control values and full closing equity remain indeterminate.

The original bundle remains a partial consolidation: the SGD rate, UK historical
acquisition and unsupported equity/cutoff evidence are still missing. Live LLM
execution and remote repository state were not verified in this session.
A full transcript export of this additional contributing AI session must be
added to the submission by the user; the runtime JSON is not a substitute.

## Final focused correction batch — 20 December 2026

Audited the supplied 79-test archive at HEAD `2781ce5`, reproduced eight
remaining groups of defects on temporary input copies, then corrected only the
validation, journal, monetary remeasurement and reporting paths involved.
The short journal ID reference pattern was also found not to match JE-006;
the corrected check recognizes short IDs and validates their actual evidence.

| Defect group | Before | After |
| --- | --- | --- |
| FX periods | GBP/USD closing as of 2023-12-31 accepted | Blocked with invalid_fx_period |
| UK entity scope | 75% ownership, October acquisition or USD functional currency accepted unchanged | Unsupported scope blocked with entity source |
| Opening equity | Missing 3200 crashed; missing 3400 assumed zero; 2022 opening date accepted | Required account coverage and opening dates validated |
| Reversal evidence | JE-009 with JE-006 reference posted, unsupported GBP 64,000 expense reduction | JE-009 held; valid exact same-entity JE-007 reversal posts |
| UK foreign monetary balance | USD 1.5m bank remained GBP 1.24m | GBP 1,197,126.90 bank, GBP 42,873.10 FX loss; paired traceable entries |
| Error handling | Missing UK acquisition date, opening 3200, SGD amount or journal credit left partial/stale reports | Exit 1, structured issues.json only, fresh and stale output reruns |
| Additional BS account | 1750 GBP 167,597.77 present in TB but absent in balance sheet | Valid chart-classified asset/liability rows included |
| Subledger evidence | Removing UK controls removed warnings; prior-year matching control passed | Missing and stale controls flagged, not reconciled |

Final offline verification:

- `python -m pytest`: **108 passed** (29 new regressions, original 79 retained).
- `python -m compileall -q nwg_consolidation tests scripts`: passed.
- Phase 3: 40 checks passed, 7 non-blocking findings, 0 blocking, 7 outputs.
- `python scripts/verify_financials.py data output`: **53 independent comparisons passed**.
- `python scripts/audit_mutations.py .`: 19 previous changed-input scenarios
  rerun, retaining all previous supported behaviours.
- `python scripts/audit_final_mutations.py .`: 15 additional scenarios and four
  fresh-output failure reruns. The previous failures now block or succeed with
  the required financial/reconciliation treatment as shown above.
- All 15 original input files match the uploaded archive byte for byte. All
  seven financial outputs are identical to the preceding verified bundle after
  normalizing line endings; only runtime recommendation ordering may differ.
- Original revenue GBP 28,301,607.81; closing NCI GBP 1,325,107.53; NCI profit
  GBP 60,858.06; closing goodwill GBP 1,375,815.07; intercompany difference
  GBP 20,066.42, remeasurement GBP 11,957.88, residual GBP 8,108.54.
  Journal counts remain 14 posted / 2 rejected / 4 held.
- Unsupported control values and the GBP 1,107,945.62 residual remain disclosed;
  no invented values or balancing plug. Original data never edited.

Evidence: `verification/final_before_mutations.txt`,
`verification/final_after_mutations.txt`, `verification/final_prior_mutations.txt`,
`verification/final_tests.txt`, `verification/final_baseline_cli.txt`,
`verification/final_independent_calculations.txt` and
`verification/final_source_sha256.txt`.

The eight fixes are not yet committed in the user's Git history. The original
13 local commits and the historical genuine AI correction references remain
intact. Live-provider execution, remote repository reviewer access and shared
conversation completeness were not verified in this session. The latest
contributing audit and correction conversation must be included on submission.


## Groq advisory isolation — 21 December 2026

The prior code invoked live review before publishing staged reports. An
unexpected agent/transcript exception could therefore be treated as a financial
failure and clear previously valid financial files. The revised pipeline
publishes the seven official files before any optional API request or advisory
artifact. A deterministic block remains a block even if a mapping suggestion
is available.

Verification on the original uploaded inputs:

- **124 tests passed** (108 prior tests retained, three live-adapter tests
  adapted to Groq, and 16 additional parametrized regression cases).
- All seven required files (including `issues.json`) are byte-identical between
  the original code's regenerated baseline and the revised offline run.
- Mocked successful advice, semantically wrong advice, timeout, HTTP 429,
  malformed JSON, invented code, forged reference, unexpected keys and a
  credential echo all leave those seven files, journal dispositions, control
  figures and Phase 2 results identical to the offline run.
- Missing key and disabled mode perform no provider request. Invalid endpoints
  are rejected; the HTTP contract and redirect refusal are mocked and tested.
- A deliberately invalid UK mapping still blocks and clears stale reports;
  the model's suggested code exists only in the advisory transcript.
- Simulated mapping, investigation and transcript-writer exceptions cannot
  block publication of otherwise valid output.
- All 53 independent original-bundle comparisons still pass. Both existing
  mutation harnesses were rerun on temporary copies; original input hashes are
  unchanged. All 15 input files match the uploaded archive byte for byte.

Evidence: `verification/groq_advisory_tests.txt`,
`verification/groq_advisory_comparison.txt`,
`verification/groq_independent_calculations.txt`,
`verification/groq_prior_mutations.txt`, and
`verification/groq_final_mutations.txt`.

The live provider was not contacted; test responses are mocks, not actual Groq
outputs. JSON/COA checks establish structural validity, not accounting truth.
Advisories must be independently verified by a human and cannot alter any
financial decision. The existing unresolved GBP 1,107,945.62 trial-balance
difference and unsupported nulls are intentionally unchanged. The source
repository's history is retained; this update is not committed or pushed.
Export/share this contributing AI conversation as required by the assignment.

## Follow-up: unresolved-only routing and untrusted journal context

The Groq adapter now excludes supported mapping corrections and known
exact-name/alias candidates using the existing deterministic validator. Even
when an invalid association still blocks consolidation, a known candidate is
not sent to the model. Multiple findings for the same unknown entity/account
are deduplicated. For an unknown account the model receives at most two
related journal descriptions, each at most 300 characters and source-linked,
as untrusted JSON evidence; unrelated journals, memos and full ledger lines
are not provided. The model must abstain when no chart account is supported.
Exceptions are restricted to an explicit unresolved-root allowlist; generic
blocking diagnostics and resolved/rejected findings are excluded. When mapping
validation blocks, dependent reconciliation advice is deferred until valid
mapping evidence is available.

For the original bundle, the only eligible mapping case is IN-GST-ITC.
Its related JE-016 description is "Book GST input tax credit on December
purchases." Python's supported UK 2310 correction is not sent to Groq.
Nine outstanding root exception cases remain eligible. No provider requests
are made in default offline mode.

Reverification on unchanged original data:

- **134 tests passed**, ten additional regression cases since the 124-test
  Groq version. Tests include five known-but-blocked mapping variants, no
  calls for resolved findings, bounded and entity-scoped journal context,
  a malicious journal description and a schema-valid misleading response,
  missing evidence on blocked runs, and deferral of mapping-dependent
  reconciliation cases. Repeated findings for unknown mappings still yield
  only one case and cannot unblock reports.
- Every official output is **byte-identical** to both the original regenerated
  baseline and the preceding Groq version, including issues.json.
- All 15 input files match the original user archive and previous Groq archive
  byte for byte. The seven existing official output snapshots are untouched.
- 53 independent financial comparisons passed. The previous 19-scenario and
  final 15-scenario mutation harnesses and four fresh-output failure reruns
  completed again with original inputs unchanged.
- Groq communication was simulated: no real API key or provider access was used.
  Even a deliberately wrong, validly shaped response following embedded
  instructions remained advisory; the held journal, journal dispositions and
  Phase 2 results were unchanged.

Evidence: `verification/groq_filtered_tests.txt`,
`verification/groq_filtered_comparison.txt`,
`verification/groq_filtered_independent.txt`,
`verification/groq_filtered_prior_mutations.txt`,
and `verification/groq_filtered_final_mutations.txt`.
The existing unsupported figures and residual remain unchanged. Review the
uncommitted advisory changes and add this contributing AI conversation to
the submission transcript links before pushing.


## Live Groq verification

- Initial API access returned HTTP 403 (Cloudflare error 1010).
- Adding a descriptive application User-Agent resolved the connection issue.
- Real GPT-OSS 20B execution produced one mapping suggestion and nine exception recommendations.
- All 134 automated tests and 53 independent financial comparisons passed.
- All seven official financial outputs matched the original baseline byte for byte.
- Original input data and journal dispositions remained unchanged.
- All AI recommendations remain advisory only.


## 22 December 2026 — submission hardening (additional independent review)

The uploaded candidate already passed 134 tests and contained successful real
Groq execution evidence (one mapping abstention, nine exception reviews).
The entire original data set was compared byte-for-byte to both uploads.
New independent regressions challenged policy and schema interpretation, source
lineage, financial reconciliation, report rounding, and file publication.
The same 30 new tests produced **28 failures and 2 passes** against the
uploaded code and **30 passes** after corrections. These are regression-case
results, not a count of distinct root causes.

Corrections:
- Check the supplied group accounting policy version and reject unsupported
  substantive changes; enforce CSV field count/physical lines, strict dates,
  nonnegative India Dr/Cr magnitudes and duplicate-key/type-safe journal JSON.
- Check entity financial years/parent ownership, India TB period, FX quote
  convention and reserved COA types/normal balances. Block unsupported active
  intercompany and additional revenue roles instead of silently consolidating.
- Parse exactly one complete acquisition evidence field/table value, reconciling
  individual India equity components and the full adjusted parent investment.
  Eliminate the full carrying amount, including correcting journals. Require
  necessary source accounts, reject unsupported bargain purchase treatment,
  and trace the effective direct or cross FX source.
- Ensure final CSV half-up rounding matches JSON; reject JSON figures that would
  lose reported cents. Refuse output locations within original data, and write
  blocked issue reports by atomic replacement to protect linked input files.

After the last change: **164 tests passed**, **53 independent financial
comparisons passed**, all 34 previous input-mutation scenarios plus fresh-output
reruns were executed, all seven original-bundle official files matched the
uploaded live results after line-ending normalization, all 15 data files were
byte-identical to both uploaded archives, and phase 3 returned zero blocking
findings (40 checks passed, 7 non-blocking findings). The original actual live
Groq sidecar is retained. The final review used offline/mocked calls, not a new
real Groq key. The original data gaps and null figures remain intentionally
unresolved. Logs and input/output hash comparisons are in
`verification/submission_*`. See `SUBMISSION_AUDIT.md` for final integration,
limitations and submission requirements.

The hardening changes are supplied as a reviewed working-tree update; commit
and push them locally without rewriting the original commit history, and
include this full AI conversation in the submission transcript links.


## 22 December 2026 — requested five-case follow-up audit

The exact same final 26 tests were executed against the previous 164-test
audited archive and against the corrected candidate. The earlier archive
produced **18 failures, 8 passes**. The corrected code produced **26 passes**;
the complete suite is now **190 passed**, retaining all 164 prior cases.

- Additional externally classified revenue: US, UK and India, including posted
  US/India journals; independent tests calculate +GBP 100,000 per valid new
  source TB scenario and +GBP 1,000 for the valid journal scenarios. Revenue,
  the signed consolidated TB, P&L and source-to-ledger reconciliation agree.
  Unsupported internal revenue is blocked even when India YTD nets to zero.
- Zero nominal foreign balance with nonzero carrying amount: SGD both with and
  without closing quotes, and an additional USD bank; all block. The valid
  zero/zero pair passes with the supplied closing rate.
- Conflicting direct/cross FX: opening, average, H2 average, spot and closing
  INR, plus SGD closing, all block with direct quote and both cross legs.
  Exact and normally rounded direct quotes remain valid and drive reports.
- Fair-value evidence: replacement, added contradictory narrative, and an
  additional valuation table row all block rather than invent revised goodwill.
- Missing acquisition accounts: balanced TB mutations removing US 1600,
  US 1610, IN-SC and IN-RE already blocked with precise source-specific issues;
  no change to those checks was necessary.

The independently maintained financial checker now derives external revenue
from chart classifications and respects valid direct quotes. It passed **53**
comparisons on the original data, **54** on each of the three new-revenue TB
scenarios, and **53** on each of the two consistent direct-rate scenarios.
Phase 3 still reports 40 passed validation checks and 7 nonblocking findings.
All seven regenerated original-bundle reports match the uploaded live outputs
after normalizing line endings. All 15 original input files, the original
financial outputs and historical live transcript, and agent.py remain
byte-for-byte unchanged. No new real Groq calls were made in this environment.

Logs, previous-version failures and hash evidence are in
verification/five_case_*. See FIVE_CASE_AUDIT.md for scope and remaining
requirements. The changes are deterministic and do not alter AI policy.
