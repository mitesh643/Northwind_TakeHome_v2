from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from nwg_consolidation.acquisition import calculate_india_acquisition
from nwg_consolidation.fx import computed_gbp_equal, gbp_rate_sources, get_gbp_cross_rate, translate_local_to_gbp
from nwg_consolidation.intercompany import reconcile_intercompany
from nwg_consolidation.models import (
    ConsolidatedRecord,
    Issue,
    Phase2Result,
    SourceRef,
    ValidationCheck,
)
from nwg_consolidation.uk_history import review_uk_history
from nwg_consolidation.revenue import external_revenue_codes, has_internal_revenue_label


def consolidate_phase2(bundle, phase1_adjusted_ledger) -> Phase2Result:
    records: list[ConsolidatedRecord] = []
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []
    journals_by_id = {journal.journal_id: journal for journal in bundle.journals}
    external_codes = external_revenue_codes(bundle.group_accounts)
    external_code_set = set(external_codes)

    def ledger_sources(record, rate_type):
        mapping = bundle.mappings.get(record.entity_id, {}).get(record.account_code)
        entity_source = bundle.entities[record.entity_id].source
        return tuple(dict.fromkeys((
            record.source,
            *((mapping.source,) if mapping else ()),
            *((entity_source,) if entity_source else ()),
            *gbp_rate_sources(bundle, record.currency, rate_type),
        )))

    for record in phase1_adjusted_ledger:
        group_code = record.group_code
        if group_code is None:
            continue
        account = bundle.group_accounts[group_code]
        # Only the US-reporter/UK-counterparty reconciliation is implemented.
        # Detect other active intercompany roles rather than publish uneliminated balances.
        ic_roles = {"US": {"1250", "4200"}, "UK": {"2150", "6300"}, "IN": set()}
        mapping = bundle.mappings.get(record.entity_id, {}).get(record.account_code)
        unsupported_revenue = (
            account.account_type == "Revenue"
            and group_code != "4200"
            and (group_code not in external_code_set or has_internal_revenue_label(
                record.account_name, mapping.local_name if mapping else ""
            ))
        )
        if record.balance and ((group_code in {"1250", "2150", "4200", "6300"}
                                 and group_code not in ic_roles[record.entity_id])
                                or unsupported_revenue):
            issue = Issue(
                issue_id=f"UNSUPPORTED-ACCOUNT-ACTIVITY-{record.entity_id}-{record.account_code}-{record.source.row}-{record.journal_id}-{record.journal_line}",
                classification="unsupported_account_activity",
                message=f"{record.entity_id} account {group_code} requires unsupported intercompany or revenue classification evidence",
                source=record.source, amount=record.balance, currency=record.currency, blocking=True,
            )
            issues.append(issue)
            checks.append(ValidationCheck(name=issue.issue_id, passed=False, details=issue.message, blocking=True))
        if record.entity_id == "IN" and account.statement == "PL":
            continue
        if (
            record.entity_id in {"US", "UK"}
            and account.statement == "BS"
            and group_code in {"3100", "3200", "3300", "3400"}
        ):
            # Opening group equity is historical. Only supported FY2024 parent
            # equity journals are additions to it, never translated closing raw equity.
            if record.journal_id is not None:
                journal = journals_by_id[record.journal_id]
                supported = (
                    record.entity_id == "US" and group_code in {"3100", "3200"}
                )
                historical_rates = [r for r in bundle.fx_rates
                    if (r.base_currency, r.quote_currency) == ("GBP", record.currency)
                    and r.rate_type in {"spot", "closing", "opening"}
                    and r.as_of == journal.journal_date.isoformat()]
                if supported and historical_rates and len({r.rate for r in historical_rates}) == 1:
                    rate = historical_rates[0].rate
                    records.append(ConsolidatedRecord(
                        entity_id=record.entity_id, local_account_code=record.account_code,
                        local_account_name=record.account_name, group_account=group_code,
                        account_name=account.account_name, statement="BS",
                        local_currency=record.currency, local_amount=record.balance,
                        gbp_amount=record.balance / rate, rate=rate,
                        rate_type=f"historical transaction date {journal.journal_date}",
                        source=record.source, adjustment=f"parent equity movement: {record.journal_id}",
                        supporting_sources=tuple(dict.fromkeys((
                            *ledger_sources(record, "historical"),
                            *(r.source for r in historical_rates),
                        ))),
                    ))
                else:
                    explanation = (
                        "No unique supplied transaction-date GBP rate for parent equity movement"
                        if supported else "Direct equity journal requires unsupported consolidation/ownership evidence"
                    )
                    issue = Issue(
                        issue_id=f"EQUITY-MOVEMENT-{record.journal_id}-{record.journal_line}",
                        classification="equity_movement_missing_evidence",
                        message=f"{explanation}; {record.journal_id}, group account {group_code}",
                        source=record.source, amount=record.balance, currency=record.currency,
                        blocking=True, supporting_sources=(SourceRef("data/fx_rates.csv"),),
                    )
                    issues.append(issue)
                    checks.append(ValidationCheck(
                        name=issue.issue_id, passed=False, details=issue.message, blocking=True))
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
        elif (
            record.entity_id == "IN"
            and account.statement == "BS"
            and group_code in {"3100", "3200"}
        ):
            rate_type = "spot"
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
                    blocking=True,
                )
            )
            checks.append(ValidationCheck(
                name=issues[-1].issue_id, passed=False, details=issues[-1].message, blocking=True))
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
                supporting_sources=ledger_sources(record, rate_type),
            )
        )

    for opening in bundle.prior_year_group:
        opening_balance = -opening.amount_gbp
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code=opening.group_account,
                local_account_name=opening.account_name,
                group_account=opening.group_account,
                account_name=opening.account_name,
                statement="BS",
                local_currency="GBP",
                local_amount=opening_balance,
                gbp_amount=opening_balance,
                rate=Decimal("1"),
                rate_type="historical opening group equity",
                source=opening.source,
                adjustment="opening group equity",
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
        mapping = bundle.mappings["IN"][monthly.ledger_code]
        account = bundle.group_accounts[mapping.group_code]
        # Monthly activity can be nonzero even if the April–December TB
        # balance nets to zero. Do not let that hide unsupported internal
        # revenue in acquisition evidence or the post-acquisition P&L.
        if monthly.balance and (
            mapping.group_code == "6300" or (
                account.account_type == "Revenue" and (
                    mapping.group_code not in external_code_set
                    or has_internal_revenue_label(mapping.local_name)
                )
            )
        ):
            issue = Issue(
                issue_id=f"UNSUPPORTED-MONTHLY-ACTIVITY-{monthly.source.row}",
                classification="unsupported_account_activity",
                message=f"India monthly account {mapping.group_code} requires unsupported intercompany or revenue classification evidence",
                source=monthly.source, amount=monthly.balance, currency="INR", blocking=True,
            )
            issues.append(issue)
            checks.append(ValidationCheck(name=issue.issue_id, passed=False, details=issue.message, blocking=True))
        if not "2024-07" <= monthly.month <= "2024-12":
            continue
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
                    blocking=True,
                )
            )
            checks.append(ValidationCheck(
                name=issues[-1].issue_id, passed=False, details=issues[-1].message, blocking=True))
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
                supporting_sources=tuple(dict.fromkeys((
                    monthly.source, mapping.source, *bundle.acquisition_evidence["source_refs"],
                    *((bundle.entities["IN"].source,) if bundle.entities["IN"].source else ()),
                    *gbp_rate_sources(bundle, "INR", "h2_average"),
                ))),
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
                    blocking=True,
                )
            )
            checks.append(ValidationCheck(
                name=issues[-1].issue_id, passed=False, details=issues[-1].message, blocking=True))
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
                supporting_sources=(*ledger_sources(record, "h2_average"), *bundle.acquisition_evidence["source_refs"]),
            )
        )

    intercompany, intercompany_issues, intercompany_checks = reconcile_intercompany(bundle, phase1_adjusted_ledger)
    issues.extend(intercompany_issues)
    checks.extend(intercompany_checks)
    ic_valid = not any(not c.passed and c.blocking for c in intercompany_checks)

    # UK USD payable: remeasure the supplied transaction amount at closing.
    uk_payable = next(
        (
            record
            for record in bundle.ledger
            if record.entity_id == "UK"
            and record.group_code == "2150"
        ),
        None,
    )
    closing_gbp_usd = get_gbp_cross_rate(bundle, "USD", "closing")
    if ic_valid and uk_payable is not None and closing_gbp_usd is not None:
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
                    supporting_sources=(*ledger_sources(uk_payable, "local GBP"),
                        *gbp_rate_sources(bundle, "USD", "closing"),
                        *(r.source for r in bundle.intercompany if r.reporting_entity == "UK")),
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
                    supporting_sources=(*ledger_sources(uk_payable, "local GBP"),
                        *gbp_rate_sources(bundle, "USD", "closing"),
                        *(r.source for r in bundle.intercompany if r.reporting_entity == "UK")),
                )
            )
        checks.append(
            ValidationCheck(
                name="uk_usd_payable_remeasurement",
                passed=True,
                details=(
                    f"remeasured the recorded payable by "
                    f"{intercompany.remeasurement_gbp} GBP; unmatched invoice "
                    f"remains outside the payable without receipt evidence"
                ),
                blocking=False,
            )
        )
    elif ic_valid:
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

    # Other foreign-currency monetary items: use the source transaction currency
    # and nominal amount, not a hardcoded bank code. Intercompany 2150 was
    # reconciled and remeasured above; never post it twice.
    monetary_codes = {"1100", "1200", "1250", "2100", "2200", "2400", "2500"}
    for foreign in bundle.ledger:
        if foreign.entity_id != "UK" or foreign.group_code == "2150":
            continue
        values = dict(foreign.original_values)
        currency = values.get("txn_currency", "").strip()
        if not currency or currency == foreign.currency:
            continue
        amount = Decimal(values["txn_amount"])  # validated before Phase 2
        is_sgd_bank = foreign.account_code == "1210" and currency == "SGD"
        rate = get_gbp_cross_rate(bundle, currency, "closing")
        posted_to_account = any(r.entity_id == "UK" and r.account_code == foreign.account_code
                                and r.journal_id is not None for r in phase1_adjusted_ledger)
        if foreign.group_code not in monetary_codes or posted_to_account:
            message = (f"UK {foreign.account_code}: foreign-currency item requires classification or "
                       "transaction-currency evidence for accepted journals")
            issue = Issue(f"UK-MONETARY-EVIDENCE-{foreign.source.row}", "foreign_monetary_evidence_missing",
                message, foreign.source, amount, currency, blocking=True)
            issues.append(issue)
            checks.append(ValidationCheck(issue.issue_id, False, message, blocking=True))
            continue
        if rate is None:
            if is_sgd_bank:
                issues.append(Issue("UK-SGD-CLOSING-RATE", "missing_evidence",
                    "GBP/SGD closing rate is absent; SGD cash is not retranslated",
                    foreign.source, amount, currency))
                checks.append(ValidationCheck("uk_sgd_closing", False, "GBP/SGD closing rate absent"))
            else:
                message = f"UK {foreign.account_code}: GBP/{currency} closing rate is missing"
                issue = Issue(f"UK-MONETARY-RATE-{foreign.source.row}", "foreign_monetary_rate_missing",
                    message, foreign.source, amount, currency, blocking=True)
                issues.append(issue)
                checks.append(ValidationCheck(issue.issue_id, False, message, blocking=True))
            continue
        closing_value = amount / rate
        difference = closing_value - foreign.balance
        adjustment = "UK SGD cash remeasurement" if is_sgd_bank else "UK foreign monetary remeasurement"
        support = (*ledger_sources(foreign, "local GBP"), *gbp_rate_sources(bundle, currency, "closing"))
        if difference != 0:
            for local_code, group_code, delta in (
                (foreign.account_code, foreign.group_code, difference),
                ("7300", "7300", -difference),
            ):
                account = bundle.group_accounts[group_code]
                records.append(ConsolidatedRecord(
                    entity_id="UK", local_account_code=local_code,
                    local_account_name=account.account_name, group_account=group_code,
                    account_name=account.account_name, statement=account.statement,
                    local_currency="GBP", local_amount=delta, gbp_amount=delta,
                    rate=Decimal("1"), rate_type="closing remeasurement",
                    source=foreign.source, adjustment=adjustment, supporting_sources=support,
                ))
        checks.append(ValidationCheck(
            "uk_sgd_closing" if is_sgd_bank else f"uk_foreign_closing:{foreign.source.row}",
            True, f"{currency} {amount} / {rate} = {closing_value} GBP",
        ))

    closing_gbp_usd = get_gbp_cross_rate(bundle, "USD", "closing")
    average_gbp_usd = get_gbp_cross_rate(bundle, "USD", "average")
    uk_ic_records = [
        record for record in bundle.intercompany
        if record.reporting_entity == "UK"
    ]
    matched_uk_refs = set(intercompany.matched_refs) if ic_valid else set()
    matched_us_records = [
        record for record in bundle.intercompany
        if record.reporting_entity == "US"
        and record.doc_ref in matched_uk_refs
    ]
    matched_us_refs = {
        record.doc_ref for record in matched_us_records
    }
    matched_uk_records = [
        record for record in uk_ic_records
        if record.doc_ref in matched_us_refs
    ]
    matched_us_sources = tuple(record.source for record in matched_us_records)
    matched_uk_sources = tuple(record.source for record in matched_uk_records)

    def ic_ledger_sources(entity, code):
        return tuple(r.source for r in phase1_adjusted_ledger
                     if r.entity_id == entity and r.group_code == code)
    closing_sources = gbp_rate_sources(bundle, "USD", "closing")
    average_sources = gbp_rate_sources(bundle, "USD", "average")
    if closing_gbp_usd is not None and matched_us_records:
        source = matched_us_records[0].source
        matched_receivable_gbp = intercompany.matched_usd / closing_gbp_usd
        matched_payable_gbp = sum(
            (record.doc_amount for record in matched_uk_records),
            Decimal(0),
        ) / closing_gbp_usd
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="1250",
                local_account_name="Intercompany receivable elimination",
                group_account="1250",
                account_name="Intercompany receivables",
                statement="BS",
                local_currency="USD",
                local_amount=-intercompany.matched_usd,
                gbp_amount=-matched_receivable_gbp,
                rate=closing_gbp_usd,
                rate_type="closing elimination",
                source=source,
                adjustment="matched intercompany balance elimination",
                supporting_sources=(*matched_us_sources, *matched_uk_sources, *ic_ledger_sources("US", "1250"), *closing_sources),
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
                local_amount=matched_payable_gbp,
                gbp_amount=matched_payable_gbp,
                rate=Decimal("1"),
                rate_type="remeasured elimination",
                source=matched_uk_records[0].source,
                adjustment="matched intercompany balance elimination",
                supporting_sources=(*matched_uk_sources, *matched_us_sources, *ic_ledger_sources("UK", "2150"), *closing_sources),
            )
        )
        checks.append(
            ValidationCheck(
                name="matched_intercompany_balance_elimination",
                passed=computed_gbp_equal(matched_receivable_gbp, matched_payable_gbp),
                details=(
                    f"matched US receivable {matched_receivable_gbp} GBP; "
                    f"matched UK payable {matched_payable_gbp} GBP; unmatched "
                    f"balance remains "
                    f"{intercompany.residual_after_supported_adjustments_gbp} GBP"
                ),
                blocking=True,
            )
        )
    if average_gbp_usd is not None and matched_us_records:
        us_fee_gbp = intercompany.matched_usd / average_gbp_usd
        uk_fee_gbp = intercompany.matched_uk_booked_gbp
        residual_gbp = intercompany.matched_pnl_residual_gbp
        source = next(
            record.source for record in matched_us_records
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
                local_amount=intercompany.matched_usd,
                gbp_amount=us_fee_gbp,
                rate=average_gbp_usd,
                rate_type="average elimination",
                source=source,
                adjustment="matched intercompany P&L elimination",
                supporting_sources=(*matched_us_sources, *matched_uk_sources, *ic_ledger_sources("US", "4200"), *average_sources),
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
                source=matched_uk_records[0].source,
                adjustment="matched intercompany P&L elimination",
                supporting_sources=(*matched_uk_sources, *matched_us_sources, *ic_ledger_sources("UK", "6300"), *average_sources),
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
                local_amount=-residual_gbp,
                gbp_amount=-residual_gbp,
                rate=Decimal("1"),
                rate_type="balancing 7300 elimination",
                source=source,
                adjustment="matched intercompany P&L exchange difference",
                supporting_sources=(
                    *matched_us_sources,
                    *matched_uk_sources,
                    *ic_ledger_sources("US", "4200"), *ic_ledger_sources("UK", "6300"),
                    *average_sources,
                ),
            )
        )
        checks.append(
            ValidationCheck(
                name="matched_intercompany_pnl_residual",
                passed=computed_gbp_equal(us_fee_gbp - uk_fee_gbp - residual_gbp),
                details=(
                    f"matched P&L FX residual {residual_gbp} GBP; "
                    "the 7300 elimination balances the matched entry"
                ),
                blocking=False,
            )
        )

    acquisition, acquisition_issues, acquisition_checks = (
        calculate_india_acquisition(bundle, phase1_adjusted_ledger)
    )
    issues.extend(acquisition_issues)
    checks.extend(acquisition_checks)

    evidence = bundle.acquisition_evidence
    acquisition_source = SourceRef(
        "data/acquisition_note.md",
        record_id="India acquisition evidence",
    )
    india_share_capital = next(
        record for record in phase1_adjusted_ledger
        if record.entity_id == "IN" and record.account_code == "IN-SC"
    )
    india_reserves = next(
        record for record in phase1_adjusted_ledger
        if record.entity_id == "IN" and record.account_code == "IN-RE"
    )
    us_india_investments = tuple(
        record for record in phase1_adjusted_ledger
        if record.entity_id == "US" and record.account_code == "1610"
    )
    us_india_investment = us_india_investments[0]
    us_india_investment_balance = sum((r.balance for r in us_india_investments), Decimal(0))
    us_india_investment_sources = tuple(r.source for r in us_india_investments)
    acquisition_support = (
        acquisition_source,
        *evidence["source_refs"],
        *((bundle.entities["IN"].source,) if bundle.entities["IN"].source else ()),
        india_share_capital.source,
        india_reserves.source,
        *us_india_investment_sources,
        *gbp_rate_sources(bundle, "INR", "spot"),
        *gbp_rate_sources(bundle, "INR", "closing"),
        *(rate.source for rate in bundle.fx_rates if
          (rate.base_currency, rate.quote_currency, rate.rate_type) == ("USD", "INR", "spot")),
    )
    pre_acquisition_monthly_sources = tuple(
        amount.source
        for amount in bundle.monthly_amounts
        if "2024-04" <= amount.month <= "2024-06"
    )
    h2_monthly_sources = tuple(
        amount.source
        for amount in bundle.monthly_amounts
        if "2024-07" <= amount.month <= "2024-12"
    )
    accepted_india_journal_sources = tuple(
        record.source
        for record in phase1_adjusted_ledger
        if record.entity_id == "IN"
        and record.journal_id in india_h2_journal_ids
    )
    acquisition_translation_sources = (
        *acquisition_support,
        *h2_monthly_sources,
        *accepted_india_journal_sources,
        *gbp_rate_sources(bundle, "INR", "h2_average"),
        *(r.source for r in phase1_adjusted_ledger if r.entity_id == "IN"
          and r.group_code in bundle.group_accounts
          and bundle.group_accounts[r.group_code].account_type in {"Asset", "Liability"}),
    )
    pre_acquisition_profit = evidence["pre_acquisition_profit_inr"]
    spot_gbp_inr = get_gbp_cross_rate(bundle, "INR", "spot")
    closing_gbp_usd = get_gbp_cross_rate(bundle, "USD", "closing")
    if spot_gbp_inr is None or closing_gbp_usd is None:
        raise ValueError("India acquisition elimination requires supported FX rates")

    records.append(
        ConsolidatedRecord(
            entity_id="IN",
            local_account_code="PRE-ACQUISITION-PROFIT",
            local_account_name="Profit for 1 April to 30 June 2024",
            group_account="3200",
            account_name="Retained earnings",
            statement="BS",
            local_currency="INR",
            local_amount=-pre_acquisition_profit,
            gbp_amount=-pre_acquisition_profit / spot_gbp_inr,
            rate=spot_gbp_inr,
            rate_type="acquisition spot",
            source=acquisition_source,
            adjustment="acquisition pre-acquisition equity",
            supporting_sources=(*evidence["source_refs"], *pre_acquisition_monthly_sources, *gbp_rate_sources(bundle, "INR", "spot")),
        )
    )
    records.extend(
        (
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="IN-SC-ELIMINATION",
                local_account_name="India share capital elimination",
                group_account="3100",
                account_name="Share capital",
                statement="BS",
                local_currency="INR",
                local_amount=evidence["share_capital_inr"],
                gbp_amount=evidence["share_capital_inr"] / spot_gbp_inr,
                rate=spot_gbp_inr,
                rate_type="acquisition spot elimination",
                source=acquisition_source,
                adjustment="India acquisition equity elimination",
                supporting_sources=(
                    acquisition_source,
                    india_share_capital.source, *evidence["source_refs"], *gbp_rate_sources(bundle, "INR", "spot"),
                ),
            ),
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="IN-RE-ELIMINATION",
                local_account_name="India pre-acquisition reserves elimination",
                group_account="3200",
                account_name="Retained earnings",
                statement="BS",
                local_currency="INR",
                local_amount=(
                    evidence["reserves_inr"] + pre_acquisition_profit
                ),
                gbp_amount=(
                    evidence["reserves_inr"] + pre_acquisition_profit
                ) / spot_gbp_inr,
                rate=spot_gbp_inr,
                rate_type="acquisition spot elimination",
                source=acquisition_source,
                adjustment="India acquisition equity elimination",
                supporting_sources=(
                    acquisition_source,
                    india_reserves.source,
                    *pre_acquisition_monthly_sources, *evidence["source_refs"], *gbp_rate_sources(bundle, "INR", "spot"),
                ),
            ),
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="1610-ELIMINATION",
                local_account_name="India investment elimination",
                group_account="1610",
                account_name="Investments in subsidiaries - India",
                statement="BS",
                local_currency="USD",
                local_amount=-us_india_investment_balance,
                gbp_amount=-us_india_investment_balance / closing_gbp_usd,
                rate=closing_gbp_usd,
                rate_type="closing elimination",
                source=us_india_investment.source,
                adjustment="India acquisition investment elimination",
                supporting_sources=(
                    acquisition_source,
                    *us_india_investment_sources, *evidence["source_refs"],
                    *gbp_rate_sources(bundle, "USD", "closing"), *gbp_rate_sources(bundle, "INR", "spot"),
                ),
            ),
        )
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
            supporting_sources=acquisition_support,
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
            local_amount=-acquisition.nci_closing_inr,
            gbp_amount=-acquisition.nci_gbp_closing,
            rate=get_gbp_cross_rate(bundle, "INR", "closing"),
            rate_type="closing",
            source=acquisition_source,
            adjustment="acquisition accounting",
            supporting_sources=acquisition_translation_sources,
        )
    )
    if acquisition.parent_translation_gbp != 0:
        records.append(
            ConsolidatedRecord(
                entity_id="GROUP",
                local_account_code="3300-INDIA-CTA",
                local_account_name="India translation reserve movement",
                group_account="3300",
                account_name="Translation reserve",
                statement="BS",
                local_currency="GBP",
                local_amount=-acquisition.parent_translation_gbp,
                gbp_amount=-acquisition.parent_translation_gbp,
                rate=Decimal("1"),
                rate_type="historical-to-closing translation",
                source=acquisition_source,
                adjustment="acquisition India translation movement",
                supporting_sources=acquisition_translation_sources,
            )
        )
    investment_elimination = next(
        record for record in records
        if record.local_account_code == "1610-ELIMINATION"
    )
    checks.append(
        ValidationCheck(
            name="india_investment_elimination",
            passed=(
                computed_gbp_equal(sum(
                    (r.gbp_amount for r in records if r.group_account == "1610"), Decimal(0)
                ))
            ),
            details=(
                "US account 1610 is eliminated at its translated closing "
                f"carrying amount {us_india_investment_balance / closing_gbp_usd} GBP"
            ),
            blocking=True,
        )
    )
    india_equity_eliminations = [
        record for record in records
        if record.adjustment == "India acquisition equity elimination"
    ]
    checks.append(
        ValidationCheck(
            name="india_pre_acquisition_equity_elimination",
            passed=abs(
                sum(
                    (record.gbp_amount for record in records
                     if record.entity_id == "IN"
                     and record.group_account in {"3100", "3200"}),
                    Decimal(0),
                )
                + sum(
                    (record.gbp_amount for record in india_equity_eliminations),
                    Decimal(0),
                )
            ) <= Decimal("1e-18"),
            details=(
                "India share capital, opening reserves and completion-date "
                "profit are translated at acquisition spot and fully eliminated"
            ),
            blocking=True,
        )
    )

    uk_issues, uk_checks = review_uk_history(bundle)
    issues.extend(uk_issues)
    checks.extend(uk_checks)

    source_external_revenue = Decimal(0)
    for record in phase1_adjusted_ledger:
        if record.entity_id == "IN" or record.group_code not in external_code_set:
            continue
        if record.entity_id == "UK":
            source_external_revenue += record.balance
            continue
        translated = translate_local_to_gbp(
            bundle,
            record.currency,
            record.balance,
            "average",
        )
        if translated is not None:
            source_external_revenue += translated[0]
    for monthly in bundle.monthly_amounts:
        if (
            monthly.ledger_code in bundle.mappings["IN"]
            and bundle.mappings["IN"][monthly.ledger_code].group_code in external_code_set
            and "2024-07" <= monthly.month <= "2024-12"
        ):
            translated = translate_local_to_gbp(
                bundle,
                "INR",
                monthly.balance,
                "h2_average",
            )
            if translated is not None:
                source_external_revenue += translated[0]
    for record in phase1_adjusted_ledger:
        if (
            record.entity_id != "IN"
            or record.journal_id not in india_h2_journal_ids
            or record.group_code not in external_code_set
        ):
            continue
        translated = translate_local_to_gbp(
            bundle,
            record.currency,
            record.balance,
            "h2_average",
        )
        if translated is not None:
            source_external_revenue += translated[0]
    consolidated_external_revenue = sum(
        (
            record.gbp_amount
            for record in records
            if record.statement == "PL" and record.group_account in external_code_set
        ),
        Decimal(0),
    )
    unresolved_internal_income = sum(
        (
            record.gbp_amount
            for record in records
            if record.statement == "PL" and record.group_account == "4200"
        ),
        Decimal(0),
    )
    checks.append(
        ValidationCheck(
            name="external_revenue_reconciles_to_ledger",
            passed=computed_gbp_equal(source_external_revenue, consolidated_external_revenue),
            details=(
                f"source-derived external revenue {'account' if len(external_codes) == 1 else 'accounts'} {', '.join(external_codes)} "
                f"{-source_external_revenue} GBP; consolidated ledger "
                f"{-consolidated_external_revenue} GBP; unresolved internal "
                f"income account 4200 remains {-unresolved_internal_income} GBP "
                "and is excluded from external revenue"
            ),
            blocking=True,
        )
    )

    consolidated_tb_difference = sum(
        (record.gbp_amount for record in records),
        Decimal(0),
    )
    uk_equity_source_balance = sum(
        (
            record.balance
            for record in phase1_adjusted_ledger
            if record.entity_id == "UK" and record.group_code in {"3100", "3200"}
        ),
        Decimal(0),
    )
    uk_investment_gbp = sum(
        (
            record.gbp_amount
            for record in records
            if record.entity_id == "US" and record.group_account == "1600"
        ),
        Decimal(0),
    )
    displayed_tb_difference = consolidated_tb_difference.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    displayed_uk_investment_gbp = uk_investment_gbp.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    residual_details = (
        f"unclosed consolidated ledger has a signed difference of "
        f"{displayed_tb_difference} GBP; the source UK share capital and "
        f"reserves total {-uk_equity_source_balance} GBP and remain outside "
        f"group equity pending acquisition evidence, while the related "
        f"investment remains {displayed_uk_investment_gbp} GBP. US historical equity "
        "and the complete translation roll-forward are also unavailable; no "
        "balancing plug is posted."
    )
    checks.append(
        ValidationCheck(
            name="consolidated_trial_balance_difference",
            passed=consolidated_tb_difference == 0,
            details=residual_details,
            blocking=False,
        )
    )
    if consolidated_tb_difference != 0:
        issues.append(
            Issue(
                issue_id="CONSOLIDATED-TB-TRANSLATION-RESIDUAL",
                classification="translation_difference",
                message=(
                    f"{residual_details} Supported India acquisition and "
                    "intercompany adjustments are retained, but this residual "
                    "is not used to create an unsupported UK or US entry."
                ),
                source=SourceRef(
                    "data/prior_year_group.csv",
                    record_id="Opening group equity and translation reserve",
                ),
                amount=consolidated_tb_difference,
                currency="GBP",
            )
        )

    return Phase2Result(
        consolidated_records=tuple(records),
        acquisition=acquisition,
        intercompany=intercompany,
        issues=tuple(issues),
        checks=tuple(checks),
        external_revenue_codes=external_codes,
    )
