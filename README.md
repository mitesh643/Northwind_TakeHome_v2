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
- **Phase 3 — Review and Reporting:** Review accounting exceptions and generate financial reports.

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

## Optional Live LLM Review

Live LLM review is disabled by default. To enable it using PowerShell:

```powershell
$env:NWG_LLM_API_KEY = "YOUR_API_KEY"
$env:NWG_LLM_MODEL = "gpt-4o-mini"

python -m nwg_consolidation.pipeline --phase phase3 --live-llm --data data --output output

Remove-Item Env:NWG_LLM_API_KEY
Remove-Item Env:NWG_LLM_MODEL
```

The LLM provides advisory recommendations only. Financial calculations and journal posting decisions remain deterministic. Invalid or unavailable LLM responses trigger a retry and deterministic fallback.

Successful live-provider execution has not been confirmed.

## Testing and Verification

```bash
python -m pytest
python -m compileall -q nwg_consolidation tests scripts
python scripts/verify_financials.py data output
python scripts/audit_mutations.py .
python scripts/audit_final_mutations.py .
```

The corrected uploaded project was verified offline using the original, unchanged input bundle.

- 108 automated tests passed (29 new regressions in the final correction batch).
- 40 runtime validation checks passed.
- 7 non-blocking validation findings.
- 0 blocking validation findings.
- All seven financial output files generated.
- 53 independent financial comparisons passed.
- 34 input-change scenarios (19 previous and 15 additional) were rerun on temporary copies, plus four fresh-output failure reruns.
- All 15 original input-file SHA-256 hashes were preserved.

Run the pipeline before the independent calculation script. The latter verifies the original bundle, not hypothetical inputs. Both mutation scripts generate their own copies and does not alter `data/`. See `VALIDATION.md` and `verification/` for reproducible evidence, including the final before/after mutation logs.

Blocking input or accounting conflicts prevent publication of financial reports. Phase 3 stages all reports before publishing them; a failed run exits nonzero, writes structured `issues.json`, and clears stale official reports from the selected output directory. Required dates, supported entity scope and opening equity are validated. Unverified reversals remain held, supported foreign-currency monetary balances are remeasured, and new valid asset/liability codes are reported using the group chart. Missing or stale subledger controls are flagged. Non-blocking missing evidence remains explicitly disclosed. The consolidated ledger includes source record IDs and supporting references; elimination stages distinguish amounts posted to the closing ledger from acquisition-date references.

## Accounting Limitations

Unresolved accounting differences and missing financial evidence are documented in the issue reports. Unsupported financial figures are reported as null rather than estimated.

The consolidated trial balance retains an unresolved difference of GBP 1,107,945.62. No unsupported balancing entry is introduced.

## AI Tool Transcripts

### ChatGPT

- [Main assignment conversation](https://chatgpt.com/share/6b262e72-b434-83ee-bb32-9bf3f375c74c)


- [Additional ChatGPT review and final corrections](https://chatgpt.com/share/6b277614-85cc-83ec-b2c9-981849e2e5bc)

### GitHub Copilot

- [Original construction session](transcripts/construction_chat_redacted.json)
- [Final review session](transcripts/copilot_session_1_redacted.json)
- [Accounting correction session](transcripts/copilot_session_2_redacted.json)
- [Project handoff session](transcripts/copilot_session_3_redacted.json)

### Runtime Agent

- [Agent execution transcript](transcripts/phase3_agent.md)
