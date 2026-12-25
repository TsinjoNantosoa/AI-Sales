"""Lead scoring — mirrors frontend lib/score.ts."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LeadStatus, LeadTemperature
from app.models.lead import Lead, LeadScore, LeadScoreHistory
from app.schemas.lead import ScoreBreakdownOut
from app.services.scoring_thresholds import (
    ScoringThresholds,
    default_scoring_thresholds,
    temperature_from_score,
)

__all__ = [
    "LeadScoringService",
    "advance_status",
    "compute_lead_score",
    "parse_budget_range",
    "temperature_from_score",
    "ScoringThresholds",
    "default_scoring_thresholds",
]

# "Not defined yet" in the public form, "I don't know" in the chat: this is not an answer.
NO_ANSWER = re.compile(
    r"(not (defined|decided|sure)|i['’]?m not sure|(i )?(don['’]?t|do not) know|no idea"
    r"|(je )?(ne )?sais pas|pas (encore )?(d[ée]fini|d[ée]cid[ée]|s[ûu]re?)|aucune id[ée]e)"
    r"( yet| encore)?[ .!…]*"
)


def compute_lead_score(
    lead: Lead | dict[str, Any],
    thresholds: ScoringThresholds | None = None,
) -> dict[str, Any]:
    """Compute score breakdown matching frontend computeLeadScore.

    A question without an answer gives no points: a lead gets warmer with what is known.
    """

    def g(key: str, default: Any = None) -> Any:
        if isinstance(lead, dict):
            return lead.get(key, default)
        return getattr(lead, key, default)

    def answer(key: str) -> str:
        text = (g(key) or "").strip().lower()
        return "" if NO_ANSWER.fullmatch(text) else text

    budget_fit = 0
    budget_max = g("budget_max")
    budget_min = g("budget_min")
    if budget_max and budget_max >= 10000:
        budget_fit = 25
    elif budget_max and budget_max >= 5000:
        budget_fit = 20
    elif budget_max and budget_max >= 3000:
        budget_fit = 15
    elif budget_min and budget_min >= 1000:
        budget_fit = 12
    elif budget_max or budget_min:
        budget_fit = 10

    urgency = 0
    timeline = answer("timeline")
    if "immediately" in timeline:
        urgency = 20
    elif "30" in timeline:
        urgency = 16
    elif "3 month" in timeline and "more than" not in timeline:
        urgency = 10
    elif timeline:
        urgency = 8

    service_fit = 0
    interest = answer("service_interest")
    # Whole words: "maintenance" or "email" must not count as "AI"
    if "automation" in interest or re.search(r"\b(ai|ia|rag)\b", interest):
        service_fit = 18
    elif interest:
        service_fit = 14

    decision_authority = 0
    auth = answer("decision_authority")
    if "team" in auth:
        decision_authority = 10
    elif re.search(r"\b(no|not|don['’]?t|cannot|can['’]?t|non|pas)\b", auth):
        decision_authority = 8
    elif re.search(r"\byes\b|\boui\b|decide|décide|decision[- ]maker|décideur", auth):
        decision_authority = 15
    elif auth:
        decision_authority = 8

    company_size_score = 0
    size = answer("company_size")
    if "500" in size or "201" in size:
        company_size_score = 12
    elif "51" in size or "11" in size:
        company_size_score = 10
    elif size:
        company_size_score = 8

    profile_completeness = 0
    if g("first_name"):
        profile_completeness += 2
    if g("last_name"):
        profile_completeness += 2
    if g("email"):
        profile_completeness += 2
    if g("company_name"):
        profile_completeness += 2
    if g("phone"):
        profile_completeness += 1
    need = g("need_description") or ""
    if need and len(need) > 20:
        profile_completeness += 3
    if g("country"):
        profile_completeness += 1
    if g("service_interest"):
        profile_completeness += 2
    profile_completeness = min(profile_completeness, 15)

    total = min(
        100,
        budget_fit
        + urgency
        + service_fit
        + decision_authority
        + company_size_score
        + profile_completeness,
    )

    reasoning: list[str] = []
    if budget_fit >= 20:
        reasoning.append("Strong budget fit")
    if urgency >= 16:
        reasoning.append("High urgency timeline")
    if service_fit >= 18:
        reasoning.append("Service interest aligns with AI/automation")
    if decision_authority >= 15:
        reasoning.append("Decision maker identified")

    temperature = temperature_from_score(total, thresholds)
    recommended = "Prioritize outreach" if temperature == LeadTemperature.HOT else "Nurture"

    return {
        "budget_fit": budget_fit,
        "urgency": urgency,
        "service_fit": service_fit,
        "decision_authority": decision_authority,
        "company_size": company_size_score,
        "profile_completeness": profile_completeness,
        "total": total,
        "temperature": temperature,
        "recommended_action": recommended,
        "reasoning": reasoning,
    }


# A lead past these stages is handled by a salesperson: the chat must not move it back.
_AUTOMATIC_STAGES = {
    LeadStatus.NEW,
    LeadStatus.CONTACTED,
    LeadStatus.QUALIFYING,
    LeadStatus.QUALIFIED,
}


def advance_status(lead: Lead, thresholds: ScoringThresholds) -> None:
    """Move an early-stage lead along the pipeline according to its score."""
    if lead.status not in _AUTOMATIC_STAGES:
        return
    score = int(lead.score or 0)
    if score >= thresholds.auto_qualify_at:
        lead.status = LeadStatus.QUALIFIED
    elif score >= thresholds.warm_threshold:
        lead.status = LeadStatus.QUALIFYING
    elif lead.status == LeadStatus.NEW:
        lead.status = LeadStatus.CONTACTED


def parse_budget_range(label: str) -> dict[str, float]:
    if "More than $10,000" in label:
        return {"budget_min": 10000, "budget_max": 25000, "estimated_value": 15000}
    if "Less than $1,000" in label:
        return {"budget_min": 0, "budget_max": 1000, "estimated_value": 800}
    # A range is recognised by its lower bound: "$1,000 – $3,000" also contains "$3,000"
    lower_bound = label.strip()
    if lower_bound.startswith("$5,000"):
        return {"budget_min": 5000, "budget_max": 10000, "estimated_value": 7500}
    if lower_bound.startswith("$3,000"):
        return {"budget_min": 3000, "budget_max": 5000, "estimated_value": 4000}
    if lower_bound.startswith("$1,000"):
        return {"budget_min": 1000, "budget_max": 3000, "estimated_value": 2000}
    return {}


class LeadScoringService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def breakdown(self, lead: Lead, thresholds: ScoringThresholds | None = None) -> ScoreBreakdownOut:
        data = compute_lead_score(lead, thresholds)
        return ScoreBreakdownOut(**data)

    async def score_and_persist(
        self,
        lead: Lead,
        *,
        user_id: uuid.UUID | None = None,
        reason: str | None = None,
        calculated_by: str = "system",
        thresholds: ScoringThresholds | None = None,
    ) -> tuple[Lead, dict[str, Any]]:
        if thresholds is None:
            from app.services.scoring_thresholds import get_scoring_thresholds

            thresholds = await get_scoring_thresholds(self.db)
        data = compute_lead_score(lead, thresholds)
        previous = lead.score or 0
        new_score = int(data["total"])
        lead.score = new_score
        lead.temperature = data["temperature"]

        score_row = LeadScore(
            lead_id=lead.id,
            total_score=new_score,
            budget_score=data["budget_fit"],
            urgency_score=data["urgency"],
            service_fit_score=data["service_fit"],
            decision_authority_score=data["decision_authority"],
            company_size_score=data["company_size"],
            profile_completeness_score=data["profile_completeness"],
            reasoning_json={"reasoning": data["reasoning"], "recommended_action": data["recommended_action"]},
            calculated_by=calculated_by,
        )
        self.db.add(score_row)
        self.db.add(
            LeadScoreHistory(
                lead_id=lead.id,
                previous_score=previous,
                new_score=new_score,
                reason=reason or "Score recalculated",
                changed_by_user_id=user_id,
                changed_by_system=user_id is None,
            )
        )
        await self.db.flush()
        return lead, data
