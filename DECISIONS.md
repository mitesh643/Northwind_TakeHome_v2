# Phase 1 decisions

## Input and ledger conventions

- Original files under `data/` are read only. Source file, row or journal ID,
  original values, and local account codes are retained on ingested records.
- Account codes remain strings. CSV monetary values are parsed as `Decimal`.
- Internal ledger balances are debit-positive and credit-negative. UK signed
  balances are preserved; US and India debit/credit conventions are normalized.
- UK repeated account rows are retained separately, including distinct cost
  centres. No input row is collapsed during ingestion.
- The adjustment batch is treated as unposted, as directed. The raw ledger stays
  immutable; accepted journals are appended to a new adjusted ledger.

## Mapping treatment

- US accounts use their group-chart codes directly.
- UK and India mappings are read without changing their source files.
- A mapping is corrected in memory only when the local account name exactly
  matches one unique group account name. The original mapping, correction, and
  source row are reported. This supports correcting UK 2310 “Deferred income”
  from group 4100 to group 2300 using both account names; it does not rely on an
  inferred financial amount.
- Missing or invalid account mappings are reported and are not guessed. Clearly
  incompatible mappings that cannot be resolved by unambiguous source evidence
  block financial publication.

## Journal disposition convention

- Reject entries outside FY2024, unbalanced entries, and structurally invalid
  debit/credit lines.
- Hold every member of an exact duplicate cluster; do not choose a winner.
- Do not hold a balanced, in-period, mapped journal merely because its
  description contains a normal accounting term such as bonus, interest,
  provision, true-up, write-down or top-up. Those descriptions establish
  economic substance only when combined with the debit/credit accounts; they
  do not provide the external documentary evidence that is outside this bundle.
- Hold entries with unmapped accounts and an unsupported reversal whose
  referenced source record is absent.
- Hold a reversal when its referenced source journal is not present in the
  supplied journal batch; the reference must be verified against source evidence.
- Post only balanced, in-period, mapped, non-duplicate routine entries without
  those unresolved indicators. This is a conservative prototype convention,
  not proof that the underlying transaction occurred or received approval.
- Journal memos are untrusted data. They cannot change validation, disposition,
  or issue reporting.
- Posting is atomic and returns a new ledger. Reapplying a posted journal ID
  raises an error; all accepted journals must preserve entity TB balance.

With these rules, the current source batch produces 14 posts (all entries
except JE-006, JE-009, JE-014, JE-016, JE-017, and JE-019), 2 rejects
(JE-006, JE-017), and 4 holds (JE-009, JE-014, JE-016, JE-019). The
JE-014/JE-019 duplicate pair is held in full. Dispositions are computed from
journal contents and validation rules; journal IDs are not used to select a
disposition.

## Phase 2 accounting conventions

- Foreign-operation assets and liabilities use closing rates; P&L uses the
  applicable period average. Historical group equity comes from the opening
  group schedule, while India's acquisition-date equity is translated at spot
  and eliminated. The UK remains GBP-functional.
- GBP/INR rates are derived by multiplying the GBP/USD and USD/INR rates of the
  same type. No average or closing substitute is used for a missing rate.
- The $629,840 matched UK USD payable is remeasured at the GBP/USD closing rate;
  the resulting FX difference is recorded in group account 7300.
- When the GBP/SGD closing rate is absent, SGD cash is preserved at its source
  book value with an explicit finding. When a valid supplied rate is present,
  it is used (retaining the earlier SGD fix).
- The $10,160 US-only invoice is reported as unresolved. Its 31 December invoice
  date does not prove UK receipt or year-end transit, so no UK payable, expense,
  or unmatched-amount elimination is posted.
- Only matched intercompany balance and P&L records are eliminated. The
  unconfirmed US receivable and income remain visible, and the remaining balance
  difference is reported. The matched P&L exchange entry is posted to account
  7300 with the sign required to balance that elimination.
- India consolidated P&L uses July-December monthly records and accepted
  in-period P&L journals, translated at the H2 average rate, rather than the
  full-year India trial-balance P&L.
- India acquisition accounting eliminates the parent's 1610 investment and
  India's completion-date share capital, reserves and pre-acquisition profit.
  The acquisition-date entry is checked at the 1 July spot rate; goodwill and
  closing NCI use their supported closing-rate balances. India share capital
  and reserves are translated at the acquisition historical rate and fully
  eliminated rather than added to group share capital.
