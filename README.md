# Northwind Group consolidation: take-home assignment (v2)

Bundle ID: NWG-D0BC

1. Read `AI_Agentic_Engineer_TakeHome_v2.pdf` first. It lists what to submit and how we evaluate.
2. The input data is in `data/`. Process it as given; do not clean it by hand.
3. Quote your bundle ID (NWG-D0BC) in your submission email.

You may email up to 3 clarifying questions before you start.

## Phase 1 development

The original files in `data/` are treated as read-only.

```powershell
python -m pip install -e ".[test]"
python -m pytest
python -m nwg_consolidation.pipeline --data data
```

The Phase 1 pipeline validates and maps entity ledgers and reports journal
dispositions. It does not produce the final consolidated reporting outputs.

## Phase 3 end-to-end run

```powershell
python -m pytest
python -m nwg_consolidation.pipeline --phase phase3 --data data --output output
```

This writes `consolidated_tb.csv`, `balance_sheet.json`,
`profit_and_loss.json`, `changes_in_equity.json`, `eliminations.csv`,
`issues.json`, and `control_figures_XX.json` under `output/`. Replace `XX`
with the submitter initials if this implementation is used as the submission.
The placeholder cannot be replaced until initials are confirmed.

Live LLM review is optional and off by default:

```powershell
$env:NWG_LLM_API_KEY = "..."
$env:NWG_LLM_MODEL = "gpt-4o-mini"
python -m nwg_consolidation.pipeline --phase phase3 --live-llm --data data --output output
Remove-Item Env:NWG_LLM_API_KEY
```

The live adapter sends only issue IDs, classifications, amounts/currency,
source references and issue messages. It cannot post journals or modify
financial source files. Missing credentials or invalid live responses fall back
to deterministic recommendations; malformed live JSON is retried once.

## Phase 4 verification

```powershell
python -m pytest
python -m compileall -q nwg_consolidation tests
python -m nwg_consolidation.pipeline --phase phase3 --data data --output output
git status --short --branch
```
