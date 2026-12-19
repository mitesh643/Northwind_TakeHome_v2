from __future__ import annotations

import csv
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
        (tmp_path / "control_figures_mp.json").read_text(encoding="utf-8")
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
    assert control["breakdown"]["transit_gbp"] == 0.0
    assert control["residual_after_supported_adjustments_gbp"] == 8108.54
    assert control["matched_pnl_residual_gbp"] == 2124.83
    assert control["full_pnl_residual_gbp"] == 10074.75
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
    statement = json.loads(
        (tmp_path / "profit_and_loss.json").read_text(encoding="utf-8")
    )
    balance_sheet = json.loads(
        (tmp_path / "balance_sheet.json").read_text(encoding="utf-8")
    )

    assert "GOODWILL" in consolidated_tb
    assert "1375815.07" in consolidated_tb
    assert "IC-INV-US-2291" in {issue["issue_id"] for issue in issues}
    revenue_4200 = next(
        line for line in statement["lines"]
        if line["account_code"] == "4200"
    )
    receivable_1250 = next(
        line for line in balance_sheet["assets"]
        if line["account_code"] == "1250"
    )
    assert revenue_4200["amount_gbp"] == 7949.92
    assert receivable_1250["amount_gbp"] == 8108.54


def test_all_seven_outputs_share_the_same_supported_figures(
    tmp_path: Path,
) -> None:
    result = run_phase3(DATA, tmp_path)
    paths = result["paths"]
    expected_names = {
        "consolidated_tb.csv",
        "balance_sheet.json",
        "profit_and_loss.json",
        "changes_in_equity.json",
        "eliminations.csv",
        "issues.json",
        "control_figures_mp.json",
    }
    assert {path.name for path in paths.values()} == expected_names

    with (tmp_path / "consolidated_tb.csv").open(
        encoding="utf-8",
        newline="",
    ) as stream:
        rows = list(csv.DictReader(stream))
    tb_by_account = {}
    for row in rows:
        account = row["group_account"]
        tb_by_account[account] = tb_by_account.get(
            account,
            Decimal(0),
        ) + Decimal(row["gbp_amount"])

    balance_sheet = json.loads(
        (tmp_path / "balance_sheet.json").read_text(encoding="utf-8")
    )
    profit_and_loss = json.loads(
        (tmp_path / "profit_and_loss.json").read_text(encoding="utf-8")
    )
    changes_in_equity = json.loads(
        (tmp_path / "changes_in_equity.json").read_text(encoding="utf-8")
    )
    controls = json.loads(
        (tmp_path / "control_figures_mp.json").read_text(encoding="utf-8")
    )

    assets = {row["account_code"]: row["amount_gbp"] for row in balance_sheet["assets"]}
    equity = {row["account_code"]: row["amount_gbp"] for row in balance_sheet["equity"]}
    pl_lines = {
        row["account_code"]: row["amount_gbp"]
        for row in profit_and_loss["lines"]
    }
    nci_closing = changes_in_equity["closing_balances"][
        "non_controlling_interest"
    ]["amount_gbp"]

    assert Decimal(str(controls["group_revenue"])) == Decimal(
        str(pl_lines["4100"])
    )
    assert Decimal(str(controls["nci_closing"])) == Decimal(
        str(equity["3400"])
    ) == Decimal(str(nci_closing)) == -tb_by_account["3400"]
    assert Decimal(str(controls["goodwill_closing"])) == Decimal(
        str(assets["1700"])
    ) == tb_by_account["1700"]
    assert Decimal(str(controls["intercompany_difference"][
        "residual_after_supported_adjustments_gbp"
    ])) == Decimal(str(assets["1250"]))

    with (tmp_path / "eliminations.csv").open(
        encoding="utf-8",
        newline="",
    ) as stream:
        eliminations = list(csv.DictReader(stream))
    acquisition_rows = [
        row for row in eliminations
        if row["elimination"] == "India acquisition entry at 1 July 2024"
    ]
    assert sum(
        (Decimal(row["gbp_amount"]) for row in acquisition_rows),
        Decimal(0),
    ) == 0

    issues = json.loads((tmp_path / "issues.json").read_text(encoding="utf-8"))
    issue_ids = {issue["issue_id"] for issue in issues}
    assert "CONSOLIDATED-TB-TRANSLATION-RESIDUAL" in issue_ids
    assert "CONTROL-GROUP_PROFIT" in issue_ids


