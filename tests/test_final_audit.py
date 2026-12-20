"""Focused regressions for the eight defect groups found in the latest audit.

All mutations use temporary copies; expected numbers derive from source values.
"""
import csv
import json
import shutil
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest

from nwg_consolidation.pipeline import BlockedRun, run_phase3

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def data(tmp_path):
    dest = tmp_path / "data"
    shutil.copytree(DATA, dest)
    return dest


def mutate(path, editor):
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    editor(rows)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fields)
        writer.writeheader()
        writer.writerows(rows)


def edit(path, pred, **values):
    def change(rows):
        selected = [r for r in rows if pred(r)]
        assert len(selected) == 1
        selected[0].update(values)
    mutate(path, change)


def journal_edit(data, journal_id, editor):
    path = data / "adjustments.json"
    payload = json.loads(path.read_text())
    editor(next(j for j in payload["entries"] if j["id"] == journal_id))
    path.write_text(json.dumps(payload), encoding="utf-8")


def issues(output):
    return json.loads((output / "issues.json").read_text())


def blocked(data, output, classification, *, stale=True):
    if stale:
        run_phase3(DATA, output)
    with pytest.raises(BlockedRun):
        run_phase3(data, output)
    found = issues(output)
    assert any(i["classification"] == classification and i["system_action"] == "blocked" for i in found)
    assert {p.name for p in output.iterdir() if p.is_file()} == {"issues.json"}
    assert not (output / "transcripts" / "phase3_agent.json").exists()
    assert not list(output.glob(".phase3-*"))
    return found


# 1. FX cannot be used merely because its rate_type says closing/average/spot.
@pytest.mark.parametrize("kind,as_of", [
    ("closing", "2023-12-31"),
    ("average", "FY2023"),
    ("h2_average", "2024-01-01 to 2024-06-30"),
    ("spot", "2024-06-30"),
])
def test_wrong_fx_period_blocks(data, tmp_path, kind, as_of):
    edit(data / "fx_rates.csv", lambda r: r["base_currency"] == "GBP"
         and r["quote_currency"] == "USD" and r["rate_type"] == kind, as_of=as_of)
    found = blocked(data, tmp_path / "output", "invalid_fx_period")
    assert any("data/fx_rates.csv:" in i["source"] for i in found if i["classification"] == "invalid_fx_period")


# 2. Unsupported UK ownership/date or functional currency cannot produce unchanged reports.
@pytest.mark.parametrize("change,classification", [
    ({"ownership_pct": "75"}, "unsupported_uk_ownership_or_period"),
    ({"acquisition_date": "2024-10-01"}, "unsupported_uk_ownership_or_period"),
    ({"acquisition_date": ""}, "unsupported_uk_ownership_or_period"),
    ({"functional_currency": "USD"}, "unsupported_entity_currency"),
])
def test_uk_master_changes_block(data, tmp_path, change, classification):
    edit(data / "entities.csv", lambda r: r["entity_id"] == "UK", **change)
    found = blocked(data, tmp_path / "output", classification)
    assert any(i["source"] == "data/entities.csv:3" for i in found if i["classification"] == classification)


# 3. Opening equity must be supplied at the correct date.
@pytest.mark.parametrize("code", ["3100", "3200", "3300", "3400"])
def test_missing_opening_equity_blocks(data, tmp_path, code):
    mutate(data / "prior_year_group.csv", lambda rows: rows.__setitem__(
        slice(None), [r for r in rows if r["group_account"] != code]))
    found = blocked(data, tmp_path / "output", "missing_opening_equity", stale=False)
    assert any(i["source"] == f"data/prior_year_group.csv#{code}" for i in found)


def test_stale_opening_equity_blocks(data, tmp_path):
    edit(data / "prior_year_group.csv", lambda r: r["group_account"] == "3100", as_of="2022-12-31")
    blocked(data, tmp_path / "output", "invalid_opening_equity")


# 4. Reversal needs an actual posted, same-entity source, not merely an ID.
@pytest.mark.parametrize("reference", ["JE-006", "JE-007", "JE-009", ""])
def test_invalid_reversal_reference_stays_held(data, tmp_path, reference):
    journal_edit(data, "JE-009", lambda j: j.update(description=f"Reverse Q3 consultancy accrual {reference}"))
    result = run_phase3(data, tmp_path / "output")
    assert result["control_figures"]["journals"] == {"posted": 14, "rejected": 2, "held": 4}
    assert any(i["classification"] == "unverified_reversal_reference" and i["source"].endswith("#JE-009")
               and i["system_action"] == "held" for i in issues(tmp_path / "output"))
    assert not any(r.source.record_id == "JE-009" for r in result["phase2"].consolidated_records)


def test_valid_same_entity_exact_reversal_posts(data, tmp_path):
    # JE-007 is a valid UK debit 7500 6800 / credit 2109 6800.
    def inverse(journal):
        journal["description"] = "Reverse utilities accrual JE-007"
        journal["lines"] = [
            {"account": "2109", "debit": "6800.00", "credit": "0.00"},
            {"account": "7500", "debit": "0.00", "credit": "6800.00"},
        ]
    journal_edit(data, "JE-009", inverse)
    result = run_phase3(data, tmp_path / "output")
    assert result["control_figures"]["journals"] == {"posted": 15, "rejected": 2, "held": 3}
    posted = [r for r in result["phase2"].consolidated_records if r.source.record_id in {"JE-007", "JE-009"}]
    assert len(posted) == 4
    for code in ("2200", "6500"):
        assert sum(r.gbp_amount for r in posted if r.group_account == code) == 0


