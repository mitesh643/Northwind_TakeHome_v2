from __future__ import annotations

import json
from pathlib import Path

from nwg_consolidation.models import AgentRecommendation, Issue


def issues_as_dict(issues: tuple[Issue, ...]) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    for issue in issues:
        if issue.issue_id in seen:
            continue
        seen.add(issue.issue_id)
        source = issue.source.file
        if issue.source.row is not None:
            source = f"{source}:{issue.source.row}"
        if issue.source.record_id:
            source = f"{source}#{issue.source.record_id}"
        result.append(
            {
                "issue_id": issue.issue_id,
                "classification": issue.classification,
                "amount": str(issue.amount) if issue.amount is not None else None,
                "currency": issue.currency,
                "source": source,
                "message": issue.message,
            }
        )
    result.sort(key=lambda item: item["issue_id"])
    return result


def write_issues(output_dir: Path, issues: tuple[Issue, ...]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "issues.json"
    path.write_text(
        json.dumps(issues_as_dict(issues), indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def write_agent_transcript(
    output_dir: Path,
    *,
    mode: str,
    provider: str,
    model: str,
    recommendations: tuple[AgentRecommendation, ...],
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
        "security": {
            "source_text_treated_as_untrusted": True,
            "financial_postings_authorized": False,
            "source_files_modified": False,
        },
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path
