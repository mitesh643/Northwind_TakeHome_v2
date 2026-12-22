from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from nwg_consolidation.models import (
    AccountMapping,
    Entity,
    FxRate,
    GroupAccount,
    IntercompanyRecord,
    InputBundle,
    Journal,
    JournalLine,
    LedgerRecord,
    MonthlyAmount,
    PriorYearGroupAmount,
    SourceRef,
    SubledgerControl,
)


class InputDataError(ValueError):
    """Raised when an input file cannot be interpreted without guessing."""


_CSV_SCHEMAS = {
    "entities.csv": (
        "entity_id",
        "legal_name",
        "country",
        "functional_currency",
        "ownership_pct",
        "acquisition_date",
        "financial_year_end",
        "erp_system",
        "tb_file",
    ),
    "group_coa.csv": (
        "account_code",
        "account_name",
        "account_type",
        "statement",
        "cash_flow_category",
        "normal_balance",
    ),
    "map_uk.csv": ("local_code", "local_name", "group_code"),
    "map_in.csv": ("local_code", "local_name", "group_code"),
    "tb_us.csv": ("account_code", "account_name", "debit", "credit"),
    "tb_uk.csv": (
        "nominal_code",
        "description",
        "cost_centre",
        "txn_currency",
        "txn_amount",
        "balance",
    ),
    "tb_in.csv": ("ledger_code", "ledger_name", "period", "amount", "dr_cr"),
    "in_pl_monthly.csv": ("ledger_code", "ledger_name", "month", "amount", "dr_cr"),
    "subledger_controls.csv": ("entity_id", "ledger", "currency", "control_total", "as_of"),
    "fx_rates.csv": (
        "base_currency",
        "quote_currency",
        "rate_type",
        "rate",
        "as_of",
        "convention",
    ),
    "intercompany.csv": (
        "reporting_entity",
        "counterparty",
        "doc_ref",
        "doc_date",
        "doc_currency",
        "doc_amount",
        "booked_currency",
        "booked_amount",
        "description",
    ),
    "prior_year_group.csv": (
        "group_account",
        "account_name",
        "amount_gbp",
        "as_of",
        "note",
    ),
}


def _decimal(value: str, *, field: str, source: SourceRef) -> Decimal:
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise InputDataError(
            f"{source.file} row {source.row}: invalid decimal in {field}: {value!r}"
        ) from exc
    if not result.is_finite():
        raise InputDataError(
            f"{source.file} row {source.row}: non-finite decimal in {field}"
        )
    return result


def _csv_rows(data_dir: Path, filename: str) -> list[tuple[int, dict[str, str]]]:
    path = data_dir / filename
    expected = _CSV_SCHEMAS[filename]
    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            header = next(reader, None)
            if tuple(header or ()) != expected:
                raise InputDataError(f"data/{filename} row 1: expected columns {expected}")
            while True:
                line_number = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    break
                if not row:
                    continue
                if len(row) != len(expected):
                    raise InputDataError(
                        f"data/{filename} row {line_number}: expected {len(expected)} fields, got {len(row)}"
                    )
                rows.append((line_number, dict(zip(expected, row))))
        except (csv.Error, UnicodeDecodeError) as exc:
            raise InputDataError(f"data/{filename} row {reader.line_num}: invalid CSV: {exc}") from exc
    return rows


def _date(value: str, source: SourceRef) -> date:
    try:
        parsed = date.fromisoformat(value)
        if value != parsed.isoformat():
            raise ValueError("expected YYYY-MM-DD")
        return parsed
    except (ValueError, TypeError) as exc:
        raise InputDataError(f"{source.file} row {source.row}: invalid ISO date {value!r}") from exc


def _nonnegative_amount(row: dict[str, str], source: SourceRef) -> Decimal:
    amount = _decimal(row["amount"], field="amount", source=source)
    if amount < 0:
        raise InputDataError(f"{source.file} row {source.row}: amount must be nonnegative with dr_cr")
    return amount


