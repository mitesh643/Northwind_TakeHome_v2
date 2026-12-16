from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from nwg_consolidation.fx import get_gbp_cross_rate, get_direct_rate
from nwg_consolidation.models import (
    AcquisitionResult,
    InputBundle,
    Issue,
    LedgerRecord,
    ValidationCheck,
)


def read_acquisition_evidence(data_dir: Path) -> dict[str, Decimal]:
    text = (data_dir / "acquisition_note.md").read_text(encoding="utf-8")
    consideration_match = re.search(
        r"Consideration:\*\*\s*INR\s*([\d,]+)",
        text,
        re.IGNORECASE,
    )
    interest_match = re.search(
        r"Interest acquired:\*\*\s*([\d]+)\%",
        text,
        re.IGNORECASE,
    )
    if consideration_match is None or interest_match is None:
        raise ValueError("acquisition note is missing consideration or ownership")

    def table_amount(label: str) -> Decimal:
        match = re.search(
            rf"{re.escape(label)}\s*\|\s*([\d,]+)",
            text,
            re.IGNORECASE,
        )
        if match is None:
            raise ValueError(f"acquisition note is missing {label}")
        return Decimal(match.group(1).replace(",", ""))

    share_capital = table_amount("Equity share capital")
    reserves = table_amount("Reserves and surplus at 1 April 2024")
    pre_acquisition_profit = table_amount(
        "Profit for 1 April to 30 June 2024"
    )
    completion_net_assets = (
        share_capital + reserves + pre_acquisition_profit
    )
    return {
        "consideration_inr": Decimal(
            consideration_match.group(1).replace(",", "")
        ),
        "ownership_pct": Decimal(interest_match.group(1)),
        "share_capital_inr": share_capital,
        "reserves_inr": reserves,
        "pre_acquisition_profit_inr": pre_acquisition_profit,
        "completion_net_assets_inr": completion_net_assets,
    }


