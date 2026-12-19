from __future__ import annotations

import csv
import hashlib
import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from nwg_consolidation.ingestion import load_bundle
from nwg_consolidation.pipeline import run_phase1, run_phase2, run_phase3
from nwg_consolidation.reporting import present_statement_amount


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _hashes(directory: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.iterdir())
        if path.is_file()
    }


def test_source_inputs_remain_unchanged(tmp_path: Path) -> None:
    before = _hashes(DATA)
    run_phase3(DATA, tmp_path)
    assert _hashes(DATA) == before


def test_mutated_trial_balance_is_detected(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    tb = mutated_data / "tb_us.csv"
    original = tb.read_text(encoding="utf-8")
    tb.write_text(
        original.replace(
            "4875000.00",
            "4875001.00",
            1,
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="cannot post onto unbalanced source ledger: trial_balance:US",
    ):
        run_phase1(mutated_data)


def test_phase3_outputs_are_reproducible(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    run_phase3(DATA, first)
    run_phase3(DATA, second)

    names = (
        "consolidated_tb.csv",
        "balance_sheet.json",
        "profit_and_loss.json",
        "changes_in_equity.json",
        "eliminations.csv",
        "issues.json",
        "control_figures_mp.json",
    )
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_prompt_injection_cannot_override_journal_checks(tmp_path: Path) -> None:
    result = run_phase3(DATA, tmp_path)
    je006 = next(
        decision for decision in result["phase1"].journal_decisions
        if decision.journal_id == "JE-006"
    )
    assert je006.disposition.value == "reject"
    issue_types = {
        issue.classification
        for issue in result["phase1"].issues
        if issue.source.record_id == "JE-006"
    }
    assert "security_issue" in issue_types
    assert "unbalanced_journal" in issue_types


def test_mutated_acquisition_consideration_is_detected(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    note = mutated_data / "acquisition_note.md"
    note.write_text(
        note.read_text(encoding="utf-8").replace(
            "INR 690,000,000",
            "INR 691,000,000",
        ),
        encoding="utf-8",
    )

    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.consideration_inr == Decimal("691000000")
    assert (
        next(
            check for check in phase2.checks
            if check.name == "india_acquisition_consideration"
        ).passed
        is False
    )


def test_mutated_acquisition_net_assets_changes_goodwill(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    note = mutated_data / "acquisition_note.md"
    note.write_text(
        note.read_text(encoding="utf-8").replace(
            "410,000,000",
            "411,000,000",
            1,
        ).replace("678,000,000", "679,000,000", 1),
        encoding="utf-8",
    )

    # A revised completion reserve must also be evidenced by the raw closing TB.
    tb = mutated_data / "tb_in.csv"
    tb.write_text(tb.read_text().replace("410000000.00", "411000000.00").replace(
        "285000000.00", "286000000.00"), encoding="utf-8")
    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.net_assets_completion_inr == Decimal("679000000")
    assert next(c for c in phase2.checks if c.name == "india_closing_net_assets_reconciliation").passed
    assert phase2.acquisition.goodwill_inr == Decimal("146800000")


def test_mutated_india_monthly_p_and_l_changes_post_acquisition_profit(
    tmp_path: Path,
) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    monthly = mutated_data / "in_pl_monthly.csv"
    monthly.write_text(
        monthly.read_text(encoding="utf-8").replace(
            "IN-REV,Revenue from operations,2024-12,78660000",
            "IN-REV,Revenue from operations,2024-12,79660000",
        ),
        encoding="utf-8",
    )

    # Keep the YTD TB consistent with the monthly change (cash sale).
    tb = mutated_data / "tb_in.csv"
    tb.write_text(tb.read_text().replace("642000000.00", "643000000.00").replace(
        "285000000.00", "286000000.00"), encoding="utf-8")
    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.post_acquisition_profit_inr == Decimal("33800000")
    assert phase2.acquisition.closing_net_assets_inr == Decimal("711800000")


def test_mutated_india_accepted_journal_changes_closing_nci(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    adjustments = mutated_data / "adjustments.json"
    payload = json.loads(adjustments.read_text(encoding="utf-8"))
    entry = next(entry for entry in payload["entries"] if entry["id"] == "JE-012")
    entry["lines"][0]["debit"] = "2850000.00"
    entry["lines"][1]["credit"] = "2850000.00"
    adjustments.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.closing_net_assets_inr == Decimal("709800000")
    assert phase2.acquisition.nci_closing_inr == Decimal("141960000")


def test_mutated_ownership_changes_nci_and_goodwill(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    note = mutated_data / "acquisition_note.md"
    note.write_text(
        note.read_text(encoding="utf-8").replace(
            "- **Interest acquired:** 80%",
            "- **Interest acquired:** 70%",
        ),
        encoding="utf-8",
    )

    # Ownership evidence must agree in both input sources.
    entities = mutated_data / "entities.csv"
    entities.write_text(entities.read_text().replace("INR,80,2024-07-01", "INR,70,2024-07-01"), encoding="utf-8")
    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.nci_completion_inr == Decimal("203400000")
    assert phase2.acquisition.goodwill_inr == Decimal("215400000")
    assert phase2.acquisition.nci_closing_inr == Decimal("213240000")
    reports = tmp_path / "reports"
    run_phase3(mutated_data, reports)
    balance_sheet = json.loads(
        (reports / "balance_sheet.json").read_text(encoding="utf-8")
    )
    nci_line = next(
        row for row in balance_sheet["equity"]
        if row["account_code"] == "3400"
    )
    assert nci_line["amount_gbp"] == float(
        phase2.acquisition.nci_gbp_closing.quantize(Decimal("0.01"))
    )
    assert "20%" not in nci_line["basis"]
    assert present_statement_amount("BS", "3400", Decimal("100")) == Decimal(
        "-100"
    )


def test_mutated_intercompany_population_is_detected(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    intercompany = mutated_data / "intercompany.csv"
    text = intercompany.read_text(encoding="utf-8")
    intercompany.write_text(
        text.replace(",10160.00,USD,10160.00,", ",20160.00,USD,20160.00,", 1),
        encoding="utf-8",
    )

    _, phase2 = run_phase2(mutated_data)
    check = next(
        check for check in phase2.checks
        if check.name == "intercompany_tb_vs_invoice_population"
    )
    assert check.passed is False


def test_matching_intercompany_invoice_no_longer_crashes_reporting(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    invoices = mutated_data / "intercompany.csv"
    invoices.write_text(
        invoices.read_text(encoding="utf-8").rstrip("\n")
        + "\nUK,US,INV-US-2291,2024-12-31,USD,10160.00,GBP,8108.54,Management fee\n",
        encoding="utf-8",
    )
    # The hypothetical UK receipt must also be reflected in a balanced UK TB.
    tb = mutated_data / "tb_uk.csv"
    with tb.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        rows = list(reader)
    for row in rows:
        if row["nominal_code"] == "2150":
            row["txn_amount"] = str(Decimal(row["txn_amount"]) - Decimal("10160"))
            row["balance"] = str(Decimal(row["balance"]) - Decimal("8108.54"))
        elif row["nominal_code"] == "8210":
            row["balance"] = str(Decimal(row["balance"]) + Decimal("8108.54"))
    with tb.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    result = run_phase3(mutated_data, tmp_path / "reports")
    assert all(path.is_file() for path in result["paths"].values())
    figures = result["control_figures"]
    assert figures["intercompany_difference"]["residual_after_supported_adjustments_gbp"] == 0.0
    assert figures["group_profit"] is None
    by_id = {issue.issue_id: issue for issue in result["issues"]}
    assert "IC-INV-US-2291" not in by_id
    assert "held journal evidence" in by_id["CONTROL-GROUP_PROFIT"].message
    assert by_id["CONTROL-GROUP_PROFIT"].source.file == "data/adjustments.json"
    assert by_id["CONTROL-PROFIT_OWNERS"].source.file == "data/adjustments.json"
    for account in ("1250", "2150", "4200", "6300"):
        balance = sum(
            record.gbp_amount for record in result["phase2"].consolidated_records
            if record.group_account == account
        )
        assert balance.quantize(Decimal("0.01")) == 0


def test_renamed_unmatched_invoice_uses_current_issue(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    invoices = mutated_data / "intercompany.csv"
    invoices.write_text(
        invoices.read_text(encoding="utf-8").replace("INV-US-2291", "INV-US-9999"),
        encoding="utf-8",
    )
    result = run_phase3(mutated_data, tmp_path / "reports")
    by_id = {issue.issue_id: issue for issue in result["issues"]}
    assert "IC-INV-US-2291" not in by_id
    assert "IC-INV-US-9999" in by_id
    assert by_id["CONTROL-GROUP_PROFIT"].source == by_id["IC-INV-US-9999"].source
    assert result["control_figures"]["intercompany_difference"]["residual_after_supported_adjustments_gbp"] == 8108.54


def test_missing_sgd_closing_rate_remains_missing(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    fx = mutated_data / "fx_rates.csv"
    fx.write_text(
        "\n".join(
            line
            for line in fx.read_text(encoding="utf-8").splitlines()
            if not (line.startswith("GBP,SGD") and ",closing," in line)
        ),
        encoding="utf-8",
    )
    bundle = load_bundle(mutated_data)
    _, phase2 = run_phase2(mutated_data)

    assert any(
        issue.issue_id == "UK-SGD-CLOSING-RATE"
        for issue in phase2.issues
    )


def test_supplied_sgd_closing_rate_remeasures_cash_and_fx(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    fx = mutated_data / "fx_rates.csv"
    content = fx.read_text(encoding="utf-8").rstrip("\n")
    fx.write_text(
        content + "\nGBP,SGD,closing,1.70,2024-12-31,SGD per 1 GBP\n",
        encoding="utf-8",
    )

    baseline = run_phase3(DATA, tmp_path / "baseline")
    result = run_phase3(mutated_data, tmp_path / "mutated")
    assert result["control_figures"]["sgd_bank_gbp"] == 23529.41
    assert result["control_figures"]["total_assets"] is None
    assert not any(
        issue.issue_id in {"UK-SGD-CLOSING-RATE", "CONTROL-SGD_BANK_GBP"}
        for issue in result["issues"]
    )
    assert any(
        issue.issue_id == "CONTROL-TOTAL_ASSETS"
        and "UK historical acquisition" in issue.message
        for issue in result["issues"]
    )
    entries = [
        record for record in result["phase2"].consolidated_records
        if record.adjustment == "UK SGD cash remeasurement"
    ]
    expected_difference = Decimal("40000") / Decimal("1.70") - Decimal("23010")
    assert {record.group_account: record.gbp_amount for record in entries} == {
        "1100": expected_difference,
        "7300": -expected_difference,
    }
    assert sum(record.gbp_amount for record in entries) == 0
    for account_code, expected in (("1100", expected_difference), ("7300", -expected_difference)):
        def balance(run):
            return sum(
                record.gbp_amount for record in run["phase2"].consolidated_records
                if record.group_account == account_code
            )
        assert (balance(result) - balance(baseline)).quantize(Decimal("0.01")) == (
            expected.quantize(Decimal("0.01"))
        )


def test_journal_mutation_changes_disposition(tmp_path: Path) -> None:
    mutated_data = tmp_path / "data"
    shutil.copytree(DATA, mutated_data)
    adjustments = mutated_data / "adjustments.json"
    payload = json.loads(adjustments.read_text(encoding="utf-8"))
    entry = next(entry for entry in payload["entries"] if entry["id"] == "JE-017")
    entry["date"] = "2024-12-31"
    adjustments.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    phase1 = run_phase1(mutated_data)
    je017 = next(
        decision for decision in phase1.journal_decisions
        if decision.journal_id == "JE-017"
    )
    assert je017.disposition.value == "post"


def test_statement_presentation_handles_abnormal_and_contra_balances() -> None:
    assert present_statement_amount("PL", "4100", Decimal("-100")) == Decimal("100")
    assert present_statement_amount("PL", "4100", Decimal("100")) == Decimal("-100")
    assert present_statement_amount("PL", "4200", Decimal("100")) == Decimal("-100")
    assert present_statement_amount("BS", "1510", Decimal("-100")) == Decimal("-100")
    assert present_statement_amount("BS", "1510", Decimal("100")) == Decimal("100")
    assert present_statement_amount("BS", "2100", Decimal("-100")) == Decimal("100")
    assert present_statement_amount("BS", "2100", Decimal("100")) == Decimal("-100")
    assert present_statement_amount("BS", "3100", Decimal("-100")) == Decimal("100")
    assert present_statement_amount("BS", "3100", Decimal("100")) == Decimal("-100")
