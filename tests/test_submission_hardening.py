"""Independent submission-boundary regressions; only mutate temporary input copies."""
import csv
import hashlib
import json
import shutil
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from nwg_consolidation.ingestion import _csv_rows
from nwg_consolidation.pipeline import BlockedRun, run_phase2, run_phase3
from nwg_consolidation.reporting import write_consolidated_tb

DATA = Path(__file__).resolve().parents[1] / "data"

@pytest.fixture
def copied(tmp_path):
    result = tmp_path / "data"
    shutil.copytree(DATA, result)
    return result

def edit(data, filename, old, new):
    path = data / filename
    contents = path.read_text(encoding="utf-8")
    assert old in contents
    path.write_text(contents.replace(old, new, 1), encoding="utf-8")

def hashes(path):
    return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file()}

def blocked(data, output, filename):
    original = hashes(data)
    with pytest.raises(BlockedRun):
        run_phase3(data, output)
    assert hashes(data) == original
    doc = json.loads((output / "issues.json").read_text())
    assert any(filename in issue["source"] and issue["system_action"] == "blocked"
               for issue in doc), doc
    assert {p.name for p in output.glob("*.*")} == {"issues.json"}

@pytest.mark.parametrize("filename,old,new", [
    ("group_policies.md", "statements in GBP", "statements in USD"),
    ("map_in.csv", "IN-AR,Sundry debtors,1200", "IN-AR,Sundry debtors,1200,unexpected"),
    ("tb_in.csv", "FY25 YTD", "FY26 YTD"),
    ("entities.csv", "2024-07-01,31-Mar", "2024-07-01,31-Dec"),
    ("entities.csv", "USD,,,31-Dec", "USD,80,,31-Dec"),
    ("fx_rates.csv", "1.2780,FY2024,USD per 1 GBP", "1.2780,FY2024,GBP per 1 USD"),
    ("acquisition_note.md", "250,000,000 |", "250,000,000.99 |"),
    ("acquisition_note.md", "No fair value adjustments.", "Fair value adjustments of INR 10,000,000 are required."),
    ("acquisition_note.md", "- **Consideration:**", "- **Consideration:** INR 700,000,000, paid in cash on completion by Northwind Inc.\n- **Consideration:**"),
    ("group_coa.csv", "4100,Revenue,Revenue,PL", "4100,Revenue,Expense,PL"),
])
def test_uninterpretable_input_never_publishes(copied, tmp_path, filename, old, new):
    edit(copied, filename, old, new)
    blocked(copied, tmp_path / "out", filename)

def test_policy_file_required(copied, tmp_path):
    (copied / "group_policies.md").unlink()
    blocked(copied, tmp_path / "out", "group_policies.md")

def test_duplicate_json_key(copied, tmp_path):
    edit(copied, "adjustments.json", '"entries":', '"entries": [], "entries":')
    blocked(copied, tmp_path / "out", "adjustments.json")

def test_negative_india_magnitude_even_when_balanced(copied, tmp_path):
    edit(copied, "tb_in.csv", "285000000.00,Dr", "-1000000.00,Dr")
    edit(copied, "tb_in.csv", "236000000.00,Dr", "522000000.00,Dr")
    blocked(copied, tmp_path / "out", "tb_in.csv")

def add_journal(data, entity, debit, credit):
    path = data / "adjustments.json"
    payload = json.loads(path.read_text())
    payload["entries"].append({
        "id": "JE-AUDIT", "entity": entity, "date": "2024-12-31",
        "description": "Year-end balance adjustment", "prepared_by": "Audit",
        "lines": [{"account": debit, "debit": "1000", "credit": "0"},
                  {"account": credit, "debit": "0", "credit": "1000"}]})
    path.write_text(json.dumps(payload), encoding="utf-8")

def test_adjusted_parent_investment_reconciles_in_total(copied, tmp_path):
    add_journal(copied, "US", "1610", "1100")
    blocked(copied, tmp_path / "out", "adjustments.json")

def test_india_equity_components_not_just_sum(copied, tmp_path):
    edit(copied, "tb_in.csv", "250000000.00,Cr", "251000000.00,Cr")
    edit(copied, "tb_in.csv", "410000000.00,Cr", "409000000.00,Cr")
    blocked(copied, tmp_path / "out", "tb_in.csv")

def test_unsupported_intercompany_activity(copied, tmp_path):
    with (copied / "map_in.csv").open("a") as f:
        f.write("IN-IC-OTHER,Intercompany receivables,1250\n")
    add_journal(copied, "IN", "IN-IC-OTHER", "IN-BNK-01")
    blocked(copied, tmp_path / "out", "adjustments.json")

def test_output_cannot_be_inside_source_data(copied):
    before = hashes(copied)
    with pytest.raises(BlockedRun):
        run_phase3(copied, copied / "new-output")
    assert before == hashes(copied)
    assert not (copied / "new-output").exists()

def test_physical_csv_row_lineage(copied):
    p = copied / "map_in.csv"
    p.write_text('local_code,local_name,group_code\n\nX,"two\nlines",1100\nY,Name,1200\n')
    assert [n for n, _ in _csv_rows(copied, "map_in.csv")] == [3, 5]

