# Requested five-case follow-up audit — 22 December 2026

## Result

The previous audited 164-test candidate was retested using the **same final 26
additional cases**. There were 18 failures and 8 passes. After fixes, all 26
pass and the complete 190-test suite passes. All tests use temporary source data
copies; deliberate changes do not affect the original bundle.

| Scenario | Actual end-to-end test outcome |
|---|---|
| New external revenue | US, UK, India new source revenue accounts and posted US/India journal cases pass; new external revenue appears as a positive P&L line and in group revenue with source reconciliation. Unsupported internal accounts, including zero-YTD India monthly activity, block. |
| Zero foreign amount with nonzero bank carrying amount | SGD with/without closing quote and USD bank cases block with invalid_transaction_amount; true zero/zero is valid. |
| Conflicting direct/cross FX | Five INR rate periods plus SGD closing conflicts block with references to both cross legs and direct quote. Exact/rounded consistent direct quotes pass. |
| Changed acquisition fair values | Replaced assumption, contradictory appended narrative and extra table row all block with acquisition_note.md evidence. |
| Missing required acquisition accounts | US 1600, US 1610, IN-SC, IN-RE removals all block even when their source TB is rebalanced. Existing checks were already sufficient. |

Valid new revenue scenarios (each independent temporary mutation):
- Original external revenue: GBP 28,301,607.81.
- Added GBP 100,000 of external revenue in the US, UK or India respectively:
  GBP 28,401,607.81 group external revenue; each passed 54 independently
  recalculated financial comparisons (including the new P&L account).
- New source-based US and India journal scenarios add GBP 1,000 of external
  revenue and post a balanced journal.
- Unresolved existing internal revenue account 4200 still has GBP 7,949.92
  shown separately and excluded from the external revenue control.

## Design boundaries

This source chart does not have a separate external indicator. The deterministic
rule is Revenue/PL excluding known intercompany account 4200 and group/local
account labels explicitly indicating internal, intercompany or related-party
activity. Such activity requires supported elimination evidence and may not be
automatically classified as external. The correctness of the financial source
classification itself remains the responsibility of the source data owner.

Direct GBP quotes take precedence in accordance with group policy, but redundant
same-period GBP/USD × USD/local rates must agree to the stated direct quote
precision. For example GBP/INR closing 107.281860 matches the cross product
1.2530 × 85.62; a quote of 107.28 is legitimate rounding, whereas 120.0000
is a conflict. A missing rate leg is not a contradiction; available direct rates
are used subject to existing period and rate validation.

The supplied acquisition note explicitly assumes no fair-value adjustments.
The prototype recognizes this note structure and blocks any novel acquisition
facts or valuation rows (including a contradiction after the original
no-adjustment sentence). Changed fair values are not estimated or silently
ignored, and are not automatically calculated; a reviewed valuation and full
accounting treatment for such a scenario would be required.

In blocked cases the output folder retains only issues.json (stale financial
files and the earlier advisory transcript are cleared). Source records and
amounts are not overwritten. The original partial group figures remain subject
to the previously disclosed unresolved evidence.

## Verification and evidence

- 190 automated tests passed, including all 164 previous cases.
- 53 independent original-bundle comparisons passed.
- 54 independent comparisons passed on each of three added-revenue TB cases.
- 53 comparisons passed on each of two valid direct-FX input cases.
- All three CLI phases passed; phase 3 had 40 passing runtime validations,
  7 nonblocking findings, 0 blocking findings.
- Both previous mutation harnesses were rerun.
- All 15 original source files match the earlier uploads byte-for-byte.
- All seven regenerated official reports match prior live reports after
  normalizing Windows/Linux line endings; original uploaded files remain intact.
- agent.py and the historical successful real Groq sidecar are unchanged.
  Existing mock/failure/isolation tests pass; no new live Groq key was accessed.

Evidence: verification/five_case_before.txt, verification/five_case_targeted.txt,
verification/five_case_full_tests.txt, verification/five_case_financials.txt,
verification/five_case_hashes.txt and the CLI/mutation logs.

The final local live Groq rerun, full AI transcript accessibility, Git commit/push
and reviewer-access verification are still pending. Retain the complete
conversation as required by the assignment.
