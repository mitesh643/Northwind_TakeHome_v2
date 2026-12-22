from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import TemporaryDirectory

from nwg_consolidation.models import (
    AgentRecommendation,
    Disposition,
    Issue,
    JournalDecision,
)

_REPORTING_QUANTUM = Decimal("0.01")


def issues_as_dict(
    issues: tuple[Issue, ...],
    journal_decisions: tuple[JournalDecision, ...] = (),
) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    decisions_by_id = {
        decision.journal_id: decision
        for decision in journal_decisions
    }
    for issue in issues:
        if issue.issue_id in seen:
            continue
        seen.add(issue.issue_id)
        source = issue.source.file
        if issue.source.row is not None:
            source = f"{source}:{issue.source.row}"
        if issue.source.record_id:
            source = f"{source}#{issue.source.record_id}"
        decision = decisions_by_id.get(issue.source.record_id or "")
        if issue.blocking:
            action = "blocked"
        elif decision is not None:
            action = {
                Disposition.POST: "posted",
                Disposition.REJECT: "blocked",
                Disposition.HOLD: "held",
            }[decision.disposition]
        elif issue.classification == "supported_mapping_correction":
            action = "corrected_in_memory"
        elif issue.classification == "supported_adjustment":
            action = "included"
        else:
            action = "flagged"
        result.append(
            {
                "issue_id": issue.issue_id,
                "classification": issue.classification,
                "system_action": action,
                "amount": (
                    str(
                        issue.amount.quantize(
                            _REPORTING_QUANTUM,
                            rounding=ROUND_HALF_UP,
                        )
                    )
                    if issue.amount is not None
                    else None
                ),
                "currency": issue.currency,
                "source": source,
                "message": issue.message,
                **({"supporting_sources": [
                    s.file + (f":{s.row}" if s.row is not None else "") + (f"#{s.record_id}" if s.record_id else "")
                    for s in issue.supporting_sources
                ]} if issue.supporting_sources else {}),
                **(
                    {"journal_disposition": decision.disposition.value}
                    if decision is not None
                    else {}
                ),
            }
        )
    result.sort(key=lambda item: item["issue_id"])
    return result


def write_issues(
    output_dir: Path,
    issues: tuple[Issue, ...],
    journal_decisions: tuple[JournalDecision, ...] = (),
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "issues.json"
    # Replace the directory entry instead of writing through an existing
    # file/link. A blocked rerun must not damage its source evidence.
    with TemporaryDirectory(prefix=".issues-", dir=output_dir) as temporary:
        stage = Path(temporary) / path.name
        stage.write_text(
            json.dumps(issues_as_dict(issues, journal_decisions), indent=2) + "\n",
            encoding="utf-8",
        )
        stage.replace(path)
    return path


def write_agent_transcript(
    output_dir: Path,
    *,
    mode: str,
    provider: str,
    model: str,
    recommendations: tuple[AgentRecommendation, ...],
    advisories: dict | None = None,
) -> Path:
    transcript_dir = output_dir / "transcripts"
    transcript_dir.mkdir(parents=True, exist_ok=True)
    path = transcript_dir / "phase3_agent.json"
    payload = {
        "mode": mode,
        "provider": provider,
        "model": model if mode == "live" else None,
        "recommendations": [
            {
                "subject": recommendation.subject,
                "disposition": recommendation.disposition,
                "rationale": recommendation.rationale,
                "evidence_refs": list(recommendation.evidence_refs),
            }
            for recommendation in recommendations
        ],
        "advisories": advisories or {},
        "advisory_notice": "Unverified suggestions only; not used in accounting or validation.",
        "security": {
            "source_text_treated_as_untrusted": True,
            "financial_postings_authorized": False,
            "source_files_modified": False,
        },
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path
