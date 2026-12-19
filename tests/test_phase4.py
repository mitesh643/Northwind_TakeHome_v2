from __future__ import annotations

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
        "control_figures_ABC.json",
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
        ),
        encoding="utf-8",
    )

    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.net_assets_completion_inr == Decimal("679000000")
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

    _, phase2 = run_phase2(mutated_data)
    assert phase2.acquisition.post_acquisition_profit_inr == Decimal("33800000")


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
