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
`issues.json`, and `control_figures_ABC.json` under `output/`.
`ABC` is the confirmed filename suffix.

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
Live requests require an HTTPS endpoint, and the transcript records a provider
label rather than the configured URL or API key. Keep local credentials and
unredacted conversation exports out of Git.

## Phase 4 verification

```powershell
python -m pytest
python -m compileall -q nwg_consolidation tests
python -m nwg_consolidation.pipeline --phase phase3 --data data --output output
git status --short --branch
```

The complete construction conversation export is available in
`transcripts/construction_chat_redacted.json`. The local raw `chat.json` is
ignored by Git; the sanitized export redacts API-key values and local
usernames in absolute paths.


## AI Tool Transcripts

### ChatGPT

- [Main assignment conversation](https://chatgpt.com/share/6b262e72-b434-83ee-bb32-9bf3f375c74c)

### GitHub Copilot

- [Original construction session](transcripts/construction_chat_redacted.json)
- [Final review session](transcripts/copilot_session_1_redacted.json)
- [Accounting correction session](transcripts/copilot_session_2_redacted.json)
- [Project handoff session](transcripts/copilot_session_3_redacted.json)

### Runtime Agent

- [Agent execution transcript](transcripts/phase3_agent.md)