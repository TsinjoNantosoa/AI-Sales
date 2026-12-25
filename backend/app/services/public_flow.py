"""Orchestration for the public (unauthenticated) lead / chat / booking flow."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agents.graph import run_agent
from app.agents.result import AgentRunResult
from app.core.config import get_settings
from app.core.enums import (
    ActivityType,
    AppointmentStatus,
    ConversationChannel,
    ConversationStatus,
    LeadStatus,
    LeadTemperature,
    MessageSender,
    NotificationCategory,
    Priority,
    TaskStatus,
)
from app.core.exceptions import (
    AuthenticationError,
    NotFoundError,
    ValidationAppError,
)
from app.core.public_tokens import (
    PUBLIC_BOOKING,
    PUBLIC_CHAT,
    create_public_token,
    decode_public_token,
    require_permission,
)
from app.models.appointment import Appointment
from app.models.conversation import Conversation, Message
from app.models.lead import Lead
from app.models.task import Task
from app.models.user import User
from app.schemas.common import AppointmentOut
from app.schemas.lead import LeadCreate, LeadOut
from app.schemas.public import (
    PublicAppointmentCreate,
    PublicBookingInfo,
    PublicConversationOut,
    PublicLeadCreateResponse,
    PublicMessageResponse,
    QualificationInfo,
)
from app.services.activity import create_activity
from app.services.appointment import AppointmentService, _zone
from app.services.automation_hooks import emit_post_qualification_events
from app.services.conversation import ConversationService
from app.services.lead import LeadService
from app.services.mappers import (
    appointment_to_out,
    conversation_to_out,
    lead_to_out,
    message_to_out,
)
from app.services.notification import create_notification
from app.services.qualification_flow import (
    BOOK_REPLY,
    CLOSING_REPLIES,
    HOT_MESSAGE,
    QUESTIONS,
    closing_message,
    opening_message,
    question_at,
    side_request,
    suggested_replies,
)
from app.services.scoring import compute_lead_score
from app.services.scoring_thresholds import (
    ScoringThresholds,
    default_scoring_thresholds,
    get_scoring_thresholds,
)
from app.services.settings import SettingsService
from app.utils import utcnow

DEFAULT_TOKEN_MINUTES = 60

QUALIFICATION_FIELDS = (
    "service_interest",
    "need_description",
    "budget_max",
    "timeline",
    "decision_authority",
)

def _qualification_info(
    lead: Lead,
    thresholds: ScoringThresholds | None = None,
    *,
    next_step: int = 0,
    quick_replies: tuple[str, ...] = (),
) -> QualificationInfo:
    t = thresholds or default_scoring_thresholds()
    missing: list[str] = []
    if not (lead.service_interest or "").strip():
        missing.append("service_interest")
    need = lead.need_description or ""
    if not need.strip() or len(need.strip()) < 10:
        missing.append("need_description")
    if lead.budget_max is None and lead.budget_min is None:
        missing.append("budget_max")
    if not (lead.timeline or "").strip():
        missing.append("timeline")
    if not (lead.decision_authority or "").strip():
        missing.append("decision_authority")

    filled = len(QUALIFICATION_FIELDS) - len(missing)
    progress = round(filled / len(QUALIFICATION_FIELDS), 2)
    score_data = compute_lead_score(lead, t)
    score = int(lead.score or score_data["total"])
    recommended = score_data.get("recommended_action") or "Nurture"
    if progress >= 1.0 and score >= t.hot_threshold:
        recommended = "Book meeting"
    elif progress >= 0.6:
        recommended = "Continue qualification"
    return QualificationInfo(
        score=score,
        temperature=str(lead.temperature or score_data["temperature"]),
        progress=progress,
        missing_fields=missing,
        recommended_action=recommended,
        next_step=next_step,
        completed=next_step >= len(QUESTIONS),
        quick_replies=list(quick_replies),
    )


def _chat_state(conv: Conversation) -> tuple[int, tuple[str, ...]]:
    """Question currently asked and its suggested answers, as saved with the last AI message."""
    with_a_person = conv.status in (ConversationStatus.HUMAN_HANDOFF, ConversationStatus.ASSIGNED)
    for message in reversed(conv.messages or []):
        meta = message.metadata_json or {}
        if message.sender_type == MessageSender.AI and "step" in meta:
            replies = () if with_a_person else tuple(meta.get("quickReplies") or ())
            return int(meta["step"]), replies
    return 0, QUESTIONS[0].quick_replies


class PublicFlowService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.leads = LeadService(db)
        self.conversations = ConversationService(db)
        self.appointments = AppointmentService(db)

    def decode_token(self, token: str) -> dict:
        return decode_public_token(token)

    def validate_token(
        self,
        token: str,
        *,
        conversation_id: str | uuid.UUID | None = None,
        lead_id: str | uuid.UUID | None = None,
        permission: str | None = None,
    ) -> dict:
        payload = decode_public_token(token)
        if conversation_id is not None and str(payload["conversation_id"]) != str(conversation_id):
            raise AuthenticationError("Public token does not match conversation")
        if lead_id is not None and str(payload["lead_id"]) != str(lead_id):
            raise AuthenticationError("Public token does not match lead")
        if permission:
            require_permission(payload, permission)
        return payload

    async def _get_lead(self, lead_id: uuid.UUID) -> Lead:
        result = await self.db.execute(
            select(Lead)
            .options(selectinload(Lead.tag_entities))
            .where(Lead.id == lead_id, Lead.deleted_at.is_(None))
        )
        lead = result.scalar_one_or_none()
        if lead is None:
            raise NotFoundError("Lead not found", code="LEAD_NOT_FOUND")
        return lead

    async def _get_conversation(self, conv_id: uuid.UUID) -> Conversation:
        result = await self.db.execute(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(Conversation.id == conv_id)
        )
        conv = result.scalar_one_or_none()
        if conv is None:
            raise NotFoundError("Conversation not found")
        return conv

    async def create_public_lead(self, data: LeadCreate) -> PublicLeadCreateResponse:
        if not data.consent_given:
            raise ValidationAppError(
                "Consent is required to submit a public lead",
                details={"field": "consent_given"},
            )

        # Score, temperature, status, priority and owner are decided by the CRM, never by
        # the visitor: anything sent for them on this open endpoint is ignored.
        data = data.model_copy(
            update={
                "score": None,
                "temperature": None,
                "status": LeadStatus.NEW,
                "priority": Priority.MEDIUM,
                "assigned_user_id": None,
            }
        )
        lead_out = await self.leads.create_lead(data, user=None, public=True)
        lead = await self._get_lead(uuid.UUID(lead_out.id))

        if lead.assigned_user_id is None:
            await self.leads.assignment.auto_assign(lead)
            await self.db.flush()

        result = await self.db.execute(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(
                Conversation.lead_id == lead.id,
                Conversation.channel == ConversationChannel.CHATBOT,
                Conversation.status != ConversationStatus.CLOSED,
            )
            .order_by(Conversation.created_at.desc())
            .limit(1)
        )
        conv = result.scalar_one_or_none()
        if conv is None:
            conv = Conversation(
                lead_id=lead.id,
                channel=ConversationChannel.CHATBOT,
                status=ConversationStatus.OPEN,
                assigned_user_id=lead.assigned_user_id,
            )
            self.db.add(conv)
            await self.db.flush()
            await self.db.refresh(conv, attribute_names=["messages"])

        # Welcome assistant message
        welcome = Message(
            conversation_id=conv.id,
            content=opening_message(lead),
            sender_type=MessageSender.AI,
            sender_name="Ava",
            read=False,
            metadata_json={"step": 0, "quickReplies": list(QUESTIONS[0].quick_replies)},
        )
        self.db.add(welcome)

        token = create_public_token(
            str(lead.id),
            str(conv.id),
            permissions=[PUBLIC_CHAT, PUBLIC_BOOKING],
            expires_minutes=DEFAULT_TOKEN_MINUTES,
        )
        await self.db.flush()
        lead = await self._get_lead(lead.id)
        return PublicLeadCreateResponse(
            lead=lead_to_out(lead),
            conversation_id=str(conv.id),
            public_token=token,
            expires_in=DEFAULT_TOKEN_MINUTES * 60,
        )

    async def get_public_lead(self, token: str, lead_id: str | None = None) -> LeadOut:
        payload = self.validate_token(token, lead_id=lead_id, permission=PUBLIC_CHAT)
        lead = await self._get_lead(uuid.UUID(str(payload["lead_id"])))
        return lead_to_out(lead)

    async def get_or_create_conversation(
        self, token: str, lead_id: str
    ) -> PublicConversationOut:
        payload = self.validate_token(token, lead_id=lead_id, permission=PUBLIC_CHAT)
        conv = await self._get_conversation(uuid.UUID(str(payload["conversation_id"])))
        lead = await self._get_lead(uuid.UUID(str(payload["lead_id"])))
        if str(conv.lead_id) != str(lead.id):
            raise AuthenticationError("Public token conversation/lead mismatch")
        step, quick_replies = _chat_state(conv)
        thresholds = await get_scoring_thresholds(self.db)
        return PublicConversationOut(
            **conversation_to_out(conv, lead=lead).model_dump(),
            qualification=_qualification_info(
                lead, thresholds, next_step=step, quick_replies=quick_replies
            ),
        )

    async def send_public_message(
        self,
        token: str,
        conversation_id: uuid.UUID,
        content: str,
    ) -> PublicMessageResponse:
        """Free message: it answers the question currently asked in this conversation."""
        payload = self.validate_token(
            token, conversation_id=conversation_id, permission=PUBLIC_CHAT
        )
        conv = await self._get_conversation(conversation_id)
        lead = await self._get_lead(uuid.UUID(str(payload["lead_id"])))
        step, _ = _chat_state(conv)
        return await self._handle_turn(conv, lead, content=content, step=step)

    async def qualify_public(
        self,
        token: str,
        conversation_id: uuid.UUID,
        step: int,
        answer: str,
        lead_id: str | None = None,
    ) -> PublicMessageResponse:
        """Answer to question ``step`` of the guided flow (0 = opening question)."""
        payload = self.validate_token(
            token, conversation_id=conversation_id, permission=PUBLIC_CHAT
        )
        resolved_lead_id = uuid.UUID(lead_id) if lead_id else uuid.UUID(str(payload["lead_id"]))
        self.validate_token(token, lead_id=resolved_lead_id)
        conv = await self._get_conversation(conversation_id)
        lead = await self._get_lead(resolved_lead_id)
        return await self._handle_turn(conv, lead, content=answer, step=step)

    async def _handle_turn(
        self, conv: Conversation, lead: Lead, *, content: str, step: int
    ) -> PublicMessageResponse:
        """One visitor message in, one assistant message out, both saved once."""
        if conv.lead_id != lead.id:
            raise AuthenticationError("Public token does not match conversation")

        settings = get_settings()
        self.db.add(
            Message(
                conversation_id=conv.id,
                content=content,
                sender_type=MessageSender.USER,
                read=True,
            )
        )
        await self.db.flush()

        if conv.status == ConversationStatus.ASSIGNED:
            # A salesperson is answering in this conversation: nothing to add
            conv.updated_at = utcnow()
            lead.last_interaction_at = utcnow()
            return await self._turn_response(conv, lead, None, step, ())

        quick_replies: tuple[str, ...]
        if conv.status == ConversationStatus.HUMAN_HANDOFF:
            # Waiting for a person: the assistant passes the message on and stays out
            result = AgentRunResult(
                reply=(
                    "Your message has been passed on to our team. "
                    "A specialist will answer you here or by email."
                ),
                intent="handoff",
                model="deterministic",
            )
            next_step, quick_replies = step, ()
        elif settings.ai_enabled and not settings.ai_mock_mode and settings.openai_api_key:
            result = await self._run_agent(conv, lead, content)
            missing = _qualification_info(lead).missing_fields
            next_step = step if missing else len(QUESTIONS)
            quick_replies = () if result.requires_human else suggested_replies(missing)
        else:
            result, next_step, quick_replies = await self._guided_turn(conv, lead, content, step)

        assistant = Message(
            conversation_id=conv.id,
            content=result.reply,
            sender_type=MessageSender.AI,
            sender_name="Ava",
            intent=result.intent,
            read=False,
            llm_model=result.model,
            prompt_tokens=result.input_tokens,
            completion_tokens=result.output_tokens,
            total_tokens=result.total_tokens,
            metadata_json={
                **result.message_metadata(),
                "step": next_step,
                "quickReplies": list(quick_replies),
            },
        )
        self.db.add(assistant)
        conv.updated_at = utcnow()
        lead.last_interaction_at = utcnow()
        return await self._turn_response(conv, lead, assistant, next_step, quick_replies)

    async def _turn_response(
        self,
        conv: Conversation,
        lead: Lead,
        assistant: Message | None,
        next_step: int,
        quick_replies: tuple[str, ...],
    ) -> PublicMessageResponse:
        await self.db.flush()
        conv = await self._get_conversation(conv.id)
        await self.db.refresh(conv, attribute_names=["messages"])
        lead = await self._get_lead(lead.id)
        thresholds = await get_scoring_thresholds(self.db)
        return PublicMessageResponse(
            conversation=conversation_to_out(conv, lead=lead),
            assistant_message=message_to_out(assistant) if assistant else None,
            lead=lead_to_out(lead),
            qualification=_qualification_info(
                lead, thresholds, next_step=next_step, quick_replies=quick_replies
            ),
        )

    async def _run_agent(self, conv: Conversation, lead: Lead, content: str) -> AgentRunResult:
        """LangGraph agent (OpenAI, or its rules when the model is off) + automation events."""
        previous_score = int(lead.score or 0)
        previous_temperature = str(lead.temperature or "COLD")
        result = await run_agent(self.db, conversation=conv, lead=lead, user_message=content)
        await self.db.flush()
        await emit_post_qualification_events(
            self.db,
            lead=lead,
            conversation_id=conv.id,
            result=result,
            previous_score=previous_score,
            previous_temperature=previous_temperature,
            trace_id=result.trace_id,
        )
        return result

    async def _guided_turn(
        self, conv: Conversation, lead: Lead, content: str, step: int
    ) -> tuple[AgentRunResult, int, tuple[str, ...]]:
        """Guided qualification without a language model."""
        question = question_at(step)
        request = side_request(step, content)
        if request:
            result = await self._run_agent(conv, lead, content)
            if result.requires_human:
                return result, step, ()
            if request == "book_meeting":
                result.reply = "With pleasure — pick the time that suits you best."
                return result, step, (BOOK_REPLY,)
            if question:
                result.reply = f"{result.reply}\n\n{question.message}"
                return result, step, question.quick_replies
            return result, step, CLOSING_REPLIES

        if question is None:
            return await self._after_qualification(lead, content), step, (BOOK_REPLY,)

        was_hot = lead.temperature == LeadTemperature.HOT
        outcome = await self.conversations.qualify(
            conv.id, lead.id, step=step, answer=content, record_message=False
        )
        following = question_at(step + 1)
        if following is None:
            reply = closing_message(lead, score=outcome.score, temperature=outcome.temperature)
            return (
                AgentRunResult(reply=reply, intent="qualification", model="deterministic"),
                len(QUESTIONS),
                CLOSING_REPLIES,
            )
        reply, quick_replies = following.message, following.quick_replies
        if outcome.temperature == LeadTemperature.HOT:
            # Booking opens at once, and the salesperson still gets the remaining answers
            quick_replies = (*quick_replies, BOOK_REPLY)
            if not was_hot:
                reply = f"{HOT_MESSAGE}\n\n{reply}"
        return (
            AgentRunResult(reply=reply, intent="qualification", model="deterministic"),
            step + 1,
            quick_replies,
        )

    async def _after_qualification(self, lead: Lead, content: str) -> AgentRunResult:
        """Answers to "book / more info / not now", once every question has been asked."""
        lower = content.lower()
        if "info" in lower:
            title = f"Send information to {lead.first_name} {lead.last_name}"
            pending = await self.db.execute(
                select(Task.id)
                .where(Task.lead_id == lead.id, Task.title == title)
                .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
                .limit(1)
            )
            if pending.scalar_one_or_none() is None:
                self.db.add(
                    Task(
                        title=title,
                        description=f"Requested in the chat — {lead.service_interest or 'project'}",
                        lead_id=lead.id,
                        lead_name=f"{lead.first_name} {lead.last_name}",
                        assigned_user_id=lead.assigned_user_id,
                        priority=Priority.HIGH,
                        status=TaskStatus.TODO,
                        due_at=utcnow() + timedelta(days=1),
                    )
                )
            reply = f"Of course. Our team will send the details to {lead.email}."
        elif re.search(r"\b(not|no|later|non|plus tard)\b", lower):
            reply = (
                "No problem. Your answers are saved, "
                "and you can book a call whenever you are ready."
            )
        else:
            reply = "Thank you, I've added that to your file. Would you like to book a call?"
        return AgentRunResult(reply=reply, intent="qualification", model="deterministic")

    async def _availability(self) -> dict:
        return (await SettingsService(self.db)._load_merged()).get("availability") or {}

    async def _salesperson(self, lead: Lead) -> User:
        """Owner of the lead: a visitor never chooses whose calendar is used."""
        if lead.assigned_user_id is None:
            await self.leads.assignment.auto_assign(lead)
        if lead.assigned_user_id is not None:
            result = await self.db.execute(select(User).where(User.id == lead.assigned_user_id))
            user = result.scalar_one_or_none()
            if user is not None:
                return user
        raise ValidationAppError("No salesperson available for booking")

    async def get_booking_info(self, token: str) -> PublicBookingInfo:
        payload = self.validate_token(token, permission=PUBLIC_BOOKING)
        lead = await self._get_lead(uuid.UUID(str(payload["lead_id"])))
        user = await self._salesperson(lead)
        return PublicBookingInfo(
            salesperson_name=f"{user.first_name} {user.last_name}",
            salesperson_role=str(user.role).replace("_", " ").capitalize(),
            timezone=(await self._availability()).get("timezone") or "UTC",
        )

    async def get_public_slots(self, token: str, date: str, duration: int = 30) -> list[str]:
        payload = self.validate_token(token, permission=PUBLIC_BOOKING)
        lead = await self._get_lead(uuid.UUID(str(payload["lead_id"])))
        user = await self._salesperson(lead)

        availability = await self._availability()
        try:
            weekday = datetime.fromisoformat(date).strftime("%A")
        except ValueError as exc:
            raise ValidationAppError("Invalid date format, expected YYYY-MM-DD") from exc
        days = availability.get("days") or []
        day: dict = next((d for d in days if d.get("day") == weekday), {})
        if not day.get("enabled", True):
            return []

        return await self.appointments.free_slots(
            user.id,
            date,
            _zone(availability.get("timezone") or "UTC"),
            duration=duration,
            start_hhmm=day.get("start", "09:00"),
            end_hhmm=day.get("end", "18:00"),
        )

    async def create_public_appointment(
        self,
        token: str,
        data: PublicAppointmentCreate,
        *,
        idempotency_key: str | None = None,
    ) -> AppointmentOut:
        payload = self.validate_token(token, permission=PUBLIC_BOOKING)
        token_lead_id = uuid.UUID(str(payload["lead_id"]))
        if data.lead_id and str(data.lead_id) != str(token_lead_id):
            raise AuthenticationError("Public token does not match lead")

        if idempotency_key:
            existing = await self.db.execute(
                select(Appointment).where(Appointment.idempotency_key == idempotency_key)
            )
            row = existing.scalar_one_or_none()
            if row is not None:
                return appointment_to_out(row)

        lead = await self._get_lead(token_lead_id)
        user = await self._salesperson(lead)
        assigned_uuid = user.id
        salesperson = f"{user.first_name} {user.last_name}"

        timezone = data.timezone or (await self._availability()).get("timezone") or "UTC"
        start = self.appointments._parse_start(data.date, data.time, timezone)
        if start <= utcnow():
            raise ValidationAppError("This time has already passed", details={"field": "time"})
        end = start + timedelta(minutes=data.duration)
        await self.appointments._check_conflict(assigned_uuid, start, end)

        meeting_url = data.meeting_link
        if data.google_meet and not meeting_url:
            meeting_url = f"https://meet.google.com/mock-{uuid.uuid4().hex[:10]}"

        appt = Appointment(
            lead_id=lead.id,
            assigned_user_id=assigned_uuid,
            title=data.type or "Discovery Call",
            start_at=start,
            end_at=end,
            timezone=timezone,
            duration_minutes=data.duration,
            meeting_type=data.type,
            meeting_url=meeting_url,
            status=AppointmentStatus.CONFIRMED,
            notes=data.notes,
            google_meet=data.google_meet,
            idempotency_key=idempotency_key,
            lead_name=data.lead_name or f"{lead.first_name} {lead.last_name}",
            lead_company=data.lead_company or lead.company_name,
            lead_email=data.lead_email or lead.email,
            salesperson_name=salesperson,
        )
        self.db.add(appt)
        lead.status = LeadStatus.MEETING_SCHEDULED
        lead.last_interaction_at = utcnow()

        await create_activity(
            self.db,
            lead_id=lead.id,
            lead_name=appt.lead_name,
            type=ActivityType.APPOINTMENT,
            description=f"Meeting scheduled on {data.date} at {data.time}",
            user_name="public",
        )
        await create_notification(
            self.db,
            user_id=assigned_uuid,
            title="Meeting booked",
            message=f"Meeting with {appt.lead_name} on {data.date} at {data.time}",
            category=NotificationCategory.MEETINGS,
            related_id=str(lead.id),
            related_type="appointment",
        )

        await self.db.flush()

        from app.services.automation_events import AutomationEventService

        await AutomationEventService(self.db).emit_appointment_created(
            appointment_id=appt.id,
            lead_id=lead.id,
            assigned_user_id=assigned_uuid,
        )
        return appointment_to_out(appt)
