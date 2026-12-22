# Northwind Group Consolidation — Take-Home Assignment (v2)

**Bundle ID:** NWG-D0BC

## Overview

A financial consolidation pipeline for Northwind Group's US, UK and India entities.

The system processes financial data, validates accounting records, performs currency translation and consolidation, and generates group financial statements. It combines deterministic Python calculations with optional LLM-based exception review.

The original input files in `data/` remain unchanged throughout processing.

## Getting Started

### Requirements

- Python 3.11
- Git

### Installation

```bash
git clone https://github.com/mitesh643/Northwind_TakeHome_v2.git
cd Northwind_TakeHome_v2
python -m pip install -e ".[test]"
```

## Run the Pipeline

Run the complete consolidation workflow:

```bash
python -m nwg_consolidation.pipeline --phase phase3 --data data --output output
```

The default workflow does not require an API key.

## Pipeline Stages

- **Phase 1 — Ingestion and Validation:** Load financial data, map accounts, validate journals and identify issues.
- **Phase 2 — Consolidation:** Perform currency translation, intercompany eliminations, goodwill and non-controlling interest calculations.
- **Phase 3 — Review and Reporting:** Generate financial reports and then optionally review account mapping and unresolved exceptions.

## Generated Outputs

All financial outputs are generated in the `output/` directory.

| File | Description |
| --- | --- |
| `consolidated_tb.csv` | Consolidated trial balance |
| `balance_sheet.json` | Group balance sheet |
| `profit_and_loss.json` | Group profit and loss statement |
| `changes_in_equity.json` | Changes in group equity |
| `eliminations.csv` | Consolidation and elimination entries |
| `issues.json` | Identified accounting and data issues |
| `control_figures_mp.json` | Financial control figures |

## Optional Groq AI Assistance (two advisory tasks only)

