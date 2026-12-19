"""Regression tests for independently reproduced defects 3–12.

All mutations occur only in a temporary copy. Assertions use the source evidence,
not the output of the function under test as its own expected-value oracle.
"""
import csv
import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from nwg_consolidation.pipeline import BlockedRun, run_phase2, run_phase3

DATA = Path(__file__).resolve().parents[1] / "data"

@pytest.fixture
def copied_data(tmp_path):
    target = tmp_path / "data"
    shutil.copytree(DATA, target)
    return target

def change(data, filename, before, after):
    path = data / filename
    text = path.read_text(encoding="utf-8")
    assert before in text
    path.write_text(text.replace(before, after, 1), encoding="utf-8")

def edit_journal(data, journal_id, edit):
    path = data / "adjustments.json"
    doc = json.loads(path.read_text())
    edit(next(j for j in doc["entries"] if j["id"] == journal_id))
    path.write_text(json.dumps(doc), encoding="utf-8")

def read_issues(output):
    return json.loads((output / "issues.json").read_text(encoding="utf-8"))

def assert_blocked(data, output, classification):
    with pytest.raises(BlockedRun):
        run_phase3(data, output)
    issues = read_issues(output)
    assert any(i["classification"] == classification and i["system_action"] == "blocked" for i in issues)
    assert {p.name for p in output.glob("*.*")} == {"issues.json"}
    return issues

@pytest.mark.parametrize("replacement,classification", [
    ("", "unmapped_trial_balance_account"),
    ("4000,Sales,6500\n", "suspect_account_mapping"),
    ("4000,Sales,9999\n", "invalid_mapping"),
])
def test_bad_sales_mapping_blocks_reporting(copied_data, tmp_path, replacement, classification):
    change(copied_data, "map_uk.csv", "4000,Sales,4100\n", replacement)
    issues = assert_blocked(copied_data, tmp_path / "output", classification)
    if classification != "invalid_mapping":
        assert any(i["amount"] == "-9850000.00" and i["currency"] == "GBP" for i in issues)

def test_monthly_duplicate_and_missing_month_block_even_if_ytd_ties(copied_data, tmp_path):
    change(copied_data, "in_pl_monthly.csv", "IN-REV,Revenue from operations,2024-12",
           "IN-REV,Revenue from operations,2024-06")
    issues = assert_blocked(copied_data, tmp_path / "output", "duplicate_monthly_record")
    assert any(i["classification"] == "missing_monthly_period" and "2024-12" in i["message"] for i in issues)

def test_monthly_change_without_tb_change_blocks(copied_data, tmp_path):
    change(copied_data, "in_pl_monthly.csv", "2024-12,78660000", "2024-12,79660000")
    assert_blocked(copied_data, tmp_path / "output", "india_monthly_to_tb_mismatch")

def test_pre_acquisition_journal_must_reconcile_closing_assets(copied_data, tmp_path):
    edit_journal(copied_data, "JE-012", lambda j: j.update(date="2024-06-30"))
    _, phase2 = run_phase2(copied_data)
    assert phase2.acquisition.closing_net_assets_inr == Decimal("710800000")
    assert phase2.acquisition.post_acquisition_profit_inr == Decimal("34650000")
    issues = assert_blocked(copied_data, tmp_path / "output", "india_net_assets_mismatch")
    assert any(i["amount"] == "-1850000.00" for i in issues if i["classification"] == "india_net_assets_mismatch")

@pytest.mark.parametrize("before,after,classification", [
    ("INR,80,2024-07-01", "INR,70,2024-07-01", "acquisition_ownership_conflict"),
    ("INR,80,2024-07-01", "INR,80,2024-10-01", "acquisition_date_conflict"),
])
def test_master_acquisition_conflicts_block(copied_data, tmp_path, before, after, classification):
    change(copied_data, "entities.csv", before, after)
    assert_blocked(copied_data, tmp_path / "output", classification)

