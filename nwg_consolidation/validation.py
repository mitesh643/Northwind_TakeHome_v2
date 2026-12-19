from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from nwg_consolidation.fx import get_direct_rate, get_gbp_cross_rate
from decimal import Decimal

from nwg_consolidation.models import (
    InputBundle,
    Issue,
    LedgerRecord,
    SourceRef,
    ValidationCheck,
)


_CONTROL_GROUP_ACCOUNTS = {
    "Accounts receivable (trade)": "1200",
    "Accounts payable (trade)": "2100",
}


def _issue(
    classification: str,
    message: str,
    source: SourceRef,
    amount: Decimal | None = None,
    currency: str | None = None,
    *, blocking: bool = False, supporting_sources: tuple[SourceRef, ...] = (),
) -> Issue:
    identity = "|".join(
        (
            classification,
            source.file,
            str(source.row),
            source.record_id or "",
            message,
        )
    )
    issue_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return Issue(
        issue_id=issue_id,
        classification=classification,
        message=message,
        source=source,
        amount=amount,
        currency=currency,
        blocking=blocking,
        supporting_sources=supporting_sources,
    )


def trial_balance_checks(
    ledger: tuple[LedgerRecord, ...] | list[LedgerRecord],
) -> tuple[ValidationCheck, ...]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    currencies: dict[str, str] = {}
    for record in ledger:
        totals[record.entity_id] += record.balance
        currencies[record.entity_id] = record.currency
    return tuple(
        ValidationCheck(
            name=f"trial_balance:{entity_id}",
            passed=balance == 0,
            details=(
                f"net={balance} {currencies[entity_id]}"
                if balance
                else f"debits equal credits in {currencies[entity_id]}"
            ),
            blocking=True,
        )
        for entity_id, balance in sorted(totals.items())
    )


# Clear ERP terminology with a unique financial meaning in this bundle.
# Do not infer a mapping for unfamiliar labels; require an explicit valid map.
_ACCOUNT_NAME_ALIASES = {
    "sales": "Revenue", "revenue from operations": "Revenue",
    "stock": "Inventory", "stock-in-trade": "Inventory",
    "debtors control": "Trade receivables", "sundry debtors": "Trade receivables",
    "creditors control": "Trade payables", "sundry creditors": "Trade payables",
    "gross wages": "Staff costs", "employee benefit expense": "Staff costs",
    "purchases and direct costs": "Cost of sales",
    "rent": "Rent and occupancy", "general overheads": "Other operating expenses",
    "other expenses": "Other operating expenses",
    "corporation tax charge": "Income tax expense", "tax expense": "Income tax expense",
    "corporation tax": "Income tax payable",
    "provisions and accruals": "Accruals", "prepaid expenses": "Prepayments",
    "exchange differences": "Foreign exchange gains and losses",
    "depreciation and amortisation": "Depreciation",
    "equity share capital": "Share capital",
    "profit and loss reserve": "Retained earnings",
    "reserves and surplus (opening 1 apr 2024)": "Retained earnings",
    "due to northwind inc": "Intercompany payables",
    "management charges - northwind inc": "Intercompany management fees",
    "plant and machinery - cost": "Property, plant and equipment - cost",
    "plant and machinery": "Property, plant and equipment - cost",
    "plant and machinery - depreciation": "Property, plant and equipment - accumulated depreciation",
    "accumulated depreciation": "Property, plant and equipment - accumulated depreciation",
    "finance costs": "Finance costs",
    "term loan - sbi": "Borrowings", "bank loan": "Borrowings",
}


def _expected_group_code(bundle: InputBundle, name: str) -> str | None:
    label = name.strip().casefold()
    canonical = _ACCOUNT_NAME_ALIASES.get(label, label).casefold()
    if label.startswith("bank - ") or label == "hdfc bank current account":
        canonical = "cash and cash equivalents"
    matches = [a.account_code for a in bundle.group_accounts.values()
               if a.account_name.strip().casefold() == canonical]
    return matches[0] if len(matches) == 1 else None


