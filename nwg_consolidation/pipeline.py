from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from nwg_consolidation.ingestion import load_bundle
from nwg_consolidation.journals import apply_posted_journals, review_journals
from nwg_consolidation.consolidation import consolidate_phase2
from nwg_consolidation.models import Phase1Result, Phase2Result, ValidationCheck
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


def run_phase2(data_dir: Path) -> tuple[Phase1Result, Phase2Result]:
    phase1 = run_phase1(data_dir)
    phase2 = consolidate_phase2(phase1.bundle, phase1.adjusted_ledger)
    return phase1, phase2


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
    parser.add_argument(
        "--phase",
        choices=("phase1", "phase2"),
        default="phase1",
        help="run Phase 1 validation or add the Phase 2 consolidation",
    )
    args = parser.parse_args()

    if args.phase == "phase2":
        result, phase2 = run_phase2(args.data)
    else:
        result = run_phase1(args.data)
        phase2 = None
    dispositions = Counter(
        decision.disposition.value for decision in result.journal_decisions
    )
    all_checks = list(result.checks)
    all_issues = list(result.issues)
    if phase2 is not None:
        all_checks.extend(phase2.checks)
        all_issues.extend(phase2.issues)
    failed_checks = [check for check in all_checks if not check.passed]
    blocking_failures = [check for check in failed_checks if check.blocking]
    print(f"Entities loaded: {len(result.bundle.entities)}")
    print(f"Source ledger records: {len(result.raw_ledger)}")
    print(f"Adjusted ledger records: {len(result.adjusted_ledger)}")
    print(
        "Journal dispositions: "
        f"post={dispositions['post']}, reject={dispositions['reject']}, "
        f"hold={dispositions['hold']}"
    )
    if phase2 is not None:
        print(f"Consolidated ledger records: {len(phase2.consolidated_records)}")
        print(
            f"India goodwill: {phase2.acquisition.goodwill_gbp_closing} GBP "
            f"({phase2.acquisition.goodwill_inr} INR)"
        )
        print(
            f"India NCI closing: {phase2.acquisition.nci_gbp_closing} GBP "
            f"({phase2.acquisition.nci_closing_inr} INR)"
        )
    print(f"Issues recorded: {len(all_issues)}")
    print(
        f"Validation checks: {len(all_checks) - len(failed_checks)} passed, "
        f"{len(failed_checks)} findings "
        f"({len(blocking_failures)} blocking)"
    )
    for check in failed_checks:
        prefix = "FAILED" if check.blocking else "WARN"
        print(f"{prefix} {check.name}: {check.details}")
    for issue in all_issues:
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
