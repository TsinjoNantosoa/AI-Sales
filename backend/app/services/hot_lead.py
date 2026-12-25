"""One place that reacts when a lead becomes HOT, whatever made it so."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LeadTemperature, NotificationCategory, Priority
from app.models.lead import Lead
from app.services.automation_events import AutomationEventService
from app.services.notification import create_notification
from app.services.settings import SettingsService
from app.utils import utcnow

HOT_LEAD_TITLE = "Hot lead detected"


async def announce_hot_lead(
    db: AsyncSession,
    lead: Lead,
    *,
    previous_temperature: str | None,
    conversation_id: uuid.UUID | None = None,
    correlation_id: str | None = None,
) -> bool:
    """Notify the salesperson and tell n8n. Returns True only on the change to HOT."""
    if lead.temperature != LeadTemperature.HOT or previous_temperature == LeadTemperature.HOT:
        return False

    if lead.priority in (Priority.LOW, Priority.MEDIUM):
        lead.priority = Priority.HIGH
        lead.updated_at = utcnow()

    settings = await SettingsService(db)._load_merged()
    alerts_enabled = (settings.get("notifications") or {}).get("hot_lead_alerts", True)
    if lead.assigned_user_id and alerts_enabled:
        await create_notification(
            db,
            user_id=lead.assigned_user_id,
            title=HOT_LEAD_TITLE,
            message=f"{lead.first_name} {lead.last_name} reached score {lead.score}",
            category=NotificationCategory.LEADS,
            related_id=str(lead.id),
            related_type="lead",
        )

    await AutomationEventService(db).emit(
        "lead.hot",
        lead_id=lead.id,
        conversation_id=conversation_id,
        aggregate_type="lead",
        aggregate_id=str(lead.id),
        correlation_id=correlation_id,
        payload={
            "leadId": str(lead.id),
            "score": lead.score,
            "assignedUserId": str(lead.assigned_user_id) if lead.assigned_user_id else None,
            "becameHot": True,
        },
    )
    return True