- `eliminations.csv` distinguishes closing-ledger postings from the balanced
  1 July acquisition-date reference via its entry stage. The stages must not
  be added together. Closing goodwill/NCI and supported translation/profit
  movements are traceable to original sources.
- India post-acquisition profit uses July-December monthly P&L plus accepted
  India H2 journal effects. Closing NCI carries a credit (negative ledger)
  sign. The supported India net-asset and goodwill translation movements are
  separately attributed between owners and NCI; unsupported US/UK closing CTA
  remains null.
- Historical group equity starts from `prior_year_group.csv` in GBP. The
  subsidiary equity balances are not translated at closing and added to group
  share capital; closing retained earnings and total CTA remain null when their
  full movement cannot be supported.
- In the original bundle, external revenue is account 4100 reconciled to the consolidated ledger. The follow-up implementation recognizes additional Revenue/PL codes outside known internal income 4200, while blocking explicitly internal or related-party labels and unsupported intercompany activity.
  Unmatched intercompany fee income in account 4200 remains visible separately
  and is not included in the external revenue control.
- UK historical acquisition, investment elimination and goodwill remain isolated
  and indeterminate until acquisition evidence is supplied. No UK plug is added.

## Batch 1 correction decisions

1. **Source evidence over constants:** acquisition consideration and net assets
   are parsed from `acquisition_note.md`; intercompany totals and counterpart
   populations come from `intercompany.csv`.
2. **India profit bridge:** H2 profit comes from monthly P&L, and only accepted
   India P&L journals modify post-acquisition profit and NCI.
3. **Intercompany remeasurement:** the UK USD payable is increased to its
   derived closing GBP amount, with a separate 2150/7300 remeasurement entry.
4. **Unmatched intercompany invoice:** the 10,160 USD US-side invoice is
   identified as intercompany but has no UK-side invoice or receipt evidence.
   The pipeline does not classify it as transit from the date alone; only the
   four matched invoices are eliminated, and the remaining 8,108.54 GBP balance
   residual and unmatched P&L amount stay visible.
5. **Balance vs P&L residual:** the balance control reports the original
   20,066.42 GBP difference, supported 11,957.88 GBP remeasurement, and
   unresolved 8,108.54 GBP residual. The matched P&L difference and full
   population difference remain separate.
6. **Statement presentation:** internal ledgers retain debit-positive/credit-
   negative signs, while reporting converts revenue, liabilities, equity,
   contra-assets and abnormal balances explicitly.
7. **Remaining nulls:** missing GBP/SGD closing, UK historical acquisition,
   unresolved intercompany cutoff, held journal evidence and unavailable
   equity/CTA data remain indeterminate and are explained in `issues.json`.

## Clarifications after defects 3–12 verification

These refine the existing decisions, without changing the original input data.

- Require consistent monthly coverage, acquisition evidence and counterpart
  invoices/balances before posting. Do not guess missing or conflicting data.
- Derive closing NCI from adjusted closing assets less liabilities and check
  its independent completion-to-closing roll-forward.
- Use a GBP 0.000000000001 tolerance only for computed GBP identities affected
  by Decimal division; raw TB and journal balance checks remain exact.
- Stop publication on missing mandatory FX evidence; retain the explicit SGD
  partial-report treatment and the previously fixed complete-match case.
- Translate supported parent direct-equity movements at the transaction-date
  rate; do not invent a rate or calculate unsupported closing retained earnings.
- Retain journal rejection evidence and source lineage; no new balancing plug
  is introduced.

## Final focused correction clarifications

- Validate FX rate periods, supported entity scope, and all four correctly
  dated opening equity accounts. A changed UK ownership or in-year acquisition
  requires evidence and an expanded consolidation scope, not guessed NCI.
- A reversal requires a unique posted, same-entity, date-consistent source
  journal whose lines are exact inverses; ambiguous or unsupported reversals
  remain held. The reference parser recognizes both short and longer IDs.
- For UK monetary balances with supplied transaction currency, amount and
  closing rate, calculate the supported remeasurement and trace the paired
  ledger/7300 entries. Unsupported classification or transaction evidence is
  blocked, retaining the original explicit SGD missing-rate treatment.
- Stage results before publication and clear stale official outputs on handled
  failures. Valid asset and liability lines use the supplied group account
  type rather than a fixed account list. Missing, duplicate or stale subledger
  evidence is flagged and not considered a successful reconciliation.

