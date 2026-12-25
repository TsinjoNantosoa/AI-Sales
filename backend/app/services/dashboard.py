"""Dashboard and analytics aggregates."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import CurrentUser
from app.core.enums import (
    AppointmentStatus,
    ConversationStatus,
    LeadStatus,
    LeadTemperature,
    MessageSender,
)
from app.core.permissions import can_access_all_leads
from app.models.activity import Activity
from app.models.appointment import Appointment
from app.models.conversation import Conversation, Message
from app.models.lead import Lead
from app.models.user import User
from app.models.workflow import Workflow, WorkflowExecution
from app.schemas.dashboard import (
    ActivityOut,
    AiPerformance,
    AnalyticsData,
    AutomationPerformanceMetric,
    DashboardChanges,
    DashboardOverview,
    LeadTrendPoint,
    PipelineMetric,
    PipelineStage,
    SourceData,
    SourceMetric,
    TeamPerformanceMetric,
)
from app.services.activity import activity_to_out
from app.utils import utcnow

PIPELINE_STATUSES = [
    LeadStatus.NEW,
    LeadStatus.CONTACTED,
    LeadStatus.QUALIFYING,
    LeadStatus.QUALIFIED,
    LeadStatus.MEETING_SCHEDULED,
    LeadStatus.PROPOSAL_SENT,
    LeadStatus.NEGOTIATION,
    LeadStatus.WON,
    LeadStatus.LOST,
]


TREND_PERIOD = timedelta(days=30)
TREND_DAYS = 30

# Won and later stages have been qualified too
QUALIFIED_STATUSES = {
    LeadStatus.QUALIFIED,
    LeadStatus.MEETING_SCHEDULED,
    LeadStatus.PROPOSAL_SENT,
    LeadStatus.NEGOTIATION,
    LeadStatus.WON,
}


@dataclass(frozen=True, slots=True)
class LeadTotals:
    total: int
    new: int
    qualified: int
    hot: int
    conversion_rate: float
    pipeline_value: float


def _lead_totals(leads: list[Lead]) -> LeadTotals:
    wins = sum(1 for lead in leads if lead.status == LeadStatus.WON)
    return LeadTotals(
        total=len(leads),
        new=sum(1 for lead in leads if lead.status == LeadStatus.NEW),
        qualified=sum(1 for lead in leads if lead.status in QUALIFIED_STATUSES),
        hot=sum(1 for lead in leads if lead.temperature == LeadTemperature.HOT),
        conversion_rate=round(wins / len(leads) * 100, 1) if leads else 0.0,
        pipeline_value=sum(
            lead.estimated_value or 0 for lead in leads if lead.status != LeadStatus.LOST
        ),
    )


def _change(current: float, previous: float) -> float | None:
    """Change in % from the previous period, or None when there is nothing to compare with."""
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def _format_seconds(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    if seconds < 60:
        return f"{max(1, round(seconds))}s"
    if seconds < 3600:
        return f"{round(seconds / 60)}m"
    return f"{round(seconds / 3600, 1):g}h"


class DashboardService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _lead_filter(self, user: CurrentUser) -> list:
        conds: list = [Lead.deleted_at.is_(None), Lead.archived_at.is_(None)]
        if not can_access_all_leads(user.role):
            conds.append(Lead.assigned_user_id == user.uuid)
        return conds

    async def overview(self, user: CurrentUser) -> DashboardOverview:
        conds = self._lead_filter(user)
        result = await self.db.execute(select(Lead).where(*conds))
        leads = list(result.scalars().all())

        aq = select(Appointment.created_at).where(
            Appointment.status != AppointmentStatus.CANCELLED
        )
        if not can_access_all_leads(user.role):
            aq = aq.where(Appointment.assigned_user_id == user.uuid)
        booked_at = list((await self.db.execute(aq)).scalars().all())

        now = utcnow()
        recent, earlier = now - TREND_PERIOD, now - 2 * TREND_PERIOD
        everything = _lead_totals(leads)
        current = _lead_totals([lead for lead in leads if lead.created_at >= recent])
        previous = _lead_totals([lead for lead in leads if earlier <= lead.created_at < recent])
        response_time = await self._first_response_seconds(user)

        return DashboardOverview(
            total_leads=everything.total,
            new_leads=everything.new,
            qualified_leads=everything.qualified,
            hot_leads=everything.hot,
            meetings_booked=len(booked_at),
            conversion_rate=everything.conversion_rate,
            pipeline_value=everything.pipeline_value,
            average_response_time_seconds=round(response_time or 0, 1),
            avg_response_time=_format_seconds(response_time),
            changes=DashboardChanges(
                total_leads=_change(current.total, previous.total),
                new_leads=_change(current.new, previous.new),
                qualified_leads=_change(current.qualified, previous.qualified),
                hot_leads=_change(current.hot, previous.hot),
                meetings_booked=_change(
                    sum(1 for d in booked_at if d >= recent),
                    sum(1 for d in booked_at if earlier <= d < recent),
                ),
                conversion_rate=_change(current.conversion_rate, previous.conversion_rate),
                pipeline_value=_change(current.pipeline_value, previous.pipeline_value),
            ),
        )

    async def _first_response_seconds(self, user: CurrentUser) -> float | None:
        """Average delay between a visitor's first message and the first answer to it."""
        asked = (
            select(Message.conversation_id, func.min(Message.created_at).label("at"))
            .where(Message.sender_type.in_([MessageSender.USER, MessageSender.LEAD]))
            .group_by(Message.conversation_id)
            .subquery()
        )
        answered = (
            select(Message.conversation_id, func.min(Message.created_at).label("at"))
            .join(asked, asked.c.conversation_id == Message.conversation_id)
            .where(
                Message.sender_type.in_([MessageSender.AI, MessageSender.AGENT]),
                Message.created_at >= asked.c.at,
            )
            .group_by(Message.conversation_id)
            .subquery()
        )
        result = await self.db.execute(
            select(func.avg(func.extract("epoch", answered.c.at - asked.c.at)))
            .select_from(asked)
            .join(answered, answered.c.conversation_id == asked.c.conversation_id)
            .join(Conversation, Conversation.id == asked.c.conversation_id)
            .join(Lead, Lead.id == Conversation.lead_id)
            .where(*self._lead_filter(user))
        )
        value = result.scalar_one_or_none()
        return None if value is None else float(value)

    async def pipeline(self, user: CurrentUser) -> list[PipelineStage]:
        conds = self._lead_filter(user)
        result = await self.db.execute(select(Lead).where(*conds))
        leads = list(result.scalars().all())
        out: list[PipelineStage] = []
        for status in PIPELINE_STATUSES:
            group = [l for l in leads if l.status == status]
            out.append(
                PipelineStage(
                    status=status,
                    count=len(group),
                    value=sum(l.estimated_value or 0 for l in group),
                )
            )
        return out

    async def sources(self, user: CurrentUser) -> list[SourceData]:
        conds = self._lead_filter(user)
        result = await self.db.execute(select(Lead).where(*conds))
        leads = list(result.scalars().all())
        counts: dict[str, int] = defaultdict(int)
        for l in leads:
            counts[l.source or "Other"] += 1
        total = sum(counts.values()) or 1
        return [
            SourceData(source=s, count=c, percentage=round((c / total) * 100))
            for s, c in sorted(counts.items(), key=lambda x: -x[1])
        ]

    async def conversions(self, user: CurrentUser) -> list[LeadTrendPoint]:
        conds = self._lead_filter(user)
        result = await self.db.execute(select(Lead).where(*conds))
        leads = list(result.scalars().all())
        by_day: dict[str, list[Lead]] = defaultdict(list)
        for l in leads:
            day = l.created_at.date().isoformat() if l.created_at else utcnow().date().isoformat()
            by_day[day].append(l)
        points: list[LeadTrendPoint] = []
        today = utcnow().date()
        for i in range(TREND_DAYS - 1, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            group = by_day.get(d, [])
            points.append(
                LeadTrendPoint(
                    date=d,
                    leads=len(group),
                    qualified=sum(
                        1
                        for l in group
                        if l.status
                        in QUALIFIED_STATUSES
                    ),
                    value=sum(l.estimated_value or 0 for l in group),
                )
            )
        return points

    async def analytics(self, user: CurrentUser) -> AnalyticsData:
        conds = self._lead_filter(user)
        leads = list((await self.db.execute(select(Lead).where(*conds))).scalars().all())
        funnel = [
            PipelineMetric(
                status=s,
                label=s.replace("_", " ").title(),
                count=sum(1 for l in leads if l.status == s),
                value=sum(l.estimated_value or 0 for l in leads if l.status == s),
            )
            for s in PIPELINE_STATUSES
        ]
        source_counts: dict[str, list[Lead]] = defaultdict(list)
        for l in leads:
            source_counts[l.source or "Other"].append(l)
        sources = []
        for src, group in source_counts.items():
            qualified = sum(
                1
                for l in group
                if l.status
                in QUALIFIED_STATUSES
            )
            wins = sum(1 for l in group if l.status == LeadStatus.WON)
            n = len(group) or 1
            sources.append(
                SourceMetric(
                    source=src,
                    count=len(group),
                    qualification_rate=round(qualified / n * 100, 1),
                    conversion_rate=round(wins / n * 100, 1),
                    pipeline_value=sum(l.estimated_value or 0 for l in group),
                )
            )

        users = list(
            (
                await self.db.execute(select(User).where(User.deleted_at.is_(None)))
            ).scalars().all()
        )
        appointments = list((await self.db.execute(select(Appointment))).scalars().all())
        team: list[TeamPerformanceMetric] = []
        for u in users:
            if u.role == "ADMIN":
                continue
            user_leads = [lead for lead in leads if lead.assigned_user_id == u.id]
            won_leads = [lead for lead in user_leads if lead.status == LeadStatus.WON]
            user_meetings = [a for a in appointments if a.assigned_user_id == u.id]
            denom = len(user_leads) or 1
            team.append(
                TeamPerformanceMetric(
                    user_id=str(u.id),
                    name=f"{u.first_name} {u.last_name}",
                    assigned_leads=len(user_leads),
                    qualified_leads=sum(
                        1
                        for lead in user_leads
                        if lead.status
                        in QUALIFIED_STATUSES
                    ),
                    meetings=len(user_meetings),
                    wins=len(won_leads),
                    conversion_rate=round(len(won_leads) / denom * 100, 1),
                    revenue=sum(lead.estimated_value or 0 for lead in won_leads),
                )
            )

        workflows = list((await self.db.execute(select(Workflow))).scalars().all())
        executions = list((await self.db.execute(select(WorkflowExecution))).scalars().all())
        automation: list[AutomationPerformanceMetric] = []
        for w in workflows:
            execs = [e for e in executions if e.workflow_id == w.id]
            success = sum(1 for e in execs if e.status == "Success")
            failed = sum(1 for e in execs if e.status == "Failed")
            n = len(execs) or 1
            durations = [e.duration_ms or 0 for e in execs]
            automation.append(
                AutomationPerformanceMetric(
                    workflow_id=str(w.id),
                    workflow_name=w.name,
                    executions=len(execs),
                    success_rate=round(success / n * 100, 1),
                    average_duration_ms=round(sum(durations) / n, 1) if execs else 0,
                    failed_executions=failed,
                    recovered_executions=0,
                )
            )

        convs = list((await self.db.execute(select(Conversation))).scalars().all())
        handoffs = sum(1 for c in convs if c.human_handoff_requested)
        ai_handled = sum(1 for c in convs if c.status == ConversationStatus.AI_HANDLED)
        return AnalyticsData(
            lead_trend=await self.conversions(user),
            funnel=funnel,
            sources=sources,
            team_performance=team,
            automation_performance=automation,
            ai_performance=AiPerformance(
                conversations_handled=ai_handled or len(convs),
                qualification_rate=round(
                    sum(1 for l in leads if l.status != LeadStatus.NEW) / (len(leads) or 1) * 100, 1
                ),
                avg_score=round(sum(l.score or 0 for l in leads) / (len(leads) or 1), 1),
                human_handoff_rate=round(handoffs / (len(convs) or 1) * 100, 1),
                appointment_rate=round(
                    sum(1 for l in leads if l.status == LeadStatus.MEETING_SCHEDULED)
                    / (len(leads) or 1)
                    * 100,
                    1,
                ),
            ),
        )

    async def activities(self, lead_id: str | None = None) -> list[ActivityOut]:
        q = select(Activity).order_by(Activity.created_at.desc()).limit(200)
        if lead_id:
            q = q.where(Activity.lead_id == lead_id)
        result = await self.db.execute(q)
        return [activity_to_out(a) for a in result.scalars().all()]
