from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from nwg_consolidation.ingestion import load_bundle
from nwg_consolidation.journals import apply_posted_journals, review_journals
from nwg_consolidation.models import Phase1Result, ValidationCheck
from nwg_consolidation.validation import trial_balance_checks, validate_bundle


def run_phase1(data_dir: Path) -> Phase1Result:
    bundle = load_bundle(data_dir)
    validation_issues, checks = validate_bundle(bundle)
    decisions, journal_issues = review_journals(bundle)
    adjusted_ledger = apply_posted_journals(bundle, bundle.ledger, decisions)

    adjusted_checks = tuple(
        ValidationCheck(
            name=f"adjusted_{check.name}",
            passed=check.passed,
            details=check.details,
            blocking=True,
        )
        for check in trial_balance_checks(adjusted_ledger)
    )
    issues = (*validation_issues, *journal_issues)
    return Phase1Result(
        bundle=bundle,
        raw_ledger=bundle.ledger,
        adjusted_ledger=adjusted_ledger,
        journal_decisions=decisions,
        issues=issues,
        checks=(*checks, *adjusted_checks),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate and prepare the Northwind FY2024 entity ledgers."
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=Path("data"),
        help="directory containing the original assignment inputs (default: data)",
    )
    args = parser.parse_args()

    result = run_phase1(args.data)
    dispositions = Counter(
        decision.disposition.value for decision in result.journal_decisions
    )
    failed_checks = [check for check in result.checks if not check.passed]
    blocking_failures = [check for check in failed_checks if check.blocking]
    print(f"Entities loaded: {len(result.bundle.entities)}")
    print(f"Source ledger records: {len(result.raw_ledger)}")
    print(f"Adjusted ledger records: {len(result.adjusted_ledger)}")
    print(
        "Journal dispositions: "
        f"post={dispositions['post']}, reject={dispositions['reject']}, "
        f"hold={dispositions['hold']}"
    )
    print(f"Issues recorded: {len(result.issues)}")
    print(
        f"Validation checks: {len(result.checks) - len(failed_checks)} passed, "
        f"{len(failed_checks)} findings "
        f"({len(blocking_failures)} blocking)"
    )
    for check in failed_checks:
        prefix = "FAILED" if check.blocking else "WARN"
        print(f"{prefix} {check.name}: {check.details}")
    for issue in result.issues:
        source = issue.source.file
        if issue.source.row is not None:
            source += f":{issue.source.row}"
        if issue.source.record_id:
            source += f" ({issue.source.record_id})"
        amount = (
            f" amount={issue.amount} {issue.currency or ''}".rstrip()
            if issue.amount is not None
            else ""
        )
        print(
            f"ISSUE {issue.issue_id} [{issue.classification}] "
            f"{source}{amount}: {issue.message}"
        )
    return 1 if blocking_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