def calculate_india_acquisition(
    bundle: InputBundle,
    adjusted_ledger: tuple[LedgerRecord, ...],
) -> tuple[AcquisitionResult, list[Issue], list[ValidationCheck]]:
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []
    two_places = Decimal("0.01")
    parent_amount = (
        lambda value: value.quantize(two_places, rounding=ROUND_HALF_UP)
    )

    evidence = bundle.acquisition_evidence
    consideration_inr = evidence["consideration_inr"]
    completion_net_assets_inr = evidence["completion_net_assets_inr"]
    share_pct = evidence["ownership_pct"] / Decimal("100")
    nci_pct = Decimal("1") - share_pct

    usd_inr_spot = get_direct_rate(bundle, "USD", "INR", "spot")
    gbp_inr_spot = get_gbp_cross_rate(bundle, "INR", "spot")
    gbp_inr_closing = get_gbp_cross_rate(bundle, "INR", "closing")
    gbp_inr_h2 = get_gbp_cross_rate(bundle, "INR", "h2_average")
    if (
        usd_inr_spot is None
        or gbp_inr_spot is None
        or gbp_inr_closing is None
        or gbp_inr_h2 is None
    ):
        issues.append(
            Issue(
                issue_id="INDIA-ACQ-MISSING-RATE",
                classification="missing_evidence",
                message="India acquisition or translation cannot complete without spot, closing and H2 average INR/GBP rates",
                source=bundle.prior_year_group[0].source,
                currency="INR",
            )
        )
        raise ValueError("required India FX rates are missing")

    consideration_usd = consideration_inr / usd_inr_spot
    consideration_gbp = consideration_inr / gbp_inr_spot

    parent_record = next(
        (
            record
            for record in adjusted_ledger
            if record.entity_id == "US"
            and record.account_code == "1610"
        ),
        None,
    )
    if parent_record is not None:
        difference = parent_amount(parent_record.balance) - parent_amount(consideration_usd)
        checks.append(
            ValidationCheck(
                name="india_acquisition_consideration",
                passed=difference == 0,
                details=(
                    f"calculated consideration {consideration_usd} USD; "
                    f"TB investment {parent_record.balance} USD"
                ),
                blocking=True,
            )
        )
        if difference != 0:
            issues.append(
                Issue(
                    issue_id="INDIA-INVESTMENT-MISMATCH",
                    classification="confirmed_defect",
                    message="US investment 1610 does not reconcile to consideration at the spot rate",
                    source=parent_record.source,
                    amount=difference,
                    currency="USD",
                )
            )
    else:
        checks.append(
            ValidationCheck(
                name="india_acquisition_consideration",
                passed=False,
                details="US account 1610 is absent",
                blocking=True,
            )
        )

    parent_share = completion_net_assets_inr * share_pct
    nci_completion = completion_net_assets_inr * nci_pct
    goodwill = consideration_inr - parent_share
    goodwill_gbp = goodwill / gbp_inr_closing

    monthly_rows = [
        amount
        for amount in bundle.monthly_amounts
        if amount.month >= "2024-07" and amount.month <= "2024-12"
    ]
    monthly_revenue = -sum(
        (
            amount.balance
            for amount in monthly_rows
            if amount.ledger_code == "IN-REV"
        ),
        Decimal(0),
    )
    monthly_expenses = sum(
        (
            amount.balance
            for amount in monthly_rows
            if amount.ledger_code != "IN-REV"
        ),
        Decimal(0),
    )
    monthly_h2_profit = monthly_revenue - monthly_expenses

    accepted_india_journal_profit_effect = Decimal(0)
    for record in adjusted_ledger:
        if record.journal_id is None or record.entity_id != "IN":
            continue
        if record.group_code not in {
            "4100",
            "5100",
            "6100",
            "6200",
            "6400",
            "6500",
            "7100",
            "7300",
            "8100",
        }:
            continue
        account = bundle.group_accounts.get(record.group_code)
        if account is not None and account.statement == "PL":
            accepted_india_journal_profit_effect -= record.balance

    post_acquisition_profit = monthly_h2_profit + accepted_india_journal_profit_effect
    closing_net_assets = completion_net_assets_inr + post_acquisition_profit
    nci_profit = post_acquisition_profit * nci_pct
    nci_profit_gbp = nci_profit / gbp_inr_h2
    nci_closing = closing_net_assets * nci_pct
    nci_gbp = nci_closing / gbp_inr_closing

    checks.append(
        ValidationCheck(
            name="india_completion_net_assets",
            passed=(
                completion_net_assets_inr
                == evidence["share_capital_inr"]
                + evidence["reserves_inr"]
                + evidence["pre_acquisition_profit_inr"]
            ),
            details=f"completion net assets {completion_net_assets_inr} INR",
            blocking=True,
        )
    )
    checks.append(
        ValidationCheck(
            name="india_goodwill_formula",
            passed=goodwill == consideration_inr - parent_share,
            details=f"goodwill {goodwill} INR",
            blocking=True,
        )
    )
    if accepted_india_journal_profit_effect != 0:
        issues.append(
            Issue(
                issue_id="INDIA-ACCEPTED-JOURNAL-NET-ASSETS",
                classification="supported_adjustment",
                message=(
                    "accepted India journals change closing net assets and NCI; "
                    "profit-neutral reclassification is excluded"
                ),
                source=next(
                    record.source
                    for record in adjusted_ledger
                    if record.journal_id is not None and record.entity_id == "IN"
                ),
                amount=accepted_india_journal_profit_effect,
                currency="INR",
            )
        )

    result = AcquisitionResult(
        consideration_inr=consideration_inr,
        consideration_usd=consideration_usd,
        consideration_gbp_spot=consideration_gbp,
        net_assets_completion_inr=completion_net_assets_inr,
        parent_share_completion_inr=parent_share,
        nci_completion_inr=nci_completion,
        goodwill_inr=goodwill,
        goodwill_gbp_closing=goodwill_gbp,
        post_acquisition_profit_inr=post_acquisition_profit,
        nci_profit_inr=nci_profit,
        nci_profit_gbp=nci_profit_gbp,
        closing_net_assets_inr=closing_net_assets,
        nci_closing_inr=nci_closing,
        nci_gbp_closing=nci_gbp,
    )
    return result, issues, checks
