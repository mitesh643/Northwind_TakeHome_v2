from __future__ import annotations

import hashlib
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from nwg_consolidation.fx import get_gbp_cross_rate, translate_local_to_gbp
from nwg_consolidation.ingestion import load_bundle
from nwg_consolidation.pipeline import run_phase1, run_phase2


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
TWO_PLACES = Decimal("0.01")


def _two(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _data_hashes() -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(DATA.iterdir())
        if path.is_file()
    }


def test_fx_cross_rates_and_directions() -> None:
    bundle = load_bundle(DATA)

    assert get_gbp_cross_rate(bundle, "INR", "closing") == Decimal(
        "107.28186000"
    )
    assert get_gbp_cross_rate(bundle, "INR", "h2_average") == Decimal(
        "107.79180000"
    )
    assert get_gbp_cross_rate(bundle, "INR", "spot") == Decimal(
        "105.44665500"
    )
    assert get_gbp_cross_rate(bundle, "SGD", "closing") is None

    result = translate_local_to_gbp(
        bundle,
        "USD",
        Decimal("18400000"),
        "average",
    )
    assert result is not None
    gbp, rate = result
    assert rate == Decimal("1.2780")
    assert _two(gbp) == Decimal("14397496.09")


def test_india_acquisition_and_consideration_tie() -> None:
    _, phase2 = run_phase2(DATA)

    assert phase2.acquisition.consideration_inr == Decimal("690000000")
    assert _two(phase2.acquisition.consideration_usd) == Decimal("8274373.43")
    assert _two(phase2.acquisition.consideration_gbp_spot) == Decimal(
        "6543593.06"
    )
    assert phase2.acquisition.net_assets_completion_inr == Decimal(
        "678000000"
    )
    assert phase2.acquisition.parent_share_completion_inr == Decimal(
        "542400000"
    )
    assert phase2.acquisition.nci_completion_inr == Decimal("135600000")
    assert phase2.acquisition.goodwill_inr == Decimal("147600000")
    assert _two(phase2.acquisition.goodwill_gbp_closing) == Decimal(
        "1375815.07"
    )


def test_india_closing_net_assets_include_supported_journals() -> None:
    _, phase2 = run_phase2(DATA)

    assert phase2.acquisition.closing_net_assets_inr == Decimal("710800000")
    assert phase2.acquisition.nci_closing_inr == Decimal("142160000")
    assert _two(phase2.acquisition.nci_gbp_closing) == Decimal("1325107.53")
    assert _two(phase2.acquisition.nci_profit_gbp) == Decimal("60858.06")


def test_intercompany_population_and_missing_invoice_are_visible() -> None:
    _, phase2 = run_phase2(DATA)
    classifications = {issue.classification for issue in phase2.issues}

    assert "missing_counterparty_record" in classifications
    issues = [
        issue for issue in phase2.issues
        if issue.issue_id == "IC-INV-US-2291"
    ]
    assert len(issues) == 1
    assert issues[0].amount == Decimal("10160.00")
    assert issues[0].currency == "USD"
    residual = [
        record for record in phase2.consolidated_records
        if record.adjustment == "matched intercompany P&L exchange difference"
    ]
    assert len(residual) == 1
    assert _two(residual[0].gbp_amount) == Decimal("1966.21")


def test_intercompany_income_elimination_reconciles_to_zero() -> None:
    _, phase2 = run_phase2(DATA)

    income_records = [
        record for record in phase2.consolidated_records
        if record.group_account == "4200"
    ]

    assert len(income_records) == 2
    assert sum(
        (record.gbp_amount for record in income_records),
        Decimal(0),
    ) == 0


