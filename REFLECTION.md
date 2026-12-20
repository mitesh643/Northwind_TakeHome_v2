# Reflection

## What I would build differently with three months

I would develop the prototype into a configurable consolidation platform that supports additional entities, currencies and acquisition scenarios without hardcoded assumptions. I would introduce persistent audit records, automated data ingestion, human approval workflows and a formal exception resolution process. Financial calculations would remain deterministic, while AI would assist with interpreting ambiguous accounting evidence and drafting clarification requests.

## Where the prototype would break at scale

The current implementation is designed for three entities and processes records in memory. With thousands of accounts and dozens of entities, repeated record scans, complex intercompany matching and manual mapping review would become inefficient. I would introduce indexed storage, incremental processing, entity-level parallelism and stronger automated reconciliation.

## What I think is underestimated

The most challenging part is not the financial arithmetic but determining whether the underlying evidence can be trusted. A calculation can be mathematically correct and still produce an incorrect financial statement if mappings, dates or intercompany records are wrong.

During verification, I found that passing tests alone did not establish financial correctness. Input mutations and independent recalculations exposed validation gaps that were subsequently corrected. The final implementation passed 108 automated tests and 53 independent financial comparisons.

Where accounting evidence remains unavailable, the system reports the limitation rather than inventing financial values. I believe this traceability and refusal to guess are essential for a reliable financial reporting product.
