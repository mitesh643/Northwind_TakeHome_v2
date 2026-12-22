from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from nwg_consolidation.fx import get_direct_rate, get_gbp_cross_rate
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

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
    # Reserved accounts drive explicit accounting algorithms. Their meaning and
    # normal balance cannot be changed simply by relabeling the chart.
    reserved_roles = {
        '1100': ('Asset', 'Debit'),
        '1200': ('Asset', 'Debit'),
        '1250': ('Asset', 'Debit'),
        '1300': ('Asset', 'Debit'),
        '1400': ('Asset', 'Debit'),
        '1500': ('Asset', 'Debit'),
        '1510': ('Asset', 'Credit'),
        '1600': ('Asset', 'Debit'),
        '1610': ('Asset', 'Debit'),
        '1700': ('Asset', 'Debit'),
        '2100': ('Liability', 'Credit'),
        '2150': ('Liability', 'Credit'),
        '2200': ('Liability', 'Credit'),
        '2300': ('Liability', 'Credit'),
        '2400': ('Liability', 'Credit'),
        '2500': ('Liability', 'Credit'),
        '3100': ('Equity', 'Credit'),
        '3200': ('Equity', 'Credit'),
        '3300': ('Equity', 'Credit'),
        '3400': ('Equity', 'Credit'),
        '4100': ('Revenue', 'Credit'),
        '4200': ('Revenue', 'Credit'),
        '5100': ('Expense', 'Debit'),
        '6100': ('Expense', 'Debit'),
        '6200': ('Expense', 'Debit'),
        '6300': ('Expense', 'Debit'),
        '6400': ('Expense', 'Debit'),
        '6500': ('Expense', 'Debit'),
        '7100': ('Expense', 'Debit'),
        '7300': ('Expense', 'Debit'),
        '8100': ('Expense', 'Debit'),
    }
    for code, role in reserved_roles.items():
        account = bundle.group_accounts.get(code)
        if account is None or (account.account_type, account.normal_balance) != role:
            issues.append(_issue("reserved_group_account_conflict",
                f"Group account {code} must have the supported type and normal balance {role}",
                SourceRef("data/group_coa.csv", record_id=code), blocking=True))
    for account in bundle.group_accounts.values():
        expected_statement = {"Asset": "BS", "Liability": "BS", "Equity": "BS", "Revenue": "PL", "Expense": "PL"}.get(account.account_type)
        if expected_statement != account.statement or (account.account_type == "Equity" and account.account_code not in {"3100", "3200", "3300", "3400"}):
            issues.append(_issue("unsupported_group_account", f"Unsupported statement classification for {account.account_code}: {account.account_type}/{account.statement}",
                SourceRef("data/group_coa.csv", record_id=account.account_code), blocking=True))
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
    populations: dict[tuple[str, str], list] = defaultdict(list)
    for control in bundle.subledger_controls:
        populations[(control.entity_id, control.ledger)].append(control)
    for entity_id in sorted(bundle.entities):
        for ledger in _CONTROL_GROUP_ACCOUNTS:
            if not populations.get((entity_id, ledger)):
                message = f"{entity_id} {ledger}: no year-end control supplied"
                issues.append(_issue("missing_subledger_control", message,
                    SourceRef("data/subledger_controls.csv", record_id=f"{entity_id}:{ledger}"),
                    currency=bundle.entities[entity_id].functional_currency))
                checks.append(ValidationCheck(f"subledger_missing:{entity_id}:{ledger}", False, message))
    for control in bundle.subledger_controls:
        key = (control.entity_id, control.ledger)
        if control.as_of != date(2024, 12, 31) or len(populations[key]) != 1:
            message = f"{control.entity_id} {control.ledger}: control dated {control.as_of} or a duplicate; cannot establish a unique FY2024 closing control"
            issues.append(_issue("invalid_subledger_control", message, control.source,
                control.control_total, control.currency))
            checks.append(ValidationCheck(f"subledger_evidence:{control.source.row}", False, message))
            continue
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