def _validate_mapping_and_ledger(
    bundle: InputBundle, issues: list[Issue]
) -> None:
    for entity_id, entity_mappings in bundle.mappings.items():
        for mapping in entity_mappings.values():
            rows = [r for r in bundle.ledger if r.entity_id == entity_id and r.account_code == mapping.local_code]
            affected = sum((r.balance for r in rows), Decimal(0)) if rows else None
            currency = rows[0].currency if rows else None
            if mapping.group_code not in bundle.group_accounts:
                issues.append(
                    _issue(
                        "invalid_mapping",
                        f"{entity_id} local account {mapping.local_code} maps to "
                        f"unknown group account {mapping.group_code}",
                        mapping.source, affected, currency,
                        blocking=True, supporting_sources=tuple(r.source for r in rows),
                    )
                )
            elif mapping.group_code != mapping.source_group_code:
                issues.append(
                    _issue(
                        "supported_mapping_correction",
                        f"{entity_id} {mapping.local_code} mapping corrected from "
                        f"{mapping.source_group_code} to {mapping.group_code} by "
                        "an exact unique account-name match; source map is unchanged",
                        mapping.source, affected, currency,
                        supporting_sources=tuple(r.source for r in rows),
                    )
                )
            elif not rows:
                expected = _expected_group_code(bundle, mapping.local_name)
                if expected is not None and mapping.group_code != expected:
                    issues.append(_issue("suspect_account_mapping",
                        f"{entity_id} {mapping.local_code} ({mapping.local_name}) maps to {mapping.group_code}, expected {expected} from a known name/alias",
                        mapping.source, blocking=True))

    seen_ledger_keys: set[tuple[str, str, str]] = set()
    for record in bundle.ledger:
        dimensions = dict(record.original_values)
        cost_centre = dimensions.get("cost_centre", "")
        ledger_key = (
            record.entity_id,
            record.account_code,
            cost_centre if record.entity_id == "UK" else "",
        )
        if ledger_key in seen_ledger_keys:
            issues.append(
                _issue(
                    "duplicate_trial_balance_record",
                    f"duplicate trial-balance key {ledger_key}",
                    record.source,
                    amount=record.balance,
                    currency=record.currency,
                    blocking=True,
                )
            )
        seen_ledger_keys.add(ledger_key)
        if record.group_code not in bundle.group_accounts:
            issues.append(
                _issue(
                    "unmapped_trial_balance_account",
                    f"{record.entity_id} account {record.account_code} "
                    f"({record.account_name}) has no valid group mapping",
                    record.source,
                    amount=record.balance,
                    currency=record.currency,
                    blocking=True,
                )
            )
        else:
            expected = _expected_group_code(bundle, record.account_name)
            if expected is not None and expected != record.group_code:
                mapping = bundle.mappings.get(record.entity_id, {}).get(record.account_code)
                issues.append(_issue(
                    "suspect_account_mapping",
                    f"{record.entity_id} {record.account_code} ({record.account_name}) maps to "
                    f"{record.group_code}, but the unique account name/known alias supports {expected}; review required",
                    mapping.source if mapping else record.source,
                    record.balance, record.currency, blocking=True,
                    supporting_sources=(record.source,),
                ))


def _validate_monthly_reconciliation(
    bundle: InputBundle,
    issues: list[Issue],
    checks: list[ValidationCheck],
) -> None:
    monthly_totals: dict[str, Decimal] = defaultdict(Decimal)
    seen_periods: set[tuple[str, str]] = set()
    expected_months = {f"2024-{month:02}" for month in range(4, 13)}
    for amount in bundle.monthly_amounts:
        key = (amount.ledger_code, amount.month)
        if key in seen_periods:
            issues.append(
                _issue(
                    "duplicate_monthly_record",
                    f"duplicate India P&L record for {key[0]} in {key[1]}",
                    amount.source, amount.balance, "INR", blocking=True,
                )
            )
        if amount.month not in expected_months:
            issues.append(_issue("unexpected_monthly_period",
                f"India P&L period {amount.month} is outside April–December 2024",
                amount.source, amount.balance, "INR", blocking=True))
        seen_periods.add(key)
        monthly_totals[amount.ledger_code] += amount.balance

    india_tb: dict[str, LedgerRecord] = {}
    for record in bundle.ledger:
        group_account = bundle.group_accounts.get(record.group_code or "")
        if (
            record.entity_id == "IN"
            and group_account is not None
            and group_account.statement == "PL"
        ):
            india_tb[record.account_code] = record
    all_codes = sorted(set(monthly_totals) | set(india_tb))
    for code in all_codes:
        monthly_total = monthly_totals.get(code, Decimal(0))
        tb_record = india_tb.get(code)
        missing_months = expected_months - {month for ledger, month in seen_periods if ledger == code}
        if missing_months:
            issues.append(_issue("missing_monthly_period",
                f"India {code} is missing monthly rows: {', '.join(sorted(missing_months))}",
                SourceRef("data/in_pl_monthly.csv", record_id=code),
                currency="INR", blocking=True,
                supporting_sources=(tb_record.source,) if tb_record else ()))
        if tb_record is None:
            source = next(
                amount.source
                for amount in bundle.monthly_amounts
                if amount.ledger_code == code
            )
            issues.append(
                _issue(
                    "monthly_ledger_missing_from_trial_balance",
                    f"India monthly ledger {code} is absent from the trial balance",
                    source,
                    amount=monthly_total,
                    currency="INR",
                    blocking=True,
                )
            )
            checks.append(
                ValidationCheck(
                    name=f"india_monthly_to_tb:{code}",
                    passed=False,
                    details="monthly ledger is absent from trial balance",
                    blocking=True,
                )
            )
            continue
        if monthly_total != tb_record.balance:
            issues.append(
                _issue(
                    "india_monthly_to_tb_mismatch",
                    f"India monthly total for {code} is {monthly_total}; "
                    f"trial-balance balance is {tb_record.balance}",
                    tb_record.source,
                    amount=monthly_total - tb_record.balance,
                    currency="INR",
                    blocking=True,
                )
            )
            checks.append(
                ValidationCheck(
                    name=f"india_monthly_to_tb:{code}",
                    passed=False,
                    details=(
                        f"monthly={monthly_total}; trial_balance={tb_record.balance} INR"
                    ),
                    blocking=True,
                )
            )
        else:
            checks.append(
                ValidationCheck(
                    name=f"india_monthly_to_tb:{code}",
                    passed=True,
                    details=f"monthly total equals trial balance: {monthly_total} INR",
                    blocking=True,
                )
            )


