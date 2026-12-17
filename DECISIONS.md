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
- Missing or invalid account mappings are reported and are not guessed.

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

- Entity balance-sheet accounts use closing rates. US and India P&L accounts use
  their applicable average and H2-average rates; the UK remains GBP-functional.
- GBP/INR rates are derived by multiplying the GBP/USD and USD/INR rates of the
  same type. No average or closing substitute is used for a missing rate.
- The $629,840 matched UK USD payable is remeasured at the GBP/USD closing rate;
  the resulting FX difference is recorded in group account 7300.
- The GBP/SGD closing rate is absent, so the SGD cash balance is preserved at
  its source book value and is not retranslated.
- The $10,160 US-only invoice is reported as unresolved; it is not assumed to be
  UK in transit or posted by a balancing plug.
- Matched intercompany balance and P&L records are eliminated; the income
  elimination reverses the translated US balance. The matched P&L exchange
  residual is recorded in account 7300; the unmatched invoice remains unresolved.
- India consolidated P&L uses July-December monthly records and accepted
  in-period P&L journals, translated at the H2 average rate, rather than the
  full-year India trial-balance P&L.
- India goodwill and closing NCI are recorded only from the acquisition note and
  supported closing net assets. India adjusted closing net assets include the
  accepted India Phase 1 journal profit effects.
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
4. **Intercompany transit:** the US-only December invoice is separately
   represented as a balanced 2150/6300 year-end adjustment, without inventing
   unsupported extra evidence.
5. **Balance vs P&L residual:** the balance control reports the supported
   20,066.42 GBP pre-resolution difference and zero residual; the P&L residual
   remains separately identifiable.
6. **Statement presentation:** internal ledgers retain debit-positive/credit-
   negative signs, while reporting converts revenue, liabilities, equity,
   contra-assets and abnormal balances explicitly.
7. **Remaining nulls:** missing GBP/SGD closing, UK historical acquisition,
   and unavailable equity/CTA data remain indeterminate and are not plugged.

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
   - Alternative: no AI integration or an unconstrained agentic loop.
   - Trade-off: optional live review adds limited semantic explanation but
     defaults to deterministic fallback and cannot authorize postings.
   - Accepted suggestion: a single restricted issue-review agent; no agent was
     allowed to modify ledgers or source files.

5. **Source-derived acquisition and intercompany values**
   - Alternative: constants or configuration-file values.
   - Trade-off: parsing Markdown/table text is more fragile, but it keeps
     financial answers traceable to evidence and mutation-sensitive.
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

The supplied workspace was not a Git checkout and the `git` command was not
available. No repository initialization or commit was attempted. The source
package and tests are established in the workspace; meaningful Git history
requires the user’s repository environment.