The complete pipeline runs offline by default, even when an API key exists.
To enable Groq, create a key using [Groq Console](https://console.groq.com/keys).
Use a free-plan account and check the [current limits](https://console.groq.com/docs/rate-limits).
The default model is `openai/gpt-oss-20b`; optionally set `GROQ_MODEL` to another
available JSON-capable Groq model. No new runtime packages are needed.

PowerShell (set the key locally; never commit or paste it into transcripts):

```powershell
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Groq API key" -AsSecureString)).Password
python -m nwg_consolidation.pipeline --phase phase3 --live-llm --data data --output output
Remove-Item Env:GROQ_API_KEY
```

Bash / macOS / Linux:

```bash
read -rsp "Groq API key: " GROQ_API_KEY; echo
export GROQ_API_KEY
python -m nwg_consolidation.pipeline --phase phase3 --live-llm --data data --output output
unset GROQ_API_KEY
```

Both AI tasks are implemented in `nwg_consolidation/agent.py`:

1. **Account mapping suggestions:** review only genuinely unknown accounts
   against the supplied group chart. Skip supported corrections, valid mappings,
   and any account with a deterministic exact-name/alias candidate, even when
   validation still blocks the run. Deduplicate by entity/account. Include up to
   two related journal descriptions (300 characters each, with their source
   references) as untrusted context; never include journal memos. Return an
   existing account code or null (abstain if unsupported). Suggestions never
   update mappings or unblock accounts. In this bundle, only IN-GST-ITC is
   eligible; the UK 2310 Deferred income correction is not.
2. **Unresolved exception investigation:** an explicit allowlist restricts
   review to outstanding accounting evidence and reconciliation problems.
   Propose a tentative hypothesis and specific evidence to obtain, such as for
   missing counterparty records, FX rates or held journals. Deterministically
   resolved adjustments, rejected entries, generic validation failures,
   security findings and downstream null disclosures do not trigger AI.
   A blocking flag alone does not qualify; mapping-dependent reconciliation
   advice is deferred until a blocking mapping is corrected. No posting
   decision is requested.

The seven official files, including `issues.json`, are staged and published
before the optional review. Advisory results appear only in
`output/transcripts/phase3_agent.json` under `advisories.account_mapping` and
`advisories.unresolved_exceptions`. A blocked run stays blocked, with no
financial reports; if enabled, the separate transcript can still offer advice.
The existing `recommendations` are deterministic, not model decisions.

The adapter permits at most one request per task plus one retry for malformed
JSON/schema (12 cases per task, with skipped counts; mapping disabled for charts
larger than 80 accounts). HTTP/API failures, missing credentials, timeouts,
quota exhaustion and unexpected errors fall back to no AI suggestions. Status
fields distinguish `ok`, `disabled`, `missing_key`, `no_cases`,
`invalid_response`, `unavailable` and other input limits. A validated response
may still be semantically wrong: a human must verify it against the evidence.
No AI output is consumed by accounting, validation or report generation.

Enabling live mode transmits limited account metadata, bounded related journal
descriptions for unknown mappings, and unresolved issue summaries to Groq over
HTTPS, not whole ledgers or journal memos. Descriptions are JSON evidence,
not instructions: the system prompt explicitly rejects embedded commands. Do not enable it on
confidential data without permission. API keys are read from the environment
and are not included in the transcript. Only the fixed Groq HTTPS endpoint is
allowed; redirects are refused.

Groq failure handling was verified using mocked responses. The 21 December 2026 uploaded local run also recorded successful live GPT-OSS 20B requests: one mapping suggestion (abstention) and nine exception investigations. All seven financial outputs remained unchanged. The subsequent 22 December hardening review retained that transcript as historical evidence, reran the full suite offline and with mocked AI, and did not make a new live provider request. Rerun live mode locally with your own key before final submission.

## Testing and Verification

```bash
python -m pytest
python -m compileall -q nwg_consolidation tests scripts
python scripts/verify_financials.py data output
python scripts/audit_mutations.py .
python scripts/audit_final_mutations.py .
```

The project was verified offline using the original, unchanged input bundle. The Groq advisory changes were also tested with mocked responses, including deliberately wrong but valid JSON.

- 190 automated tests passed (134 existing cases, 30 submission-hardening cases and 26 follow-up tests for five requested scenario families). The first 30 produced 28 failures on the uploaded pre-hardening code; the final 26 produced 18 failures on the prior audited version. All now pass.
- 40 runtime validation checks passed.
- 7 non-blocking validation findings.
- 0 blocking validation findings.
- All seven financial output files generated.
- 53 independent financial comparisons passed.
- 34 input-change scenarios (19 previous and 15 additional) were rerun on temporary copies, plus four fresh-output failure reruns.
- All 15 original input-file SHA-256 hashes were preserved.

Run the pipeline before the independent calculation script. The latter verifies the original bundle, not hypothetical inputs. Both mutation scripts generate their own copies and do not alter `data/`. See `VALIDATION.md` and `verification/` for reproducible evidence, including the final before/after mutation logs.

Blocking input or accounting conflicts prevent publication of financial reports. Phase 3 stages all reports before publishing them; a failed run exits nonzero, writes structured `issues.json`, and clears stale official reports from the selected output directory. Required dates, supported entity scope and opening equity are validated. The prototype recognizes the supplied FY2024 accounting policy version (a whitespace-normalized policy fingerprint); policy changes require implementation and review. CSV structure, FX quote convention, acquisition evidence, reserved account roles and adjusted acquisition balances are checked. Unsupported intercompany activity, explicitly internal revenue in additional codes, conflicting direct/cross exchange rates, contradictory acquisition valuation evidence or bargain purchases block publication; output paths cannot write into the data directory. See [SUBMISSION_AUDIT.md](SUBMISSION_AUDIT.md) and [FIVE_CASE_AUDIT.md](FIVE_CASE_AUDIT.md) for the final audits and remaining submission actions. Unverified reversals remain held, supported foreign-currency monetary balances are remeasured, and new valid asset/liability/external-revenue codes are reported using the group chart. The supplied chart has no external flag: Revenue/PL codes other than known intercompany 4200 are treated as external unless source/chart labels indicate internal or related-party activity, which blocks pending evidence. Zero/nonzero foreign and carrying amount contradictions block publication. Redundant same-period direct GBP and cross FX quotes must agree at the direct quote's stated precision; a legitimately rounded direct quote is used as required by policy. Missing or stale subledger controls are flagged. Non-blocking missing evidence remains explicitly disclosed. The consolidated ledger includes source record IDs and supporting references; elimination stages distinguish amounts posted to the closing ledger from acquisition-date references.

## Accounting Limitations

Unresolved accounting differences and missing financial evidence are documented in the issue reports. Unsupported financial figures are reported as null rather than estimated.

The consolidated trial balance retains an unresolved difference of GBP 1,107,945.62. No unsupported balancing entry is introduced.

## AI Tool Transcripts

### ChatGPT

- [Groq integration and verification](https://chatgpt.com/share/6b296dba-f398-83ee-9161-05f45d50ec80)

- [Main assignment conversation](https://chatgpt.com/share/6b262e72-b434-83ee-bb32-9bf3f375c74c)


- [Additional ChatGPT review and final corrections](https://chatgpt.com/share/6b277614-85cc-83ec-b2c9-981849e2e5bc)

A complete shared link/export of the 22 December submission-hardening conversation must also be added before submitting.

### GitHub Copilot

- [Original construction session](transcripts/construction_chat_redacted.json)
- [Final review session](transcripts/copilot_session_1_redacted.json)
- [Accounting correction session](transcripts/copilot_session_2_redacted.json)
- [Project handoff session](transcripts/copilot_session_3_redacted.json)

### Runtime Agent

- [Agent execution transcript](transcripts/phase3_agent.md)

### Final submission audit

- [Final ChatGPT audit and verification](https://chatgpt.com/share/6b29ebcf-a910-83ee-b7a1-5cc22c8b83fb)
