"""Independent end-to-end regressions for the five requested scenario families."""
import csv
import hashlib
import json
import shutil
import subprocess
import sys
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

import pytest

from nwg_consolidation.pipeline import BlockedRun, run_phase3

DATA = Path(__file__).resolve().parents[1] / "data"
BASE_REVENUE = D("28301607.81")
OFFICIAL = {"consolidated_tb.csv", "balance_sheet.json", "profit_and_loss.json",
            "changes_in_equity.json", "eliminations.csv", "issues.json", "control_figures_mp.json"}


def snapshot(path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.iterdir() if p.is_file()}


@pytest.fixture
def data(tmp_path):
    dest = tmp_path / "data"
    shutil.copytree(DATA, dest)
    before = snapshot(DATA)
    yield dest
    assert snapshot(DATA) == before


def table(path, editor):
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    editor(rows)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def edit(path, match, **changes):
    def change(rows):
        found = [r for r in rows if match(r)]
        assert len(found) == 1
        found[0].update(changes)
    table(path, change)


def add(path, **row):
    table(path, lambda rows: rows.append(row))


def q(value):
    return D(value).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def read_json(out, file):
    return json.loads((out / file).read_text(), parse_float=D)


def independently_verify(data, out, expected_count):
    completed = subprocess.run(
        [sys.executable, str(DATA.parent / "scripts" / "verify_financials.py"), str(data), str(out)],
        capture_output=True, text=True, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert f"PASS: {expected_count} independent original-bundle comparisons" in completed.stdout


def fail_closed(data, out, classification, source):
    # Test real publication and stale-file cleanup, not only helper functions.
    run_phase3(DATA, out)
    before = snapshot(data)
    with pytest.raises(BlockedRun):
        run_phase3(data, out)
    assert snapshot(data) == before
    issues = read_json(out, "issues.json")
    matches = [i for i in issues if i["classification"] == classification
               and i["system_action"] == "blocked" and source in i["source"]]
    assert matches, issues
    assert {p.name for p in out.iterdir() if p.is_file()} == {"issues.json"}
    assert not (out / "transcripts" / "phase3_agent.json").exists()
    return matches


def add_revenue(data, entity, name="External service revenue"):
    add(data / "group_coa.csv", account_code="4110", account_name=name,
        account_type="Revenue", statement="PL", cash_flow_category="Operating",
        normal_balance="Credit")
    if entity == "US":
        # Additional 127,800 USD earned = exactly 100,000 GBP.
        add(data / "tb_us.csv", account_code="4110", account_name=name,
            debit="0", credit="127800")
        edit(data / "tb_us.csv", lambda r: r["account_code"] == "1100", debit="5002800")
        return D("100000")
    if entity == "UK":
        add(data / "map_uk.csv", local_code="4010", local_name=name, group_code="4110")
        add(data / "tb_uk.csv", nominal_code="4010", description=name, cost_centre="",
            txn_currency="GBP", txn_amount="", balance="-100000")
        edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == "1200", balance="1340000")
        return D("100000")
    # Six months of H2 income plus zero April–June rows preserves acquisition-date evidence.
    add(data / "map_in.csv", local_code="IN-SERV", local_name=name, group_code="4110")
    # INR/GBP H2 = 1.2840 * 83.95 = 107.7918. Choose exact +100,000 GBP.
    total = D("10779180")
    add(data / "tb_in.csv", ledger_code="IN-SERV", ledger_name=name, period="FY25 YTD",
        amount=str(total), dr_cr="Cr")
    edit(data / "tb_in.csv", lambda r: r["ledger_code"] == "IN-BNK-01",
         amount=str(D("285000000") + total))
    for month in range(4, 13):
        add(data / "in_pl_monthly.csv", ledger_code="IN-SERV", ledger_name=name,
            month=f"2024-{month:02}", amount=str(total / 6 if month >= 7 else 0), dr_cr="Cr")
    return D("100000")


