from __future__ import annotations

import csv
import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from nwg_consolidation.models import Phase1Result, Phase2Result, SourceRef
from nwg_consolidation.fx import computed_gbp_equal, gbp_rate_sources
from nwg_consolidation.revenue import external_revenue_codes


TWO_PLACES = Decimal("0.01")


def _two(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _number(value: Decimal) -> float:
    value = _two(value)
    if value == 0:
        value = Decimal("0.00")
    as_number = float(value)
    # JSON numbers are emitted through Python's float encoder. Reject values
    # that would silently lose reportable cents rather than publish wrong totals.
    if not Decimal(str(as_number)).is_finite() or Decimal(str(as_number)) != value:
        raise ValueError("Reported amount cannot be represented to two decimals as a JSON number")
    return as_number


def present_statement_amount(statement: str, code: str, amount: Decimal, account_type: str | None = None) -> Decimal:
    if statement == "BS":
        if account_type is not None:
            return -amount if account_type in {"Liability", "Equity"} else amount
        if code in {
            "2100", "2150", "2200", "2300", "2400", "2500",
            "3100", "3200", "3300", "3400",
        }:
            return -amount
        return amount
    if statement == "PL":
        if account_type is not None:
            return -amount if account_type == "Revenue" else amount
        if code in {"4100", "4200"}:
            return -amount
        return amount
    return amount


def unresolved_intercompany_issues(phase2: Phase2Result):
    """Identify unresolved counterparty evidence without relying on invoice IDs."""
    return tuple(
        issue for issue in phase2.issues
        if issue.classification in {
            "missing_counterparty_record",
            "missing_reporter_record",
            "intercompany_document_mismatch",
        }
    )


def intercompany_is_unresolved(phase2: Phase2Result) -> bool:
    return bool(
        unresolved_intercompany_issues(phase2)
        or not computed_gbp_equal(phase2.intercompany.residual_after_supported_adjustments_gbp)
    )


def _equity_rollforward(phase1: Phase1Result, phase2: Phase2Result) -> dict:
    opening = {
        row.group_account: row.amount_gbp
        for row in phase1.bundle.prior_year_group
    }
    acquisition = phase2.acquisition

    def sources_for(predicate) -> list[str]:
        sources = []
        seen = set()
        for record in phase2.consolidated_records:
            if not predicate(record):
                continue
            for source in (record.source, *record.supporting_sources):
                label = _source_label(source)
                if label not in seen:
                    sources.append(label)
                    seen.add(label)
        return sources

    acquisition_source = SourceRef(
        "data/acquisition_note.md",
        record_id="India acquisition evidence",
    )
    spot_rate_sources = gbp_rate_sources(phase1.bundle, "INR", "spot")
    selected_translation_sources = {
        source for kind in ("spot", "h2_average", "closing")
        for source in gbp_rate_sources(phase1.bundle, "INR", kind)
    }
    # Preserve file-order lineage while retaining only the selected rate legs.
    translation_rate_sources = tuple(
        rate.source for rate in phase1.bundle.fx_rates
        if rate.source in selected_translation_sources
    )
    india_profit_sources = tuple(
        source
        for record in phase2.consolidated_records
        if record.entity_id == "IN"
        and record.statement == "PL"
        for source in (record.source, *record.supporting_sources)
    )
    india_translation_sources = (
        acquisition_source,
        *phase1.bundle.acquisition_evidence["source_refs"],
        *translation_rate_sources,
        *india_profit_sources,
        *(source for r in phase2.consolidated_records if r.local_account_code == "NCI"
          for source in (r.source, *r.supporting_sources)),
    )

    known_opening_total = sum(opening.values(), Decimal(0))
    owner_india_profit = (
        acquisition.post_acquisition_profit_gbp
        - acquisition.nci_profit_gbp
    )
    india_translation_total = (
        acquisition.parent_translation_gbp
        + acquisition.nci_translation_gbp
    )

    movements = [
        {
            "movement": "India NCI recognized on acquisition",
            "owners_gbp": 0.0,
            "nci_gbp": _number(acquisition.nci_completion_gbp),
            "total_gbp": _number(acquisition.nci_completion_gbp),
            "source_refs": [
                _source_label(acquisition_source),
                *(_source_label(s) for s in phase1.bundle.acquisition_evidence["source_refs"]),
                *(
                    _source_label(source)
                    for source in spot_rate_sources
                ),
            ],
        },
        {
            "movement": "India post-acquisition profit",
            "owners_gbp": _number(owner_india_profit),
            "nci_gbp": _number(acquisition.nci_profit_gbp),
            "total_gbp": _number(acquisition.post_acquisition_profit_gbp),
            "source_refs": sources_for(
                lambda record: record.entity_id == "IN"
                and record.statement == "PL"
            ),
        },
        {
            "movement": "India translation differences",
            "owners_gbp": _number(acquisition.parent_translation_gbp),
            "nci_gbp": _number(acquisition.nci_translation_gbp),
            "total_gbp": _number(india_translation_total),
            "components_gbp": {
                "owners_share_of_net_assets": _number(
                    acquisition.parent_net_assets_translation_gbp
                ),
                "goodwill": _number(
                    acquisition.goodwill_translation_gbp
                ),
                "nci_share_of_net_assets": _number(
                    acquisition.nci_translation_gbp
                ),
            },
            "source_refs": list(dict.fromkeys(
                _source_label(source)
                for source in india_translation_sources
            )),
        },
        {
            "movement": "Other group profit attributable to owners",
            "owners_gbp": None,
            "nci_gbp": 0.0,
            "total_gbp": None,
            "reason": (
                "The final owner-attributable group profit remains uncertain "
                "because held journal evidence and the unmatched intercompany "
                "income/cutoff remain unresolved."
                if intercompany_is_unresolved(phase2)
                else "Intercompany cutoff is reconciled, but final owner-attributable "
                "group profit remains partial pending remaining journal and financial evidence."
            ),
        },
        {
            "movement": "Other group translation differences",
            "owners_gbp": None,
            "nci_gbp": 0.0,
            "total_gbp": None,
            "reason": (
                "A complete translation-reserve roll-forward for the existing "
                "US/UK group is not supported by the supplied historical "
                "equity and UK acquisition evidence."
            ),
        },
    ]

    capital_movement = Decimal(0)
    retained_movement = Decimal(0)
    for code, name in (("3100", "Parent share capital movement"),
                       ("3200", "Parent direct retained earnings movement")):
        selected = [r for r in phase2.consolidated_records if r.group_account == code
                    and (r.adjustment or "").startswith("parent equity movement:")]
        if not selected:
            continue
        amount = -sum((r.gbp_amount for r in selected), Decimal(0))
        if code == "3100":
            capital_movement = amount
        else:
            retained_movement = amount
        movements.append({
            "movement": name, "owners_gbp": _number(amount), "nci_gbp": 0.0,
            "total_gbp": _number(amount),
            "source_refs": sources_for(lambda r: r in selected),
        })
    closing_share_capital = opening["3100"] + capital_movement if "3100" in opening else None
    return {
        "opening": opening,
        "closing_share_capital": closing_share_capital,
        "capital_movement": capital_movement,
        "retained_movement": retained_movement,
        "opening_total": known_opening_total,
        "movements": movements,
        "owner_india_profit": owner_india_profit,
        "india_translation_total": india_translation_total,
    }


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
        "source_record_id",
        "supporting_sources",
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
                    "gbp_amount": format(_two(record.gbp_amount), ".2f"),
                    "rate": "" if record.rate is None else str(record.rate),
                    "rate_type": record.rate_type,
                    "source_file": record.source.file,
                    "source_row": "" if record.source.row is None else record.source.row,
                    "source_record_id": record.source.record_id or "",
                    "supporting_sources": ";".join(dict.fromkeys(
                        _source_label(s) for s in (record.source, *record.supporting_sources)
                    )),
                    "adjustment": record.adjustment or "",
                }
            )
    return path


