from __future__ import annotations

import hashlib
from collections import defaultdict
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


def _validate_mapping_and_ledger(
    bundle: InputBundle, issues: list[Issue]
) -> None:
    for entity_id, entity_mappings in bundle.mappings.items():
        for mapping in entity_mappings.values():
            if mapping.group_code not in bundle.group_accounts:
                issues.append(
                    _issue(
                        "invalid_mapping",
                        f"{entity_id} local account {mapping.local_code} maps to "
                        f"unknown group account {mapping.group_code}",
                        mapping.source,
                    )
                )
            elif mapping.group_code != mapping.source_group_code:
                issues.append(
                    _issue(
                        "supported_mapping_correction",
                        f"{entity_id} {mapping.local_code} mapping corrected from "
                        f"{mapping.source_group_code} to {mapping.group_code} by "
                        "an exact unique account-name match; source map is unchanged",
                        mapping.source,
                    )
                )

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
                )
            )
        seen_ledger_keys.add(ledger_key)
        if record.group_code is None:
            issues.append(
                _issue(
                    "unmapped_trial_balance_account",
                    f"{record.entity_id} account {record.account_code} "
                    f"({record.account_name}) has no valid group mapping",
                    record.source,
                    amount=record.balance,
                    currency=record.currency,
                )
            )


def _validate_monthly_reconciliation(
    bundle: InputBundle,
    issues: list[Issue],
    checks: list[ValidationCheck],
) -> None:
    monthly_totals: dict[str, Decimal] = defaultdict(Decimal)
    seen_periods: set[tuple[str, str]] = set()
    for amount in bundle.monthly_amounts:
        key = (amount.ledger_code, amount.month)
        if key in seen_periods:
            issues.append(
                _issue(
                    "duplicate_monthly_record",
                    f"duplicate India P&L record for {key[0]} in {key[1]}",
                    amount.source,
                )
            )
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
                )
            )

    _validate_monthly_reconciliation(bundle, issues, checks)
    _validate_subledger_controls(bundle, issues, checks)
    return tuple(issues), tuple(checks)