@pytest.mark.parametrize("entity", ["US", "UK", "IN"])
def test_new_external_revenue_is_included_in_all_reports(data, tmp_path, entity):
    increment = add_revenue(data, entity)
    before = snapshot(data)
    out = tmp_path / "out"
    result = run_phase3(data, out)
    assert snapshot(data) == before
    assert OFFICIAL == {p.name for p in out.iterdir() if p.is_file()}
    figures = read_json(out, "control_figures_mp.json")
    assert figures["group_revenue"] == BASE_REVENUE + increment
    pl = read_json(out, "profit_and_loss.json")
    row = next(r for r in pl["lines"] if r["account_code"] == "4110")
    assert row["amount_gbp"] == increment
    assert pl["revenue_basis"]["external_revenue_accounts"] == ["4100", "4110"]
    assert pl["revenue_basis"]["unresolved_internal_income_gbp"] == D("7949.92")
    assert pl["revenue_basis"]["included_in_external_revenue"] is False
    with (out / "consolidated_tb.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert q(sum((r.gbp_amount for r in result["phase2"].consolidated_records
                  if r.entity_id == entity and r.group_account == "4110"), D(0))) == -increment
    assert any(r["group_account"] == "4110" for r in rows)
    assert next(c for c in result["phase2"].checks
                if c.name == "external_revenue_reconciles_to_ledger").passed
    if entity == "IN":
        assert figures["profit_nci"] == D("80858.06")
        assert figures["nci_closing"] == q((D("710800000") + D("10779180")) * D(".2") / (D("1.2530") * D("85.62")))
    independently_verify(data, out, 54)


def test_additional_intercompany_revenue_is_not_treated_as_external(data, tmp_path):
    add_revenue(data, "US", "Intercompany service revenue")
    fail_closed(data, tmp_path / "out", "unsupported_account_activity", "tb_us.csv")


@pytest.mark.parametrize("bank,currency,closing", [
    ("1210", "SGD", False), ("1210", "SGD", True), ("1200", "USD", True),
])
def test_zero_foreign_amount_with_nonzero_carrying_balance_blocks(data, tmp_path, bank, currency, closing):
    edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == bank,
         txn_currency=currency, txn_amount="0.00",
         **({"description": "Bank - Barclays USD"} if bank == "1200" else {}))
    if currency == "SGD" and closing:
        add(data / "fx_rates.csv", base_currency="GBP", quote_currency="SGD",
            rate_type="closing", rate="1.75", as_of="2024-12-31", convention="SGD per 1 GBP")
    fail_closed(data, tmp_path / "out", "invalid_transaction_amount", "tb_uk.csv")


def test_genuine_zero_foreign_bank_is_not_rejected(data, tmp_path):
    # Move the whole carrying balance to the GBP bank; the TB remains balanced.
    edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == "1210", txn_amount="0", balance="0")
    edit(data / "tb_uk.csv", lambda r: r["nominal_code"] == "1200", balance="1263010")
    add(data / "fx_rates.csv", base_currency="GBP", quote_currency="SGD",
        rate_type="closing", rate="1.75", as_of="2024-12-31", convention="SGD per 1 GBP")
    result = run_phase3(data, tmp_path / "out")
    assert result["control_figures"]["sgd_bank_gbp"] == 0


@pytest.mark.parametrize("kind,period", [
    ("opening", "2023-12-31"), ("average", "FY2024"),
    ("h2_average", "2024-07-01 to 2024-12-31"), ("spot", "2024-07-01"),
    ("closing", "2024-12-31"),
])
def test_conflicting_direct_and_cross_rates_block(data, tmp_path, kind, period):
    add(data / "fx_rates.csv", base_currency="GBP", quote_currency="INR",
        rate_type=kind, rate="120.0000", as_of=period, convention="INR per 1 GBP")
    matches = fail_closed(data, tmp_path / "out", "fx_rate_conflict", "fx_rates.csv")
    assert any(kind in row["message"] for row in matches)
    assert any(len(row.get("supporting_sources", [])) >= 2 for row in matches)


@pytest.mark.parametrize("direct", ["107.281860", "107.28"])
def test_consistent_direct_rate_or_rounding_uses_direct_quote(data, tmp_path, direct):
    # Exact cross: 1.2530 * 85.62 = 107.281860.
    add(data / "fx_rates.csv", base_currency="GBP", quote_currency="INR",
        rate_type="closing", rate=direct, as_of="2024-12-31", convention="INR per 1 GBP")
    out = tmp_path / "out"
    result = run_phase3(data, out)
    assert D(str(result["control_figures"]["goodwill_closing"])) == q(D("147600000") / D(direct))
    assert D(str(result["control_figures"]["nci_closing"])) == q(D("142160000") / D(direct))
    independently_verify(data, out, 53)


@pytest.mark.parametrize("variant", ["replace", "append", "table"])
def test_changed_or_contradictory_fair_value_evidence_blocks(data, tmp_path, variant):
    path = data / "acquisition_note.md"
    note = path.read_text()
    if variant == "replace":
        note = note.replace("No fair value adjustments.", "Fair value uplift of INR 10,000,000 for property.")
    elif variant == "append":
        note += "\n- Fair value uplift of INR 10,000,000 for property.\n"
    else:
        note = note.replace("| **Net assets at completion**", "| Fair value uplift | 10,000,000 |\n| **Net assets at completion**")
    path.write_text(note, encoding="utf-8")
    fail_closed(data, tmp_path / "out", "input_load_failure", "acquisition_note.md")


