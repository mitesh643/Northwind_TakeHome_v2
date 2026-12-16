from __future__ import annotations

import csv
import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from nwg_consolidation.fx import get_gbp_cross_rate
from nwg_consolidation.models import Phase1Result, Phase2Result


TWO_PLACES = Decimal("0.01")


def _two(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _number(value: Decimal) -> float:
    value = _two(value)
    if value == 0:
        value = Decimal("0.00")
    return float(value)


def present_statement_amount(statement: str, code: str, amount: Decimal) -> Decimal:
    if statement == "BS":
        if code == "1510":
            return -abs(amount)
        if code in {
            "2100", "2150", "2200", "2300", "2400", "2500",
            "3100", "3200", "3300", "3400",
        }:
            if code in {"3100", "3200", "3300", "3400"}:
                return abs(amount)
            return abs(amount) if amount <= 0 else -abs(amount)
        return amount
    if statement == "PL":
        if code in {"4100", "4200"}:
            return abs(amount)
        return amount
    return amount


def write_consolidated_tb(
    output_dir: Path,
    phase2: Phase2Result,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "consolidated_tb.csv"
    fields = (
        "entity_id",
        "local_account_code",
        "local_account_name",
        "group_account",
        "account_name",
        "statement",
        "local_currency",
        "local_amount",
        "gbp_amount",
        "rate",
        "rate_type",
        "source_file",
        "source_row",
        "adjustment",
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in phase2.consolidated_records:
            writer.writerow(
                {
                    "entity_id": record.entity_id,
                    "local_account_code": record.local_account_code,
                    "local_account_name": record.local_account_name,
                    "group_account": record.group_account,
                    "account_name": record.account_name,
                    "statement": record.statement,
                    "local_currency": record.local_currency,
                    "local_amount": str(record.local_amount),
                    "gbp_amount": format(record.gbp_amount, ".2f"),
                    "rate": "" if record.rate is None else str(record.rate),
                    "rate_type": record.rate_type,
                    "source_file": record.source.file,
                    "source_row": "" if record.source.row is None else record.source.row,
                    "adjustment": record.adjustment or "",
                }
            )
    return path


def _aggregated_statement(
    phase2: Phase2Result,
    statement: str,
) -> list[dict]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    names: dict[str, str] = {}
    for record in phase2.consolidated_records:
        if record.statement == statement:
            totals[record.group_account] += record.gbp_amount
            names[record.group_account] = record.account_name
    return [
        {
            "account_code": code,
            "account_name": names[code],
            "amount_gbp": _number(
                present_statement_amount(statement, code, amount)
            ),
        }
        for code, amount in sorted(totals.items())
    ]


def write_balance_sheet(output_dir: Path, phase2: Phase2Result) -> Path:
    path = output_dir / "balance_sheet.json"
    path.write_text(
        json.dumps(
            {
                "currency": "GBP",
                "as_of": "2024-12-31",
                "assets": [
                    row for row in _aggregated_statement(phase2, "BS")
                    if row["account_code"] in {
                        "1100", "1200", "1250", "1300", "1400",
                        "1500", "1510", "1600", "1610", "1700",
                    }
                ],
                "liabilities": [
                    row for row in _aggregated_statement(phase2, "BS")
                    if row["account_code"] in {
                        "2100", "2150", "2200", "2300", "2400", "2500",
                    }
                ],
                "equity": [
                    row for row in _aggregated_statement(phase2, "BS")
                    if row["account_code"] in {
                        "3100", "3200", "3300", "3400",
                    }
                ],
                "status": "partial",
                "reason": (
                    "UK historical equity/elimination and total equity movements "
                    "remain indeterminate"
                ),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return path


def write_profit_and_loss(output_dir: Path, phase2: Phase2Result) -> Path:
    path = output_dir / "profit_and_loss.json"
    p_and_l = _aggregated_statement(phase2, "PL")
    p_and_l = [
        row for row in p_and_l
        if row["account_code"] not in {"4200", "6300"}
    ]
    path.write_text(
        json.dumps(
            {
                "currency": "GBP",
                "period": "FY2024",
                "lines": p_and_l,
                "status": "partial",
                "reason": (
                    "Final group profit depends on unresolved intercompany cutoff, "
                    "SGD closing FX, journal holds and UK historical equity"
                ),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return path


def write_changes_in_equity(output_dir: Path) -> Path:
    path = output_dir / "changes_in_equity.json"
    path.write_text(
        json.dumps(
            {
                "currency": "GBP",
                "as_of": "2024-12-31",
                "status": "indeterminate",
                "reason": (
                    "Prior-year and current equity roll-forwards plus UK historical "
                    "acquisition/CTA evidence are incomplete"
                ),
                "movements": None,
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return path


def write_eliminations(output_dir: Path, phase2: Phase2Result) -> Path:
    path = output_dir / "eliminations.csv"
    fields = (
        "elimination",
        "entity_id",
        "account_code",
        "account_name",
        "local_currency",
        "local_amount",
        "gbp_amount",
        "source_file",
        "source_row",
    )
    rows = [
        record for record in phase2.consolidated_records
        if record.adjustment
        and ("elimination" in record.adjustment.lower()
             or record.adjustment.lower().startswith("acquisition"))
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in rows:
            writer.writerow(
                {
                    "elimination": record.adjustment,
                    "entity_id": record.entity_id,
                    "account_code": record.group_account,
                    "account_name": record.account_name,
                    "local_currency": record.local_currency,
                    "local_amount": str(record.local_amount),
                    "gbp_amount": format(record.gbp_amount, ".2f"),
                    "source_file": record.source.file,
                    "source_row": "" if record.source.row is None else record.source.row,
                }
            )
    return path


def write_control_figures(
    output_dir: Path,
    phase1: Phase1Result,
    phase2: Phase2Result,
    initials: str = "ABC",
) -> tuple[dict, Path]:
    bundle = phase1.bundle
    gbp_inr_h2 = get_gbp_cross_rate(bundle, "INR", "h2_average")
    gbp_usd_avg = get_gbp_cross_rate(bundle, "USD", "average")

    group_revenue = None
    if gbp_inr_h2 is not None and gbp_usd_avg is not None:
        india_h2_revenue = Decimal(0)
        us_external_revenue_record = next(
            (
                record.balance
                for record in phase1.adjusted_ledger
                if record.entity_id == "US"
                and record.account_code == "4100"
            ),
            None,
        )
        us_external_revenue = (
            abs(us_external_revenue_record) / gbp_usd_avg
            if us_external_revenue_record is not None
            else None
        )
        uk_sales = sum(
            (
                record.balance
                for record in phase1.adjusted_ledger
                if record.entity_id == "UK"
                and record.account_code == "4000"
            ),
            Decimal(0),
        )
        uk_sales = -uk_sales
        india_h2_revenue = sum(
            (
                record.balance
                for record in bundle.monthly_amounts
                if record.ledger_code == "IN-REV"
                and record.month >= "2024-07"
            ),
            Decimal(0),
        ) / gbp_inr_h2
        india_h2_revenue = -india_h2_revenue
        if us_external_revenue is not None:
            group_revenue = (
                us_external_revenue
                + uk_sales
                + india_h2_revenue
            )

    counts = {
        "post": sum(
            decision.disposition.value == "post"
            for decision in phase1.journal_decisions
        ),
        "reject": sum(
            decision.disposition.value == "reject"
            for decision in phase1.journal_decisions
        ),
        "hold": sum(
            decision.disposition.value == "hold"
            for decision in phase1.journal_decisions
        ),
    }

    profit_nci = phase2.acquisition.nci_profit_gbp

    intercompany_control = {
        "original_difference_gbp": _number(
            phase2.intercompany.original_balance_difference_gbp
        ),
        "breakdown": {
            "remeasurement_gbp": _number(
                phase2.intercompany.remeasurement_gbp
            ),
            "transit_gbp": _number(
                phase2.intercompany.transit_gbp
            ),
        },
        "residual_after_resolution_gbp": _number(
            phase2.intercompany.residual_after_resolution_gbp
        ),
        "matched_pnl_residual_gbp": _number(
            phase2.intercompany.matched_pnl_residual_gbp
        ),
        "full_pnl_residual_gbp": _number(
            phase2.intercompany.full_pnl_residual_gbp
        ),
    }

    figures = {
        "group_revenue": _number(group_revenue) if group_revenue is not None else None,
        "group_profit": None,
        "profit_owners": None,
        "profit_nci": _number(profit_nci) if profit_nci is not None else None,
        "nci_closing": _number(phase2.acquisition.nci_gbp_closing),
        "goodwill_closing": _number(phase2.acquisition.goodwill_gbp_closing),
        "translation_reserve_movement": None,
        "total_assets": None,
        "total_equity": None,
        "intercompany_difference": intercompany_control,
        "sgd_bank_gbp": None,
        "journals": {
            "posted": counts["post"],
            "rejected": counts["reject"],
            "held": counts["hold"],
        },
    }
    safe_initials = "".join(
        character
        for character in initials.strip()
        if character.isalnum()
    )
    if not safe_initials:
        raise ValueError("control figure initials must contain at least one alphanumeric character")
    path = output_dir / f"control_figures_{safe_initials}.json"
    path.write_text(json.dumps(figures, indent=2) + "\n", encoding="utf-8")
    return figures, path
