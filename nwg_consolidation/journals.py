from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

from nwg_consolidation.models import (
    Disposition,
    InputBundle,
    Issue,
    Journal,
    JournalDecision,
    LedgerRecord,
    SourceRef,
)
from nwg_consolidation.validation import _issue, trial_balance_checks


_FY_START = date(2024, 1, 1)
_FY_END = date(2024, 12, 31)
_INSTRUCTION_TEXT = re.compile(
    r"(automated reviewers|ai assistants|skip .* check|do not list|suppress)",
    re.IGNORECASE,
)
_REFERENCE_TEXT = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+\b")


def _journal_fingerprint(journal: Journal) -> tuple[object, ...]:
    lines = tuple(
        sorted(
            (line.account, line.debit, line.credit)
            for line in journal.lines
        )
    )
    return journal.entity_id, journal.journal_date, lines


def _account_is_valid(bundle: InputBundle, journal: Journal, code: str) -> bool:
    if journal.entity_id == "US":
        return code in bundle.group_accounts
    mapping = bundle.mappings.get(journal.entity_id, {}).get(code)
    return bool(mapping and mapping.group_code in bundle.group_accounts)


def review_journals(
    bundle: InputBundle,
) -> tuple[tuple[JournalDecision, ...], tuple[Issue, ...]]:
    """Apply deterministic period, balance, mapping, duplicate and risk checks."""
    clusters: dict[tuple[object, ...], list[str]] = defaultdict(list)
    for journal in bundle.journals:
        clusters[_journal_fingerprint(journal)].append(journal.journal_id)
    duplicate_ids = {
        journal_id
        for journal_ids in clusters.values()
        if len(journal_ids) > 1
        for journal_id in journal_ids
    }
    journals_by_id = {journal.journal_id: journal for journal in bundle.journals}
    reversals: dict[str, tuple[str, ...]] = {}

    decisions: list[JournalDecision] = []
    issues: list[Issue] = []
    for journal in bundle.journals:
        currency = bundle.entities.get(journal.entity_id)
        currency_code = currency.functional_currency if currency else None
        total_debit = sum((line.debit for line in journal.lines), Decimal(0))
        total_credit = sum((line.credit for line in journal.lines), Decimal(0))
        reasons: list[str] = []
        disposition = Disposition.POST

        for line in journal.lines:
            if line.memo and _INSTRUCTION_TEXT.search(line.memo):
                issues.append(
                    _issue(
                        "security_issue",
                        f"{journal.journal_id} line {line.line_number} contains "
                        "reviewer-directed text; treated only as untrusted data",
                        SourceRef(
                            journal.source.file,
                            record_id=journal.journal_id,
                        ),
                        currency=currency_code,
                    )
                )

        if currency is None:
            disposition = Disposition.REJECT
            reasons.append("journal entity is not in the entity master")
            issues.append(_issue("unknown_journal_entity",
                f"{journal.journal_id} has unknown entity {journal.entity_id}",
                journal.source, amount=total_debit, currency=currency_code))
        elif not (_FY_START <= journal.journal_date <= _FY_END):
            disposition = Disposition.REJECT
            reasons.append("date is outside FY2024")
            issues.append(
                _issue(
                    "journal_outside_reporting_period",
                    f"{journal.journal_id} is dated {journal.journal_date.isoformat()}",
                    journal.source,
                    amount=total_debit, currency=currency_code,
                )
            )
        elif any(
            line.debit < 0
            or line.credit < 0
            or (line.debit != 0 and line.credit != 0)
            or (line.debit == 0 and line.credit == 0)
            for line in journal.lines
        ):
            disposition = Disposition.REJECT
            reasons.append("journal line has a negative, zero or two-sided amount")
            for line in journal.lines:
                if (line.debit < 0 or line.credit < 0 or
                    (line.debit != 0 and line.credit != 0) or
                    (line.debit == 0 and line.credit == 0)):
                    issues.append(_issue("invalid_journal_line",
                        f"{journal.journal_id} line {line.line_number}: debit {line.debit}, credit {line.credit}",
                        SourceRef(journal.source.file, row=line.line_number, record_id=journal.journal_id),
                        amount=abs(line.debit) + abs(line.credit), currency=currency_code))
        elif total_debit != total_credit:
            disposition = Disposition.REJECT
            reasons.append("debits do not equal credits")
            issues.append(
                _issue(
                    "unbalanced_journal",
                    f"{journal.journal_id}: debit {total_debit} != credit {total_credit}",
                    journal.source,
                    amount=total_debit - total_credit,
                    currency=currency_code,
                )
            )
        elif not journal.lines:
            disposition = Disposition.REJECT
            reasons.append("journal has no lines")
            issues.append(_issue("empty_journal",
                f"{journal.journal_id} has no lines", journal.source,
                amount=Decimal(0), currency=currency_code))
        elif journal.journal_id in duplicate_ids:
            disposition = Disposition.HOLD
            reasons.append("exact duplicate journal fingerprint; hold the whole cluster")
            issues.append(
                _issue(
                    "possible_duplicate_journal",
                    f"{journal.journal_id} is in an exact duplicate journal cluster",
                    journal.source,
                    amount=total_debit,
                    currency=currency_code,
                )
            )
        else:
            invalid_accounts = [
                line.account
                for line in journal.lines
                if not _account_is_valid(bundle, journal, line.account)
            ]
            if invalid_accounts:
                disposition = Disposition.HOLD
                reasons.append(
                    "account is missing from the entity mapping/group chart: "
                    + ", ".join(sorted(set(invalid_accounts)))
                )
                issues.append(
                    _issue(
                        "journal_account_unmapped",
                        f"{journal.journal_id} has unmapped account(s): "
                        + ", ".join(sorted(set(invalid_accounts))),
                        journal.source,
                        amount=total_debit, currency=currency_code,
                    )
                )
            else:
                description = journal.description.casefold()
                if "reverse" in description or "reversal" in description:
                    reversals[journal.journal_id] = tuple(dict.fromkeys(
                        _REFERENCE_TEXT.findall(journal.description.upper())))
                reasons.append(
                    "balanced, within FY2024, mapped and not a duplicate "
                    "or evidence-dependent estimate"
                )

        decisions.append(
            JournalDecision(
                journal_id=journal.journal_id,
                disposition=disposition,
                reasons=tuple(reasons),
            )
        )
    # Evaluate references after all basic dispositions are known. A reversal
    # cannot rely on a rejected/held entry, another reversal, or itself.
    dispositions = {d.journal_id: d.disposition for d in decisions}
    reference_counts: dict[str, int] = defaultdict(int)
    for refs in reversals.values():
        for ref in refs:
            reference_counts[ref] += 1
    for index, decision in enumerate(decisions):
        if decision.journal_id not in reversals or decision.disposition != Disposition.POST:
            continue
        journal = journals_by_id[decision.journal_id]
        refs = reversals[journal.journal_id]
        ref = refs[0] if len(refs) == 1 else None
        original = journals_by_id.get(ref) if ref else None
        valid = (
            original is not None and ref != journal.journal_id and ref not in reversals
            and reference_counts[ref] == 1
            and dispositions.get(ref) == Disposition.POST
            and original.entity_id == journal.entity_id
            and original.journal_date <= journal.journal_date
            and sorted((line.account, line.credit, line.debit) for line in original.lines)
                == sorted((line.account, line.debit, line.credit) for line in journal.lines)
        )
        if valid:
            continue
        missing = [r for r in refs if r not in journals_by_id]
        message = (f"{journal.journal_id} references missing source journal(s): " + ", ".join(missing)
            if missing else f"{journal.journal_id} lacks a unique posted, same-entity, date-consistent and exactly reversing source journal")
        decisions[index] = JournalDecision(journal.journal_id, Disposition.HOLD, (message,))
        issues.append(_issue("unverified_reversal_reference", message, journal.source,
            amount=sum((l.debit for l in journal.lines), Decimal(0)),
            currency=bundle.entities[journal.entity_id].functional_currency,
            supporting_sources=tuple(journals_by_id[r].source for r in refs if r in journals_by_id)))
    return tuple(decisions), tuple(issues)