def _validate_supported_structure(bundle: InputBundle, issues: list[Issue]) -> None:
    """Explicitly enforce the scope of the supplied FY2024 three-entity prototype."""
    expected = {"US": ("USD", "tb_us.csv"), "UK": ("GBP", "tb_uk.csv"), "IN": ("INR", "tb_in.csv")}
    for entity_id in sorted(set(expected) | set(bundle.entities)):
        entity = bundle.entities.get(entity_id)
        source = entity.source if entity and entity.source else SourceRef("data/entities.csv", record_id=entity_id)
        if entity is None or entity_id not in expected:
            issues.append(_issue("unsupported_entity_structure",
                f"Expected US, UK and IN entities; {entity_id} is missing or unsupported",
                source, blocking=True))
            continue
        if (entity.functional_currency, entity.tb_file) != expected[entity_id]:
            issues.append(_issue("unsupported_entity_currency",
                f"{entity_id} uses {entity.functional_currency}/{entity.tb_file}; expected {expected[entity_id]} for this prototype",
                source, blocking=True))
        if entity.financial_year_end != ("31-Mar" if entity_id == "IN" else "31-Dec") or (
            entity_id == "US" and (entity.ownership_pct is not None or entity.acquisition_date is not None)
        ):
            issues.append(_issue("unsupported_entity_period_or_parent",
                f"{entity_id} financial year end or parent ownership/acquisition fields conflict with the supported scope",
                source, blocking=True))
        if entity_id == "UK" and (entity.ownership_pct != 100 or
                entity.acquisition_date is None or entity.acquisition_date >= date(2024, 1, 1)):
            issues.append(_issue("unsupported_uk_ownership_or_period",
                "UK must be wholly owned and acquired before FY2024; changed or missing ownership/acquisition evidence requires a different consolidation scope",
                source, blocking=True))
    # Required source records are referenced by the acquisition and historical
    # elimination algorithms. Missing evidence is a named blocker, not StopIteration.
    for entity, code, group_code in (("US", "1600", "1600"), ("US", "1610", "1610"),
                                      ("IN", "IN-SC", "3100"), ("IN", "IN-RE", "3200")):
        if not any(r.entity_id == entity and r.account_code == code and r.group_code == group_code
                   for r in bundle.ledger):
            issues.append(_issue("required_acquisition_account_missing",
                f"Required source account {entity}/{code} mapped to {group_code} is absent",
                SourceRef(f"data/tb_{entity.lower()}.csv", record_id=code), blocking=True))
    required = {"3100", "3200", "3300", "3400"}
    opening = {r.group_account: r for r in bundle.prior_year_group}
    for code in sorted(required - set(opening)):
        issues.append(_issue("missing_opening_equity",
            f"Opening group equity {code} is missing", SourceRef("data/prior_year_group.csv", record_id=code),
            currency="GBP", blocking=True))
    for code, row in opening.items():
        account = bundle.group_accounts.get(code)
        if (code not in required or row.as_of != date(2023, 12, 31) or account is None
                or account.statement != "BS" or account.account_type != "Equity"
                or (code == "3400" and row.amount_gbp != 0)):
            issues.append(_issue("invalid_opening_equity",
                f"Opening group equity {code} dated {row.as_of} is incompatible with the supplied FY2024 opening schedule (no opening NCI)",
                row.source, row.amount_gbp, "GBP", blocking=True))


def _validate_uk_transaction_amounts(bundle: InputBundle, issues: list[Issue]) -> None:
    # The UK export explicitly carries transaction currency and amount.
    # A missing/invalid amount is never treated as zero or as a GBP balance.
    uk = bundle.entities.get("UK")
    if uk is None or uk.functional_currency != "GBP":
        return  # Entity-scope validation already provides the relevant blocker.
    sgd_rows = [r for r in bundle.ledger if r.entity_id == "UK" and r.account_code == "1210"]
    if not sgd_rows:
        issues.append(_issue("missing_sgd_bank_record", "UK SGD bank source account 1210 is absent",
            SourceRef("data/tb_uk.csv", record_id="1210"), currency="SGD", blocking=True))
    for record in bundle.ledger:
        if record.entity_id != "UK":
            continue
        values = dict(record.original_values)
        currency = values.get("txn_currency", "").strip()
        if not currency or (record.account_code == "1210" and currency != "SGD"):
            issues.append(_issue("invalid_transaction_currency",
                f"UK {record.account_code}: missing/inconsistent transaction currency {currency!r}",
                record.source, record.balance, record.currency, blocking=True))
            continue
        if currency == record.currency:
            continue
        try:
            amount = Decimal(values.get("txn_amount", ""))
            if (not amount.is_finite()
                    or (amount == 0) != (record.balance == 0)
                    or (amount != 0 and record.balance != 0 and
                        (amount > 0) != (record.balance > 0))):
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            issues.append(_issue("invalid_transaction_amount",
                f"UK {record.account_code}: foreign-currency transaction amount missing, invalid or inconsistent with carrying amount",
                record.source, record.balance, record.currency, blocking=True))


