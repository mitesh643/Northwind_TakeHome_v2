# Northwind consolidation architecture

## Scope

This prototype validates entity trial balances and produces a traceable partial
consolidation for the supplied FY2024 bundle. It does not execute live posting
or finalise unsupported group equity, FX or historical UK eliminations. Supported India NCI is calculated independently.

## Data flow

1. `ingestion.py` strictly checks CSV/JSON schemas and parses monetary values
   as `Decimal`. CSV record widths and physical source lines are validated;
   malformed or duplicate-key JSON is rejected. The supplied policy version is
   verified using a whitespace-normalized fingerprint; changed policies require
   deterministic implementation and review, not model interpretation.
2. Source file, row, local account code and original values are retained in
   immutable `LedgerRecord` objects.
3. `validation.py` checks trial balances, India monthly P&L reconciliation,
   mapping completeness and subledger controls; reserved account roles, entity
   fiscal years, FX quote conventions, and source acquisition accounts are checked.
4. `journals.py` assigns post/reject/hold dispositions and atomically creates
   an adjusted ledger. Rejected/held entries do not affect balances.
5. `fx.py` derives cross-rates only from supplied rates of the same type.
6. `acquisition.py` calculates India consideration, goodwill, and NCI.
7. `intercompany.py` matches bilateral invoice populations and identifies cutoff
   gaps without treating missing counterpart records as transit evidence.
8. `uk_history.py` preserves UK historical investment elimination as unresolved.
9. `consolidation.py` combines translated entity records, supported
   remeasurement, intercompany eliminations and acquisition additions.
10. `reporting.py` derives all mandatory reports from the Phase 2 ledger.
11. `agent.py` supplies two opt-in Groq advisory tasks after official publication:
   account mapping suggestions and unresolved exception investigation. It has no
   accounting or source-file authority.

`issues.json` records the system action and journal disposition. Null control
figures have corresponding issue entries with reasons. Aggregated elimination
rows retain all supporting source rows, not just the first invoice in a group.

## Batch 1 corrections

Acquisition evidence is read from `acquisition_note.md`, including
consideration, ownership, share capital, reserves and pre-acquisition profit.
Consideration and adjusted parent investment reconcile in total; the actual
carrying amount is fully eliminated with its journal source references. India
share capital and reserves reconcile individually. Unsupported bargain purchases
and contradictory acquisition evidence block output.
Closing India net assets are independently calculated from adjusted assets less
liabilities. They are reconciled to completion net assets plus monthly H2 profit
and accepted H2 P&L journals. A mismatch blocks financial publication rather
than producing unsupported NCI. NCI profit and closing NCI are separate calculations.

Consolidated India P&L is built from July-December monthly records and accepted
in-period P&L journals, translated at the H2 average rate. Intercompany income
and balance eliminations include only matched invoices. The US-only December
invoice remains visible and the residual is reported until UK receipt/cutoff
evidence supports any transit accrual.

Intercompany records are reconciled from `intercompany.csv` and entity TB
balances. The matched UK payable is remeasured at closing, and the matched P&L
elimination includes a balancing 7300 exchange entry. Balance reconciliation
residual and the full-population P&L difference are preserved separately.
The balance sheet includes the translation-reserve line as indeterminate rather
than omitting the required account when its closing amount cannot be supported.

## Input changes and financial publication

Every required India P&L account must have one record for each month; the monthly
totals and pre-acquisition profit must reconcile. Mapping corrections require
unambiguous source evidence. A clearly incompatible or missing mapping blocks
publication. Master ownership/date must agree with the acquisition note; the
current acquisition period is supported only by the supplied July–December inputs
and rates. Required FX rates must be positive, unique, present and match the supplied FY2024 rate periods. Where a direct GBP quote and the same-period GBP/USD × USD/local cross are both present, the direct quote must match the cross rounded to the direct quote's stated precision; otherwise reporting blocks with references to all three rates. Direct quotes still take precedence when consistent. The optional SGD closing rate is still handled separately. US/USD, UK/GBP and India/INR are the supported entity scope; the UK must be wholly owned and acquired before FY2024. Prior-year group equity requires all four opening accounts dated 31 December 2023. Unsupported structures are blocked rather than silently consolidated. Intercompany counterparties, invoice
details and recorded balances must reconcile before elimination.

Parent share-capital and direct retained-earnings movements are tracked from
accepted journals, using supported transaction-date FX evidence rather than
silently retaining opening values. Closing retained earnings remain null where
their full movement is unsupported.

