"""Schemas for the public (unauthenticated) chatbot / booking flow."""

from __future__ import annotations

from pydantic import Field

from app.schemas.base import APIModel
from app.schemas.common import ConversationOut, MessageOut
from app.schemas.lead import LeadOut


class PublicLeadCreateResponse(APIModel):
    lead: LeadOut
    conversation_id: str
    public_token: str
    expires_in: int = 3600


class PublicMessageCreate(APIModel):
    content: str = Field(min_length=1, max_length=8000)
    sender: str | None = None  # FE compat; ignored for public user messages


class PublicQualifyRequest(APIModel):
    step: int = Field(ge=0, le=20)
    answer: str = Field(min_length=1, max_length=8000)
    lead_id: str | None = None


class QualificationInfo(APIModel):
    score: int
    temperature: str
    progress: float
    missing_fields: list[str] = []
    recommended_action: str = ""
    # Guided chat: question now asked, its suggested answers, and whether all were answered
    next_step: int = 0
    completed: bool = False
    quick_replies: list[str] = []


class PublicConversationOut(ConversationOut):
    """Conversation as the visitor finds it again after a reload."""

    qualification: QualificationInfo


class PublicMessageResponse(APIModel):
    conversation: ConversationOut
    # None while a salesperson is answering: the assistant stays out
    assistant_message: MessageOut | None = None
    lead: LeadOut
    qualification: QualificationInfo


class PublicConversationCreate(APIModel):
    lead_id: str
    public_token: str | None = None


class PublicBookingInfo(APIModel):
    """Who the visitor will meet, and in which time zone the slots are given."""

    salesperson_name: str
    salesperson_role: str
    timezone: str


class PublicAppointmentCreate(APIModel):
    """Same fields as AppointmentCreate. The salesperson and status sent here are ignored."""

    lead_id: str | None = None
    lead_name: str = ""
    lead_company: str = ""
    lead_email: str = ""
    assigned_user_id: str | None = None
    salesperson_name: str = ""
    date: str
    time: str
    duration: int = Field(default=30, ge=5, le=480)
    timezone: str | None = None  # None → the sales team's own time zone
    type: str
    status: str = "Confirmed"
    meeting_link: str | None = None
    notes: str | None = None
    google_meet: bool = True
    public_token: str | None = None
