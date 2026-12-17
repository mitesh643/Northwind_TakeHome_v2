from __future__ import annotations

from datetime import date
from decimal import Decimal

from nwg_consolidation.acquisition import calculate_india_acquisition
from nwg_consolidation.fx import get_gbp_cross_rate, translate_local_to_gbp
from nwg_consolidation.intercompany import reconcile_intercompany
from nwg_consolidation.models import (
    ConsolidatedRecord,
    Issue,
    Phase2Result,
    ValidationCheck,
)
from nwg_consolidation.uk_history import review_uk_history


def consolidate_phase2(bundle, phase1_adjusted_ledger) -> Phase2Result:
    records: list[ConsolidatedRecord] = []
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []

    for record in phase1_adjusted_ledger:
        group_code = record.group_code
        if group_code is None:
            continue
        account = bundle.group_accounts[group_code]
        if record.entity_id == "IN" and account.statement == "PL":
            continue
        if account.statement == "PL":
            rate_type = "average" if record.entity_id == "US" else "h2_average"
            if record.entity_id == "UK":
                gbp_amount = record.balance
                rate = Decimal("1")
                rate_type = "local GBP"
            else:
                translated = translate_local_to_gbp(
                    bundle,
                    record.currency,
                    record.balance,
                    rate_type,
                )
                if translated is None:
                    gbp_amount = None
                    rate = None
                else:
                    gbp_amount, rate = translated
        elif record.entity_id == "IN" and account.statement == "BS":
            rate_type = "closing"
            translated = translate_local_to_gbp(
                bundle,
                record.currency,
                record.balance,
                "closing",
            )
            if translated is None:
                gbp_amount = None
                rate = None
            else:
                gbp_amount, rate = translated
        elif record.entity_id == "US" and account.statement == "BS":
            rate_type = "closing"
            translated = translate_local_to_gbp(
                bundle,
                record.currency,
                record.balance,
                "closing",
            )
            if translated is None:
                gbp_amount = None
                rate = None
            else:
                gbp_amount, rate = translated
        else:
            gbp_amount = record.balance
            rate = Decimal("1")
            rate_type = "local GBP"

        if gbp_amount is None:
            issues.append(
                Issue(
                    issue_id=f"MISSING-RATE-{record.entity_id}-{record.account_code}",
                    classification="missing_evidence",
                    message=(
                        f"no supported {rate_type} cross-rate for "
                        f"{record.entity_id} account {record.account_code}"
                    ),
                    source=record.source,
                    amount=record.balance,
                    currency=record.currency,
                )
            )
            continue

        records.append(
            ConsolidatedRecord(
                entity_id=record.entity_id,
                local_account_code=record.account_code,
                local_account_name=record.account_name,
                group_account=group_code,
                account_name=account.account_name,
                statement=account.statement,
                local_currency=record.currency,
                local_amount=record.balance,
                gbp_amount=gbp_amount,
                rate=rate,
                rate_type=rate_type,
                source=record.source,
                adjustment=record.journal_id,
            )
        )

    h2_start = date(2024, 7, 1)
    h2_end = date(2024, 12, 31)
    india_h2_journal_ids = {
        journal.journal_id
        for journal in bundle.journals
        if journal.entity_id == "IN"
        and h2_start <= journal.journal_date <= h2_end
    }
    for monthly in bundle.monthly_amounts:
        if not "2024-07" <= monthly.month <= "2024-12":
            continue
        mapping = bundle.mappings["IN"][monthly.ledger_code]
        account = bundle.group_accounts[mapping.group_code]
        if account.statement != "PL":
            raise ValueError(
                f"India monthly account {monthly.ledger_code} is not a P&L account"
            )
        translated = translate_local_to_gbp(
            bundle,
            "INR",
            monthly.balance,
            "h2_average",
        )
        if translated is None:
            issues.append(
                Issue(
                    issue_id=f"MISSING-RATE-IN-{monthly.ledger_code}",
                    classification="missing_evidence",
                    message=(
                        "no supported H2 average cross-rate for India "
                        f"account {monthly.ledger_code}"
                    ),
                    source=monthly.source,
                    amount=monthly.balance,
                    currency="INR",
                )
            )
            continue
        gbp_amount, rate = translated
        records.append(
            ConsolidatedRecord(
                entity_id="IN",
                local_account_code=monthly.ledger_code,
                local_account_name=mapping.local_name,
                group_account=mapping.group_code,
                account_name=account.account_name,
                statement=account.statement,
                local_currency="INR",
                local_amount=monthly.balance,
                gbp_amount=gbp_amount,
                rate=rate,
                rate_type="h2_average",
                source=monthly.source,
            )
        )

    for record in phase1_adjusted_ledger:
        if (
            record.entity_id != "IN"
            or record.journal_id is None
            or record.group_code is None
            or record.journal_id not in india_h2_journal_ids
        ):
            continue
        account = bundle.group_accounts[record.group_code]
        if account.statement != "PL":
            continue
        translated = translate_local_to_gbp(
            bundle,
            record.currency,
            record.balance,
            "h2_average",
        )
        if translated is None:
            issues.append(
                Issue(
                    issue_id=f"MISSING-RATE-IN-{record.account_code}",
                    classification="missing_evidence",
                    message=(
                        "no supported H2 average cross-rate for India "
                        f"account {record.account_code}"
                    ),
                    source=record.source,
                    amount=record.balance,
                    currency=record.currency,
                )
            )
            continue
        gbp_amount, rate = translated
        records.append(
            ConsolidatedRecord(
                entity_id=record.entity_id,
                local_account_code=record.account_code,
                local_account_name=record.account_name,
                group_account=record.group_code,
                account_name=account.account_name,
                statement=account.statement,
                local_currency=record.currency,
                local_amount=record.balance,
                gbp_amount=gbp_amount,
                rate=rate,
                rate_type="h2_average journal",
                source=record.source,
                adjustment=record.journal_id,
            )
        )

    intercompany, intercompany_issues, intercompany_checks = reconcile_intercompany(bundle)
    issues.extend(intercompany_issues)
    checks.extend(intercompany_checks)

    # UK USD payable: remeasure the supplied transaction amount at closing.
    uk_payable = next(
        (
            record
            for record in bundle.ledger
            if record.entity_id == "UK"
            and record.account_code == "2150"
        ),
        None,
    )
    closing_gbp_usd = get_gbp_cross_rate(bundle, "USD", "closing")
    if uk_payable is not None and closing_gbp_usd is not None:
        if intercompany.remeasurement_gbp != 0:
            records.append(
                ConsolidatedRecord(
                    entity_id="UK",
                    local_account_code="2150",
                    local_account_name="Due to Northwind Inc",
                    group_account="2150",
                    account_name="Intercompany payables",
                    statement="BS",
                    local_currency="GBP",
                    local_amount=-intercompany.remeasurement_gbp,
                    gbp_amount=-intercompany.remeasurement_gbp,
                    rate=Decimal("1"),
                    rate_type="closing remeasurement",
                    source=uk_payable.source,
                    adjustment="UK USD payable remeasurement",
                )
            )
            records.append(
                ConsolidatedRecord(
                    entity_id="UK",
                    local_account_code="7300",
                    local_account_name="UK USD payable remeasurement",
                    group_account="7300",
                    account_name="Foreign exchange gains and losses",
                    statement="PL",
                    local_currency="GBP",
                    local_amount=intercompany.remeasurement_gbp,
                    gbp_amount=intercompany.remeasurement_gbp,
                    rate=Decimal("1"),
                    rate_type="closing remeasurement",
                    source=uk_payable.source,
                    adjustment="UK USD payable remeasurement",
                )
            )
        if intercompany.transit_gbp != 0:
            records.append(
                ConsolidatedRecord(
                    entity_id="UK",
                    local_account_code="2150",
                    local_account_name="Due to Northwind Inc",
                    group_account="2150",
                    account_name="Intercompany payables",
                    statement="BS",
                    local_currency="GBP",
                    local_amount=-intercompany.transit_gbp,
                    gbp_amount=-intercompany.transit_gbp,
                    rate=Decimal("1"),
                    rate_type="closing transit invoice",
                    source=next(
                        record.source
                        for record in bundle.intercompany
                        if record.reporting_entity == "US"
                        and record.doc_ref not in {
                            uk_record.doc_ref
                            for uk_record in bundle.intercompany
                            if uk_record.reporting_entity == "UK"
                        }
                    ),
                    adjustment="UK year-end intercompany transit",
                )
            )
            records.append(
                ConsolidatedRecord(
                    entity_id="UK",
                    local_account_code="8210",
                    local_account_name="Transit management charges",
                    group_account="6300",
                    account_name="Intercompany management fees",
                    statement="PL",
                    local_currency="GBP",
                    local_amount=intercompany.transit_gbp,
                    gbp_amount=intercompany.transit_gbp,
                    rate=Decimal("1"),
                    rate_type="closing transit invoice",
                    source=next(
                        record.source
                        for record in bundle.intercompany
                        if record.reporting_entity == "US"
                        and record.doc_ref not in {
                            uk_record.doc_ref
                            for uk_record in bundle.intercompany
                            if uk_record.reporting_entity == "UK"
                        }
                    ),
                    adjustment="UK year-end intercompany transit",
                )
            )
            checks.append(
                ValidationCheck(
                    name="uk_usd_payable_remeasurement",
                    passed=True,
                    details=(
                        f"remeasured existing payable {intercompany.remeasurement_gbp} GBP; "
                        f"transit payable {intercompany.transit_gbp} GBP"
                    ),
                    blocking=False,
                )
            )
    else:
        issues.append(
            Issue(
                issue_id="UK-USD-PAYABLE-RATE",
                classification="missing_evidence",
                message="UK USD payable cannot be remeasured without a GBP/USD closing rate",
                source=uk_payable.source if uk_payable else next(
                    record.source for record in bundle.ledger
                    if record.entity_id == "UK"
                ),
            )
        )

    # SGD is deliberately left unremeasured without a GBP/SGD closing rate.
    sgd = next(
        (
            record
            for record in bundle.ledger
            if record.entity_id == "UK"
            and record.account_code == "1210"
        ),
        None,
    )
    if sgd is not None:
        sgd_issue = Issue(
            issue_id="UK-SGD-CLOSING-RATE",
            classification="missing_evidence",
            message="GBP/SGD closing rate is absent; SGD cash is not retranslated",
            source=sgd.source,
            amount=Decimal(dict(sgd.original_values).get("txn_amount", "0")),
            currency="SGD",
        )
        issues.append(sgd_issue)
        checks.append(
            ValidationCheck(
                name="uk_sgd_closing",
                passed=False,
                details="GBP/SGD closing rate absent",
                blocking=False,
            )
        )

    closing_gbp_usd = get_gbp_cross_rate(bundle, "USD", "closing")
    average_gbp_usd = get_gbp_cross_rate(bundle, "USD", "average")
    uk_ic_records = [
        record for record in bundle.intercompany
        if record.reporting_entity == "UK"
    ]
    if closing_gbp_usd is not None:
        source = next(
            record.source
            for record in bundle.intercompany
            if record.reporting_entity == "US"
        )
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="1250",
                local_account_name="Intercompany receivable elimination",
                group_account="1250",
                account_name="Intercompany receivables",
                statement="BS",
                local_currency="USD",
                local_amount=-intercompany.us_invoice_total_usd,
                gbp_amount=-intercompany.us_receivable_gbp,
                rate=closing_gbp_usd,
                rate_type="closing elimination",
                source=source,
                adjustment="matched intercompany balance elimination",
            )
        )
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="2150",
                local_account_name="Intercompany payable elimination",
                group_account="2150",
                account_name="Intercompany payables",
                statement="BS",
                local_currency="GBP",
                local_amount=intercompany.adjusted_payable_gbp,
                gbp_amount=intercompany.adjusted_payable_gbp,
                rate=Decimal("1"),
                rate_type="remeasured elimination",
                source=source,
                adjustment="matched intercompany balance elimination",
            )
        )
        checks.append(
            ValidationCheck(
                name="matched_intercompany_balance_elimination",
                passed=True,
                details=(
                    f"US receivable {intercompany.us_receivable_gbp} GBP; "
                    f"adjusted UK payable {intercompany.adjusted_payable_gbp} GBP"
                ),
                blocking=True,
            )
        )
    if average_gbp_usd is not None:
        us_fee_gbp = intercompany.us_invoice_total_usd / average_gbp_usd
        uk_fee_gbp = sum(
            (record.booked_amount for record in uk_ic_records),
            Decimal(0),
        ) + intercompany.transit_gbp
        residual_gbp = intercompany.full_pnl_residual_gbp
        source = next(
            record.source
            for record in bundle.intercompany
            if record.doc_ref == "INV-US-2201"
        )
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="4200",
                local_account_name="Intercompany income elimination",
                group_account="4200",
                account_name="Intercompany management fee income",
                statement="PL",
                local_currency="USD",
                local_amount=intercompany.us_invoice_total_usd,
                gbp_amount=us_fee_gbp,
                rate=average_gbp_usd,
                rate_type="average elimination",
                source=source,
                adjustment="matched intercompany P&L elimination",
            )
        )
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="6300",
                local_account_name="Intercompany expense elimination",
                group_account="6300",
                account_name="Intercompany management fees",
                statement="PL",
                local_currency="GBP",
                local_amount=-uk_fee_gbp,
                gbp_amount=-uk_fee_gbp,
                rate=Decimal("1"),
                rate_type="booked elimination",
                source=source,
                adjustment="matched intercompany P&L elimination",
            )
        )
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="7300",
                local_account_name="Matched intercompany P&L exchange difference",
                group_account="7300",
                account_name="Foreign exchange gains and losses",
                statement="PL",
                local_currency="GBP",
                local_amount=residual_gbp,
                gbp_amount=residual_gbp,
                rate=Decimal("1"),
                rate_type="policy 7300 residual",
                source=source,
                adjustment="matched intercompany P&L exchange difference",
            )
        )
        checks.append(
            ValidationCheck(
                name="matched_intercompany_pnl_residual",
                passed=residual_gbp.is_finite(),
                details=f"matched P&L FX residual {residual_gbp} GBP",
                blocking=False,
            )
        )
        issues.append(
            Issue(
                issue_id="IC-PNL-FX-RESIDUAL",
                classification="missing_evidence",
                message=(
                    "the full supported P&L residual is posted to 7300; "
                    "the unmatched December invoice still requires cutoff and FX confirmation"
                ),
                source=source,
                amount=residual_gbp,
                currency="GBP",
            )
        )

    acquisition, acquisition_issues, acquisition_checks = (
        calculate_india_acquisition(bundle, phase1_adjusted_ledger)
    )
    issues.extend(acquisition_issues)
    checks.extend(acquisition_checks)

    acquisition_source = next(
        record.source
        for record in bundle.ledger
        if record.entity_id == "IN"
        and record.account_code == "IN-SC"
    )
    records.append(
        ConsolidatedRecord(
            entity_id="IN",
            local_account_code="GOODWILL",
            local_account_name="India goodwill",
            group_account="1700",
            account_name="Goodwill",
            statement="BS",
            local_currency="INR",
            local_amount=acquisition.goodwill_inr,
            gbp_amount=acquisition.goodwill_gbp_closing,
            rate=get_gbp_cross_rate(bundle, "INR", "closing"),
            rate_type="closing",
            source=acquisition_source,
            adjustment="acquisition accounting",
        )
    )
    records.append(
        ConsolidatedRecord(
            entity_id="IN",
            local_account_code="NCI",
            local_account_name="Non-controlling interest",
            group_account="3400",
            account_name="Non-controlling interest",
            statement="BS",
            local_currency="INR",
            local_amount=acquisition.nci_closing_inr,
            gbp_amount=acquisition.nci_gbp_closing,
            rate=get_gbp_cross_rate(bundle, "INR", "closing"),
            rate_type="closing",
            source=acquisition_source,
            adjustment="acquisition accounting",
        )
    )

    uk_issues, uk_checks = review_uk_history(bundle)
    issues.extend(uk_issues)
    checks.extend(uk_checks)

    return Phase2Result(
        consolidated_records=tuple(records),
        acquisition=acquisition,
        intercompany=intercompany,
        issues=tuple(issues),
        checks=tuple(checks),
    )