def test_eliminations_include_all_supporting_invoice_rows(tmp_path: Path) -> None:
    run_phase3(DATA, tmp_path)
    with (tmp_path / "eliminations.csv").open(
        encoding="utf-8",
        newline="",
    ) as stream:
        rows = list(csv.DictReader(stream))

    receivable = next(
        row for row in rows
        if row["elimination"] == "matched intercompany balance elimination"
        and row["account_code"] == "1250"
    )
    payable = next(
        row for row in rows
        if row["elimination"] == "matched intercompany balance elimination"
        and row["account_code"] == "2150"
    )
    invoice_refs = {f"data/intercompany.csv:{row}" for row in (*range(2, 6), *range(7, 11))}
    for row, tb_ref in ((receivable, "data/tb_us.csv:4"), (payable, "data/tb_uk.csv:10")):
        refs = set(row["supporting_sources"].split(";"))
        assert {r for r in refs if r.startswith("data/intercompany.csv:")} == invoice_refs
        assert "data/fx_rates.csv:6" in refs
        assert tb_ref in refs

    pnl_fx = next(
        row for row in rows
        if row["elimination"] == "matched intercompany P&L exchange difference"
        and row["account_code"] == "7300"
    )
    assert Decimal(pnl_fx["gbp_amount"]) == Decimal("-2124.83")
    refs = set(pnl_fx["supporting_sources"].split(";"))
    assert {r for r in refs if r.startswith("data/intercompany.csv:")} == invoice_refs
    assert "data/fx_rates.csv:3" in refs
    acquisition_rows = [
        row for row in rows
        if row["elimination"] == "India acquisition entry at 1 July 2024"
    ]
    assert len(acquisition_rows) == 5
    assert sum(
        (Decimal(row["gbp_amount"]) for row in acquisition_rows),
        Decimal(0),
    ) == 0
    india_share_capital = next(
        row for row in acquisition_rows if row["account_code"] == "3100"
    )
    india_reserves = next(
        row for row in acquisition_rows if row["account_code"] == "3200"
    )
    india_investment = next(
        row for row in acquisition_rows if row["account_code"] == "1610"
    )
    assert "data/tb_in.csv:12" in india_share_capital["supporting_sources"]
    assert "data/tb_in.csv:13" in india_reserves["supporting_sources"]
    assert india_investment["source_file"] == "data/tb_us.csv"
    assert india_investment["source_row"] == "10"