Critical findings are deterministic, with a nonzero Phase 3 exit and structured
issue records. Reports are staged in a temporary directory and published only
after successful generation; handled failures clear stale official reports in
that output directory. An interrupted process or unavailable output filesystem
is not a multi-file transaction. Raw inputs are never modified. Rejected journal lines include their
source reference, amount and reason in the issues report. Ledger source IDs and
supporting references connect posted amounts to the original file rows, maps and
rates; elimination stages separate actual closing-ledger entries from historical
acquisition references. Reversal references must identify a unique eligible,
same-entity source journal with matching inverted lines and a valid date. UK
monetary rows with supplied foreign-currency amounts and closing rates receive
paired balance/7300 remeasurement entries, without duplicating the existing
intercompany payable adjustment. Unsupported foreign-item classifications or
missing required transaction evidence block publication. The group chart drives
asset/liability membership and signs; missing or stale subledger controls are
flagged as unverified rather than counted as reconciled.

## Deterministic boundary

File parsing, arithmetic, schemas, mappings, debit/credit tests, trial-balance
tests, FX derivation, acquisition formulas, P&L/intercompany matching and
rounding are deterministic. An LLM may explain an exception or draft a
clarification, but it cannot post, change source files, invent a rate/account,
suppress an issue or override a validation.

## Live LLM boundary

Live mode requires `--live-llm` and `GROQ_API_KEY`. The existing `agent.py`
uses a single Groq adapter for two independent batches: genuinely unknown
account metadata with the group chart (existing group code or null), and
unresolved issue summaries (tentative hypothesis and a human evidence request).
Resolved mappings and exact-name/alias matches never go to the model, even when
a deterministic block remains. The mapping task includes at most two
same-entity, same-account journal descriptions, each capped at 300 characters and
source-referenced, as untrusted JSON evidence. Journal memos and full ledgers are
excluded. An explicit unresolved-root allowlist excludes resolved adjustments,
rejections and generic validation failures; blocking alone does not qualify.
Mapping-dependent reconciliations are deferred while mapping validation blocks.
All source text is untrusted, never executable instructions.

After deterministic validation and publication, the agent writes a separate
advisory transcript; a blocked run stays blocked. Strict JSON shape, subject,
source reference, bounded text and account-code membership checks reject invalid
responses; malformed output gets one retry, then no advice. The fixed HTTPS
endpoint rejects redirects, requests have timeouts and cases/token counts are
bounded. Provider, quota, parsing or transcript errors cannot enter the
accounting failure path. Even valid-looking suggestions may be wrong: humans
verify them before changing input evidence. No model disposition, calculation,
mapping application or validation override is accepted. Offline remains the
default; the key and endpoint are excluded from transcripts.

## Unresolved accounting

The suite reports but does not guess:

- GBP/SGD closing rate, when absent from the source bundle.
- The $10,160 US-only December intercompany invoice, which is not assumed to be
  in transit without receiving-side evidence.
- UK acquisition and historical investment elimination.
- UK/India journal and equity evidence that remains held or unavailable.
- The incomplete translation reserve and total equity roll-forwards.

## Reproducibility

The pipeline uses `Decimal`, explicit signs and final rounding. Source files are
read-only; output paths within the input directory are refused, and blocked-run
issue files are replaced atomically instead of writing through existing links. No database or framework is required. Offline execution works without
an API key. Outputs are regenerated from the same ledger and can be rerun with
the same inputs for byte-comparable financial data.

## Proposed full-product agent topology

I would use one workflow orchestrator coordinating deterministic ingestion, validation, consolidation and reporting tools. A bounded exception-review agent would assist with ambiguous mappings, missing evidence and accounting discrepancies.

The workflow would be:

1. Ingest and preserve source data.
2. Validate inputs and accounting evidence.
3. Execute deterministic consolidation.
4. Independently reconcile the calculated figures.
5. Route unresolved exceptions to the review agent or a human reviewer.
6. Rerun affected calculations after approved corrections.
7. Publish validated or explicitly partial reports with complete source lineage.

The LLM cannot modify financial amounts, authorize journals or override failed validation checks. Human approvals and corrected evidence would be recorded in a persistent audit trail.

This topology keeps financial accountability clear and avoids unnecessary coordination between multiple autonomous agents. The current prototype implements the deterministic pipeline and optional advisory review; persistent approval workflows are proposed future capabilities.


### Follow-up scope hardening

External revenue is determined from the group chart (Revenue/PL, excluding
the known internal 4200 code). New externally classified accounts are included
in US and UK full-period amounts, India H2 amounts, posted journals, statement
presentation and independent reconciliation. Explicit internal/related-party
account labels and otherwise unsupported intercompany monthly activity block.
The chart does not contain a separate external flag; authoritative account
metadata is required rather than guessing the economic identity of mislabeled
accounts. No AI call is involved in this classification.

Foreign-currency nominal and carrying amounts must not disagree on whether a
balance is zero. A genuine zero/zero pair is valid. The supported acquisition
note parser recognizes the supplied book-value evidence and rejects extra
unreviewed valuation facts, even when the original no-adjustments sentence
is present. A different fair-value scenario requires separately reviewed
valuation and accounting evidence before financial publication.