def test_india_consolidated_profit_uses_only_h2_months_and_journals() -> None:
    phase1, phase2 = run_phase2(DATA)
    india_profit = [
        record for record in phase2.consolidated_records
        if record.entity_id == "IN" and record.statement == "PL"
    ]
    actual_local_by_account = {
        code: sum(
            (record.local_amount for record in india_profit
             if record.group_account == code),
            Decimal(0),
        )
        for code in {
            "4100", "5100", "6100", "6200",
            "6400", "6500", "7100", "8100",
        }
    }

    assert actual_local_by_account == {
        "4100": Decimal("-437000000.00"),
        "5100": Decimal("252100000.00"),
        "6100": Decimal("68400000.00"),
        "6200": Decimal("14000000.00"),
        "6400": Decimal("20250000.00"),
        "6500": Decimal("20750000.00"),
        "7100": Decimal("9100000.00"),
        "8100": Decimal("19600000.00"),
    }
    assert sum(actual_local_by_account.values(), Decimal(0)) == Decimal(
        "-32800000.00"
    )
    assert {record.source.file for record in india_profit} == {
        "data/in_pl_monthly.csv",
        "data/adjustments.json",
    }

    h2_rate = get_gbp_cross_rate(phase1.bundle, "INR", "h2_average")
    assert h2_rate is not None
    for code, local_amount in actual_local_by_account.items():
        translated_amount = sum(
            (record.gbp_amount for record in india_profit
             if record.group_account == code),
            Decimal(0),
        )
        assert _two(translated_amount) == _two(local_amount / h2_rate)


def test_uk_usable_fx_adjustment_and_sgd_gap_are_separate() -> None:
    phase1 = run_phase1(DATA)
    _, phase2 = run_phase2(DATA)

    fx_records = [
        record for record in phase2.consolidated_records
        if record.adjustment == "UK USD payable remeasurement"
        and record.group_account == "7300"
    ]
    assert len(fx_records) == 1
    assert _two(fx_records[0].gbp_amount) == Decimal("11957.88")
    payable_remeasurement = [
        record for record in phase2.consolidated_records
        if record.adjustment == "UK USD payable remeasurement"
        and record.group_account == "2150"
    ]
    assert len(payable_remeasurement) == 1
    assert _two(payable_remeasurement[0].gbp_amount) == Decimal("-11957.88")

    sgd_issues = [
        issue for issue in phase2.issues
        if issue.issue_id == "UK-SGD-CLOSING-RATE"
    ]
    assert len(sgd_issues) == 1
    assert sgd_issues[0].currency == "SGD"
    assert phase1.bundle.entities["UK"].functional_currency == "GBP"


def test_uk_historical_elimination_is_explicitly_not_calculated() -> None:
    _, phase2 = run_phase2(DATA)

    issue = next(
        issue for issue in phase2.issues
        if issue.issue_id == "UK-HISTORY-UNRESOLVED"
    )
    assert issue.classification == "missing_evidence"
    assert "acquisition" in issue.message.lower()
    assert not any(
        record.adjustment == "UK historical investment elimination"
        for record in phase2.consolidated_records
    )


def test_goodwill_and_nci_are_both_recorded_once() -> None:
    _, phase2 = run_phase2(DATA)

    goodwill = [
        record for record in phase2.consolidated_records
        if record.group_account == "1700"
    ]
    nci = [
        record for record in phase2.consolidated_records
        if record.group_account == "3400"
    ]
    assert len(goodwill) == 1
    assert len(nci) == 1
    assert goodwill[0].local_amount == Decimal("147600000")
    assert nci[0].local_amount == Decimal("142160000")


def test_phase2_preserves_source_files() -> None:
    before = _data_hashes()
    _, phase2 = run_phase2(DATA)
    assert phase2.consolidated_records
    assert _data_hashes() == before


def test_supported_intercompany_reconciliation_reaches_zero_residual() -> None:
    _, phase2 = run_phase2(DATA)

    reconciliation = phase2.intercompany
    assert _two(reconciliation.us_receivable_gbp) == Decimal("510774.14")
    assert reconciliation.uk_recorded_payable_gbp == Decimal("490707.72")
    assert _two(reconciliation.remeasurement_gbp) == Decimal("11957.88")
    assert _two(reconciliation.transit_gbp) == Decimal("8108.54")
    assert _two(reconciliation.adjusted_payable_gbp) == Decimal("510774.14")
    assert _two(reconciliation.original_balance_difference_gbp) == Decimal(
        "20066.42"
    )
    assert _two(reconciliation.residual_after_resolution_gbp) == Decimal("0.00")
    assert _two(reconciliation.matched_pnl_residual_gbp) == Decimal("2124.83")
    assert _two(reconciliation.full_pnl_residual_gbp) == Decimal("1966.21")