def test_changes_in_equity_uses_opening_balances_and_supported_movements(
    tmp_path: Path,
) -> None:
    run_phase3(DATA, tmp_path)
    statement = json.loads(
        (tmp_path / "changes_in_equity.json").read_text(encoding="utf-8")
    )
    assert statement["status"] == "partial"
    assert statement["opening_balances"] == {
        "share_capital": 1250000.0,
        "retained_earnings": 12604747.93,
        "translation_reserve": 412350.0,
        "non_controlling_interest": 0.0,
        "total_equity": 14267097.93,
    }
    movements = {row["movement"]: row for row in statement["movements"]}
    assert movements["India NCI recognized on acquisition"]["nci_gbp"] == (
        1285958.29
    )
    india_profit = movements["India post-acquisition profit"]
    assert india_profit["owners_gbp"] == 243432.25
    assert india_profit["nci_gbp"] == 60858.06
    assert india_profit["total_gbp"] == 304290.31
    assert any(
        source.startswith("data/in_pl_monthly.csv:")
        for source in india_profit["source_refs"]
    )
    assert movements["India translation differences"]["owners_gbp"] == (
        -110780.13
    )
    assert movements["India translation differences"]["nci_gbp"] == (
        -21708.82
    )
    assert movements["India translation differences"]["components_gbp"] == {
        "owners_share_of_net_assets": -86835.3,
        "goodwill": -23944.83,
        "nci_share_of_net_assets": -21708.82,
    }
    assert statement["closing_balances"]["share_capital"]["amount_gbp"] == (
        1250000.0
    )
    assert statement["closing_balances"]["retained_earnings"]["amount_gbp"] is None
    assert statement["closing_balances"]["translation_reserve"]["amount_gbp"] is None
    assert statement["closing_balances"]["non_controlling_interest"][
        "amount_gbp"
    ] == 1325107.53
    assert statement["closing_balances"]["total_equity"]["amount_gbp"] is None

    balance_sheet = json.loads(
        (tmp_path / "balance_sheet.json").read_text(encoding="utf-8")
    )
    equity = {row["account_code"]: row for row in balance_sheet["equity"]}
    assert equity["3100"]["amount_gbp"] == 1250000.0
    assert equity["3200"]["amount_gbp"] is None
    assert equity["3300"]["amount_gbp"] is None
    assert equity["3400"]["amount_gbp"] == 1325107.53


def test_external_revenue_control_reconciles_and_excludes_internal_income(
    tmp_path: Path,
) -> None:
    result = run_phase3(DATA, tmp_path)
    figures = json.loads(
        (tmp_path / "control_figures_mp.json").read_text(encoding="utf-8")
    )
    statement = json.loads(
        (tmp_path / "profit_and_loss.json").read_text(encoding="utf-8")
    )
    records = result["phase2"].consolidated_records
    revenue_ledger = sum(
        (
            record.gbp_amount
            for record in records
            if record.statement == "PL" and record.group_account == "4100"
        ),
        Decimal(0),
    )
    internal_income = sum(
        (
            record.gbp_amount
            for record in records
            if record.statement == "PL" and record.group_account == "4200"
        ),
        Decimal(0),
    )

    assert figures["group_revenue"] == 28301607.81
    assert Decimal(str(figures["group_revenue"])) == abs(
        revenue_ledger.quantize(Decimal("0.01"))
    )
    assert statement["revenue_basis"] == {
        "external_revenue_account": "4100",
        "unresolved_internal_income_account": "4200",
        "unresolved_internal_income_gbp": 7949.92,
        "included_in_external_revenue": False,
    }
    assert abs(internal_income.quantize(Decimal("0.01"))) == Decimal(
        "7949.92"
    )
    assert next(
        check for check in result["phase2"].checks
        if check.name == "external_revenue_reconciles_to_ledger"
    ).passed


def test_remaining_trial_balance_difference_is_explicit_not_plugged(
    tmp_path: Path,
) -> None:
    result = run_phase3(DATA, tmp_path)
    check = next(
        check for check in result["phase2"].checks
        if check.name == "consolidated_trial_balance_difference"
    )
    issue = next(
        issue for issue in result["issues"]
        if issue.issue_id == "CONSOLIDATED-TB-TRANSLATION-RESIDUAL"
    )

    assert check.passed is False
    assert check.blocking is False
    assert Decimal(issue.amount).quantize(Decimal("0.01")) == Decimal(
        "1107945.62"
    )
    assert "not used to create an unsupported UK or US entry" in issue.message
    assert "1107945.62 GBP" in issue.message
    issues_file = json.loads(
        (tmp_path / "issues.json").read_text(encoding="utf-8")
    )
    residual_issue = next(
        item for item in issues_file
        if item["issue_id"] == "CONSOLIDATED-TB-TRANSLATION-RESIDUAL"
    )
    assert residual_issue["amount"] == "1107945.62"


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
        elif account_code == "4200":
            ledger_balance = abs(ledger_balance)
        expected = ledger_balance.quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        assert Decimal(str(line["amount_gbp"])) == expected


