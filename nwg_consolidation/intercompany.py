from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from nwg_consolidation.models import InputBundle, Issue, SourceRef, ValidationCheck


def reconcile_intercompany(
    bundle: InputBundle,
) -> tuple[list[Issue], list[ValidationCheck]]:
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
                    "and is not automatically assumed to be a year-end transit item"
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
    return issues, checks