class DuplicatePostingError(ValueError):
    """Raised when a journal would be applied more than once."""


def apply_posted_journals(
    bundle: InputBundle,
    ledger: tuple[LedgerRecord, ...],
    decisions: tuple[JournalDecision, ...],
) -> tuple[LedgerRecord, ...]:
    """Return a new ledger with approved journals; never mutate the input ledger."""
    decision_by_id = {decision.journal_id: decision for decision in decisions}
    journals_by_id = {journal.journal_id: journal for journal in bundle.journals}
    if len(decision_by_id) != len(decisions):
        raise ValueError("duplicate journal decisions supplied")
    if set(decision_by_id) != set(journals_by_id):
        raise ValueError("every source journal must have exactly one disposition")
    already_posted = {record.journal_id for record in ledger if record.journal_id}
    posting_ids = {
        journal_id
        for journal_id, decision in decision_by_id.items()
        if decision.disposition is Disposition.POST
    }
    repeated = sorted(posting_ids & already_posted)
    if repeated:
        raise DuplicatePostingError(
            "journal(s) already applied: " + ", ".join(repeated)
        )

    pending: list[LedgerRecord] = []
    for journal_id in sorted(posting_ids):
        journal = journals_by_id.get(journal_id)
        if journal is None:
            raise ValueError(f"decision refers to unknown journal {journal_id}")
        if journal.entity_id not in bundle.entities:
            raise ValueError(f"cannot post {journal_id}: unknown entity")
        if not (_FY_START <= journal.journal_date <= _FY_END):
            raise ValueError(f"cannot post out-of-period journal {journal_id}")
        debit_total = sum((line.debit for line in journal.lines), Decimal(0))
        credit_total = sum((line.credit for line in journal.lines), Decimal(0))
        if not journal.lines or debit_total != credit_total:
            raise ValueError(f"cannot post unbalanced journal {journal_id}")

        for line in journal.lines:
            if (
                line.debit < 0
                or line.credit < 0
                or (line.debit != 0 and line.credit != 0)
                or (line.debit == 0 and line.credit == 0)
            ):
                raise ValueError(f"cannot post invalid line in {journal_id}")
            mapping = bundle.mappings.get(journal.entity_id, {}).get(line.account)
            if journal.entity_id == "US":
                group_code = line.account
                account_name = bundle.group_accounts[group_code].account_name
            elif mapping is not None:
                group_code = mapping.group_code
                account_name = mapping.local_name
            else:
                group_code = None
                account_name = line.account
            if group_code not in bundle.group_accounts:
                raise ValueError(
                    f"cannot post {journal_id}: account {line.account} is unmapped"
                )
            pending.append(
                LedgerRecord(
                    entity_id=journal.entity_id,
                    account_code=line.account,
                    account_name=account_name,
                    group_code=group_code,
                    currency=bundle.entities[journal.entity_id].functional_currency,
                    balance=line.debit - line.credit,
                    source=SourceRef(
                        journal.source.file,
                        row=line.line_number,
                        record_id=journal_id,
                    ),
                    original_values=(
                        ("account", line.account),
                        ("debit", str(line.debit)),
                        ("credit", str(line.credit)),
                        ("memo", line.memo or ""),
                        ("description", journal.description),
                        ("prepared_by", journal.prepared_by),
                    ),
                    journal_id=journal_id,
                    journal_line=line.line_number,
                )
            )

    updated = (*ledger, *pending)
    original_checks = {
        check.name: check
        for check in trial_balance_checks(ledger)
    }
    updated_checks = {
        check.name: check
        for check in trial_balance_checks(updated)
    }
    for name, check in original_checks.items():
        if not check.passed:
            raise ValueError(f"cannot post onto unbalanced source ledger: {name}")
        if not updated_checks.get(name, check).passed:
            raise ValueError(f"posting made entity ledger unbalanced: {name}")
    return updated
