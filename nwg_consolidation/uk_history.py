from __future__ import annotations

from nwg_consolidation.models import InputBundle, Issue, ValidationCheck


def review_uk_history(
    bundle: InputBundle,
) -> tuple[list[Issue], list[ValidationCheck]]:
    issues: list[Issue] = []
    checks: list[ValidationCheck] = []
    uk = bundle.entities.get("UK")

    source = bundle.entities["UK"].tb_file
    if uk is None or uk.acquisition_date is None:
        issues.append(
            Issue(
                issue_id="UK-HISTORY-MISSING",
                classification="missing_evidence",
                message="UK acquisition date or historical acquisition evidence is missing",
                source=next(
                    record.source
                    for record in bundle.ledger
                    if record.entity_id == "UK"
                ),
            )
        )
    else:
        issues.append(
            Issue(
                issue_id="UK-HISTORY-UNRESOLVED",
                classification="missing_evidence",
                message=(
                    "No UK acquisition consideration, acquisition-date net assets, "
                    "historical goodwill or investment-elimination schedule is supplied"
                ),
                source=next(
                    record.source
                    for record in bundle.ledger
                    if record.entity_id == "US"
                    and record.account_code == "1600"
                ),
                amount=next(
                    (
                        record.balance
                        for record in bundle.ledger
                        if record.entity_id == "US"
                        and record.account_code == "1600"
                    ),
                    None,
                ),
                currency="USD",
            )
        )

    checks.append(
        ValidationCheck(
            name="uk_historical_elimination",
            passed=False,
            details=(
                "indeterminate: supplied TBs contain no supported "
                "acquisition net assets or UK elimination schedule"
            ),
            blocking=False,
        )
    )
    return issues, checks
