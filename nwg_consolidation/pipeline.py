from __future__ import annotations

import argparse
import re
import sys
from tempfile import TemporaryDirectory
from collections import Counter
from pathlib import Path

from nwg_consolidation.ingestion import InputDataError, load_bundle
from nwg_consolidation.journals import apply_posted_journals, review_journals
from nwg_consolidation.consolidation import consolidate_phase2
from nwg_consolidation.models import (
    Issue,
    Phase1Result,
    Phase2Result,
    SourceRef,
    ValidationCheck,
)
from nwg_consolidation.agent import (
    investigate_unresolved_exceptions,
    live_llm_config_from_env,
    review_semantic_exceptions,
    suggest_account_mappings,
)
from nwg_consolidation.audit import write_agent_transcript, write_issues
from nwg_consolidation.reporting import (
    write_balance_sheet,
    write_changes_in_equity,
    write_consolidated_tb,
    write_control_figures,
    write_eliminations,
    write_profit_and_loss,
    intercompany_is_unresolved,
    unresolved_intercompany_issues,
)
from nwg_consolidation.validation import trial_balance_checks, validate_bundle


class BlockedRun(ValueError):
    """Validation failed; carry evidence to the CLI even when reports cannot be made."""
    def __init__(self, message, issues=(), decisions=(), bundle=None):
        super().__init__(message)
        self.issues = tuple(issues)
        self.decisions = tuple(decisions)
        self.bundle = bundle


def _block_on_checks(checks, issues, decisions=(), bundle=None):
    failures = [check for check in checks if check.blocking and not check.passed]
    if not failures:
        return
    # Preserve the specific evidence and mark it as blocked. Also account for
    # failed checks which do not already have a source-specific issue.
    diagnostic = list(issues)
    source_messages = {i.message for i in issues if i.blocking}
    for check in failures:
        if check.details in source_messages or any(
            check.name.endswith(i.issue_id) for i in issues if i.blocking
        ):
            continue
        if check.name.startswith("india_monthly_to_tb:") and any(
            i.blocking and i.classification in {"india_monthly_to_tb_mismatch", "monthly_ledger_missing_from_trial_balance"}
            and check.name.rsplit(":", 1)[-1] in i.message for i in issues
        ):
            continue
        filename = ("acquisition_note.md" if check.name.startswith("india_")
                    else "intercompany.csv" if "intercompany" in check.name
                    else "group_coa.csv" if "revenue" in check.name
                    else "prior_year_group.csv")
        diagnostic.append(Issue(
            issue_id=f"BLOCKED-CHECK-{check.name}", classification="blocking_validation",
            message=check.details, source=SourceRef(f"data/{filename}", record_id=check.name),
            blocking=True,
        ))
    raise BlockedRun("; ".join(check.name for check in failures), diagnostic, decisions, bundle)


def _write_blocked_run(output_dir, error):
    # Never leave previous successful financial outputs beside new failure evidence.
    for name in ("consolidated_tb.csv", "balance_sheet.json", "profit_and_loss.json",
                 "changes_in_equity.json", "eliminations.csv", "control_figures_mp.json"):
        (output_dir / name).unlink(missing_ok=True)
    write_issues(output_dir, error.issues, error.decisions)
    try:
        (output_dir / "transcripts" / "phase3_agent.json").unlink(missing_ok=True)
    except OSError:
        print("WARN: could not remove stale advisory transcript", file=sys.stderr)


def run_phase1(data_dir: Path) -> Phase1Result:
    try:
        bundle = load_bundle(data_dir)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        filename = Path(exc.filename).name if isinstance(exc, OSError) and exc.filename else None
        match = re.search(r"([A-Za-z_]+\.(?:csv|json|md))", str(exc))
        filename = filename or (match.group(1) if match else None)
        row_match = re.search(r"\.(?:csv|json|md) row (\d+)", str(exc))
        source = SourceRef(f"data/{filename}" if filename else "data",
                           row=int(row_match.group(1)) if row_match else None, record_id="input loading")
        issue = Issue("INPUT-LOAD-FAILED", "input_load_failure", str(exc), source, blocking=True)
        raise BlockedRun(str(exc), (issue,)) from exc
    validation_issues, checks = validate_bundle(bundle)
    decisions, journal_issues = review_journals(bundle)
    try:
        adjusted_ledger = apply_posted_journals(bundle, bundle.ledger, decisions)
    except ValueError as exc:
        raise BlockedRun(str(exc), (*validation_issues, *journal_issues), decisions, bundle) from exc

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
    _block_on_checks(phase1.checks, phase1.issues, phase1.journal_decisions, phase1.bundle)
    phase2 = consolidate_phase2(phase1.bundle, phase1.adjusted_ledger)
    return phase1, phase2