def test_missing_required_fx_creates_issues_and_removes_stale_reports(copied_data, tmp_path):
    output = tmp_path / "output"
    run_phase3(DATA, output)
    path = copied_data / "fx_rates.csv"
    path.write_text("\n".join(line for line in path.read_text().splitlines()
                      if not line.startswith("USD,INR,h2_average,")) + "\n")
    issues = assert_blocked(copied_data, output, "required_fx_rate_missing")
    assert any("GBP/INR h2_average" in i["message"] for i in issues)
    assert not (output / "transcripts" / "phase3_agent.json").exists()

@pytest.mark.parametrize("before,after", [
    ("UK,US,INV-US-2201", "UK,IN,INV-US-2201"),
    ("UK,US,INV-US-2201,2024-03-31", "UK,US,INV-US-2201,2025-03-31"),
    ("157460.00,GBP,124770.21", "157460.00,SGD,124770.21"),
])
def test_intercompany_invalid_counterparty_date_or_currency_blocks(copied_data, tmp_path, before, after):
    change(copied_data, "intercompany.csv", before, after)
    assert_blocked(copied_data, tmp_path / "output", "intercompany_invalid_document")
    _, diagnostic = run_phase2(copied_data)
    assert not any(r.adjustment and "matched intercompany" in r.adjustment for r in diagnostic.consolidated_records)

def test_intercompany_uk_booked_amount_must_tie_to_tb(copied_data, tmp_path):
    change(copied_data, "intercompany.csv", "124770.21", "174770.21")
    issues = assert_blocked(copied_data, tmp_path / "output", "intercompany_tb_mismatch")
    assert any(i["amount"] == "-50000.00" and "2150" in i["message"] for i in issues)
    assert any(i["amount"] == "-50000.00" and "6300" in i["message"] for i in issues)

def test_intercompany_uk_transaction_amount_must_tie(copied_data, tmp_path):
    change(copied_data, "tb_uk.csv", "-629840.00", "-629841.00")
    assert_blocked(copied_data, tmp_path / "output", "intercompany_tb_mismatch")

def test_small_valid_spot_rate_change_does_not_fail_precision(copied_data, tmp_path):
    change(copied_data, "fx_rates.csv", "GBP,USD,spot,1.2645", "GBP,USD,spot,1.2646")
    result = run_phase3(copied_data, tmp_path / "output")
    assert all(c.passed for c in result["phase2"].checks if c.blocking)
    # Closing goodwill uses the unchanged closing cross-rate.
    assert result["control_figures"]["goodwill_closing"] == 1375815.07

def test_invalid_journal_line_is_rejected_and_reported(copied_data, tmp_path):
    def negative(j):
        j["lines"][0]["debit"] = "-85000.00"
        j["lines"][1]["credit"] = "-85000.00"
    edit_journal(copied_data, "JE-001", negative)
    result = run_phase3(copied_data, tmp_path / "output")
    assert result["control_figures"]["journals"] == {"posted": 13, "rejected": 3, "held": 4}
    records = [i for i in read_issues(tmp_path / "output") if i["classification"] == "invalid_journal_line"]
    assert len(records) == 2
    assert all("#JE-001" in i["source"] and i["system_action"] == "blocked" and i["amount"] == "85000.00" for i in records)

def append_parent_journal(data, code, transaction_date="2024-12-31"):
    path = data / "adjustments.json"
    doc = json.loads(path.read_text())
    doc["entries"].append({
        "id": "JE-TEST-EQUITY", "entity": "US", "date": transaction_date,
        "description": "Supported parent equity movement", "prepared_by": "test",
        "lines": [
            {"account": "1100", "debit": "125300.00", "credit": "0.00"},
            {"account": code, "debit": "0.00", "credit": "125300.00"},
        ],
    })
    path.write_text(json.dumps(doc), encoding="utf-8")

def test_parent_capital_journal_is_translated_at_transaction_date(copied_data, tmp_path):
    append_parent_journal(copied_data, "3100")
    result = run_phase3(copied_data, tmp_path / "output")
    bs = json.loads(result["paths"]["balance_sheet"].read_text())
    equity = json.loads(result["paths"]["changes_in_equity"].read_text())
    assert next(r["amount_gbp"] for r in bs["equity"] if r["account_code"] == "3100") == 1350000.00
    assert equity["opening_balances"]["share_capital"] == 1250000.00
    assert equity["closing_balances"]["share_capital"]["amount_gbp"] == 1350000.00
    move = next(r for r in equity["movements"] if r["movement"] == "Parent share capital movement")
    assert move["owners_gbp"] == 100000.00
    assert "data/fx_rates.csv:6" in move["source_refs"]
    assert next(r["amount_gbp"] for r in bs["assets"] if r["account_code"] == "1100") == 7910225.90
    assert next(i.amount.quantize(Decimal(".01")) for i in result["issues"]
                if i.issue_id == "CONSOLIDATED-TB-TRANSLATION-RESIDUAL") == Decimal("1107945.62")

