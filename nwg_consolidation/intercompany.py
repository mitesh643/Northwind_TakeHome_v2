from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from nwg_consolidation.fx import get_gbp_cross_rate
from nwg_consolidation.models import (
    InputBundle,
    IntercompanyReconciliation,
    Issue,
    ValidationCheck,
)


def reconcile_intercompany(
    bundle: InputBundle,
) -> tuple[IntercompanyReconciliation, list[Issue], list[ValidationCheck]]:
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []

    us = {
        record.doc_ref: record
        for record in bundle.intercompany
        if record.reporting_entity == "US"
    }
    uk = {
        record.doc_ref: record
        for record in bundle.intercompany
        if record.reporting_entity == "UK"
    }

    us_refs = set(us)
    uk_refs = set(uk)
    for doc_ref in sorted(us_refs - uk_refs):
        record = us[doc_ref]
        issues.append(
            Issue(
                issue_id=f"IC-{doc_ref}",
                classification="missing_counterparty_record",
                message=(
                    f"{doc_ref} is recorded by US but has no UK-side invoice "
                    "or receipt evidence; no UK transit accrual or elimination "
                    "is posted without that support"
                ),
                source=record.source,
                amount=record.doc_amount,
                currency=record.doc_currency,
            )
        )
    for doc_ref in sorted(uk_refs - us_refs):
        record = uk[doc_ref]
        issues.append(
            Issue(
                issue_id=f"IC-{doc_ref}",
                classification="missing_reporter_record",
                message=f"{doc_ref} is recorded by UK but has no US-side invoice",
                source=record.source,
                amount=record.doc_amount,
                currency=record.doc_currency,
            )
        )

    matched_usd = Decimal(0)
    matched_uk_gbp = Decimal(0)
    for doc_ref in sorted(us_refs & uk_refs):
        us_record = us[doc_ref]
        uk_record = uk[doc_ref]
        if us_record.doc_currency != "USD" or uk_record.doc_currency != "USD":
            checks.append(
                ValidationCheck(
                    name=f"intercompany_currency:{doc_ref}",
                    passed=False,
                    details="matched invoice is not denominated consistently in USD",
                    blocking=True,
                )
            )
            continue
        difference = us_record.doc_amount - uk_record.doc_amount
        matched_usd += min(us_record.doc_amount, uk_record.doc_amount)
        matched_uk_gbp += uk_record.booked_amount
        if difference != 0:
            issues.append(
                Issue(
                    issue_id=f"IC-AMOUNT-{doc_ref}",
                    classification="intercompany_document_mismatch",
                    message=f"{doc_ref} document amounts differ",
                    source=us_record.source,
                    amount=difference,
                    currency="USD",
                )
            )
        checks.append(
            ValidationCheck(
                name=f"intercompany_match:{doc_ref}",
                passed=difference == 0,
                details=(
                    f"US {us_record.doc_amount} USD; UK "
                    f"{uk_record.doc_amount} USD"
                ),
                blocking=True,
            )
        )

    us_total = sum((record.doc_amount for record in us.values()), Decimal(0))
    uk_total = sum((record.doc_amount for record in uk.values()), Decimal(0))
    balance_difference = us_total - uk_total
    checks.append(
        ValidationCheck(
            name="intercompany_population",
            passed=balance_difference == 0,
            details=(
                f"US-side {us_total} USD; UK-side {uk_total} USD"
            ),
            blocking=False,
        )
    )

    closing_gbp_usd = get_gbp_cross_rate(bundle, "USD", "closing")
    average_gbp_usd = get_gbp_cross_rate(bundle, "USD", "average")
    if closing_gbp_usd is None:
        raise ValueError("GBP/USD closing rate is missing")
    if average_gbp_usd is None:
        raise ValueError("GBP/USD average rate is missing")

    us_receivable_record = next(
        (
            record
            for record in bundle.ledger
            if record.entity_id == "US"
            and record.account_code == "1250"
        ),
        None,
    )
    uk_payable_record = next(
        (
            record
            for record in bundle.ledger
            if record.entity_id == "UK"
            and record.account_code == "2150"
        ),
        None,
    )
    us_receivable_usd = (
        us_receivable_record.balance
        if us_receivable_record is not None
        else us_total
    )
    us_receivable_gbp = us_receivable_usd / closing_gbp_usd
    tb_vs_invoice_check = us_receivable_usd == us_total
    checks.append(
        ValidationCheck(
            name="intercompany_tb_vs_invoice_population",
            passed=tb_vs_invoice_check,
            details=(
                f"US TB receivable {us_receivable_usd} USD; "
                f"US invoice population {us_total} USD"
            ),
            blocking=True,
        )
    )
    uk_recorded_payable_gbp = (
        -uk_payable_record.balance
        if uk_payable_record is not None
        else matched_uk_gbp
    )
    uk_txn_usd = sum(
        (
            record.doc_amount
            for record in uk.values()
        ),
        Decimal(0),
    )
    uk_booked_total = sum(
        (record.booked_amount for record in uk.values()),
        Decimal(0),
    )
    remeasurement_gbp = (
        uk_txn_usd / closing_gbp_usd - uk_recorded_payable_gbp
    )
    unmatched_us_total = sum(
        (
            record.doc_amount
            for doc_ref, record in us.items()
            if doc_ref not in uk_refs
        ),
        Decimal(0),
    )
    # No receiving-side invoice or receipt evidence supports a transit accrual.
    transit_gbp = Decimal(0)
    adjusted_payable_gbp = uk_recorded_payable_gbp + remeasurement_gbp
    original_difference = us_receivable_gbp - uk_recorded_payable_gbp
    residual = us_receivable_gbp - adjusted_payable_gbp

    matched_pnl_residual = (
        matched_usd / average_gbp_usd - matched_uk_gbp
    )
    full_pnl_residual = (
        us_receivable_usd / average_gbp_usd
        - uk_booked_total
    )
    checks.append(
        ValidationCheck(
            name="intercompany_balance_after_supported_adjustments",
            passed=residual == 0,
            details=(
                f"unresolved balance residual {residual} GBP after supported "
                "remeasurement; no transit accrual is assumed"
            ),
            blocking=False,
        )
    )

    result = IntercompanyReconciliation(
        us_invoice_total_usd=us_total,
        uk_invoice_total_usd=uk_total,
        matched_usd=matched_usd,
        matched_uk_booked_gbp=matched_uk_gbp,
        unmatched_us_total_usd=unmatched_us_total,
        us_receivable_gbp=us_receivable_gbp,
        uk_recorded_payable_gbp=uk_recorded_payable_gbp,
        remeasurement_gbp=remeasurement_gbp,
        transit_gbp=transit_gbp,
        adjusted_payable_gbp=adjusted_payable_gbp,
        original_balance_difference_gbp=original_difference,
        residual_after_supported_adjustments_gbp=residual,
        matched_pnl_residual_gbp=matched_pnl_residual,
        full_pnl_residual_gbp=full_pnl_residual,
    )
    return result, issues, checks