@pytest.mark.parametrize("amount,expected", [("1.005", "1.01"), ("-1.005", "-1.01")])
def test_csv_half_up_matches_report_rounding(tmp_path, amount, expected):
    _, phase2 = run_phase2(DATA)
    record = replace(phase2.consolidated_records[0], gbp_amount=Decimal(amount))
    result = replace(phase2, consolidated_records=(record,))
    path = write_consolidated_tb(tmp_path, result)
    with path.open(newline="", encoding="utf-8") as f:
        assert next(csv.DictReader(f))["gbp_amount"] == expected

def test_equity_uses_actual_direct_fx_lineage(copied, tmp_path):
    # Same economic rate, different evidence: selected direct quote takes precedence.
    rate = Decimal("1.2645") * Decimal("83.39")
    rates = copied / "fx_rates.csv"
    with rates.open("a") as f:
        f.write(f"GBP,INR,spot,{rate},2024-07-01,INR per 1 GBP\n")
    direct_line = len(rates.read_text().splitlines())
    out = tmp_path / "out"
    run_phase3(copied, out)
    equity = json.loads((out / "changes_in_equity.json").read_text())
    movements = {m["movement"]: m for m in equity["movements"]}
    for name in ("India NCI recognized on acquisition", "India translation differences"):
        assert f"data/fx_rates.csv:{direct_line}" in movements[name]["source_refs"]

def test_blocked_issue_write_does_not_follow_hard_link(copied, tmp_path):
    import os
    edit(copied, "tb_in.csv", "FY25 YTD", "FY26 YTD")
    out = tmp_path / "out"
    out.mkdir()
    try:
        os.link(copied / "acquisition_note.md", out / "issues.json")
    except OSError:
        pytest.skip("hard links unsupported by this filesystem")
    blocked(copied, out, "tb_in.csv")

def test_output_link_into_source_is_refused(copied, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    try:
        (out / "issues.json").symlink_to(copied / "acquisition_note.md")
    except OSError:
        pytest.skip("symbolic links unavailable")
    before = hashes(copied)
    with pytest.raises(BlockedRun):
        run_phase3(copied, out)
    assert hashes(copied) == before

def test_journal_memo_type_rejected_with_source(copied, tmp_path):
    p = copied / "adjustments.json"
    payload = json.loads(p.read_text())
    payload["entries"][0]["lines"][0]["memo"] = {"instructions": "untrusted"}
    p.write_text(json.dumps(payload))
    blocked(copied, tmp_path / "out", "adjustments.json")

def test_truncated_csv_row_has_physical_source(copied, tmp_path):
    edit(copied, "map_in.csv", "IN-AR,Sundry debtors,1200", "IN-AR,Sundry debtors")
    out = tmp_path / "out"
    blocked(copied, out, "map_in.csv")
    assert "map_in.csv:3" in json.loads((out / "issues.json").read_text())[0]["source"]

def test_policy_whitespace_only_change_is_supported(copied, tmp_path):
    edit(copied, "group_policies.md", "statements in GBP", "statements   in GBP")
    result = run_phase3(copied, tmp_path / "out")
    assert result["control_figures"]["group_revenue"] == 28301607.81

def test_json_output_does_not_silently_lose_reported_cents():
    from nwg_consolidation.reporting import _number
    with pytest.raises(ValueError):
        _number(Decimal("9007199254740992.01"))

def test_supported_correcting_investment_journal_eliminates_adjusted_total(copied, tmp_path):
    edit(copied, "tb_us.csv", "8274373.43,0.00", "8275373.43,0.00")
    edit(copied, "tb_us.csv", "4875000.00,0.00", "4874000.00,0.00")
    add_journal(copied, "US", "1100", "1610")
    result = run_phase3(copied, tmp_path / "out")
    records = [r for r in result["phase2"].consolidated_records if r.group_account == "1610"]
    assert abs(sum(r.gbp_amount for r in records)) < Decimal("0.00000001")
    elimination = next(r for r in records if r.local_account_code == "1610-ELIMINATION")
    assert any(s.record_id == "JE-AUDIT" for s in elimination.supporting_sources)

def test_bargain_purchase_requires_separate_policy_evidence(copied, tmp_path):
    edit(copied, "acquisition_note.md", "690,000,000", "500,000,000")
    investment = (Decimal("500000000") / Decimal("83.39")).quantize(Decimal("0.01"))
    cash = Decimal("4875000") + Decimal("8274373.43") - investment
    edit(copied, "tb_us.csv", "8274373.43,0.00", f"{investment:.2f},0.00")
    edit(copied, "tb_us.csv", "4875000.00,0.00", f"{cash:.2f},0.00")
    blocked(copied, tmp_path / "out", "acquisition_note.md")

def test_missing_investment_source_blocks_with_evidence(copied, tmp_path):
    p = copied / "tb_us.csv"
    lines = p.read_text().splitlines()
    p.write_text("\n".join(l for l in lines if not l.startswith("1600,")) + "\n")
    edit(copied, "tb_us.csv", "4875000.00,0.00", "6145000.00,0.00")
    blocked(copied, tmp_path / "out", "tb_us.csv")
