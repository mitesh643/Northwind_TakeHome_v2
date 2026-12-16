# One-page reflection

## What was hardest

The most important challenge was refusing to turn missing evidence into
convenient balancing entries. In this bundle, the UK mapping defect, SGD
missing closing rate, intercompany cutoff, duplicate journals and UK historical
investment cannot be repaired safely by assumptions.

## Accounting decisions

I preserved signed TB conventions internally and translated/remeasured by the
supplied policy. India completion net assets were separated from H2 profit.
Goodwill and NCI were calculated only from supplied acquisition facts.
Intercompany population differences remain visible, while matched P&L FX
residuals are isolated in account 7300. UK historical elimination remains
indeterminate rather than being invented.

## AI engineering decisions

Financial arithmetic is deterministic. The agent exists only for bounded
semantic exception review. Live LLM use is optional and restricted. Its result
cannot authorize posting or suppress findings. Source descriptions and memos
are untrusted text.

## What this demonstrates

The implementation proves raw TB reconciliation, India monthly P&L tie-out,
journal balance and posting guards, FX cross-rate derivation, acquisition
arithmetic, intercompany residual traceability and source immutability.
Unresolved figures remain `null` or partial rather than appearing verified.

## What I would change with more evidence

I would resolve the three highest-impact clarifications: India/GST and journal
support, UK historical acquisition evidence, and intercompany cutoff. I would
then replace no-longer-required indeterminate outputs and rerun independent
reconciliation tests.

## Batch 1 correction experience

The fresh-clone audit identified hardcoded acquisition amounts, incomplete UK
payable remeasurement, a misused P&L residual in the intercompany control, raw
H2 NCI profit and incorrect statement presentation. These were corrected in
commit `4eb6571` by deriving values from acquisition evidence, monthly P&L,
accepted journals and invoice records. Independent mutation regressions were
added in commit `1ee80ee`.
