"""Visitor journey: each answer in its field, one alert per hot lead, reliable bookings."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select

from app.agents.memory import compute_known_and_missing
from app.core.config import get_settings
from app.core.enums import AppointmentStatus, MessageSender
from app.models.appointment import Appointment
from app.models.automation_event import AutomationEvent
from app.models.conversation import Conversation, Message
from app.models.email import EmailLog
from app.models.lead import Lead
from app.models.notification import Notification
from app.models.task import Task
from app.models.user import User
from app.models.workflow import Workflow, WorkflowExecution
from app.services.follow_up import FollowUpService
from app.services.n8n_internal import N8nInternalService
from app.services.public_flow import _qualification_info
from app.services.qualification_flow import BOOK_REPLY, QUESTIONS, apply_answer, side_request
from app.services.scoring import compute_lead_score, parse_budget_range
from app.tests.conftest import requires_db
from app.utils import utcnow
from app.workers.tasks import dispatch_schedule

ANSWERS = [
    "I need AI automation",
    "Lead qualification",
    "HubSpot",
    "More than $10,000",
    "Immediately",
    "Yes, I decide",
]


def _lead(**overrides: Any) -> Lead:
    values: dict[str, Any] = {
        "first_name": "Nadia",
        "last_name": "Berg",
        "company_name": "Lumen Studio",
        "email": f"{uuid.uuid4().hex[:10]}@lumen.example",
        "source": "Website",
        "language": "en",
        "status": "NEW",
        "score": 0,
        "temperature": "COLD",
        "consent_given": True,
    }
    return Lead(**{**values, **overrides})


def _next_weekday(weekday: int) -> str:
    """Date, at least a week ahead, of the given weekday (Monday = 0)."""
    day = utcnow().date() + timedelta(days=7)
    return (day + timedelta(days=(weekday - day.weekday()) % 7)).isoformat()


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login", json={"email": "admin@aisales.demo", "password": "Demo123!"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


async def _open_chat(client: AsyncClient, **form: Any) -> dict[str, Any]:
    body = {
        "firstName": "Nadia",
        "lastName": "Berg",
        "companyName": "Lumen Studio",
        "email": f"{uuid.uuid4().hex[:10]}@lumen.example",
        "consentGiven": True,
        **form,
    }
    response = await client.post("/api/v1/public/leads", json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    return {
        "lead": data["lead"],
        "conversation": data["conversationId"],
        "headers": {"X-Public-Token": data["publicToken"]},
    }


async def _answer(client: AsyncClient, chat: dict[str, Any], step: int, text: str) -> dict:
    response = await client.post(
        f"/api/v1/public/conversations/{chat['conversation']}/qualify",
        headers=chat["headers"],
        json={"step": step, "answer": text, "leadId": chat["lead"]["id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _book(client: AsyncClient, chat: dict[str, Any], **slot: Any):
    return await client.post(
        "/api/v1/public/appointments",
        headers={**chat["headers"], "Idempotency-Key": uuid.uuid4().hex},
        json={"type": "Discovery call", "duration": 30, "timezone": "UTC", **slot},
    )


# --- answers ----------------------------------------------------------------------------


def test_each_answer_changes_only_its_own_field():
    lead = _lead()
    changed = [set(apply_answer(lead, step, answer)) for step, answer in enumerate(ANSWERS)]
    assert changed == [
        {"service_interest"},
        {"need_description"},
        {"need_description"},
        {"budget_min", "budget_max", "estimated_value"},
        {"timeline"},
        {"decision_authority"},
    ]
    assert lead.need_description == "Process to improve: Lead qualification\nCurrent tools: HubSpot"
    assert lead.timeline == "Immediately"
    assert lead.decision_authority == "Yes, I decide"


def test_an_unclear_answer_is_never_turned_into_a_value():
    lead = _lead()
    assert apply_answer(lead, 3, "It depends on the scope") == {}
    assert lead.budget_max is None


def test_an_empty_budget_field_is_still_a_question_to_ask():
    lead = _lead(budget_min=0, budget_max=0, timeline="Immediately")
    assert "budget_max" in _qualification_info(lead).missing_fields
    assert "budget" in compute_known_and_missing(lead)[1]


def test_every_suggested_budget_is_understood():
    ranges = [parse_budget_range(reply) for reply in QUESTIONS[3].quick_replies]
    assert [r["budget_max"] for r in ranges] == sorted(r["budget_max"] for r in ranges)
    assert ranges[1]["budget_min"] == 1000
    assert ranges[1]["budget_max"] == 3000
    assert ranges[2]["budget_min"] == 3000
    assert ranges[2]["budget_max"] == 5000


def test_a_later_start_never_scores_more():
    def urgency(reply: str) -> int:
        return compute_lead_score(_lead(timeline=reply))["total"]

    scores = [urgency(reply) for reply in QUESTIONS[4].quick_replies]
    assert scores == sorted(scores, reverse=True)
    assert scores[2] > scores[3]


@pytest.mark.parametrize(
    ("step", "text", "expected"),
    [
        (1, "Lead qualification", None),
        (0, "I want to book a meeting", None),
        (3, "Hello, can I speak to a human please?", "handoff"),
        (2, "How much does it cost?", "pricing"),
        (2, "Can I book a call for tomorrow?", "book_meeting"),
        (1, "We want to score all leads from our website", None),
    ],
)
def test_requests_that_are_not_answers(step: int, text: str, expected: str | None):
    assert side_request(step, text) == expected


# --- guided chat ------------------------------------------------------------------------


@requires_db
@pytest.mark.asyncio
async def test_full_chat_fills_the_crm_and_alerts_once(client: AsyncClient, db_session):
    chat = await _open_chat(client)
    lead_id = uuid.UUID(chat["lead"]["id"])

    scores = []
    for step, answer in enumerate(ANSWERS):
        data = await _answer(client, chat, step, answer)
        scores.append(data["qualification"]["score"])
        assert data["qualification"]["nextStep"] == step + 1
        if step + 1 == len(QUESTIONS):
            break
        following = QUESTIONS[step + 1]
        hot = data["qualification"]["temperature"] == "HOT"
        assert data["assistantMessage"]["content"].endswith(following.message)
        assert data["qualification"]["quickReplies"] == [
            *following.quick_replies,
            *([BOOK_REPLY] if hot else []),
        ]

    assert data["qualification"]["completed"] is True
    assert scores == sorted(scores)
    assert data["lead"]["temperature"] == "HOT"
    assert data["lead"]["budgetMin"] == 10000
    assert data["lead"]["timeline"] == "Immediately"
    assert f"Lead Score: {scores[-1]}/100" in data["assistantMessage"]["content"]
    assert data["lead"]["decisionAuthority"] == "Yes, I decide"
    assert data["lead"]["priority"] == "High", "a HOT lead comes first"
    assert data["qualification"]["quickReplies"][0] == BOOK_REPLY

    messages = (
        await db_session.execute(
            select(Message.sender_type, Message.content)
            .where(Message.conversation_id == uuid.UUID(chat["conversation"]))
            .order_by(Message.created_at)
        )
    ).all()
    visitor = [content for sender, content in messages if sender == MessageSender.USER]
    assert visitor == ANSWERS, "each answer is stored once, in order"
    assert len(messages) == 2 * len(ANSWERS) + 1

    hot_events = (
        await db_session.execute(
            select(AutomationEvent).where(
                AutomationEvent.lead_id == lead_id, AutomationEvent.event_type == "lead.hot"
            )
        )
    ).scalars().all()
    assert len(hot_events) == 1
    alerts = (
        await db_session.execute(
            select(Notification).where(
                Notification.entity_id == str(lead_id), Notification.title == "Hot lead detected"
            )
        )
    ).scalars().all()
    assert len(alerts) == 1

    # The n8n workflow that follows creates the task but does not notify a second time
    result = await N8nInternalService(db_session).hot_lead_actions(lead_id, event_id="evt-hot-1")
    assert not result.get("duplicate")
    await db_session.commit()
    notices = (
        await db_session.execute(
            select(Notification.title).where(
                Notification.entity_id == str(lead_id), Notification.title.ilike("%hot lead%")
            )
        )
    ).scalars().all()
    assert notices == ["Hot lead detected"]


@requires_db
@pytest.mark.asyncio
async def test_a_complete_form_can_be_hot_from_the_start(client: AsyncClient):
    chat = await _open_chat(
        client,
        phone="+33 1 99 00 31 08",
        country="France",
        companySize="11–50",
        serviceInterest="AI Automation",
        budgetMin=5000,
        budgetMax=10000,
        timeline="Within 30 days",
        needDescription="We open two new agencies next month.",
    )
    assert chat["lead"]["temperature"] == "HOT"
    assert chat["lead"]["priority"] == "High"


@requires_db
@pytest.mark.asyncio
async def test_a_visitor_who_answers_nothing_precise_stays_cold(client: AsyncClient):
    chat = await _open_chat(client, timeline="Not defined yet")
    assert (chat["lead"]["score"], chat["lead"]["temperature"]) == (8, "COLD")

    data = await _answer(client, chat, 0, "I have a question")
    assert data["lead"]["status"] == "CONTACTED"

    for step, answer in enumerate(["Not sure", "A few", "It depends", "I don't know yet"], start=1):
        data = await _answer(client, chat, step, answer)
        assert data["lead"]["temperature"] == "COLD"
    assert data["lead"]["timeline"] == "I don't know yet"
    data = await _answer(client, chat, 5, "I don't know yet")
    assert data["qualification"]["completed"] is True
    assert data["lead"]["temperature"] == "COLD"
    assert data["lead"]["score"] < 40
    assert "Your project is still taking shape" in data["assistantMessage"]["content"]


@requires_db
@pytest.mark.asyncio
async def test_reload_gives_back_the_question_in_progress(client: AsyncClient):
    chat = await _open_chat(client)
    await _answer(client, chat, 0, ANSWERS[0])
    response = await client.post(
        "/api/v1/public/conversations",
        headers=chat["headers"],
        json={"leadId": chat["lead"]["id"]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == chat["conversation"]
    assert data["qualification"]["nextStep"] == 1
    assert data["qualification"]["quickReplies"] == list(QUESTIONS[1].quick_replies)


@requires_db
@pytest.mark.asyncio
async def test_a_question_is_answered_then_the_flow_resumes(client: AsyncClient):
    chat = await _open_chat(client)
    await _answer(client, chat, 0, ANSWERS[0])
    data = await _answer(client, chat, 1, "How much does it cost?")
    assert data["qualification"]["nextStep"] == 1
    assert QUESTIONS[1].message in data["assistantMessage"]["content"]
    assert not data["lead"].get("needDescription")


@requires_db
@pytest.mark.asyncio
async def test_the_assistant_stays_out_after_a_handoff(client: AsyncClient):
    chat = await _open_chat(client)
    data = await _answer(client, chat, 0, "I want to speak to a human")
    assert data["conversation"]["status"] == "human_handoff"
    assert data["qualification"]["quickReplies"] == []

    data = await _answer(client, chat, 0, "More than $10,000")
    assert data["conversation"]["status"] == "human_handoff"
    assert "specialist" in data["assistantMessage"]["content"]
    assert data["lead"]["budgetMax"] is None


@requires_db
@pytest.mark.asyncio
async def test_a_salesperson_answers_without_the_assistant(client: AsyncClient, auth_headers):
    chat = await _open_chat(client)
    conversation = f"/api/v1/conversations/{chat['conversation']}"
    reply = "Hello, this is Alex. I can prepare a quote today."
    sent = await client.post(
        f"{conversation}/messages",
        json={"content": reply, "sender": "agent"},
        headers=auth_headers,
    )
    assert sent.status_code == 200, sent.text

    # The visitor's next message reaches the salesperson, and nothing is added to it
    data = await _answer(client, chat, 0, "More than $10,000")
    assert data["assistantMessage"] is None
    assert data["qualification"]["quickReplies"] == []
    assert data["conversation"]["status"] == "assigned"
    assert [m["sender"] for m in data["conversation"]["messages"]] == ["ai", "agent", "user"]
    assert data["conversation"]["messages"][1]["content"] == reply
    assert data["conversation"]["messages"][1]["senderName"]


@requires_db
@pytest.mark.asyncio
async def test_more_info_creates_one_task(client: AsyncClient, db_session):
    chat = await _open_chat(client)
    for _ in range(2):
        data = await _answer(client, chat, len(QUESTIONS), "Send me more info")
    assert chat["lead"]["email"] in data["assistantMessage"]["content"]
    tasks = (
        await db_session.execute(
            select(Task).where(
                Task.lead_id == uuid.UUID(chat["lead"]["id"]),
                Task.title.startswith("Send information"),
            )
        )
    ).scalars().all()
    assert len(tasks) == 1


@requires_db
@pytest.mark.asyncio
async def test_a_visitor_cannot_choose_score_status_or_owner(client: AsyncClient):
    chat = await _open_chat(
        client,
        score=99,
        temperature="HOT",
        status="WON",
        assignedUserId=str(uuid.uuid5(uuid.NAMESPACE_DNS, "admin@aisales.demo")),
    )
    assert chat["lead"]["score"] < 70
    assert chat["lead"]["temperature"] != "HOT"
    assert chat["lead"]["status"] == "NEW"


# --- booking ----------------------------------------------------------------------------


@requires_db
@pytest.mark.asyncio
async def test_slots_leave_room_for_the_whole_meeting(client: AsyncClient):
    chat = await _open_chat(client)
    monday = _next_weekday(0)
    assert (await _book(client, chat, date=monday, time="10:00")).status_code == 200

    async def slots(duration: int, date: str = monday) -> list[str]:
        response = await client.get(
            "/api/v1/public/calendar/slots",
            headers=chat["headers"],
            params={"date": date, "duration": duration},
        )
        assert response.status_code == 200, response.text
        return response.json()

    info = await client.get("/api/v1/public/calendar/info", headers=chat["headers"])
    assert info.json()["salespersonName"]
    if info.json()["timezone"] == "UTC":
        assert "09:30" in await slots(30)
        assert "09:30" not in await slots(60)
        assert "10:00" not in await slots(30)
    assert await slots(30, _next_weekday(6)) == [], "closed on Sundays"


@requires_db
@pytest.mark.asyncio
async def test_a_long_meeting_over_two_others_is_a_conflict(client: AsyncClient):
    chat = await _open_chat(client)
    monday = _next_weekday(0)
    assert (await _book(client, chat, date=monday, time="10:00")).status_code == 200
    assert (await _book(client, chat, date=monday, time="10:30")).status_code == 200
    response = await _book(client, chat, date=monday, time="10:00", duration=60)
    assert response.status_code == 409, response.text


@requires_db
@pytest.mark.asyncio
async def test_changing_the_duration_keeps_the_hour(client: AsyncClient, auth_headers):
    chat = await _open_chat(client)
    booked = await _book(
        client, chat, date=_next_weekday(1), time="14:00", timezone="America/New_York"
    )
    assert booked.status_code == 200, booked.text
    response = await client.patch(
        f"/api/v1/appointments/{booked.json()['id']}", headers=auth_headers, json={"duration": 60}
    )
    assert response.status_code == 200, response.text
    assert response.json()["time"] == "14:00"
    assert response.json()["duration"] == 60


# --- n8n --------------------------------------------------------------------------------


async def _salesperson(db_session) -> User:
    return (await db_session.execute(select(User).limit(1))).scalar_one()


@requires_db
@pytest.mark.asyncio
async def test_reminders_skip_cancelled_meetings_and_cover_each_one(client, db_session):
    user = await _salesperson(db_session)
    lead = _lead(assigned_user_id=user.id)
    db_session.add(lead)
    await db_session.flush()

    def meeting(hours: int, status: AppointmentStatus) -> Appointment:
        start = utcnow() + timedelta(hours=hours)
        return Appointment(
            lead_id=lead.id,
            assigned_user_id=user.id,
            title="Discovery call",
            start_at=start,
            end_at=start + timedelta(minutes=30),
            duration_minutes=30,
            meeting_type="30-minute discovery call",
            timezone="UTC",
            status=status,
        )

    first = meeting(3, AppointmentStatus.CONFIRMED)
    second = meeting(6, AppointmentStatus.CONFIRMED)
    cancelled = meeting(9, AppointmentStatus.CANCELLED)
    db_session.add_all([first, second, cancelled])
    await db_session.flush()

    service = N8nInternalService(db_session)
    due = {row["appointmentId"] for row in await service.list_reminder_candidates(within_minutes=600)}
    assert due == {str(first.id), str(second.id)}
    assert (await service.send_appointment_reminder(first.id))["sent"] is True
    assert (await service.send_appointment_reminder(second.id))["sent"] is True
    assert (await service.send_appointment_reminder(first.id))["duplicate"] is True
    assert (await service.send_appointment_reminder(cancelled.id))["sent"] is False
    await db_session.rollback()


@requires_db
@pytest.mark.asyncio
async def test_exhausted_leads_do_not_hide_the_ones_waiting(db_session):
    now = utcnow()
    exhausted = _lead(next_follow_up_at=now - timedelta(days=30))
    waiting = _lead(next_follow_up_at=now - timedelta(hours=1))
    db_session.add_all([exhausted, waiting])
    await db_session.flush()
    db_session.add_all(
        EmailLog(
            lead_id=exhausted.id,
            template_slug="follow_up",
            sender="team@lumen.example",
            recipient=exhausted.email,
            subject="Following up",
        )
        for _ in range(3)
    )
    await db_session.flush()

    due = await FollowUpService(db_session).due_leads(now, max_attempts=3, limit=1)
    assert [lead.id for lead in due] == [waiting.id]
    await db_session.rollback()


@requires_db
@pytest.mark.asyncio
async def test_failure_report_finds_the_right_workflow(client: AsyncClient, db_session):
    for slug, name in [
        ("lead-capture", "AI Sales — Lead Capture"),
        ("hot-lead-alert", "AI Sales — Hot Lead Alert"),
    ]:
        db_session.add(Workflow(slug=slug, name=name, description="", status="Active"))
    await db_session.commit()
    response = await client.post(
        "/api/v1/internal/n8n/executions/failure-report",
        headers={"X-Internal-Key": get_settings().internal_api_key},
        json={
            "workflow": {"name": "AI Sales — Lead Capture"},
            "execution": {"id": "n8n-42"},
            "errorMessage": "Timeout",
        },
    )
    assert response.status_code == 200, response.text
    counts = dict(
        (await db_session.execute(select(Workflow.slug, Workflow.failure_count))).tuples().all()
    )
    assert counts == {"lead-capture": 1, "hot-lead-alert": 0}


@requires_db
@pytest.mark.asyncio
async def test_executions_name_their_lead(client: AsyncClient, db_session, auth_headers):
    lead = _lead()
    workflow = Workflow(slug="lead-capture", name="Lead Capture", description="", status="active")
    db_session.add_all([lead, workflow])
    await db_session.flush()
    db_session.add_all(
        WorkflowExecution(workflow_id=workflow.id, lead_id=lead_id, status="Success")
        for lead_id in (lead.id, None)
    )
    await db_session.commit()
    response = await client.get("/api/v1/automations/executions", headers=auth_headers)
    assert response.status_code == 200, response.text
    names = {row["relatedLeadName"] for row in response.json()}
    assert names == {f"{lead.first_name} {lead.last_name}", None}


def test_events_leave_within_the_configured_delay():
    assert dispatch_schedule(30) == (None, {0, 30})
    assert dispatch_schedule(1)[1] == set(range(0, 60, 5))
    assert dispatch_schedule(300) == (set(range(0, 60, 5)), {0})


# --- dashboard --------------------------------------------------------------------------


@requires_db
@pytest.mark.asyncio
async def test_dashboard_trends_come_from_the_data(client: AsyncClient, db_session, auth_headers):
    async def overview() -> dict[str, Any]:
        response = await client.get("/api/v1/dashboard/overview", headers=auth_headers)
        assert response.status_code == 200, response.text
        return response.json()

    empty = await overview()
    assert empty["changes"]["totalLeads"] is None
    assert empty["avgResponseTime"] == "—"

    now = utcnow()
    recent = [_lead(created_at=now - timedelta(days=3)) for _ in range(3)]
    db_session.add_all([*recent, *(_lead(created_at=now - timedelta(days=40)) for _ in range(2))])
    await db_session.flush()
    conversation = Conversation(lead_id=recent[0].id)
    db_session.add(conversation)
    await db_session.flush()

    def message(sender: MessageSender, at: datetime) -> Message:
        return Message(
            conversation_id=conversation.id, content="…", sender_type=sender, created_at=at
        )

    db_session.add_all(
        [
            message(MessageSender.AI, now - timedelta(minutes=5)),
            message(MessageSender.USER, now - timedelta(minutes=4)),
            message(MessageSender.AI, now - timedelta(minutes=4) + timedelta(seconds=12)),
        ]
    )
    await db_session.commit()

    data = await overview()
    assert data["totalLeads"] == 5
    assert data["changes"]["totalLeads"] == 50.0
    assert data["avgResponseTime"] == "12s"