# 5. Foreign currency monetary items beyond the original two accounts.
def test_other_uk_usd_bank_is_remeasured_and_auditable(data, tmp_path):
    edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == "1200",
         description="Bank - Barclays USD", txn_currency="USD", txn_amount="1500000.00")
    edit(data / "map_uk.csv", lambda r: r["local_code"] == "1200", local_name="Bank - Barclays USD")
    result = run_phase3(data, tmp_path / "output")
    rows = result["phase2"].consolidated_records
    bank = [r for r in rows if r.entity_id == "UK" and r.local_account_code == "1200"]
    expected = Decimal("1500000") / Decimal("1.253")
    assert sum(r.gbp_amount for r in bank) == expected
    adjustment = [r for r in rows if r.adjustment == "UK foreign monetary remeasurement"]
    assert len(adjustment) == 2 and sum(r.gbp_amount for r in adjustment) == 0
    assert next(r.gbp_amount for r in adjustment if r.group_account == "7300").quantize(
        Decimal(".01"), rounding=ROUND_HALF_UP) == Decimal("42873.10")
    with (tmp_path / "output" / "eliminations.csv").open(newline="") as f:
        entries = [r for r in csv.DictReader(f) if r["elimination"] == "UK foreign monetary remeasurement"]
    assert len(entries) == 2
    assert all("data/tb_uk.csv:2" in r["supporting_sources"] and
               "data/fx_rates.csv:6" in r["supporting_sources"] for r in entries)


def test_new_foreign_monetary_rate_missing_blocks(data, tmp_path):
    edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == "1200", txn_currency="EUR", txn_amount="1500000")
    blocked(data, tmp_path / "output", "foreign_monetary_rate_missing")


# 6. Malformed parsing and report failures must not expose stale reports.
@pytest.mark.parametrize("value", ["", "not a number", "NaN"])
def test_invalid_sgd_transaction_amount_blocks(data, tmp_path, value):
    edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == "1210", txn_amount=value)
    blocked(data, tmp_path / "output", "invalid_transaction_amount")


def test_missing_journal_field_blocks_with_source(data, tmp_path):
    journal_edit(data, "JE-001", lambda j: j["lines"][0].pop("credit"))
    found = blocked(data, tmp_path / "output", "input_load_failure")
    assert any(i["source"].startswith("data/adjustments.json") and "JE-001 line 1" in i["message"]
               for i in found)


def test_unexpected_report_failure_clears_old_outputs(data, tmp_path, monkeypatch):
    from nwg_consolidation import pipeline
    output = tmp_path / "output"
    run_phase3(DATA, output)
    def fail(*args, **kwargs):
        raise KeyError("simulated report error")
    monkeypatch.setattr(pipeline, "write_changes_in_equity", fail)
    blocked(data, output, "pipeline_failure", stale=False)


# 7. Both new asset and liability codes present in the group chart must appear.
@pytest.mark.parametrize("code,kind,old,amount", [
    ("1750", "Asset", "1400", Decimal("167597.77")),
    ("2550", "Liability", "2500", Decimal("2793296.09")),
])
def test_valid_new_bs_account_is_reported(data, tmp_path, code, kind, old, amount):
    label = f"Other {kind.lower()}"
    mutate(data / "group_coa.csv", lambda rows: rows.append(
        {"account_code": code, "account_name": label, "account_type": kind,
         "statement": "BS", "cash_flow_category": "Investing", "normal_balance": "Debit" if kind == "Asset" else "Credit"}))
    edit(data / "tb_us.csv", lambda r: r["account_code"] == old, account_code=code, account_name=label)
    run_phase3(data, tmp_path / "output")
    statement = json.loads((tmp_path / "output" / "balance_sheet.json").read_text())
    row = next(r for r in statement["assets" if kind == "Asset" else "liabilities"] if r["account_code"] == code)
    assert Decimal(str(row["amount_gbp"])) == amount


# 8. Missing or stale reconciliation controls are explicitly flagged, not guessed.
def test_missing_uk_subledger_controls_are_reported(data, tmp_path):
    mutate(data / "subledger_controls.csv", lambda rows: rows.__setitem__(
        slice(None), [r for r in rows if r["entity_id"] != "UK"]))
    result = run_phase3(data, tmp_path / "output")
    found = [i for i in issues(tmp_path / "output") if i["classification"] == "missing_subledger_control"]
    assert len(found) == 2 and all(i["system_action"] == "flagged" for i in found)
    assert len([c for c in result["phase1"].checks if c.name.startswith("subledger_missing:UK") and not c.passed]) == 2


def test_stale_matching_subledger_control_does_not_pass(data, tmp_path):
    edit(data / "subledger_controls.csv", lambda r: r["entity_id"] == "UK"
         and r["ledger"] == "Accounts receivable (trade)", as_of="2023-12-31", control_total="1985000.00")
    result = run_phase3(data, tmp_path / "output")
    assert any(i["classification"] == "invalid_subledger_control" and i["source"] == "data/subledger_controls.csv:4"
               for i in issues(tmp_path / "output"))
    assert not any(c.name == "subledger:UK:1200" and c.passed for c in result["phase1"].checks)