def _validate_subledger_controls(
    bundle: InputBundle,
    issues: list[Issue],
    checks: list[ValidationCheck],
) -> None:
    for control in bundle.subledger_controls:
        group_code = _CONTROL_GROUP_ACCOUNTS.get(control.ledger)
        if group_code is None:
            issues.append(
                _issue(
                    "unknown_subledger_control",
                    f"no account rule for control ledger {control.ledger!r}",
                    control.source,
                    amount=control.control_total,
                    currency=control.currency,
                )
            )
            continue
        records = [
            record
            for record in bundle.ledger
            if record.entity_id == control.entity_id
            and record.group_code == group_code
        ]
        if not records:
            issues.append(
                _issue(
                    "subledger_account_missing",
                    f"{control.entity_id} has no trial-balance account mapped to "
                    f"group account {group_code}",
                    control.source,
                    amount=control.control_total,
                    currency=control.currency,
                )
            )
            continue
        signed_balance = sum((record.balance for record in records), Decimal(0))
        expected_signed_balance = (
            control.control_total
            if group_code == "1200"
            else -control.control_total
        )
        difference = signed_balance - expected_signed_balance
        passed = difference == 0 and control.currency == records[0].currency
        check_name = f"subledger:{control.entity_id}:{group_code}"
        if not passed:
            issues.append(
                _issue(
                    "subledger_control_mismatch",
                    f"{control.ledger} control is {control.control_total} "
                    f"{control.currency}; signed TB balance is {signed_balance} "
                    f"{records[0].currency}",
                    control.source,
                    amount=difference,
                    currency=control.currency,
                )
            )
            checks.append(
                ValidationCheck(
                    name=check_name,
                    passed=False,
                    details=(
                        f"control={control.control_total} {control.currency}; "
                        f"signed_trial_balance={signed_balance} {records[0].currency}"
                    ),
                )
            )
        else:
            checks.append(
                ValidationCheck(
                    name=check_name,
                    passed=True,
                    details=f"control agrees at {control.control_total} {control.currency}",
                )
            )


