from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from nwg_consolidation.fx import computed_gbp_equal, get_gbp_cross_rate
from nwg_consolidation.models import (
    InputBundle,
    IntercompanyReconciliation,
    Issue,
    LedgerRecord,
    SourceRef,
    ValidationCheck,
)


def reconcile_intercompany(
    bundle: InputBundle,
    adjusted_ledger: tuple[LedgerRecord, ...] | None = None,
) -> tuple[IntercompanyReconciliation, list[Issue], list[ValidationCheck]]:
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []

    ledger = bundle.ledger if adjusted_ledger is None else adjusted_ledger
    invalid_keys = set()
    for record in bundle.intercompany:
        expected = {"US": ("UK", "USD"), "UK": ("US", "GBP")}.get(record.reporting_entity)
        invalid = (
            expected is None or record.counterparty != expected[0]
            or record.booked_currency != expected[1]
            or record.doc_currency != "USD"
            or not date(2024, 1, 1) <= record.doc_date <= date(2024, 12, 31)
            or record.doc_amount <= 0 or record.booked_amount <= 0
            or (record.reporting_entity == "US" and record.doc_amount != record.booked_amount)
        )
        if invalid:
            invalid_keys.add((record.reporting_entity, record.doc_ref))
            message = f"{record.doc_ref}: inconsistent counterparty, booked/document currency, reporting date or amount"
            issues.append(Issue(
                issue_id=f"IC-INVALID-{record.reporting_entity}-{record.doc_ref}",
                classification="intercompany_invalid_document", message=message,
                source=record.source, amount=record.doc_amount, currency=record.doc_currency,
                blocking=True,
            ))
            checks.append(ValidationCheck(
                name=f"intercompany_document:{record.reporting_entity}:{record.doc_ref}",
                passed=False, details=message, blocking=True))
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
    matched_refs = []
    for doc_ref in sorted(us_refs & uk_refs):
        us_record = us[doc_ref]
        uk_record = uk[doc_ref]
        if ("US", doc_ref) in invalid_keys or ("UK", doc_ref) in invalid_keys:
            continue
        difference = us_record.doc_amount - uk_record.doc_amount
        date_matches = us_record.doc_date == uk_record.doc_date
        if difference == 0 and date_matches:
            matched_refs.append(doc_ref)
            matched_usd += us_record.doc_amount
            matched_uk_gbp += uk_record.booked_amount
        else:
            issues.append(Issue(
                issue_id=f"IC-AMOUNT-{doc_ref}",
                classification="intercompany_document_mismatch",
                message=f"{doc_ref} document amounts or invoice dates differ",
                source=us_record.source, amount=difference, currency="USD",
                blocking=True, supporting_sources=(uk_record.source,),
            ))
        checks.append(
            ValidationCheck(
                name=f"intercompany_match:{doc_ref}",
                passed=difference == 0 and date_matches,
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

    def ledger_balance(entity, code, sign):
        rows = [r for r in ledger if r.entity_id == entity and r.group_code == code]
        return sign * sum((r.balance for r in rows), Decimal(0)), rows

    def tie(name, entity, code, signed_total, expected, rows, currency, invoice_rows):
        passed = bool(rows) and signed_total == expected
        details = f"{entity} TB {code}: {signed_total} {currency}; invoices: {expected} {currency}"
        checks.append(ValidationCheck(name=name, passed=passed, details=details, blocking=True))
        if not passed:
            issues.append(Issue(
                issue_id=f"IC-TB-{entity}-{code}-{name}", classification="intercompany_tb_mismatch",
                message=details,
                source=rows[0].source if rows else SourceRef(f"data/tb_{entity.lower()}.csv", record_id=code),
                amount=signed_total - expected, currency=currency, blocking=True,
                supporting_sources=tuple(r.source for r in (*rows, *invoice_rows)),
            ))

    us_receivable_usd, us_ar_rows = ledger_balance("US", "1250", 1)
    us_income_usd, us_income_rows = ledger_balance("US", "4200", -1)
    uk_recorded_payable_gbp, uk_ap_rows = ledger_balance("UK", "2150", -1)
    uk_expense_gbp, uk_expense_rows = ledger_balance("UK", "6300", 1)
    uk_booked_total = sum((record.booked_amount for record in uk.values()), Decimal(0))
    us_booked_total = sum((record.booked_amount for record in us.values()), Decimal(0))
    tie("intercompany_tb_vs_invoice_population", "US", "1250", us_receivable_usd,
        us_total, us_ar_rows, "USD", tuple(us.values()))
    tie("intercompany_us_income", "US", "4200", us_income_usd,
        us_booked_total, us_income_rows, "USD", tuple(us.values()))
    tie("intercompany_uk_payable", "UK", "2150", uk_recorded_payable_gbp,
        uk_booked_total, uk_ap_rows, "GBP", tuple(uk.values()))
    tie("intercompany_uk_expense", "UK", "6300", uk_expense_gbp,
        uk_booked_total, uk_expense_rows, "GBP", tuple(uk.values()))
    raw_uk_payables = [r for r in bundle.ledger if r.entity_id == "UK" and r.group_code == "2150"]
    txn_values = [dict(r.original_values) for r in raw_uk_payables]
    has_txn = bool(txn_values) and all(v.get("txn_currency") == "USD" and v.get("txn_amount") for v in txn_values)
    try:
        amounts = [Decimal(v["txn_amount"]) for v in txn_values] if has_txn else []
        has_txn = has_txn and all(a.is_finite() for a in amounts)
    except (InvalidOperation, ValueError):
        amounts = []
        has_txn = False
    uk_txn_usd = -sum(amounts, Decimal(0)) if has_txn else Decimal(0)
    tie("intercompany_uk_transaction_population", "UK", "2150", uk_txn_usd,
        uk_total, raw_uk_payables if has_txn else [], "USD", tuple(uk.values()))
    us_receivable_gbp = us_receivable_usd / closing_gbp_usd
    remeasurement_gbp = (
        uk_txn_usd / closing_gbp_usd - uk_recorded_payable_gbp
    )
    unmatched_us_total = sum(
        (
            record.doc_amount
            for doc_ref, record in us.items()
            if doc_ref not in matched_refs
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
        us_income_usd / average_gbp_usd
        - uk_expense_gbp
    )
    checks.append(
        ValidationCheck(
            name="intercompany_balance_after_supported_adjustments",
            passed=computed_gbp_equal(residual),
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
        matched_refs=tuple(matched_refs),
    )
    return result, issues, checks
