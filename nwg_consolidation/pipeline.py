from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from nwg_consolidation.ingestion import load_bundle
from nwg_consolidation.journals import apply_posted_journals, review_journals
from nwg_consolidation.consolidation import consolidate_phase2
from nwg_consolidation.models import (
    Issue,
    Phase1Result,
    Phase2Result,
    ValidationCheck,
)
from nwg_consolidation.agent import (
    live_llm_config_from_env,
    review_semantic_exceptions,
)
from nwg_consolidation.audit import write_agent_transcript, write_issues
from nwg_consolidation.reporting import (
    write_balance_sheet,
    write_changes_in_equity,
    write_consolidated_tb,
    write_control_figures,
    write_eliminations,
    write_profit_and_loss,
)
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


def _control_figure_issues(
    figures: dict[str, object],
    phase2: Phase2Result,
) -> tuple[Issue, ...]:
    reasons = {
        "group_profit": (
            "unresolved intercompany cutoff and held journal evidence prevent "
            "a final group profit"
        ),
        "profit_owners": (
            "profit attribution depends on the indeterminate group_profit"
        ),
        "translation_reserve_movement": (
            "India translation is calculated, but the complete group CTA "
            "roll-forward lacks the remaining US/UK historical evidence"
        ),
        "total_assets": (
            "the GBP/SGD closing rate is missing, so UK SGD cash cannot be "
            "translated at the required closing rate"
        ),
        "total_equity": (
            "the complete group equity roll-forward and UK historical "
            "acquisition evidence are unavailable"
        ),
        "sgd_bank_gbp": (
            "the GBP/SGD closing rate is not supplied"
        ),
    }
    source_issue_ids = {
        "group_profit": "IC-INV-US-2291",
        "profit_owners": "IC-INV-US-2291",
        "translation_reserve_movement": "UK-HISTORY-UNRESOLVED",
        "total_assets": "UK-SGD-CLOSING-RATE",
        "total_equity": "UK-HISTORY-UNRESOLVED",
        "sgd_bank_gbp": "UK-SGD-CLOSING-RATE",
    }
    issues_by_id = {issue.issue_id: issue for issue in phase2.issues}
    issues = [
        Issue(
            issue_id=f"CONTROL-{figure.upper()}",
            classification="indeterminate_control_figure",
            message=f"{figure} is null: {reason}.",
            source=issues_by_id[source_issue_ids[figure]].source,
        )
        for figure, reason in reasons.items()
        if figures[figure] is None
    ]
    issues.append(
        Issue(
            issue_id="BS-TRANSLATION-RESERVE-CLOSING",
            classification="indeterminate_statement_amount",
            message=(
                "balance_sheet account 3300 includes a supported India "
                "movement, but its closing group balance is null because the "
                "complete US/UK CTA roll-forward is unavailable"
            ),
            source=issues_by_id["UK-HISTORY-UNRESOLVED"].source,
        )
    )
    return tuple(issues)


def run_phase3(
    data_dir: Path,
    output_dir: Path,
    *,
    live_llm: bool = False,
    live_llm_config=None,
) -> dict:
    phase1, phase2 = run_phase2(data_dir)
    tb_path = write_consolidated_tb(output_dir, phase2)
    bs_path = write_balance_sheet(output_dir, phase2, phase1)
    pl_path = write_profit_and_loss(output_dir, phase2)
    equity_path = write_changes_in_equity(output_dir, phase1, phase2)
    elimination_path = write_eliminations(output_dir, phase2)
    control_figures, control_path = write_control_figures(
        output_dir, phase1, phase2, initials="ABC"
    )
    control_issues = _control_figure_issues(control_figures, phase2)
    combined_issues = (*phase1.issues, *phase2.issues, *control_issues)
    config = live_llm_config or live_llm_config_from_env(enabled=live_llm)
    recommendations = review_semantic_exceptions(combined_issues, config)
    issue_path = write_issues(
        output_dir,
        combined_issues,
        phase1.journal_decisions,
    )
    live_enabled = config.enabled and bool(config.api_key)
    write_agent_transcript(
        output_dir,
        mode="live" if live_enabled else "deterministic",
        provider="openai-compatible" if live_enabled else "none",
        model=config.model,
        recommendations=recommendations,
    )
    return {
        "phase1": phase1,
        "phase2": phase2,
        "issues": combined_issues,
        "recommendations": recommendations,
        "paths": {
            "issues": issue_path,
            "consolidated_tb": tb_path,
            "balance_sheet": bs_path,
            "profit_and_loss": pl_path,
            "changes_in_equity": equity_path,
            "eliminations": elimination_path,
            "control_figures": control_path,
        },
        "control_figures": control_figures,
    }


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
        choices=("phase1", "phase2", "phase3"),
        default="phase1",
        help="run Phase 1, Phase 2, or the complete Phase 3 outputs",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("output"),
        help="mandatory output directory (default: output)",
    )
    parser.add_argument(
        "--live-llm",
        action="store_true",
        help="enable optional live LLM exception review",
    )
    args = parser.parse_args()

    phase3_result = None
    if args.phase == "phase3":
        phase3_result = run_phase3(
            args.data,
            args.output,
            live_llm=args.live_llm,
        )
        result = phase3_result["phase1"]
        phase2 = phase3_result["phase2"]
        for name, path in phase3_result["paths"].items():
            print(f"OUTPUT {name}: {path}")
        print(f"AI recommendations: {len(phase3_result['recommendations'])}")
    elif args.phase == "phase2":
        result, phase2 = run_phase2(args.data)
    else:
        result = run_phase1(args.data)
        phase2 = None
    dispositions = Counter(
        decision.disposition.value for decision in result.journal_decisions
    )
    all_checks = list(result.checks)
    all_issues = (
        list(phase3_result["issues"])
        if phase3_result is not None
        else list(result.issues)
    )
    if phase2 is not None:
        all_checks.extend(phase2.checks)
        if phase3_result is None:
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
