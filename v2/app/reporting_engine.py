"""Daily, Weekly & Monthly Comprehensive Action & Q&A Audit Reports.

Generates structured JSON, Markdown, and HTML reports with:
- Executive KPIs
- Portal & Account Activity
- Form Navigation & Application Q&A Audit Recap
- Continuous Improvement & Learning Log
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.credential_store import redact_secrets
from app.models import (
    Application,
    ApplicationQuestionAudit,
    Job,
    PipelineEvent,
    PipelineStage,
    PortalAccountEvent,
    ReviewTask,
    SubmissionEvidence,
)

logger = logging.getLogger(__name__)

_QA_ANSWER_DISPLAY_LIMIT = 120


def compute_autonomy_metrics(
    *,
    confirmed_without_human: int,
    eligible_due: int,
    human_assisted: int = 0,
    uncertain: int = 0,
    blocked_or_handoff: int = 0,
) -> dict[str, Any]:
    """Compute the blueprint Section 7 application autonomy rate.

    A period with zero eligible journeys due is reported as ``untested``.
    Blocked, abandoned, uncertain, and human-assisted journeys stay in the denominator.
    """
    denom = max(0, int(eligible_due))
    num = max(0, int(confirmed_without_human))
    if denom == 0:
        return {
            "status": "untested",
            "rate_pct": None,
            "completed_without_human": num,
            "eligible_due": 0,
            "human_assisted": max(0, int(human_assisted)),
            "uncertain": max(0, int(uncertain)),
            "blocked_or_handoff": max(0, int(blocked_or_handoff)),
        }
    rate_pct = round((min(num, denom) / denom) * 100.0, 2)
    return {
        "status": "measured",
        "rate_pct": rate_pct,
        "completed_without_human": num,
        "eligible_due": denom,
        "human_assisted": max(0, int(human_assisted)),
        "uncertain": max(0, int(uncertain)),
        "blocked_or_handoff": max(0, int(blocked_or_handoff)),
    }


def _format_qa_answer(value: str | None, limit: int = _QA_ANSWER_DISPLAY_LIMIT) -> str:
    """Redact secrets and cleanly truncate a Q&A answer for Markdown display."""
    redacted = redact_secrets(value or "")
    cleaned = " ".join(redacted.split())
    if len(cleaned) > limit:
        cleaned = cleaned[: max(0, limit - 1)].rstrip() + "…"
    return cleaned


# ------------------------------------------------------------ data structures


@dataclass(frozen=True, slots=True)
class QAEntry:
    """Single question-answer audit entry."""
    application_id: str
    job_id: str
    job_title: str
    company: str
    question_key: str
    question_label: str
    answer_value: str
    answer_source: str  # vault|knowledge_book|llm|policy
    truth_guard_verdict: str  # pass|fail|warning
    dom_verified: bool


@dataclass(frozen=True, slots=True)
class ApplicationQASummary:
    """Q&A summary for one application."""
    application_id: str
    job_id: str
    job_title: str
    company: str
    platform: str
    resume_ats_keyword_match_delta: float
    cover_letter_attached: bool
    qa_entries: list[QAEntry]


@dataclass(frozen=True, slots=True)
class ImprovementLogEntry:
    """Continuous improvement log entry."""
    timestamp: datetime
    event_type: str  # failure_clustered, patch_synthesized, benchmark_run, champion_promoted
    details: str
    adapter: str | None = None


@dataclass(frozen=True, slots=True)
class PeriodReport:
    """Complete period report."""
    period: str  # daily|weekly|monthly
    start_date: str
    end_date: str
    generated_at: str
    timezone: str

    # Executive KPIs
    jobs_discovered: int
    jobs_shortlisted: int
    jobs_vetoed: int
    veto_reasons: dict[str, int]
    dry_runs_completed: int
    live_applications_submitted: int
    submissions_confirmed: int
    submissions_uncertain: int
    duplicates_blocked: int
    follow_ups_scheduled: int
    follow_ups_dispatched: int
    active_review_tasks: int
    active_handoff_items: int

    # Portal & Account Activity
    portals_navigated: list[str]
    sessions_reused: int
    new_accounts_created: int  # credential ref IDs only
    mfa_captcha_handoffs: int

    # Form Navigation & Q&A Audit
    application_qa_summaries: list[ApplicationQASummary]

    # Continuous Improvement & Learning Log
    failure_clusters_detected: int
    patches_synthesized: int
    tournament_results: list[dict[str, Any]]
    promoted_champions: list[str]
    unresolved_question_gaps: list[str]
    autonomy_metrics: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------ report generator


class ReportGenerator:
    """Generates comprehensive period reports."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def _get_period_bounds(self, period: str, now: datetime | None = None) -> tuple[datetime, datetime]:
        """Get start and end bounds for a period."""
        current = now or datetime.now(UTC)
        local_tz = current.astimezone()  # Use system timezone

        if period == "daily":
            start = local_tz.replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(days=1)
        elif period == "weekly":
            # ISO week: Monday start
            start = local_tz - timedelta(days=local_tz.weekday())
            start = start.replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(weeks=1)
        elif period == "monthly":
            start = local_tz.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            # First day of next month
            if start.month == 12:
                end = start.replace(year=start.year + 1, month=1)
            else:
                end = start.replace(month=start.month + 1)
        else:
            raise ValueError(f"Unknown period: {period}")

        return start.astimezone(UTC), end.astimezone(UTC)

    def _get_veto_reasons(self, start: datetime, end: datetime) -> dict[str, int]:
        """Get veto reasons for jobs rejected in period."""
        reasons: dict[str, int] = {}
        events = self.db.execute(select(PipelineEvent).where(
            PipelineEvent.to_stage == PipelineStage.rejected.value,
            PipelineEvent.created_at >= start,
            PipelineEvent.created_at < end,
        )).scalars().all()

        for event in events:
            if event.payload_json:
                try:
                    payload = json.loads(event.payload_json)
                    reason = payload.get("veto_reason", "unknown")
                    reasons[reason] = reasons.get(reason, 0) + 1
                except json.JSONDecodeError:
                    reasons["unknown"] = reasons.get("unknown", 0) + 1
            else:
                reasons["unknown"] = reasons.get("unknown", 0) + 1

        return reasons

    def _get_portal_activity(self, start: datetime, end: datetime) -> tuple[list[str], int, int, int]:
        """Get portal navigation stats."""
        # Portals from applications submitted
        apps = self.db.execute(select(Application).where(
            Application.updated_at >= start,
            Application.updated_at < end,
            Application.adapter_name.is_not(None),
        )).scalars().all()

        portals = list({app.adapter_name for app in apps if app.adapter_name})

        # New accounts created (from action_queue auth events and v9 audit trail)
        auth_events = self.db.execute(select(PipelineEvent).where(
            PipelineEvent.created_at >= start,
            PipelineEvent.created_at < end,
            PipelineEvent.message.like("%account created%"),
        )).scalars().all()
        new_accounts = len(auth_events)

        # MFA/CAPTCHA handoffs
        handoff_events = self.db.execute(select(PipelineEvent).where(
            PipelineEvent.created_at >= start,
            PipelineEvent.created_at < end,
            PipelineEvent.message.like("%mfa%"),
        )).scalars().all()
        handoffs = len(handoff_events)

        # v9 portal account lifecycle events
        portal_events = self.db.execute(select(PortalAccountEvent).where(
            PortalAccountEvent.created_at >= start,
            PortalAccountEvent.created_at < end,
        )).scalars().all()
        sessions_reused = sum(1 for event in portal_events if event.action == "reused_session")
        new_accounts += sum(1 for event in portal_events if event.action == "account_created")
        handoffs += sum(1 for event in portal_events if event.action == "handoff_required")

        return portals, sessions_reused, new_accounts, handoffs

    def _get_application_qa_summaries(self, start: datetime, end: datetime) -> list[ApplicationQASummary]:
        """Get Q&A audit summaries for applications in period."""
        summaries = []

        # v9 per-question audit rows in period, grouped by (application_id, job_id).
        audits = self.db.execute(select(ApplicationQuestionAudit).where(
            ApplicationQuestionAudit.created_at >= start,
            ApplicationQuestionAudit.created_at < end,
        ).order_by(ApplicationQuestionAudit.created_at.asc())).scalars().all()
        audits_by_app: dict[str, list[ApplicationQuestionAudit]] = {}
        for audit in audits:
            app_id = audit.application_id
            if not app_id:
                linked_app = self.db.execute(
                    select(Application).where(Application.job_id == audit.job_id)
                ).scalar_one_or_none()
                if linked_app is not None:
                    app_id = linked_app.id
            if not app_id:
                continue
            audits_by_app.setdefault(app_id, []).append(audit)

        apps = self.db.execute(select(Application).where(
            Application.updated_at >= start,
            Application.updated_at < end,
            Application.stage.in_([
                PipelineStage.submitted.value,
                PipelineStage.confirmed.value,
                PipelineStage.form_filled.value,
                PipelineStage.ready_to_apply.value,
            ]),
        )).scalars().all()
        apps_by_id = {app.id: app for app in apps}
        for app_id in audits_by_app:
            if app_id not in apps_by_id:
                linked = self.db.get(Application, app_id)
                if linked is not None:
                    apps_by_id[linked.id] = linked

        for app in apps_by_id.values():
            job = self.db.get(Job, app.job_id)
            if not job:
                continue

            # Build QA entries from v9 audit rows; fall back to pipeline events
            # only when this application has no ApplicationQuestionAudit rows.
            qa_entries: list[QAEntry] = []
            if app.id in audits_by_app:
                for audit in audits_by_app[app.id]:
                    qa_entries.append(QAEntry(
                        application_id=app.id,
                        job_id=job.id,
                        job_title=job.title,
                        company=job.company,
                        question_key=audit.field_key,
                        question_label=audit.question_label,
                        answer_value=audit.answer_value or "",
                        answer_source=audit.answer_source or "unknown",
                        truth_guard_verdict=audit.truth_guard_status or "unknown",
                        dom_verified=bool(audit.dom_verified),
                    ))
            else:
                has_audit_rows = self.db.execute(
                    select(ApplicationQuestionAudit.id)
                    .where(ApplicationQuestionAudit.application_id == app.id)
                    .limit(1)
                ).first() is not None
                if not has_audit_rows:
                    form_events = self.db.execute(select(PipelineEvent).where(
                        PipelineEvent.job_id == job.id,
                        PipelineEvent.created_at >= start,
                        PipelineEvent.created_at < end,
                        PipelineEvent.message.like("%fill%") | PipelineEvent.message.like("%answer%"),
                    )).scalars().all()

                    for event in form_events:
                        if event.payload_json:
                            try:
                                payload = json.loads(event.payload_json)
                                qa_entries.append(QAEntry(
                                    application_id=app.id,
                                    job_id=job.id,
                                    job_title=job.title,
                                    company=job.company,
                                    question_key=payload.get("question_key", ""),
                                    question_label=payload.get("question_label", ""),
                                    answer_value=payload.get("answer_value", ""),
                                    answer_source=payload.get("answer_source", "unknown"),
                                    truth_guard_verdict=payload.get("truth_guard_verdict", "unknown"),
                                    dom_verified=payload.get("dom_verified", False),
                                ))
                            except json.JSONDecodeError:
                                pass

            # Calculate resume ATS keyword match delta (placeholder)
            ats_delta = 0.0
            if app.tailored_resume_path:
                ats_delta = 0.15  # Placeholder

            summaries.append(ApplicationQASummary(
                application_id=app.id,
                job_id=job.id,
                job_title=job.title,
                company=job.company,
                platform=job.platform or "unknown",
                resume_ats_keyword_match_delta=ats_delta,
                cover_letter_attached=bool(app.cover_letter_path),
                qa_entries=qa_entries,
            ))

        return summaries

    def _get_improvement_log(self, start: datetime, end: datetime) -> tuple[int, int, list[dict], list[str], list[str]]:
        """Get continuous improvement metrics."""
        # Failure clusters
        clusters = self.db.execute(select(func.count()).select_from(
            self.db.query(PipelineEvent).where(
                PipelineEvent.created_at >= start,
                PipelineEvent.created_at < end,
                PipelineEvent.message.like("%cluster%"),
            ).subquery()
        )).scalar()

        # Patches synthesized / tournament results
        # These would come from improvement_kernel tables
        tournament_results = []
        promoted = []

        # Unresolved question gaps (from review_tasks with answer_gap reason)
        gap_tasks = self.db.execute(select(ReviewTask).where(
            ReviewTask.reason_code.like("%answer_gap%"),
            ReviewTask.created_at >= start,
            ReviewTask.created_at < end,
        )).scalars().all()
        gaps = [t.detail[:200] for t in gap_tasks[:10]]

        return clusters or 0, 0, tournament_results, promoted, gaps

    def generate(self, period: str = "daily", now: datetime | None = None) -> PeriodReport:
        """Generate a complete period report."""
        current = now or datetime.now(UTC)
        start, end = self._get_period_bounds(period, current)

        # Executive KPIs
        jobs_discovered = self.db.execute(select(func.count(Job.id)).where(
            Job.discovered_at >= start,
            Job.discovered_at < end,
        )).scalar() or 0

        jobs_shortlisted = self.db.execute(select(func.count(Job.id)).where(
            Job.stage.in_([PipelineStage.shortlisted.value, PipelineStage.approved.value, PipelineStage.ready_to_apply.value]),
            Job.updated_at >= start,
            Job.updated_at < end,
        )).scalar() or 0

        jobs_vetoed = self.db.execute(select(func.count(Job.id)).where(
            Job.stage == PipelineStage.rejected.value,
            Job.updated_at >= start,
            Job.updated_at < end,
        )).scalar() or 0

        veto_reasons = self._get_veto_reasons(start, end)

        dry_runs_completed = self.db.execute(select(func.count(SubmissionEvidence.id)).where(
            SubmissionEvidence.kind == "dry_run",
            SubmissionEvidence.created_at >= start,
            SubmissionEvidence.created_at < end,
        )).scalar() or 0

        live_submitted = self.db.execute(select(func.count(Application.id)).where(
            Application.stage.in_([PipelineStage.submitted.value, PipelineStage.confirmed.value]),
            Application.updated_at >= start,
            Application.updated_at < end,
            Application.mode == "live",
        )).scalar() or 0

        submissions_confirmed = self.db.execute(select(func.count(Application.id)).where(
            Application.stage == PipelineStage.confirmed.value,
            Application.updated_at >= start,
            Application.updated_at < end,
        )).scalar() or 0

        submissions_uncertain = self.db.execute(select(func.count(Application.id)).where(
            Application.stage == PipelineStage.submission_uncertain.value,
            Application.updated_at >= start,
            Application.updated_at < end,
        )).scalar() or 0

        # Duplicates blocked
        dup_events = self.db.execute(select(PipelineEvent).where(
            PipelineEvent.created_at >= start,
            PipelineEvent.created_at < end,
            PipelineEvent.message.like("%duplicate%"),
        )).scalars().all()
        duplicates_blocked = len(dup_events)

        # Follow-ups
        follow_up_events = self.db.execute(select(PipelineEvent).where(
            PipelineEvent.created_at >= start,
            PipelineEvent.created_at < end,
            PipelineEvent.message.like("%follow-up%"),
        )).scalars().all()
        follow_ups_scheduled = len([e for e in follow_up_events if "scheduled" in e.message.lower()])
        follow_ups_dispatched = len([e for e in follow_up_events if "dispatched" in e.message.lower()])

        # Active review/handoff
        active_review_tasks = self.db.execute(select(func.count(ReviewTask.id)).where(
            ReviewTask.status == "open",
        )).scalar() or 0

        active_handoff_items = self.db.execute(select(func.count()).select_from(
            self.db.query(PipelineEvent).where(
                PipelineEvent.message.like("%handoff%"),
                PipelineEvent.created_at >= start,
                PipelineEvent.created_at < end,
            ).subquery()
        )).scalar() or 0

        # Portal activity
        portals, sessions_reused, new_accounts, handoffs = self._get_portal_activity(start, end)

        # Q&A summaries
        qa_summaries = self._get_application_qa_summaries(start, end)

        # Improvement log
        clusters_detected, patches, tournament_results, promoted, gaps = self._get_improvement_log(start, end)
        eligible_due = submissions_confirmed + submissions_uncertain + active_handoff_items
        completed_without_human = max(0, submissions_confirmed - handoffs)
        autonomy_metrics = compute_autonomy_metrics(
            confirmed_without_human=completed_without_human,
            eligible_due=eligible_due,
            human_assisted=handoffs,
            uncertain=submissions_uncertain,
            blocked_or_handoff=active_handoff_items,
        )

        return PeriodReport(
            period=period,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            generated_at=current.isoformat(),
            timezone=self.settings.timezone,
            jobs_discovered=jobs_discovered,
            jobs_shortlisted=jobs_shortlisted,
            jobs_vetoed=jobs_vetoed,
            veto_reasons=veto_reasons,
            dry_runs_completed=dry_runs_completed,
            live_applications_submitted=live_submitted,
            submissions_confirmed=submissions_confirmed,
            submissions_uncertain=submissions_uncertain,
            duplicates_blocked=duplicates_blocked,
            follow_ups_scheduled=follow_ups_scheduled,
            follow_ups_dispatched=follow_ups_dispatched,
            active_review_tasks=active_review_tasks,
            active_handoff_items=active_handoff_items,
            portals_navigated=portals,
            sessions_reused=sessions_reused,
            new_accounts_created=new_accounts,
            mfa_captcha_handoffs=handoffs,
            application_qa_summaries=qa_summaries,
            failure_clusters_detected=clusters_detected,
            patches_synthesized=patches,
            tournament_results=tournament_results,
            promoted_champions=promoted,
            unresolved_question_gaps=gaps,
            autonomy_metrics=autonomy_metrics,
        )

    def to_json(self, report: PeriodReport) -> str:
        """Convert report to JSON string."""
        def _default(value: Any) -> Any:
            if is_dataclass(value) and not isinstance(value, type):
                return asdict(value)
            if isinstance(value, datetime):
                return value.isoformat()
            return str(value)

        return json.dumps(asdict(report), default=_default, indent=2)

    def to_markdown(self, report: PeriodReport) -> str:
        """Convert report to Markdown string."""
        lines = [
            f"# HunterXJob {report.period.capitalize()} Report",
            f"**Period:** {report.start_date} to {report.end_date} ({report.timezone})",
            f"**Generated:** {report.generated_at}",
            "",
            "## Executive KPIs",
            f"- **Jobs Discovered:** {report.jobs_discovered}",
            f"- **Jobs Shortlisted:** {report.jobs_shortlisted}",
            f"- **Jobs Vetoed:** {report.jobs_vetoed}",
        ]

        if report.veto_reasons:
            lines.append("  - **Veto Reasons:**")
            for reason, count in report.veto_reasons.items():
                lines.append(f"    - {reason}: {count}")

        lines.extend([
            f"- **Dry Runs Completed:** {report.dry_runs_completed}",
            f"- **Live Applications Submitted:** {report.live_applications_submitted}",
            f"- **Submissions Confirmed:** {report.submissions_confirmed}",
            f"- **Submissions Uncertain:** {report.submissions_uncertain}",
            f"- **Duplicates Blocked:** {report.duplicates_blocked}",
            f"- **Follow-ups Scheduled:** {report.follow_ups_scheduled}",
            f"- **Follow-ups Dispatched:** {report.follow_ups_dispatched}",
            f"- **Active Review Tasks:** {report.active_review_tasks}",
            f"- **Active Handoff Items:** {report.active_handoff_items}",
            (
                f"- **Application Autonomy Rate:** untested (0 eligible due)"
                if report.autonomy_metrics.get("status") != "measured"
                else (
                    f"- **Application Autonomy Rate:** {report.autonomy_metrics['rate_pct']:.2f}% "
                    f"({report.autonomy_metrics['completed_without_human']}/{report.autonomy_metrics['eligible_due']} eligible due)"
                )
            ),
            "",
            "## Portal & Account Activity",
            f"- **Portals Navigated:** {', '.join(report.portals_navigated) if report.portals_navigated else 'none'}",
            f"- **Sessions Reused:** {report.sessions_reused}",
            f"- **New Accounts Created:** {report.new_accounts_created} (credential refs only)",
            f"- **MFA/CAPTCHA Handoffs:** {report.mfa_captcha_handoffs}",
            "",
            "## Form Navigation & Application Q&A Audit Recap",
        ])

        for qa in report.application_qa_summaries:
            lines.extend([
                f"### {qa.company} - {qa.job_title} ({qa.platform})",
                f"- **Application ID:** {qa.application_id}",
                f"- **Resume ATS Keyword Match Delta:** {qa.resume_ats_keyword_match_delta:.1%}",
                f"- **Cover Letter Attached:** {'Yes' if qa.cover_letter_attached else 'No'}",
                f"- **Q&A Entries:** {len(qa.qa_entries)}",
            ])

            for entry in qa.qa_entries[:5]:  # Show first 5
                answer_display = _format_qa_answer(entry.answer_value) or "(empty)"
                lines.append(
                    f"  - **{entry.question_label}** (`{entry.question_key}`): "
                    f"Answer: {answer_display} | {entry.answer_source} | "
                    f"{entry.truth_guard_verdict} | DOM: {'✓' if entry.dom_verified else '✗'}"
                )

            if len(qa.qa_entries) > 5:
                lines.append(f"  - ... and {len(qa.qa_entries) - 5} more entries")

        if not report.application_qa_summaries:
            lines.append("No applications with Q&A data in this period.")

        lines.extend([
            "",
            "## Continuous Improvement & Learning Log",
            f"- **Failure Clusters Detected:** {report.failure_clusters_detected}",
            f"- **Patches Synthesized:** {report.patches_synthesized}",
            f"- **Champions Promoted:** {', '.join(report.promoted_champions) if report.promoted_champions else 'none'}",
        ])

        if report.tournament_results:
            lines.append("- **Tournament Results:**")
            for tr in report.tournament_results:
                lines.append(f"  - {tr.get('candidate', 'unknown')}: {tr.get('decision', 'unknown')} (Δ={tr.get('mean_delta', 0):.3f})")

        if report.unresolved_question_gaps:
            lines.append("- **Unresolved Question Gaps (add to Answer Vault):**")
            for gap in report.unresolved_question_gaps[:10]:
                lines.append(f"  - {gap}")

        return "\n".join(lines)

    def to_html(self, report: PeriodReport) -> str:
        """Convert report to self-contained HTML string."""
        md = self.to_markdown(report)
        # Simple markdown to HTML conversion
        html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>HunterXJob {report.period.capitalize()} Report</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; line-height: 1.6; }}
        h1 {{ color: #1a1a1a; border-bottom: 2px solid #007acc; padding-bottom: 0.5rem; }}
        h2 {{ color: #2c3e50; margin-top: 2rem; }}
        h3 {{ color: #34495e; }}
        code {{ background: #f4f4f4; padding: 0.2em 0.4em; border-radius: 3px; }}
        pre {{ background: #f8f8f8; padding: 1rem; border-radius: 5px; overflow-x: auto; }}
        table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; }}
        th, td {{ border: 1px solid #ddd; padding: 0.5rem; text-align: left; }}
        th {{ background: #f0f0f0; }}
        .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 1rem; margin: 1rem 0; }}
        .kpi-card {{ background: #f8f9fa; border: 1px solid #dee2e6; border-radius: 8px; padding: 1rem; }}
        .kpi-value {{ font-size: 2rem; font-weight: bold; color: #007acc; }}
        .kpi-label {{ font-size: 0.9rem; color: #6c757d; }}
    </style>
</head>
<body>
"""
        # Convert markdown to basic HTML
        for line in md.split("\n"):
            if line.startswith("# "):
                html += f"<h1>{line[2:]}</h1>\n"
            elif line.startswith("## "):
                html += f"<h2>{line[3:]}</h2>\n"
            elif line.startswith("### "):
                html += f"<h3>{line[4:]}</h3>\n"
            elif line.startswith("- **") and ":" in line:
                # Bold label with value
                parts = line[2:].split(":", 1)
                html += f"<p><strong>{parts[0].strip()}:</strong> {parts[1].strip()}</p>\n"
            elif line.startswith("- "):
                html += f"<li>{line[2:]}</li>\n"
            elif line.strip() == "":
                html += "<br>\n"
            else:
                html += f"<p>{line}</p>\n"

        html += """
</body>
</html>
"""
        return html

    def save_report(self, report: PeriodReport, output_dir: Path, formats: list[str] | None = None) -> dict[str, Path]:
        """Save report in specified formats."""
        formats = formats or ["json", "md", "html"]
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        date_str = report.start_date[:10]  # YYYY-MM-DD
        saved = {}

        if "json" in formats:
            path = output_dir / f"{date_str}.json"
            path.write_text(self.to_json(report), encoding="utf-8")
            saved["json"] = path

        if "md" in formats:
            path = output_dir / f"{date_str}.md"
            path.write_text(self.to_markdown(report), encoding="utf-8")
            saved["md"] = path

        if "html" in formats:
            path = output_dir / f"{date_str}.html"
            path.write_text(self.to_html(report), encoding="utf-8")
            saved["html"] = path

        return saved


def period_report(db: Session, settings: Settings, period: str = "daily") -> dict[str, Any]:
    """Backward-compatible function for mobile app."""
    generator = ReportGenerator(db, settings)
    report = generator.generate(period=period)
    return json.loads(generator.to_json(report))