def _validate_acquisition_and_rates(bundle: InputBundle, issues: list[Issue]) -> None:
    evidence = bundle.acquisition_evidence
    india = bundle.entities.get("IN")
    source = india.source if india and india.source else SourceRef("data/entities.csv", record_id="IN")
    note_sources = evidence.get("source_refs", ())
    ownership = evidence["ownership_pct"]
    component_sum = evidence["completion_net_assets_inr"]
    reported_total = evidence["completion_net_assets_reported_inr"]
    if reported_total != component_sum:
        issues.append(_issue("acquisition_net_assets_total_conflict",
            f"Completion note states {reported_total} INR but component sum is {component_sum} INR",
            SourceRef("data/acquisition_note.md", record_id="net assets at completion"),
            reported_total - component_sum, "INR", blocking=True, supporting_sources=note_sources))
    completion = evidence["completion_date"]
    if india is None or india.ownership_pct != ownership or not (0 < ownership <= 100):
        issues.append(_issue("acquisition_ownership_conflict",
            f"India entity ownership {india.ownership_pct if india else None} differs from or is incompatible with acquisition note {ownership}%",
            source, blocking=True, supporting_sources=note_sources))
    if india is None or india.acquisition_date != completion:
        issues.append(_issue("acquisition_date_conflict",
            f"India entity acquisition date {india.acquisition_date if india else None} differs from completion note {completion}",
            source, blocking=True, supporting_sources=note_sources))
    if completion != date(2024, 7, 1):
        issues.append(_issue("unsupported_acquisition_period",
            "The supplied completion accounts and H2 average support acquisition on 1 July 2024 only; an alternate date needs period-specific evidence",
            SourceRef("data/acquisition_note.md", record_id="completion date"),
            blocking=True, supporting_sources=note_sources))
    pre_profit = -sum((r.balance for r in bundle.monthly_amounts if "2024-04" <= r.month <= "2024-06"), Decimal(0))
    if pre_profit != evidence["pre_acquisition_profit_inr"]:
        issues.append(_issue("pre_acquisition_profit_mismatch",
            f"April–June monthly profit {pre_profit} INR differs from completion profit {evidence['pre_acquisition_profit_inr']} INR",
            SourceRef("data/acquisition_note.md", record_id="pre-acquisition profit"),
            pre_profit - evidence["pre_acquisition_profit_inr"], "INR", blocking=True,
            supporting_sources=tuple(r.source for r in bundle.monthly_amounts if "2024-04" <= r.month <= "2024-06")))
    seen = set()
    for rate in bundle.fx_rates:
        key = (rate.base_currency, rate.quote_currency, rate.rate_type)
        if key in seen or rate.rate <= 0:
            issues.append(_issue("invalid_fx_rate",
                f"Duplicate or nonpositive FX rate for {key}", rate.source, blocking=True))
        seen.add(key)
    for currency, rate_type in (("USD", "average"), ("USD", "closing"),
                                ("INR", "spot"), ("INR", "h2_average"), ("INR", "closing")):
        rate = get_gbp_cross_rate(bundle, currency, rate_type)
        if rate is None or rate <= 0:
            issues.append(_issue("required_fx_rate_missing",
                f"No valid GBP/{currency} {rate_type} rate or supported cross-rate; consolidation blocked",
                SourceRef("data/fx_rates.csv", record_id=f"GBP/{currency}:{rate_type}"),
                currency=currency, blocking=True))
    spot = get_direct_rate(bundle, "USD", "INR", "spot")
    if spot is None or spot <= 0:
        issues.append(_issue("required_fx_rate_missing",
            "USD/INR acquisition spot rate is required to reconcile the USD investment",
            SourceRef("data/fx_rates.csv", record_id="USD/INR:spot"), currency="INR", blocking=True))


def validate_bundle(bundle: InputBundle) -> tuple[tuple[Issue, ...], tuple[ValidationCheck, ...]]:
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []

    _validate_mapping_and_ledger(bundle, issues)

    for check in trial_balance_checks(bundle.ledger):
        checks.append(check)
        if not check.passed:
            entity_id = check.name.split(":", maxsplit=1)[1]
            currency = bundle.entities[entity_id].functional_currency
            net = sum(
                (
                    record.balance
                    for record in bundle.ledger
                    if record.entity_id == entity_id
                ),
                Decimal(0),
            )
            source = next(
                record.source
                for record in bundle.ledger
                if record.entity_id == entity_id
            )
            issues.append(
                _issue(
                    "unbalanced_trial_balance",
                    f"{entity_id} trial balance net is {net} {currency}",
                    source,
                    amount=net,
                    currency=currency,
                    blocking=True,
                )
            )

    _validate_monthly_reconciliation(bundle, issues, checks)
    _validate_subledger_controls(bundle, issues, checks)
    _validate_acquisition_and_rates(bundle, issues)
    # Include explicit blocking checks for problems not covered by another check.
    for issue in issues:
        if issue.blocking and issue.classification not in {
            "unbalanced_trial_balance", "india_monthly_to_tb_mismatch",
            "monthly_ledger_missing_from_trial_balance",
        }:
            checks.append(ValidationCheck(
                name=f"input:{issue.classification}:{issue.issue_id}",
                passed=False, details=issue.message, blocking=True,
            ))
    return tuple(issues), tuple(checks)