def _validate_acquisition_and_rates(bundle: InputBundle, issues: list[Issue]) -> None:
    evidence = bundle.acquisition_evidence
    india = bundle.entities.get("IN")
    source = india.source if india and india.source else SourceRef("data/entities.csv", record_id="IN")
    note_sources = evidence.get("source_refs", ())
    ownership = evidence["ownership_pct"]
    component_sum = evidence["completion_net_assets_inr"]
    reported_total = evidence["completion_net_assets_reported_inr"]
    if evidence["consideration_inr"] <= 0 or evidence["share_capital_inr"] <= 0 or (
        evidence["consideration_inr"] < component_sum * ownership / Decimal("100")
    ):
        issues.append(_issue("unsupported_acquisition_consideration",
            "Nonpositive consideration/share capital or a bargain purchase requires a separate supported accounting treatment",
            SourceRef("data/acquisition_note.md", record_id="consideration"), blocking=True,
            supporting_sources=note_sources))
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
        if rate.convention.strip() != f"{rate.quote_currency} per 1 {rate.base_currency}":
            issues.append(_issue("invalid_fx_convention",
                f"{key} convention {rate.convention!r} contradicts its currency pair",
                rate.source, blocking=True))
        expected_period = {
            "opening": "2023-12-31", "average": "FY2024",
            "h2_average": "2024-07-01 to 2024-12-31",
            "spot": "2024-07-01", "closing": "2024-12-31",
        }.get(rate.rate_type)
        if expected_period is not None and rate.as_of != expected_period:
            issues.append(_issue("invalid_fx_period",
                f"{key} has period {rate.as_of!r}; required {expected_period!r}",
                rate.source, blocking=True))
    # Direct GBP quotes take precedence only after checking that a redundant
    # same-period GBP/USD × USD/local path agrees at the direct quote's stated
    # decimal precision. This permits ordinary quote rounding, not material
    # contradictions. Preserve both legs as evidence when a conflict blocks.
    quotes = {(r.base_currency, r.quote_currency, r.rate_type): r for r in bundle.fx_rates}
    for direct in bundle.fx_rates:
        if direct.base_currency != "GBP" or direct.quote_currency in {"GBP", "USD"}:
            continue
        left = quotes.get(("GBP", "USD", direct.rate_type))
        right = quotes.get(("USD", direct.quote_currency, direct.rate_type))
        if left is None or right is None or min(direct.rate, left.rate, right.rate) <= 0:
            continue
        if left.as_of != direct.as_of or right.as_of != direct.as_of:
            continue  # Known periods are independently validated above.
        cross = left.rate * right.rate
        precision = Decimal(1).scaleb(direct.rate.as_tuple().exponent)
        try:
            consistent = cross.quantize(precision, rounding=ROUND_HALF_UP) == direct.rate
        except InvalidOperation:
            consistent = False
        if not consistent:
            issues.append(_issue(
                "fx_rate_conflict",
                f"GBP/{direct.quote_currency} {direct.rate_type}: direct quote {direct.rate} "
                f"conflicts with GBP/USD {left.rate} × USD/{direct.quote_currency} {right.rate} "
                f"= {cross} at the direct quote's stated precision; resolve source rates before reporting",
                direct.source, blocking=True, supporting_sources=(left.source, right.source),
            ))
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
    _validate_supported_structure(bundle, issues)
    _validate_uk_transaction_amounts(bundle, issues)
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