def test_issues_explain_control_nulls_and_system_actions(tmp_path: Path) -> None:
    run_phase3(DATA, tmp_path)
    issues = json.loads(
        (tmp_path / "issues.json").read_text(encoding="utf-8")
    )
    by_id = {issue["issue_id"]: issue for issue in issues}
    balance_sheet = json.loads(
        (tmp_path / "balance_sheet.json").read_text(encoding="utf-8")
    )

    for figure in (
        "group_profit",
        "profit_owners",
        "translation_reserve_movement",
        "total_assets",
        "total_equity",
        "sgd_bank_gbp",
    ):
        issue = by_id[f"CONTROL-{figure.upper()}"]
        assert figure in issue["message"]
        assert issue["system_action"] == "flagged"

    assert by_id["IC-INV-US-2291"]["system_action"] == "flagged"
    assert "no UK transit accrual" in by_id["IC-INV-US-2291"]["message"]
    translation_reserve = next(
        row for row in balance_sheet["equity"]
        if row["account_code"] == "3300"
    )
    assert translation_reserve["amount_gbp"] is None
    assert translation_reserve["reason"]
    assert by_id["BS-TRANSLATION-RESERVE-CLOSING"]["system_action"] == "flagged"
    unbalanced = next(
        issue for issue in issues
        if issue["source"].endswith("#JE-006")
        and issue["classification"] == "unbalanced_journal"
    )
    assert unbalanced["system_action"] == "blocked"
    assert unbalanced["journal_disposition"] == "reject"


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
    transcript = (
        tmp_path / "transcripts" / "phase3_agent.json"
    ).read_text(encoding="utf-8")
    assert '"provider": "none"' in transcript
    assert "example.invalid" not in transcript


def test_live_transcript_does_not_disclose_endpoint_or_credentials(
    tmp_path: Path,
    monkeypatch,
) -> None:
    def valid_live_response(config, issue, retry=False):
        return {
            "subject": issue.issue_id,
            "disposition": "review",
            "rationale": "Escalate this evidence to a human reviewer.",
            "evidence_refs": [agent_module._source_ref(issue)],
        }

    monkeypatch.setattr(
        agent_module,
        "_request_live_recommendation",
        valid_live_response,
    )
    config = LiveLLMConfig(
        enabled=True,
        endpoint="https://private.example/v1/chat/completions?token=endpoint-secret",
        api_key="test-key",
        model="test-model",
    )

    run_phase3(DATA, tmp_path, live_llm_config=config)
    transcript = (
        tmp_path / "transcripts" / "phase3_agent.json"
    ).read_text(encoding="utf-8")

    assert '"provider": "openai-compatible"' in transcript
    assert "private.example" not in transcript
    assert "endpoint-secret" not in transcript
    assert "test-key" not in transcript


def test_insecure_live_endpoint_is_never_called(
    monkeypatch,
    tmp_path: Path,
) -> None:
    calls = []

    def unexpected_request(request, timeout):
        calls.append(request)
        raise AssertionError("an insecure endpoint must not receive the API key")

    monkeypatch.setattr(agent_module.urllib.request, "urlopen", unexpected_request)
    issue = run_phase3(DATA, tmp_path)["issues"][0]
    config = LiveLLMConfig(
        enabled=True,
        endpoint="http://example.invalid/v1/chat/completions",
        api_key="test-key",
        model="test-model",
    )

    recommendations = review_semantic_exceptions((issue,), config)

    assert calls == []
    assert "Deterministic evidence review" in recommendations[0].rationale
    malformed_config = LiveLLMConfig(
        enabled=True,
        endpoint="https://[",
        api_key="test-key",
        model="test-model",
    )
    malformed_recommendations = review_semantic_exceptions(
        (issue,),
        malformed_config,
    )
    assert calls == []
    assert (
        "Deterministic evidence review"
        in malformed_recommendations[0].rationale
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
        return {
            "subject": current_issue.issue_id,
            "disposition": [],
        }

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
