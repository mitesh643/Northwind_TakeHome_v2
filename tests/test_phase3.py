from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import nwg_consolidation.agent as agent_module
from nwg_consolidation.agent import (
    live_llm_config_from_env,
    LiveLLMConfig,
    review_semantic_exceptions,
)

from nwg_consolidation.pipeline import run_phase3


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUTPUT = ROOT / "output"


def test_phase3_writes_all_mandatory_files(tmp_path: Path) -> None:
    result = run_phase3(DATA, tmp_path)
    paths = result["paths"]

    assert set(paths) == {
        "issues",
        "consolidated_tb",
        "balance_sheet",
        "profit_and_loss",
        "changes_in_equity",
        "eliminations",
        "control_figures",
    }
    assert all(path.exists() for path in paths.values())
    assert len(result["recommendations"]) > 0


def test_control_figure_keys_are_exact(tmp_path: Path) -> None:
    result = run_phase3(DATA, tmp_path)
    figures = json.loads(
        (tmp_path / "control_figures_ABC.json").read_text(encoding="utf-8")
    )

    assert set(figures) == {
        "group_revenue",
        "group_profit",
        "profit_owners",
        "profit_nci",
        "nci_closing",
        "goodwill_closing",
        "translation_reserve_movement",
        "total_assets",
        "total_equity",
        "intercompany_difference",
        "sgd_bank_gbp",
        "journals",
    }
    assert figures["nci_closing"] == 1325107.53
    assert figures["goodwill_closing"] == 1375815.07
    assert figures["group_revenue"] == 28301607.81
    assert figures["profit_nci"] == 60858.06
    control = figures["intercompany_difference"]
    assert control["original_difference_gbp"] == 20066.42
    assert control["breakdown"]["remeasurement_gbp"] == 11957.88
    assert control["breakdown"]["transit_gbp"] == 8108.54
    assert control["residual_after_resolution_gbp"] == 0.0
    assert control["matched_pnl_residual_gbp"] == 2124.83
    assert control["full_pnl_residual_gbp"] == 1966.21
    assert figures["sgd_bank_gbp"] is None
    assert figures["group_profit"] is None
    assert figures["journals"] == {
        "posted": 14,
        "rejected": 2,
        "held": 4,
    }


def test_agent_recommendations_cannot_authorize_posting(tmp_path: Path) -> None:
    result = run_phase3(DATA, tmp_path)
    recommendations = result["recommendations"]

    assert recommendations
    assert all(
        recommendation.disposition in {"reject", "hold", "review"}
        for recommendation in recommendations
    )
    assert all(
        "authorization" not in recommendation.rationale.lower()
        or "remains with" in recommendation.rationale.lower()
        for recommendation in recommendations
    )


def test_outputs_use_same_phase2_ledger(tmp_path: Path) -> None:
    result = run_phase3(DATA, tmp_path)
    consolidated_tb = (tmp_path / "consolidated_tb.csv").read_text(
        encoding="utf-8"
    )
    issues = json.loads(
        (tmp_path / "issues.json").read_text(encoding="utf-8")
    )

    assert "GOODWILL" in consolidated_tb
    assert "1375815.07" in consolidated_tb
    assert "IC-INV-US-2291" in {issue["issue_id"] for issue in issues}


def test_profit_and_loss_accounts_reconcile_to_consolidated_ledger(
    tmp_path: Path,
) -> None:
    result = run_phase3(DATA, tmp_path)
    statement = json.loads(
        (tmp_path / "profit_and_loss.json").read_text(encoding="utf-8")
    )
    records = result["phase2"].consolidated_records

    for line in statement["lines"]:
        account_code = line["account_code"]
        ledger_balance = sum(
            (
                record.gbp_amount
                for record in records
                if record.statement == "PL"
                and record.group_account == account_code
            ),
            Decimal(0),
        )
        if account_code == "4100":
            ledger_balance = abs(ledger_balance)
        expected = ledger_balance.quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        assert Decimal(str(line["amount_gbp"])) == expected


def test_live_llm_is_disabled_by_default_and_offline_fallback(tmp_path: Path) -> None:
    result = run_phase3(
        DATA,
        tmp_path,
        live_llm=False,
    )
    assert result["recommendations"]
    assert all(
        "Deterministic evidence review" in recommendation.rationale
        for recommendation in result["recommendations"]
    )


def test_missing_live_api_key_falls_back_to_deterministic(tmp_path: Path) -> None:
    result = run_phase3(
        DATA,
        tmp_path,
        live_llm=True,
        live_llm_config=live_llm_config_from_env(
            {"NWG_LLM_ENDPOINT": "https://example.invalid"},
            enabled=True,
        ),
    )
    assert all(
        "Deterministic evidence review" in recommendation.rationale
        for recommendation in result["recommendations"]
    )


def test_malformed_live_response_receives_one_retry_then_fallback(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from nwg_consolidation.pipeline import run_phase2

    _, phase2 = run_phase2(DATA)
    issue = next(issue for issue in phase2.issues)
    calls = []

    def malformed_request(config, current_issue, retry=False):
        calls.append(retry)
        return {"subject": "wrong", "disposition": "post"}

    monkeypatch.setattr(
        agent_module,
        "_request_live_recommendation",
        malformed_request,
    )
    config = LiveLLMConfig(
        enabled=True,
        endpoint="https://example.invalid",
        api_key="test-key",
        model="test-model",
    )
    recommendations = review_semantic_exceptions((issue,), config)

    assert calls == [False, True]
    assert recommendations[0].disposition in {"reject", "hold", "review"}
    assert "Deterministic evidence review" in recommendations[0].rationale


def test_agent_transcript_contains_no_api_key(tmp_path: Path) -> None:
    run_phase3(DATA, tmp_path)
    transcript_path = tmp_path / "transcripts" / "phase3_agent.json"

    assert transcript_path.exists()
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    assert transcript["mode"] == "deterministic"
    assert "api_key" not in transcript_path.read_text(encoding="utf-8").lower()
    assert transcript["security"]["source_files_modified"] is False