def _aggregated_statement(
    phase2: Phase2Result,
    statement: str,
    group_accounts=None,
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
                present_statement_amount(statement, code, amount,
                    (group_accounts[code].account_type if group_accounts is not None else
                     "Revenue" if statement == "PL" and code in phase2.external_revenue_codes else None))
            ),
        }
        for code, amount in sorted(totals.items())
    ]


def write_balance_sheet(
    output_dir: Path,
    phase2: Phase2Result,
    phase1: Phase1Result,
) -> Path:
    path = output_dir / "balance_sheet.json"
    rollforward = _equity_rollforward(phase1, phase2)
    opening = rollforward["opening"]
    closing_share_capital = rollforward["closing_share_capital"]
    opening_retained_earnings = opening.get("3200")
    opening_translation_reserve = opening.get("3300")
    equity = [
        {
            "account_code": "3100",
            "account_name": "Share capital",
            "amount_gbp": (
                _number(closing_share_capital)
                if closing_share_capital is not None
                else None
            ),
            "basis": "historical opening group balance plus supported parent capital movements",
            "reason": (
                "Uses the supplied opening group share capital and supported parent movements; subsidiary "
                "share capital is not added to parent share capital."
            ),
        },
        {
            "account_code": "3200",
            "account_name": "Retained earnings",
            "amount_gbp": None,
            "opening_amount_gbp": (
                _number(opening_retained_earnings)
                if opening_retained_earnings is not None
                else None
            ),
            "reason": (
                "Closing retained earnings are indeterminate because final "
                "owner-attributable group profit and other equity movements "
                "are unresolved."
            ),
        },
        {
            "account_code": "3300",
            "account_name": "Translation reserve",
            "amount_gbp": None,
            "opening_amount_gbp": (
                _number(opening_translation_reserve)
                if opening_translation_reserve is not None
                else None
            ),
            "supported_india_movement_gbp": _number(
                phase2.acquisition.parent_translation_gbp
            ),
            "reason": (
                "The India movement is supported, but closing group CTA is "
                "indeterminate because other historical translation movements "
                "cannot be completed from the supplied evidence."
            ),
        },
        {
            "account_code": "3400",
            "account_name": "Non-controlling interest",
            "amount_gbp": _number(phase2.acquisition.nci_gbp_closing),
            "basis": (
                "Proportionate share of adjusted India closing net assets at "
                "closing rate"
            ),
        },
    ]
    equity.sort(key=lambda row: row["account_code"])
    path.write_text(
        json.dumps(
            {
                "currency": "GBP",
                "as_of": "2024-12-31",
                "assets": [
                    row for row in _aggregated_statement(phase2, "BS", phase1.bundle.group_accounts)
                    if phase1.bundle.group_accounts[row["account_code"]].account_type == "Asset"
                ],
                "liabilities": [
                    row for row in _aggregated_statement(phase2, "BS", phase1.bundle.group_accounts)
                    if phase1.bundle.group_accounts[row["account_code"]].account_type == "Liability"
                ],
                "equity": equity,
                "status": "partial",
                "reason": (
                    "Opening group equity is preserved at historical amounts; "
                    "unsupported closing retained earnings and CTA remain null."
                ),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return path


def write_profit_and_loss(output_dir: Path, phase2: Phase2Result, phase1: Phase1Result | None = None) -> Path:
    path = output_dir / "profit_and_loss.json"
    p_and_l = _aggregated_statement(phase2, "PL", phase1.bundle.group_accounts if phase1 else None)
    codes = external_revenue_codes(phase1.bundle.group_accounts) if phase1 else phase2.external_revenue_codes
    account_basis = (
        {"external_revenue_account": codes[0]} if len(codes) == 1
        else {"external_revenue_accounts": list(codes)}
    )
    revenue_description = (
        f"External revenue is account {codes[0]}." if len(codes) == 1
        else f"External revenue is accounts {', '.join(codes)}."
    )
    unresolved_internal_income = sum(
        (
            record.gbp_amount
            for record in phase2.consolidated_records
            if record.statement == "PL" and record.group_account == "4200"
        ),
        Decimal(0),
    )
    path.write_text(
        json.dumps(
            {
                "currency": "GBP",
                "period": "FY2024",
                "lines": p_and_l,
                "revenue_basis": {
                    **account_basis,
                    "unresolved_internal_income_account": "4200",
                    "unresolved_internal_income_gbp": _number(
                        present_statement_amount(
                            "PL", "4200", unresolved_internal_income
                        )
                    ),
                    "included_in_external_revenue": False,
                },
                "status": "partial",
                "reason": (
                    f"{revenue_description} Unresolved internal income "
                    "in account 4200 is shown separately and is not included in "
                    "external revenue; final group profit also depends on held "
                    "journal evidence."
                    if intercompany_is_unresolved(phase2)
                    else f"{revenue_description} Intercompany cutoff is "
                    "reconciled; final group profit remains partial pending remaining "
                    "journal and financial evidence."
                ),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return path


def write_changes_in_equity(
    output_dir: Path,
    phase1: Phase1Result,
    phase2: Phase2Result,
) -> Path:
    path = output_dir / "changes_in_equity.json"
    rollforward = _equity_rollforward(phase1, phase2)
    opening = rollforward["opening"]
    acquisition = phase2.acquisition
    opening_balances = {
        "share_capital": _number(opening["3100"]),
        "retained_earnings": _number(opening["3200"]),
        "translation_reserve": _number(opening["3300"]),
        "non_controlling_interest": _number(opening.get("3400", Decimal(0))),
        "total_equity": _number(rollforward["opening_total"]),
    }
    closing_balances = {
        "share_capital": {
            "amount_gbp": _number(rollforward["closing_share_capital"]),
            "basis": "opening historical group balance plus supported parent capital movements",
            "parent_capital_movement_gbp": _number(rollforward["capital_movement"]),
        },
        "retained_earnings": {
            "amount_gbp": None,
            "opening_amount_gbp": _number(opening["3200"]),
            "supported_parent_retained_earnings_movement_gbp": _number(rollforward["retained_movement"]),
            "supported_india_profit_attributable_to_owners_gbp": _number(
                rollforward["owner_india_profit"]
            ),
            "reason": (
                "Other owner-attributable group profit and other equity "
                "movements are unresolved; no closing retained earnings "
                "balance is asserted."
            ),
        },
        "translation_reserve": {
            "amount_gbp": None,
            "opening_amount_gbp": _number(opening["3300"]),
            "supported_india_movement_gbp": _number(
                acquisition.parent_translation_gbp
            ),
            "reason": (
                "The supported India movement cannot determine closing group "
                "CTA without the remaining US/UK historical translation "
                "roll-forward."
            ),
        },
        "non_controlling_interest": {
            "amount_gbp": _number(acquisition.nci_gbp_closing),
            "basis": (
                "Completion NCI plus NCI share of post-acquisition profit and "
                "supported NCI translation movement."
            ),
        },
        "total_equity": {
            "amount_gbp": None,
            "reason": (
                "Total closing equity depends on indeterminate retained "
                "earnings and closing group translation reserve."
            ),
        },
    }
    path.write_text(
        json.dumps(
            {
                "currency": "GBP",
                "period": "FY2024",
                "as_of": "2024-12-31",
                "status": "partial",
                "reason": (
                    "Opening group equity, India acquisition movements, India "
                    "post-acquisition profit and supported India translation "
                    "movements are reported; unsupported group closing balances "
                    "remain null."
                ),
                "opening_balances": opening_balances,
                "movements": rollforward["movements"],
                "closing_balances": closing_balances,
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return path


def write_eliminations(output_dir: Path, phase2: Phase2Result) -> Path:
    path = output_dir / "eliminations.csv"
    fields = (
        "elimination", "entry_stage", "entity_id", "account_code", "account_name",
        "local_currency", "local_amount", "gbp_amount", "rate", "rate_type",
        "source_file", "source_row", "source_record_id", "supporting_sources",
    )
    # This is the actual consolidation/remeasurement population, including
    # the closing acquisition adjustment; the spot journal below is reference only.
    adjustments = {
        "matched intercompany balance elimination",
        "matched intercompany P&L elimination",
        "matched intercompany P&L exchange difference",
        "UK USD payable remeasurement", "UK SGD cash remeasurement", "UK foreign monetary remeasurement",
        "India acquisition equity elimination", "India acquisition investment elimination",
        "acquisition accounting", "acquisition India translation movement",
        "acquisition pre-acquisition equity",
    }
    records = [r for r in phase2.consolidated_records if r.adjustment in adjustments]
    share_capital = next(
        record for record in phase2.consolidated_records
        if record.adjustment == "India acquisition equity elimination"
        and record.group_account == "3100"
    )
    reserves = next(
        record for record in phase2.consolidated_records
        if record.adjustment == "India acquisition equity elimination"
        and record.group_account == "3200"
    )
    investment = next(
        record for record in phase2.consolidated_records
        if record.local_account_code == "1610-ELIMINATION"
    )
    goodwill = next(
        record for record in phase2.consolidated_records
        if record.local_account_code == "GOODWILL"
    )
    nci = next(
        record for record in phase2.consolidated_records
        if record.local_account_code == "NCI"
    )

    acquisition_rows = [
        (share_capital, share_capital.gbp_amount),
        (reserves, reserves.gbp_amount),
        (investment, -phase2.acquisition.consideration_gbp_spot),
        (goodwill, phase2.acquisition.goodwill_gbp_at_acquisition),
        (nci, -phase2.acquisition.nci_completion_gbp),
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        def write_row(record, amount, label, stage, reference=False):
            writer.writerow({
                "elimination": label, "entry_stage": stage,
                "entity_id": "GROUP" if reference else record.entity_id,
                "account_code": record.group_account, "account_name": record.account_name,
                "local_currency": "GBP" if reference else record.local_currency,
                "local_amount": str(amount if reference else record.local_amount),
                "gbp_amount": format(_two(amount), ".2f"),
                "rate": "1" if reference else (str(record.rate) if record.rate is not None else ""),
                "rate_type": "acquisition date reference" if reference else record.rate_type,
                "source_file": record.source.file,
                "source_row": record.source.row if record.source.row is not None else "",
                "source_record_id": record.source.record_id or "",
                "supporting_sources": ";".join(dict.fromkeys(
                    _source_label(source) for source in (record.source, *record.supporting_sources)
                )),
            })
        for record in records:
            write_row(record, record.gbp_amount, record.adjustment, "closing_ledger")
        for record, amount in acquisition_rows:
            write_row(record, amount, "India acquisition entry at 1 July 2024", "acquisition_date_reference", True)
    return path


def _source_label(source: SourceRef) -> str:
    label = source.file
    if source.row is not None:
        label = f"{label}:{source.row}"
    if source.record_id:
        label = f"{label}#{source.record_id}"
    return label


def write_control_figures(
    output_dir: Path,
    phase1: Phase1Result,
    phase2: Phase2Result,
    initials: str = "mp",
) -> tuple[dict, Path]:
    codes = set(external_revenue_codes(phase1.bundle.group_accounts))
    external_revenue_ledger = sum(
        (
            record.gbp_amount
            for record in phase2.consolidated_records
            if record.statement == "PL" and record.group_account in codes
        ),
        Decimal(0),
    )
    group_revenue = -external_revenue_ledger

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
        "residual_after_supported_adjustments_gbp": _number(
            phase2.intercompany.residual_after_supported_adjustments_gbp
        ),
        "matched_pnl_residual_gbp": _number(
            phase2.intercompany.matched_pnl_residual_gbp
        ),
        "full_pnl_residual_gbp": _number(
            phase2.intercompany.full_pnl_residual_gbp
        ),
    }

    sgd_cash_records = [
        record for record in phase2.consolidated_records
        if record.entity_id == "UK"
        and record.local_account_code == "1210"
        and record.group_account == "1100"
    ]
    sgd_rate_missing = any(
        issue.issue_id == "UK-SGD-CLOSING-RATE"
        for issue in phase2.issues
    )
    sgd_bank_gbp = (
        _number(sum((record.gbp_amount for record in sgd_cash_records), Decimal(0)))
        if sgd_cash_records and not sgd_rate_missing else None
    )

    figures = {
        "group_revenue": _number(group_revenue),
        "group_profit": None,
        "profit_owners": None,
        "profit_nci": _number(profit_nci) if profit_nci is not None else None,
        "nci_closing": _number(phase2.acquisition.nci_gbp_closing),
        "goodwill_closing": _number(phase2.acquisition.goodwill_gbp_closing),
        "translation_reserve_movement": None,
        "total_assets": None,
        "total_equity": None,
        "intercompany_difference": intercompany_control,
        "sgd_bank_gbp": sgd_bank_gbp,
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
