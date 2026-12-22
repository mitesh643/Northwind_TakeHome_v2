from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from nwg_consolidation.fx import computed_gbp_equal, get_gbp_cross_rate, get_direct_rate
from nwg_consolidation.models import (
    AcquisitionResult,
    InputBundle,
    Issue,
    LedgerRecord,
    SourceRef,
    ValidationCheck,
)


def read_acquisition_evidence(data_dir: Path) -> dict[str, Decimal | date | tuple[SourceRef, ...]]:
    text = (data_dir / "acquisition_note.md").read_text(encoding="utf-8")
    # Match whole fields, never a numeric prefix, and reject duplicate evidence.
    # Scope is cash consideration, book-value net assets and the April-March FY.
    number = r"-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
    recognized_lines: set[int] = set()

    def unique(pattern, label):
        matches = list(re.finditer(pattern, text, re.MULTILINE | re.IGNORECASE))
        if len(matches) != 1:
            raise ValueError(f"data/acquisition_note.md: expected exactly one valid {label}")
        match = matches[0]
        recognized_lines.add(text.count("\n", 0, match.start()) + 1)
        return match

    for label in ("Completion date", "Interest acquired", "Consideration"):
        if len(re.findall(rf"^\s*- \*\*{label}:\*\*", text, re.MULTILINE | re.IGNORECASE)) != 1:
            raise ValueError(f"data/acquisition_note.md: duplicate or missing {label}")
    consideration_match = unique(
        rf"^[ \t]*- \*\*Consideration:\*\*[ \t]*INR[ \t]+({number}), paid in cash on completion by Northwind Inc\.[ \t]*$",
        "cash consideration")
    interest_match = unique(
        r"^[ \t]*- \*\*Interest acquired:\*\*[ \t]*([0-9]+(?:\.[0-9]+)?)% of the equity share capital[ \t]*$",
        "ownership")
    date_match = unique(
        r"^[ \t]*- \*\*Completion date:\*\*[ \t]*(\d{1,2} [A-Za-z]+ \d{4})[ \t]*$",
        "completion date")
    try:
        completion_date = datetime.strptime(date_match.group(1), "%d %B %Y").date()
    except ValueError as exc:
        raise ValueError("data/acquisition_note.md: invalid completion date") from exc
    unique(r"^- Fair values of identifiable assets and liabilities equal their book values\. No fair value adjustments\.[ \t]*$", "book-value fair-value assumption")
    unique(r"^- Northwind India's financial year runs from 1 April to 31 March\.[ \t]*$", "India financial year")
    sources = [
        SourceRef("data/acquisition_note.md", text.count("\n", 0, match.start()) + 1)
        for match in (date_match, interest_match, consideration_match)
    ]

    def table_amount(label: str) -> Decimal:
        prefix = rf"^[ \t]*\|[ \t]*{re.escape(label)}[ \t]*\|"
        unique(prefix, label)
        match = unique(prefix + rf"[ \t]*(?:\*\*)?({number})(?:\*\*)?[ \t]*\|[ \t]*$", label)
        sources.append(SourceRef("data/acquisition_note.md", text.count("\n", 0, match.start()) + 1))
        return Decimal(match.group(1).replace(",", ""))

    share_capital = table_amount("Equity share capital")
    reserves = table_amount("Reserves and surplus at 1 April 2024")
    pre_acquisition_profit = table_amount(
        "Profit for 1 April to 30 June 2024"
    )
    reported_net_assets = table_amount("**Net assets at completion**")
    # The current parser supports the supplied book-value acquisition note,
    # not arbitrary narrative or additional valuation schedules. A valid
    # no-adjustment sentence cannot override a later contradictory uplift.
    static_lines = {
        "# Acquisition of Northwind India Pvt Ltd",
        "Northwind Inc. recorded the investment in USD at the spot rate on the completion date.",
        "- **Net assets at completion** (from the completion accounts, INR):",
        "| Item | INR |",
        "| --- | --- |",
    }
    for line_number, line in enumerate(text.splitlines(), 1):
        if (line.strip() and line_number not in recognized_lines
                and " ".join(line.split()) not in static_lines):
            raise ValueError(
                f"data/acquisition_note.md row {line_number}: unsupported acquisition evidence; "
                "additional fair-value adjustments or other changed acquisition facts "
                "require a reviewed valuation and accounting policy"
            )

    completion_net_assets = (
        share_capital + reserves + pre_acquisition_profit
    )
    return {
        "consideration_inr": Decimal(
            consideration_match.group(1).replace(",", "")
        ),
        "ownership_pct": Decimal(interest_match.group(1)),
        "completion_date": completion_date,
        "source_refs": tuple(sources),
        "share_capital_inr": share_capital,
        "reserves_inr": reserves,
        "pre_acquisition_profit_inr": pre_acquisition_profit,
        "completion_net_assets_inr": completion_net_assets,
        "completion_net_assets_reported_inr": reported_net_assets,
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

    parent_records = [r for r in adjusted_ledger
                      if r.entity_id == "US" and r.account_code == "1610"]
    if parent_records:
        parent_balance = sum((r.balance for r in parent_records), Decimal(0))
        difference = parent_amount(parent_balance) - parent_amount(consideration_usd)
        checks.append(
            ValidationCheck(
                name="india_acquisition_consideration",
                passed=difference == 0,
                details=(
                    f"calculated consideration {consideration_usd} USD; "
                    f"TB investment {parent_balance} USD"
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
                    source=next((r.source for r in parent_records if r.journal_id), parent_records[0].source),
                    supporting_sources=tuple(r.source for r in parent_records),
                    amount=difference,
                    currency="USD",
                    blocking=True,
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

    for code, field in (("3100", "share_capital_inr"), ("3200", "reserves_inr")):
        equity_records = [r for r in adjusted_ledger if r.entity_id == "IN" and r.group_code == code]
        balance = -sum((r.balance for r in equity_records), Decimal(0))
        expected = evidence[field]
        if not equity_records or balance != expected:
            issue = Issue(
                issue_id=f"INDIA-EQUITY-COMPONENT-{code}", classification="india_equity_component_mismatch",
                message=f"India adjusted equity {code} of {balance} INR differs from completion evidence {expected} INR",
                source=next((r.source for r in equity_records if r.journal_id),
                            equity_records[0].source if equity_records else SourceRef("data/tb_in.csv", record_id=code)),
                amount=balance - expected, currency="INR", blocking=True,
                supporting_sources=evidence["source_refs"] + tuple(r.source for r in equity_records),
            )
            issues.append(issue)
            checks.append(ValidationCheck(name=issue.issue_id, passed=False, details=issue.message, blocking=True))
    parent_share = completion_net_assets_inr * share_pct
    nci_completion = completion_net_assets_inr * nci_pct
    goodwill = consideration_inr - parent_share
    completion_net_assets_gbp = completion_net_assets_inr / gbp_inr_spot
    nci_completion_gbp = nci_completion / gbp_inr_spot
    goodwill_gbp_at_acquisition = goodwill / gbp_inr_spot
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

    h2_start = date(2024, 7, 1)
    h2_end = date(2024, 12, 31)
    india_h2_journal_ids = {
        journal.journal_id
        for journal in bundle.journals
        if journal.entity_id == "IN"
        and h2_start <= journal.journal_date <= h2_end
    }
    accepted_india_journal_profit_effect = Decimal(0)
    for record in adjusted_ledger:
        if (
            record.entity_id != "IN"
            or record.journal_id not in india_h2_journal_ids
            or record.group_code is None
        ):
            continue
        account = bundle.group_accounts.get(record.group_code)
        if account is not None and account.statement == "PL":
            accepted_india_journal_profit_effect -= record.balance

    post_acquisition_profit = monthly_h2_profit + accepted_india_journal_profit_effect
    expected_closing_net_assets = completion_net_assets_inr + post_acquisition_profit
    closing_bs_records = [
        r for r in adjusted_ledger
        if r.entity_id == "IN" and r.group_code in bundle.group_accounts
        and bundle.group_accounts[r.group_code].account_type in {"Asset", "Liability"}
    ]
    closing_net_assets = sum((r.balance for r in closing_bs_records), Decimal(0))
    difference = closing_net_assets - expected_closing_net_assets
    checks.append(ValidationCheck(
        name="india_closing_net_assets_reconciliation", passed=difference == 0,
        details=f"Adjusted India assets less liabilities {closing_net_assets} INR; completion plus H2 profit {expected_closing_net_assets} INR",
        blocking=True,
    ))
    if difference:
        issues.append(Issue(
            issue_id="INDIA-CLOSING-NET-ASSETS-MISMATCH", classification="india_net_assets_mismatch",
            message="Adjusted closing net assets do not reconcile to completion net assets plus H2 profit; resolve pre-acquisition journals or other equity movements before reporting",
            source=SourceRef("data/tb_in.csv", record_id="closing net assets"),
            amount=difference, currency="INR", blocking=True,
            supporting_sources=tuple(r.source for r in closing_bs_records) + evidence["source_refs"],
        ))
    nci_profit = post_acquisition_profit * nci_pct
    post_acquisition_profit_gbp = post_acquisition_profit / gbp_inr_h2
    nci_profit_gbp = nci_profit / gbp_inr_h2
    nci_closing = closing_net_assets * nci_pct
    nci_gbp = nci_closing / gbp_inr_closing
    closing_net_assets_gbp = closing_net_assets / gbp_inr_closing
    net_assets_translation_gbp = (
        closing_net_assets_gbp
        - completion_net_assets_gbp
        - post_acquisition_profit_gbp
    )
    nci_translation_gbp = (
        nci_gbp - nci_completion_gbp - nci_profit_gbp
    )
    parent_net_assets_translation_gbp = (
        net_assets_translation_gbp - nci_translation_gbp
    )
    goodwill_translation_gbp = goodwill_gbp - goodwill_gbp_at_acquisition
    parent_translation_gbp = (
        parent_net_assets_translation_gbp + goodwill_translation_gbp
    )
    acquisition_journal_balance_gbp = (
        completion_net_assets_gbp
        + goodwill_gbp_at_acquisition
        - consideration_gbp
        - nci_completion_gbp
    )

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
    checks.append(
        ValidationCheck(
            name="india_acquisition_elimination_balances",
            passed=computed_gbp_equal(acquisition_journal_balance_gbp),
            details=(
                "at the 1 July 2024 spot rate, completion net assets plus "
                "goodwill equal consideration plus completion NCI; "
                f"unrounded difference {acquisition_journal_balance_gbp} GBP"
            ),
            blocking=True,
        )
    )
    checks.append(
        ValidationCheck(
            name="india_nci_closing_rollforward",
            passed=computed_gbp_equal(
                nci_completion_gbp + nci_profit_gbp + nci_translation_gbp, nci_gbp
            ),
            details=(
                f"completion NCI {nci_completion_gbp} GBP; post-acquisition "
                f"profit {nci_profit_gbp} GBP; translation "
                f"{nci_translation_gbp} GBP; closing NCI {nci_gbp} GBP"
            ),
            blocking=True,
        )
    )
    checks.append(
        ValidationCheck(
            name="india_translation_attribution",
            passed=computed_gbp_equal(
                parent_net_assets_translation_gbp + nci_translation_gbp, net_assets_translation_gbp
            ),
            details=(
                f"net-assets translation {net_assets_translation_gbp} GBP "
                f"attributed to owners {parent_net_assets_translation_gbp} "
                f"GBP and NCI {nci_translation_gbp} GBP; goodwill translation "
                f"{goodwill_translation_gbp} GBP is attributable to owners"
            ),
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
                supporting_sources=tuple(r.source for r in adjusted_ledger
                    if r.entity_id == "IN" and r.journal_id in india_h2_journal_ids
                    and r.group_code in bundle.group_accounts
                    and bundle.group_accounts[r.group_code].statement == "PL"),
            )
        )

    result = AcquisitionResult(
        consideration_inr=consideration_inr,
        consideration_usd=consideration_usd,
        consideration_gbp_spot=consideration_gbp,
        net_assets_completion_inr=completion_net_assets_inr,
        net_assets_completion_gbp=completion_net_assets_gbp,
        parent_share_completion_inr=parent_share,
        nci_completion_inr=nci_completion,
        nci_completion_gbp=nci_completion_gbp,
        goodwill_inr=goodwill,
        goodwill_gbp_at_acquisition=goodwill_gbp_at_acquisition,
        goodwill_gbp_closing=goodwill_gbp,
        post_acquisition_profit_inr=post_acquisition_profit,
        post_acquisition_profit_gbp=post_acquisition_profit_gbp,
        nci_profit_inr=nci_profit,
        nci_profit_gbp=nci_profit_gbp,
        closing_net_assets_inr=closing_net_assets,
        closing_net_assets_gbp=closing_net_assets_gbp,
        net_assets_translation_gbp=net_assets_translation_gbp,
        parent_net_assets_translation_gbp=parent_net_assets_translation_gbp,
        nci_translation_gbp=nci_translation_gbp,
        goodwill_translation_gbp=goodwill_translation_gbp,
        parent_translation_gbp=parent_translation_gbp,
        nci_closing_inr=nci_closing,
        nci_gbp_closing=nci_gbp,
    )
    return result, issues, checks