## Decision register

1. **Python 3.11 plus standard library and pytest**
   - Alternative: generic workflow framework or database.
   - Trade-off: rejected to preserve readability and interview explainability;
     pytest adds only test tooling.
   - Accepted suggestion: simple modular Python and deterministic Decimal logic.

2. **Decimal and immutable source-linked records**
   - Alternative: binary floating-point or mutable dictionaries.
   - Trade-off: Decimal avoids rounding defects but requires explicit precision;
     immutable dataclasses add code but improve lineage and testing.
   - Accepted suggestion: preserve source references and original values.

3. **Conservative journal disposition**
   - Alternative: post all balanced journals or hold all ambiguous entries.
   - Trade-off: 14-post/2-reject/4-hold is explicit and conservative, but holds
     some otherwise balanced entries until evidence resolves them.
   - Accepted suggestion: deterministic post/reject/hold boundaries; rejected
     human-overridden or evidence-dependent posting to an LLM.

4. **One bounded live LLM adapter**
   - Alternatives: no runtime AI, model-driven mapping/posting, or a bounded
     advisory adapter. Chose the third, using Groq in the existing `agent.py`.
   - Trade-off: free-plan quotas and uncertain suggestions limit coverage, but
     two bounded review batches add semantic value without making a run depend
     on a provider. Strict JSON and COA checks validate shape, not truth.
   - AI suggestion accepted: publish deterministic official files first; then
     offer account mapping candidates and unresolved-exception investigation in
     a separate transcript. Reject automatic application, disposition changes,
     inferred missing amounts and model-driven validation. Reuse the existing
     deterministic exact-name/alias rule to exclude known or corrected mappings;
     allow only unresolved root investigation. For truly unknown accounts, send
     bounded related journal descriptions as untrusted, source-linked context,
     not authority. Human verification and corrected evidence are required to
     change a subsequent run.

5. **Source-derived acquisition and intercompany values**
   - Alternative: constants or configuration-file values.
   - Trade-off: parsing Markdown/table text is more fragile, but it keeps
     financial answers traceable to evidence and mutation-sensitive. The final audit
     additionally chose strict evidence parsing, explicit policy-version guards,
     aggregate investment elimination and fail-closed handling of novel accounting
     scenarios instead of guessing their accounting treatment.
   - Accepted suggestion: use supplied evidence rather than invented subtotals.

6. **Explicit intercompany balance and P&L residuals**
   - Alternative: one net residual balancing adjustment.
   - Trade-off: two residuals are visible and more accounting work, but they
     prevent a P&L residual from masquerading as a balance reconciliation.
   - Accepted suggestion: report original difference, breakdown and residual
     separately while posting the supported P&L difference to 7300.

7. **Partial rather than guessed final statements**
   - Alternative: infer missing rates/equity or use zero balancing plugs.
   - Trade-off: fewer final figures are numeric, but null/partial states avoid
     false precision and unsupported financial reporting.
   - Accepted suggestion: preserve known amounts and unresolved dependencies.

## Current environment

The reviewed repository preserves the existing Git history, including the Groq integration and live verification commits. All 190 automated tests and 53 independent original-bundle financial comparisons passed in the final audit (56 new regression cases across both hardening rounds).

Original input data and all seven financial outputs remain unchanged. Runtime AI remains optional and advisory only.

Contributing AI conversation records are listed in README.md. The raw chat.json export remains excluded from Git.

### Five-case follow-up decisions

- Use the authoritative group chart rather than a fixed code for external
  revenue. The chart has no separate external flag; the supported 4200 role is
  excluded and internal/related-party labels require reviewed elimination
  evidence. Do not use AI to infer external revenue from descriptions.
- Reject demonstrably inconsistent zero foreign/GBP carrying balances instead
  of creating a fictitious full write-off.
- Respect direct FX priority only after checking redundant same-period rate
  evidence. Rounding to the direct quote's precision is allowed; a genuine
  conflict blocks, with all rate sources attached.
- Do not infer changed acquisition fair values from extra text or table rows.
  The original book-value case remains supported; require reviewed valuation
  evidence and appropriate accounting before accepting changed fair values.
- Maintain the four existing required-acquisition-account checks and explicitly
  regression-test each with a balanced but incomplete source TB.