def _original_values(row: dict[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple((key, value or "") for key, value in row.items())


def _load_entities(data_dir: Path) -> dict[str, Entity]:
    entities: dict[str, Entity] = {}
    for row_number, row in _csv_rows(data_dir, "entities.csv"):
        source = SourceRef("data/entities.csv", row=row_number)
        entity_id = row["entity_id"]
        if entity_id in entities:
            raise InputDataError(f"duplicate entity_id {entity_id!r} in {source.file}")
        ownership = (
            _decimal(row["ownership_pct"], field="ownership_pct", source=source)
            if row["ownership_pct"]
            else None
        )
        acquisition_date = (
            _date(row["acquisition_date"], source)
            if row["acquisition_date"]
            else None
        )
        tb_file = Path(row["tb_file"])
        if tb_file.is_absolute() or ".." in tb_file.parts:
            raise InputDataError(f"unsafe trial-balance path for entity {entity_id}")
        entities[entity_id] = Entity(
            entity_id=entity_id,
            legal_name=row["legal_name"],
            functional_currency=row["functional_currency"],
            ownership_pct=ownership,
            acquisition_date=acquisition_date,
            financial_year_end=row["financial_year_end"],
            tb_file=tb_file.name,
            source=source,
        )
    return entities


def _load_group_accounts(data_dir: Path) -> dict[str, GroupAccount]:
    accounts: dict[str, GroupAccount] = {}
    for row_number, row in _csv_rows(data_dir, "group_coa.csv"):
        code = row["account_code"]
        if code in accounts:
            raise InputDataError(f"duplicate group account code {code!r}")
        accounts[code] = GroupAccount(
            account_code=code,
            account_name=row["account_name"],
            account_type=row["account_type"],
            statement=row["statement"],
            normal_balance=row["normal_balance"],
        )
    return accounts


def _load_mappings(
    data_dir: Path, group_accounts: dict[str, GroupAccount]
) -> dict[str, dict[str, AccountMapping]]:
    result: dict[str, dict[str, AccountMapping]] = {}
    for entity_id, filename in (("UK", "map_uk.csv"), ("IN", "map_in.csv")):
        mappings: dict[str, AccountMapping] = {}
        for row_number, row in _csv_rows(data_dir, filename):
            source = SourceRef(f"data/{filename}", row=row_number)
            local_code = row["local_code"]
            if local_code in mappings:
                raise InputDataError(
                    f"duplicate {entity_id} local account code {local_code!r}"
                )
            group_code = row["group_code"]
            exact_name_matches = [
                account.account_code
                for account in group_accounts.values()
                if account.account_name.strip().casefold()
                == row["local_name"].strip().casefold()
            ]
            if len(exact_name_matches) == 1 and exact_name_matches[0] != group_code:
                group_code = exact_name_matches[0]
            mappings[local_code] = AccountMapping(
                entity_id=entity_id,
                local_code=local_code,
                local_name=row["local_name"],
                group_code=group_code,
                source_group_code=row["group_code"],
                source=source,
            )
        result[entity_id] = mappings
    return result


def _map_account(
    entity_id: str,
    account_code: str,
    mappings: dict[str, dict[str, AccountMapping]],
    group_accounts: dict[str, GroupAccount],
) -> str | None:
    if entity_id == "US":
        return account_code if account_code in group_accounts else None
    mapping = mappings.get(entity_id, {}).get(account_code)
    return mapping.group_code if mapping else None


def _load_trial_balances(
    data_dir: Path,
    entities: dict[str, Entity],
    mappings: dict[str, dict[str, AccountMapping]],
    group_accounts: dict[str, GroupAccount],
) -> list[LedgerRecord]:
    records: list[LedgerRecord] = []
    filenames: dict[str, Entity] = {}
    for entity in entities.values():
        if entity.tb_file in filenames:
            raise InputDataError(
                f"multiple entities reference trial-balance file {entity.tb_file!r}"
            )
        filenames[entity.tb_file] = entity
    for filename, entity in filenames.items():
        if filename not in _CSV_SCHEMAS:
            raise InputDataError(
                f"unsupported trial-balance file {filename!r} for {entity.entity_id}"
            )
        source_rows = _csv_rows(data_dir, filename)
        if not source_rows:
            raise InputDataError(f"{filename}: trial balance contains no records")
        for row_number, row in source_rows:
            source = SourceRef(f"data/{filename}", row=row_number)
            if entity.entity_id == "US":
                account_code = row["account_code"]
                debit = _decimal(row["debit"], field="debit", source=source)
                credit = _decimal(row["credit"], field="credit", source=source)
                if debit < 0 or credit < 0:
                    raise InputDataError(
                        f"{source.file} row {row_number}: debit and credit must be nonnegative"
                    )
                account_name = row["account_name"]
                balance = debit - credit
            elif entity.entity_id == "UK":
                account_code = row["nominal_code"]
                account_name = row["description"]
                balance = _decimal(row["balance"], field="balance", source=source)
            elif entity.entity_id == "IN":
                account_code = row["ledger_code"]
                account_name = row["ledger_name"]
                if row["period"] != "FY25 YTD":
                    raise InputDataError(f"{source.file} row {source.row}: unsupported India reporting period {row['period']!r}")
                amount = _nonnegative_amount(row, source)
                if row["dr_cr"] == "Dr":
                    balance = amount
                elif row["dr_cr"] == "Cr":
                    balance = -amount
                else:
                    raise InputDataError(
                        f"{source.file} row {row_number}: invalid dr_cr {row['dr_cr']!r}"
                    )
            else:
                raise InputDataError(f"no trial-balance parser for {entity.entity_id}")
            records.append(
                LedgerRecord(
                    entity_id=entity.entity_id,
                    account_code=account_code,
                    account_name=account_name,
                    group_code=_map_account(
                        entity.entity_id, account_code, mappings, group_accounts
                    ),
                    currency=entity.functional_currency,
                    balance=balance,
                    source=source,
                    original_values=_original_values(row),
                )
            )
    return records


def _load_monthly(data_dir: Path) -> tuple[MonthlyAmount, ...]:
    amounts: list[MonthlyAmount] = []
    for row_number, row in _csv_rows(data_dir, "in_pl_monthly.csv"):
        source = SourceRef("data/in_pl_monthly.csv", row=row_number)
        try:
            date.fromisoformat(f"{row['month']}-01")
        except ValueError as exc:
            raise InputDataError(
                f"{source.file} row {row_number}: invalid month {row['month']!r}"
            ) from exc
        amount = _nonnegative_amount(row, source)
        if row["dr_cr"] == "Dr":
            balance = amount
        elif row["dr_cr"] == "Cr":
            balance = -amount
        else:
            raise InputDataError(
                f"{source.file} row {row_number}: invalid dr_cr {row['dr_cr']!r}"
            )
        amounts.append(
            MonthlyAmount(
                ledger_code=row["ledger_code"],
                month=row["month"],
                balance=balance,
                source=source,
            )
        )
    return tuple(amounts)


def _load_controls(data_dir: Path) -> tuple[SubledgerControl, ...]:
    controls: list[SubledgerControl] = []
    for row_number, row in _csv_rows(data_dir, "subledger_controls.csv"):
        source = SourceRef("data/subledger_controls.csv", row=row_number)
        controls.append(
            SubledgerControl(
                entity_id=row["entity_id"],
                ledger=row["ledger"],
                currency=row["currency"],
                control_total=_decimal(
                    row["control_total"], field="control_total", source=source
                ),
                as_of=_date(row["as_of"], source),
                source=source,
            )
        )
    return tuple(controls)


def _load_journals(data_dir: Path) -> tuple[Journal, ...]:
    path = data_dir / "adjustments.json"
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InputDataError(f"data/adjustments.json: duplicate JSON key {key!r}")
            result[key] = value
        return result

    try:
        payload: Any = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    except json.JSONDecodeError as exc:
        raise InputDataError(f"data/adjustments.json row {exc.lineno}: invalid JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise InputDataError("adjustments.json must contain an entries array")
    journals: list[Journal] = []
    seen_ids: set[str] = set()
    for entry in payload["entries"]:
        if not isinstance(entry, dict) or not {"id", "entity", "date", "description", "prepared_by", "lines"} <= entry.keys() or not isinstance(entry["lines"], list):
            raise InputDataError("data/adjustments.json: journal entry missing required fields or lines array")
        if any(not isinstance(entry[field], str) or not entry[field].strip()
               for field in ("id", "entity", "date", "prepared_by")) or not isinstance(entry["description"], str):
            raise InputDataError("data/adjustments.json: journal identifiers, date and preparer must be nonempty strings; description must be a string")
        journal_id = entry["id"]
        if journal_id in seen_ids:
            raise InputDataError(f"data/adjustments.json: duplicate journal id {journal_id!r}")
        seen_ids.add(journal_id)
        lines: list[JournalLine] = []
        for index, line in enumerate(entry["lines"], start=1):
            source = SourceRef("data/adjustments.json", record_id=journal_id)
            if not isinstance(line, dict) or not {"account", "debit", "credit"} <= line.keys():
                raise InputDataError(f"data/adjustments.json {journal_id} line {index}: missing account, debit or credit field")
            if not isinstance(line["account"], str) or not line["account"].strip() or (
                line.get("memo") is not None and not isinstance(line["memo"], str)
            ):
                raise InputDataError(f"data/adjustments.json {journal_id} line {index}: invalid account or memo type")
            if not isinstance(line["debit"], str) or not isinstance(
                line["credit"], str
            ):
                raise InputDataError(
                    f"data/adjustments.json {journal_id} line {index}: debit and credit must be decimal strings"
                )
            lines.append(
                JournalLine(
                    account=str(line["account"]),
                    debit=_decimal(
                        str(line["debit"]),
                        field=f"{journal_id}.lines[{index}].debit",
                        source=source,
                    ),
                    credit=_decimal(
                        str(line["credit"]),
                        field=f"{journal_id}.lines[{index}].credit",
                        source=source,
                    ),
                    memo=line.get("memo"),
                    line_number=index,
                )
            )
        journals.append(
            Journal(
                journal_id=journal_id,
                entity_id=str(entry["entity"]),
                journal_date=_date(entry["date"], SourceRef("data/adjustments.json", record_id=journal_id)),
                description=str(entry["description"]),
                prepared_by=str(entry["prepared_by"]),
                lines=tuple(lines),
                source=SourceRef(
                    "data/adjustments.json", record_id=journal_id
                ),
            )
        )
    return tuple(journals)


def _load_fx_rates(data_dir: Path) -> tuple[FxRate, ...]:
    rates: list[FxRate] = []
    for row_number, row in _csv_rows(data_dir, "fx_rates.csv"):
        source = SourceRef("data/fx_rates.csv", row=row_number)
        rates.append(
            FxRate(
                base_currency=row["base_currency"],
                quote_currency=row["quote_currency"],
                rate_type=row["rate_type"],
                rate=_decimal(row["rate"], field="rate", source=source),
                as_of=row["as_of"],
                convention=row["convention"],
                source=source,
            )
        )
    return tuple(rates)


def _load_intercompany(data_dir: Path) -> tuple[IntercompanyRecord, ...]:
    records: list[IntercompanyRecord] = []
    seen: set[tuple[str, str]] = set()
    for row_number, row in _csv_rows(data_dir, "intercompany.csv"):
        source = SourceRef("data/intercompany.csv", row=row_number)
        key = (row["reporting_entity"], row["doc_ref"])
        if key in seen:
            raise InputDataError(
                f"duplicate intercompany key {key} in data/intercompany.csv"
            )
        seen.add(key)
        records.append(
            IntercompanyRecord(
                reporting_entity=row["reporting_entity"],
                counterparty=row["counterparty"],
                doc_ref=row["doc_ref"],
                doc_date=_date(row["doc_date"], source),
                doc_currency=row["doc_currency"],
                doc_amount=_decimal(
                    row["doc_amount"], field="doc_amount", source=source
                ),
                booked_currency=row["booked_currency"],
                booked_amount=_decimal(
                    row["booked_amount"], field="booked_amount", source=source
                ),
                description=row["description"],
                source=source,
            )
        )
    return tuple(records)


def _load_prior_year(data_dir: Path) -> tuple[PriorYearGroupAmount, ...]:
    records: list[PriorYearGroupAmount] = []
    seen_accounts: set[str] = set()
    for row_number, row in _csv_rows(data_dir, "prior_year_group.csv"):
        source = SourceRef("data/prior_year_group.csv", row=row_number)
        if row["group_account"] in seen_accounts:
            raise InputDataError(
                f"duplicate prior-year group account {row['group_account']}"
            )
        seen_accounts.add(row["group_account"])
        records.append(
            PriorYearGroupAmount(
                group_account=row["group_account"],
                account_name=row["account_name"],
                amount_gbp=_decimal(
                    row["amount_gbp"], field="amount_gbp", source=source
                ),
                as_of=_date(row["as_of"], source),
                note=row["note"],
                source=source,
            )
        )
    return tuple(records)


def load_bundle(data_dir: Path) -> InputBundle:
    """Load all Phase 1 inputs without modifying or normalizing source files."""
    data_dir = data_dir.resolve()
    from nwg_consolidation.acquisition import read_acquisition_evidence

    # This prototype implements the supplied FY2024 policy version, not an
    # interpreter for arbitrary accounting policies. Ignore formatting-only
    # whitespace changes; require review for any substantive policy change.
    policy = (data_dir / "group_policies.md").read_text(encoding="utf-8-sig")
    policy_digest = hashlib.sha256(" ".join(policy.split()).encode("utf-8")).hexdigest()
    if policy_digest != "362b094c198427ca35d30b2a66f34d08ea91352fc9da81e08491809bfac3dfac":
        raise InputDataError("data/group_policies.md: unsupported accounting policy version; review and implement policy changes before reporting")
    entities = _load_entities(data_dir)
    group_accounts = _load_group_accounts(data_dir)
    mappings = _load_mappings(data_dir, group_accounts)
    ledger = _load_trial_balances(data_dir, entities, mappings, group_accounts)
    return InputBundle(
        entities=entities,
        group_accounts=group_accounts,
        mappings=mappings,
        ledger=tuple(ledger),
        monthly_amounts=_load_monthly(data_dir),
        subledger_controls=_load_controls(data_dir),
        journals=_load_journals(data_dir),
        fx_rates=_load_fx_rates(data_dir),
        intercompany=_load_intercompany(data_dir),
        prior_year_group=_load_prior_year(data_dir),
        acquisition_evidence=read_acquisition_evidence(data_dir),
    )