@pytest.mark.parametrize("entity,code,offset", [
    ("US", "1600", "6145000.00"), ("US", "1610", "13149373.43"),
    ("IN", "IN-SC", "270000000.00"), ("IN", "IN-RE", "110000000.00"),
])
def test_missing_each_acquisition_account_blocks_even_if_tb_balances(data, tmp_path, entity, code, offset):
    if entity == "US":
        tb = data / "tb_us.csv"
        table(tb, lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["account_code"] != code]))
        edit(tb, lambda r: r["account_code"] == "1100", debit=offset)
    else:
        tb = data / "tb_in.csv"
        table(tb, lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["ledger_code"] != code]))
        edit(tb, lambda r: r["ledger_code"] == "IN-PPE", amount=offset)
    matches = fail_closed(data, tmp_path / "out", "required_acquisition_account_missing", tb.name)
    assert any(i["source"].endswith("#" + code) for i in matches)
    # The missing-account check was not masked by an unbalanced TB.
    assert not any(i["classification"] == "unbalanced_trial_balance"
                   for i in read_json(tmp_path / "out", "issues.json"))


@pytest.mark.parametrize("entity,local,bank,amount", [
    ("US", "4110", "1100", "1278"),
    ("IN", "IN-SERV", "IN-BNK-01", "107791.80"),
])
def test_new_external_revenue_from_posted_journal(data, tmp_path, entity, local, bank, amount):
    name = "External service revenue"
    add(data / "group_coa.csv", account_code="4110", account_name=name,
        account_type="Revenue", statement="PL", cash_flow_category="Operating", normal_balance="Credit")
    if entity == "IN":
        add(data / "map_in.csv", local_code=local, local_name=name, group_code="4110")
    path = data / "adjustments.json"
    doc = json.loads(path.read_text())
    doc["entries"].append({"id": "JE-AUDIT-REV", "entity": entity,
        "date": "2024-12-31", "description": "Recognize earned service revenue",
        "prepared_by": "Audit", "lines": [
            {"account": bank, "debit": amount, "credit": "0"},
            {"account": local, "debit": "0", "credit": amount}]})
    path.write_text(json.dumps(doc))
    result = run_phase3(data, tmp_path / "out")
    assert result["control_figures"]["journals"]["posted"] == 15
    assert D(str(result["control_figures"]["group_revenue"])) == BASE_REVENUE + D("1000")
    assert any(r.source.record_id == "JE-AUDIT-REV" and r.group_account == "4110"
               for r in result["phase2"].consolidated_records)


def test_internal_india_monthly_revenue_with_zero_ytd_still_blocks(data, tmp_path):
    name = "Intercompany service revenue"
    add(data / "group_coa.csv", account_code="4110", account_name=name,
        account_type="Revenue", statement="PL", cash_flow_category="Operating", normal_balance="Credit")
    add(data / "map_in.csv", local_code="IN-ICREV", local_name=name, group_code="4110")
    add(data / "tb_in.csv", ledger_code="IN-ICREV", ledger_name=name, period="FY25 YTD",
        amount="0", dr_cr="Cr")
    # Zero year-to-date, but active in both pre/post-acquisition periods.
    # Reallocate existing sales so pre and post total profit and the TB reconcile.
    for month in range(4, 13):
        add(data / "in_pl_monthly.csv", ledger_code="IN-ICREV", ledger_name=name,
            month=f"2024-{month:02}", amount="6000000" if month in {4, 7} else "0",
            dr_cr="Dr" if month == 4 else "Cr")
    edit(data / "in_pl_monthly.csv", lambda r: r["ledger_code"] == "IN-REV" and r["month"] == "2024-04",
         amount="71600000")
    edit(data / "in_pl_monthly.csv", lambda r: r["ledger_code"] == "IN-REV" and r["month"] == "2024-07",
         amount="59550000")
    fail_closed(data, tmp_path / "out", "unsupported_account_activity", "in_pl_monthly.csv")


def test_conflicting_sgd_direct_and_cross_rates_block(data, tmp_path):
    add(data / "fx_rates.csv", base_currency="USD", quote_currency="SGD",
        rate_type="closing", rate="1.35", as_of="2024-12-31", convention="SGD per 1 USD")
    add(data / "fx_rates.csv", base_currency="GBP", quote_currency="SGD",
        rate_type="closing", rate="2.00", as_of="2024-12-31", convention="SGD per 1 GBP")
    fail_closed(data, tmp_path / "out", "fx_rate_conflict", "fx_rates.csv")
