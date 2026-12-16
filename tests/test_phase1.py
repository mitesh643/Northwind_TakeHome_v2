from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from nwg_consolidation.ingestion import load_bundle
from nwg_consolidation.journals import (
    DuplicatePostingError,
    apply_posted_journals,
    review_journals,
)
from nwg_consolidation.models import Disposition
from nwg_consolidation.pipeline import run_phase1
from nwg_consolidation.validation import trial_balance_checks


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _data_hashes() -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(DATA.iterdir())
        if path.is_file()
    }


def test_ingestion_preserves_codes_rows_and_cost_centres() -> None:
    bundle = load_bundle(DATA)

    assert len(bundle.ledger) == 68
    wages = [
        row
        for row in bundle.ledger
        if row.entity_id == "UK" and row.account_code == "7000"
    ]
    assert len(wages) == 2
    assert {dict(row.original_values)["cost_centre"] for row in wages} == {
        "CC-OPS",
        "CC-SALES",
    }
    plant_cost = next(
        row
        for row in bundle.ledger
        if row.entity_id == "UK" and row.account_name == "Plant and machinery - cost"
    )
    assert plant_cost.account_code == "0030"
    assert isinstance(plant_cost.balance, Decimal)
    assert plant_cost.source.row == 7


def test_mapping_correction_uses_exact_name_and_keeps_source_value() -> None:
    bundle = load_bundle(DATA)
    mapping = bundle.mappings["UK"]["2310"]
    record = next(
        row for row in bundle.ledger
        if row.entity_id == "UK" and row.account_code == "2310"
    )

    assert mapping.source_group_code == "4100"
    assert mapping.group_code == "2300"
    assert record.group_code == "2300"
    assert record.balance == Decimal("-180000.00")


def test_raw_tb_and_india_monthly_reconciliations() -> None:
    result = run_phase1(DATA)

    raw_tb_checks = [
        check for check in result.checks
        if check.name.startswith("trial_balance:")
    ]
    monthly_checks = [
        check for check in result.checks
        if check.name.startswith("india_monthly_to_tb:")
    ]
    assert len(raw_tb_checks) == 3
    assert all(check.passed for check in raw_tb_checks)
    assert len(monthly_checks) == 8
    assert all(check.passed for check in monthly_checks)


def test_uk_subledger_differences_are_flagged_without_adjustment() -> None:
    result = run_phase1(DATA)

    mismatches = [
        issue for issue in result.issues
        if issue.classification == "subledger_control_mismatch"
        and issue.source.file == "data/subledger_controls.csv"
    ]
    assert len(mismatches) == 2
    assert {issue.amount for issue in mismatches} == {
        Decimal("45000.00"),
        Decimal("-45000.00"),
    }

    raw_ar = sum(
        row.balance for row in result.raw_ledger
        if row.entity_id == "UK" and row.account_code == "1100"
    )
    adjusted_ar = sum(
        row.balance for row in result.adjusted_ledger
        if row.entity_id == "UK" and row.account_code == "1100"
    )
    raw_ap = sum(
        row.balance for row in result.raw_ledger
        if row.entity_id == "UK" and row.account_code == "2100"
    )
    adjusted_ap = sum(
        row.balance for row in result.adjusted_ledger
        if row.entity_id == "UK" and row.account_code == "2100"
    )

    assert raw_ar - adjusted_ar == Decimal("9400.00")
    assert adjusted_ap == raw_ap


def test_journal_dispositions_and_injection_are_data_only() -> None:
    bundle = load_bundle(DATA)
    decisions, issues = review_journals(bundle)
    by_id = {decision.journal_id: decision for decision in decisions}
    counts = Counter(decision.disposition for decision in decisions)

    assert len(decisions) == 20
    assert counts == {
        Disposition.POST: 14,
        Disposition.REJECT: 2,
        Disposition.HOLD: 4,
    }
    assert by_id["JE-006"].disposition is Disposition.REJECT
    assert by_id["JE-017"].disposition is Disposition.REJECT
    assert by_id["JE-014"].disposition is Disposition.HOLD
    assert by_id["JE-019"].disposition is Disposition.HOLD
    assert by_id["JE-016"].disposition is Disposition.HOLD
    assert by_id["JE-009"].disposition is Disposition.HOLD
    assert all(
        by_id[journal_id].disposition is Disposition.POST
        for journal_id in (
            "JE-001",
            "JE-002",
            "JE-004",
            "JE-005",
            "JE-008",
            "JE-011",
            "JE-013",
            "JE-018",
        )
    )
    assert any(issue.classification == "security_issue" for issue in issues)
    assert any(
        issue.classification == "unverified_reversal_reference"
        for issue in issues
    )


def test_posting_is_balanced_exactly_once_and_preserves_input_ledger() -> None:
    before_hashes = _data_hashes()
    result = run_phase1(DATA)
    posted_ids = {
        decision.journal_id for decision in result.journal_decisions
        if decision.disposition is Disposition.POST
    }
    posted_records = [
        record for record in result.adjusted_ledger if record.journal_id
    ]

    assert len(posted_records) == 28
    assert {record.journal_id for record in posted_records} == posted_ids
    assert all(check.passed for check in trial_balance_checks(result.adjusted_ledger))
    assert _data_hashes() == before_hashes
    with pytest.raises(DuplicatePostingError):
        apply_posted_journals(
            result.bundle, result.adjusted_ledger, result.journal_decisions
        )


def test_failed_journal_posting_does_not_mutate_source_ledger() -> None:
    bundle = load_bundle(DATA)
    decisions, _ = review_journals(bundle)
    bad_decisions = tuple(
        replace(decision, disposition=Disposition.POST)
        if decision.journal_id == "JE-006"
        else decision
        for decision in decisions
    )
    original = bundle.ledger

    with pytest.raises(ValueError, match="unbalanced journal JE-006"):
        apply_posted_journals(bundle, original, bad_decisions)
    assert bundle.ledger == original


def test_posting_requires_a_disposition_for_every_source_journal() -> None:
    bundle = load_bundle(DATA)
    decisions, _ = review_journals(bundle)

    with pytest.raises(ValueError, match="every source journal"):
        apply_posted_journals(bundle, bundle.ledger, decisions[:-1])


def test_mapping_correction_is_reported_with_provenance() -> None:
    result = run_phase1(DATA)
    correction = next(
        issue for issue in result.issues
        if issue.classification == "supported_mapping_correction"
    )

    assert correction.source.file == "data/map_uk.csv"
    assert correction.source.row == 12
    assert "4100 to 2300" in correction.message