def _control_figure_issues(
    figures: dict[str, object],
    phase1: Phase1Result,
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
        "translation_reserve_movement": "UK-HISTORY-UNRESOLVED",
        "total_assets": "UK-SGD-CLOSING-RATE",
        "total_equity": "UK-HISTORY-UNRESOLVED",
        "sgd_bank_gbp": "UK-SGD-CLOSING-RATE",
    }
    issues_by_id = {issue.issue_id: issue for issue in phase2.issues}
    if "UK-SGD-CLOSING-RATE" not in issues_by_id:
        reasons["total_assets"] = (
            "UK historical acquisition evidence is unavailable, so the "
            "remaining UK investment and any historical goodwill cannot be reconciled"
        )
        source_issue_ids["total_assets"] = "UK-HISTORY-UNRESOLVED"
    # The source of the profit limitation must follow the current inputs,
    # not the particular unmatched invoice in the original assignment bundle.
    held_ids = {
        decision.journal_id for decision in phase1.journal_decisions
        if decision.disposition.value == "hold"
    }
    held_issue = next(
        (issue for issue in phase1.issues if issue.source.record_id in held_ids),
        None,
    )
    ic_issues = unresolved_intercompany_issues(phase2)
    if intercompany_is_unresolved(phase2):
        profit_source = (
            ic_issues[0].source if ic_issues else SourceRef("data/intercompany.csv")
        )
        if not held_ids:
            reasons["group_profit"] = "unresolved intercompany cutoff prevents a final group profit"
    elif held_ids:
        profit_source = (
            held_issue.source if held_issue is not None else SourceRef("data/adjustments.json")
        )
        reasons["group_profit"] = "held journal evidence prevents a final group profit"
    elif "UK-SGD-CLOSING-RATE" in issues_by_id:
        profit_source = issues_by_id["UK-SGD-CLOSING-RATE"].source
        reasons["group_profit"] = "missing SGD closing rate leaves the FX profit or loss incomplete"
    else:
        profit_source = issues_by_id["UK-HISTORY-UNRESOLVED"].source
        reasons["group_profit"] = (
            "the prototype does not assert final group profit while consolidation "
            "and the existing group's historical evidence remain incomplete"
        )

    issues = [
        Issue(
            issue_id=f"CONTROL-{figure.upper()}",
            classification="indeterminate_control_figure",
            message=f"{figure} is null: {reason}.",
            source=(
                profit_source if figure in {"group_profit", "profit_owners"}
                else issues_by_id[source_issue_ids[figure]].source
            ),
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


def _generate_phase3(
    data_dir: Path,
    output_dir: Path,
) -> dict:
    phase1, phase2 = run_phase2(data_dir)
    _block_on_checks(phase2.checks, (*phase1.issues, *phase2.issues), phase1.journal_decisions, phase1.bundle)
    tb_path = write_consolidated_tb(output_dir, phase2)
    bs_path = write_balance_sheet(output_dir, phase2, phase1)
    pl_path = write_profit_and_loss(output_dir, phase2, phase1)
    equity_path = write_changes_in_equity(output_dir, phase1, phase2)
    elimination_path = write_eliminations(output_dir, phase2)
    control_figures, control_path = write_control_figures(
        output_dir, phase1, phase2, initials="mp"
    )
    control_issues = _control_figure_issues(control_figures, phase1, phase2)
    combined_issues = (*phase1.issues, *phase2.issues, *control_issues)
    issue_path = write_issues(
        output_dir,
        combined_issues,
        phase1.journal_decisions,
    )
    return {
        "phase1": phase1,
        "phase2": phase2,
        "issues": combined_issues,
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


def _advisory_review(output_dir, bundle, issues, *, live_llm=False, live_llm_config=None):
    """A best-effort sidecar; only called AFTER accounting output publication."""
    recommendations = ()
    advisories = {}
    try:
        # Clear prior advice so failure cannot leave an old successful review.
        (output_dir / "transcripts" / "phase3_agent.json").unlink(missing_ok=True)
        recommendations = review_semantic_exceptions(issues)
        config = live_llm_config or live_llm_config_from_env(enabled=live_llm)
        for name, review in (
            ("account_mapping", lambda: suggest_account_mappings(bundle, issues, config)),
            ("unresolved_exceptions", lambda: investigate_unresolved_exceptions(issues, config)),
        ):
            try:
                advisories[name] = review()
            except Exception:
                advisories[name] = {
                    "status": "unavailable", "advisory_only": True, "suggestions": [],
                }
        live_enabled = config.enabled and bool(config.api_key)
        # Atomic sidecar publication; NEVER a prerequisite for financial reports.
        with TemporaryDirectory(prefix=".advisory-", dir=output_dir) as temporary:
            path = write_agent_transcript(
                Path(temporary), mode="live" if live_enabled else "deterministic",
                provider="groq" if live_enabled else "none",
                model=config.model, recommendations=recommendations,
                advisories=advisories,
            )
            destination = output_dir / "transcripts" / "phase3_agent.json"
            destination.parent.mkdir(parents=True, exist_ok=True)
            path.replace(destination)
    except Exception:
        # Do not surface provider exceptions (which may contain sensitive text),
        # invoke _write_blocked_run, or change the successful accounting result.
        print("WARN: advisory transcript unavailable; accounting outputs unchanged", file=sys.stderr)
    return recommendations, advisories


def _ensure_safe_output(data_dir: Path, output_dir: Path) -> None:
    data = data_dir.resolve()
    output = output_dir.resolve()
    if output == data or data in output.parents:
        raise BlockedRun("Output directory cannot be inside the original input directory")
    # Block links into inputs (including sidecar directory) before writing or
    # clearing any reports. Explicit output paths may point to a separate folder.
    for name in ("issues.json", "consolidated_tb.csv", "balance_sheet.json",
                 "profit_and_loss.json", "changes_in_equity.json", "eliminations.csv",
                 "control_figures_mp.json", "transcripts", "transcripts/phase3_agent.json"):
        target = (output / name).resolve()
        if target == data or data in target.parents:
            raise BlockedRun("Output path resolves inside the original input directory")


def run_phase3(
    data_dir: Path,
    output_dir: Path,
    *,
    live_llm: bool = False,
    live_llm_config=None,
) -> dict:
    """Stage a complete run before publication; on failure retain only issues."""
    _ensure_safe_output(data_dir, output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        # Stage on the same filesystem so publication can use file replacement.
        with TemporaryDirectory(prefix=".phase3-", dir=output_dir) as temporary:
            stage = Path(temporary)
            result = _generate_phase3(data_dir, stage)
            for path in result["paths"].values():
                destination = output_dir / path.relative_to(stage)
                destination.parent.mkdir(parents=True, exist_ok=True)
                path.replace(destination)
            result["paths"] = {name: output_dir / path.relative_to(stage)
                               for name, path in result["paths"].items()}
    except BlockedRun as exc:
        _write_blocked_run(output_dir, exc)
        # Even blocking mapping issues can get advice without lifting the block.
        if live_llm or (live_llm_config is not None and live_llm_config.enabled):
            _advisory_review(output_dir, exc.bundle, exc.issues, live_llm=live_llm,
                             live_llm_config=live_llm_config)
        raise
    except Exception as exc:
        # A report-generation/parsing failure must not leave previous or
        # half-written official reports looking authoritative.
        issue = Issue("PHASE3-RUN-FAILED", "pipeline_failure",
            f"{type(exc).__name__}: {exc}", SourceRef("data", record_id="phase3 execution"),
            blocking=True)
        blocked = BlockedRun(str(exc), (issue,))
        _write_blocked_run(output_dir, blocked)
        raise blocked from exc
    # This is intentionally outside the accounting try/except above.
    result["recommendations"], result["advisories"] = _advisory_review(
        output_dir, result["phase1"].bundle, result["issues"],
        live_llm=live_llm, live_llm_config=live_llm_config,
    )
    return result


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
        help="enable advisory Groq mapping suggestions and unresolved exception investigation",
    )
    args = parser.parse_args()

    phase3_result = None
    try:
        _ensure_safe_output(args.data, args.output)
    except BlockedRun as exc:
        print(f"BLOCKED: {exc}")
        return 1
    try:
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
            for name, review in phase3_result["advisories"].items():
                print(f"Advisory {name}: {review['status']} ({len(review['suggestions'])} suggestions)")
        elif args.phase == "phase2":
            result, phase2 = run_phase2(args.data)
        else:
            result = run_phase1(args.data)
            phase2 = None
    except BlockedRun as exc:
        if args.phase != "phase3":
            _write_blocked_run(args.output, exc)
        print(f"BLOCKED: {exc}")
        print(f"OUTPUT issues: {args.output / 'issues.json'}")
        return 1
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
