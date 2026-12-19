# Northwind consolidation architecture

## Scope

This prototype validates entity trial balances and produces a traceable partial
consolidation for the supplied FY2024 bundle. It does not execute live posting
or finalise unsupported group equity, NCI, FX or historical UK eliminations.

## Data flow

1. `ingestion.py` strictly checks CSV/JSON schemas and parses monetary values
   as `Decimal`.
2. Source file, row, local account code and original values are retained in
   immutable `LedgerRecord` objects.
3. `validation.py` checks trial balances, India monthly P&L reconciliation,
   mapping completeness and subledger controls.
4. `journals.py` assigns post/reject/hold dispositions and atomically creates
   an adjusted ledger. Rejected/held entries do not affect balances.
5. `fx.py` derives cross-rates only from supplied rates of the same type.
6. `acquisition.py` calculates India consideration, goodwill, and NCI.
7. `intercompany.py` matches bilateral invoice populations and identifies cutoff
   gaps without treating missing counterpart records as transit evidence.
8. `uk_history.py` preserves UK historical investment elimination as unresolved.
9. `consolidation.py` combines translated entity records, supported
   remeasurement, intercompany eliminations and acquisition additions.
10. `agent.py` supplies bounded semantic review. Live LLM use is opt-in and
   never has posting or source-file authority.
11. `reporting.py` derives all mandatory reports from the Phase 2 ledger.

`issues.json` records the system action and journal disposition. Null control
figures have corresponding issue entries with reasons. Aggregated elimination
rows retain all supporting source rows, not just the first invoice in a group.

## Batch 1 corrections

Acquisition evidence is read from `acquisition_note.md`, including
consideration, ownership, share capital, reserves and pre-acquisition profit.
Closing India net assets use completion net assets plus monthly H2 profit and
accepted, in-period H2 India journals on any mapped P&L account. NCI profit and
closing NCI are separate calculations.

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

## Deterministic boundary

File parsing, arithmetic, schemas, mappings, debit/credit tests, trial-balance
tests, FX derivation, acquisition formulas, P&L/intercompany matching and
rounding are deterministic. An LLM may explain an exception or draft a
clarification, but it cannot post, change source files, invent a rate/account,
suppress an issue or override a validation.

## Live LLM boundary

Live mode requires `--live-llm` plus `NWG_LLM_API_KEY`. The adapter sends only
issue ID, classification, amount/currency, source reference and message.
Requests require HTTPS. Journal descriptions and memos are not sent as
instructions. Responses must be JSON with the supplied subject, allowed
disposition, rationale and evidence reference. Malformed results receive one
corrective retry, then deterministic fallback. The transcript records only a
provider label and excludes credentials and the configured endpoint.

## Unresolved accounting

The suite reports but does not guess:

- GBP/SGD closing rate.
- The $10,160 US-only December intercompany invoice, which is not assumed to be
  in transit without receiving-side evidence.
- UK acquisition and historical investment elimination.
- UK/India journal and equity evidence that remains held or unavailable.
- The incomplete translation reserve and total equity roll-forwards.

## Reproducibility

The pipeline uses `Decimal`, explicit signs and final rounding. Source files are
read-only. No database or framework is required. Offline execution works without
an API key. Outputs are regenerated from the same ledger and can be rerun with
the same inputs for byte-comparable financial data.