def test_parent_direct_retained_earnings_movement_is_disclosed(copied_data, tmp_path):
    append_parent_journal(copied_data, "3200")
    result = run_phase3(copied_data, tmp_path / "output")
    equity = json.loads(result["paths"]["changes_in_equity"].read_text())
    move = next(r for r in equity["movements"] if r["movement"] == "Parent direct retained earnings movement")
    assert move["owners_gbp"] == 100000.00
    assert equity["closing_balances"]["retained_earnings"]["amount_gbp"] is None
    assert equity["closing_balances"]["retained_earnings"]["supported_parent_retained_earnings_movement_gbp"] == 100000.00

def test_parent_equity_movement_without_historical_rate_blocks(copied_data, tmp_path):
    append_parent_journal(copied_data, "3100", "2024-08-01")
    assert_blocked(copied_data, tmp_path / "output", "equity_movement_missing_evidence")

def test_tb_lineage_and_closing_eliminations_reconcile(tmp_path):
    result = run_phase3(DATA, tmp_path / "output")
    with result["paths"]["consolidated_tb"].open(newline="") as f:
        tb = list(csv.DictReader(f))
    with result["paths"]["eliminations"].open(newline="") as f:
        elim = list(csv.DictReader(f))
    assert all(r["supporting_sources"] for r in tb)
    us_cash = next(r for r in tb if r["entity_id"] == "US" and r["local_account_code"] == "1100" and not r["adjustment"])
    assert {"data/tb_us.csv:2", "data/fx_rates.csv:6"} <= set(us_cash["supporting_sources"].split(";"))
    ic = next(r for r in tb if r["group_account"] == "1250" and r["adjustment"] == "matched intercompany balance elimination")
    assert {f"data/intercompany.csv:{i}" for i in (2,3,4,5,7,8,9,10)} <= set(ic["supporting_sources"].split(";"))
    nci = next(r for r in tb if r["local_account_code"] == "NCI")
    assert {"data/tb_in.csv:2", "data/fx_rates.csv:11", "data/entities.csv:4"} <= set(nci["supporting_sources"].split(";"))
    assert any("#JE-020" in ref for ref in nci["supporting_sources"].split(";"))
    actual = next(r for r in elim if r["elimination"] == "India acquisition investment elimination")
    reference = next(r for r in elim if r["entry_stage"] == "acquisition_date_reference" and r["account_code"] == "1610")
    assert actual["gbp_amount"] == "-6603649.98" and reference["gbp_amount"] == "-6543593.06"
    for row in (r for r in elim if r["entry_stage"] == "closing_ledger"):
        assert any(t["adjustment"] == row["elimination"] and t["group_account"] == row["account_code"]
                   and t["gbp_amount"] == row["gbp_amount"] for t in tb)
    assert sum(Decimal(r["gbp_amount"]) for r in elim if r["entry_stage"] == "acquisition_date_reference") == 0
    assert all(r["source_record_id"] for r in tb if r["source_file"] == "data/adjustments.json")

def test_missing_fx_file_creates_structured_issue(copied_data, tmp_path):
    (copied_data / "fx_rates.csv").unlink()
    issues = assert_blocked(copied_data, tmp_path / "output", "input_load_failure")
    assert any(i["source"].startswith("data/fx_rates.csv") for i in issues if i["classification"] == "input_load_failure")

def test_acquisition_note_total_conflict_blocks(copied_data, tmp_path):
    change(copied_data, "acquisition_note.md", "678,000,000", "679,000,000")
    assert_blocked(copied_data, tmp_path / "output", "acquisition_net_assets_total_conflict")
