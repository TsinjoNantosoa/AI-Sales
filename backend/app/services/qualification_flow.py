"""Qualification questions asked by Ava, and what each answer changes on the lead.

This module is the single source of truth for the guided chat: the visitor sees these
messages, the CRM stores the same ones, and ``step`` is always the index of the question
being answered (0 = opening question, 5 = decision authority).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.agents.guardrails import is_prompt_injection, is_sql_or_data_exfil_attempt
from app.agents.intents import detect_intent, parse_money, parse_timeline
from app.models.lead import Lead
from app.services.scoring import parse_budget_range


@dataclass(frozen=True)
class QualificationQuestion:
    key: str
    message: str
    quick_replies: tuple[str, ...]


QUESTIONS: tuple[QualificationQuestion, ...] = (
    QualificationQuestion(
        "interest",
        "What brings you here today?",
        (
            "I need AI automation",
            "I need a CRM integration",
            "I want to book a meeting",
            "I have a question",
        ),
    ),
    QualificationQuestion(
        "process",
        "Great choice! What specific business process would you like to automate or improve?",
        ("Lead qualification", "Follow-up emails", "Calendar booking", "Data entry"),
    ),
    QualificationQuestion(
        "tools",
        "Which tools are you currently using in your business?",
        ("HubSpot", "Salesforce", "Google Workspace", "None / Manual"),
    ),
    QualificationQuestion(
        "budget",
        "What is your estimated budget for this project?",
        (
            "Less than $1,000",
            "$1,000 – $3,000",
            "$3,000 – $5,000",
            "$5,000 – $10,000",
            "More than $10,000",
        ),
    ),
    QualificationQuestion(
        "timeline",
        "When would you like to get started?",
        ("Immediately", "Within 30 days", "Within 3 months", "More than 3 months"),
    ),
    QualificationQuestion(
        "authority",
        "Are you the final decision-maker for this project?",
        ("Yes, I decide", "No, I need approval", "It's a team decision"),
    ),
)

BOOK_REPLY = "Yes, book a meeting!"
INFO_REPLY = "Send me more info"
LATER_REPLY = "Not right now"
HOT_MESSAGE = "Your project is a strong fit: you can book a call at any time."
CLOSING_REPLIES: tuple[str, ...] = (BOOK_REPLY, INFO_REPLY, LATER_REPLY)

# First missing profile field → question whose suggested answers help to fill it.
_FIELD_QUESTIONS = {"budget_max": 3, "timeline": 4, "decision_authority": 5}

_BOOKING_REQUEST = re.compile(
    r"\b(book|schedule|set up|arrange|plan|r[ée]server|planifier)\b.*"
    r"\b(meeting|call|demo|appointment|appel|rendez-vous|rdv)\b",
    re.I,
)


def question_at(step: int) -> QualificationQuestion | None:
    return QUESTIONS[step] if 0 <= step < len(QUESTIONS) else None


def opening_message(lead: Lead) -> str:
    return (
        f"Hi {lead.first_name}! I'm Ava, your AI Sales Assistant.\n"
        f"I'll help qualify your project for {lead.company_name}. {QUESTIONS[0].message}"
    )


def closing_message(lead: Lead, *, score: int, temperature: str) -> str:
    head = (
        "Based on our conversation, I've calculated your lead profile:\n\n"
        f"Lead Score: {score}/100 — {temperature} Lead\n\n"
    )
    if temperature == "HOT":
        return head + "You're a strong fit. Would you like to book a discovery call?"
    if temperature == "WARM":
        return head + (
            "Our team has everything it needs to prepare a proposal. "
            "Would you like to book a discovery call?"
        )
    return head + (
        "Your project is still taking shape, and we can help you define it. "
        "Would you like a short call, or some reading first?"
    )


def suggested_replies(missing_fields: list[str]) -> tuple[str, ...]:
    """Suggested answers that go with a free-form AI reply."""
    for field in missing_fields:
        if field in _FIELD_QUESTIONS:
            return QUESTIONS[_FIELD_QUESTIONS[field]].quick_replies
    return () if missing_fields else CLOSING_REPLIES


def side_request(step: int, answer: str) -> str | None:
    """Return why ``answer`` is not an answer to the current question, or ``None``.

    A visitor can ask for a human, a price or a meeting at any time: such messages must be
    answered, not stored as a budget or a deadline.
    """
    question = question_at(step)
    if question and answer.strip() in question.quick_replies:
        return None
    if is_prompt_injection(answer) or is_sql_or_data_exfil_attempt(answer):
        return "guardrail"
    intent = detect_intent(answer)
    if intent in {"handoff", "pricing"}:
        return intent
    if _BOOKING_REQUEST.search(answer):
        return "book_meeting"
    return None


def _set_need_detail(lead: Lead, label: str, value: str) -> str:
    """Add ``label: value`` to the need description, replacing an earlier answer."""
    lines = [
        line
        for line in (lead.need_description or "").splitlines()
        if not line.startswith(f"{label}: ")
    ]
    lines.append(f"{label}: {value.strip()[:300]}")
    return "\n".join(line for line in lines if line.strip())


def _service_from_interest(lower: str) -> str | None:
    if "crm" in lower:
        return "CRM Automation"
    if re.search(r"\b(ai|ia)\b|automat", lower):
        return "AI Automation"
    return None


def _service_from_process(lower: str) -> str | None:
    if "lead" in lower or "prospect" in lower:
        return "AI Automation"
    if "follow" in lower or "relance" in lower:
        return "CRM Automation"
    if "calendar" in lower or "booking" in lower:
        return "n8n Workflow Development"
    if "data" in lower:
        return "Custom Software Development"
    return None


def apply_answer(lead: Lead, step: int, answer: str) -> dict[str, Any]:
    """Store one answer on the lead and return the fields it changed.

    An answer that cannot be understood changes nothing: no value is ever guessed.
    """
    question = question_at(step)
    answer = answer.strip()
    if question is None or not answer:
        return {}

    lower = answer.lower()
    changes: dict[str, Any] = {}
    service_known = (lead.service_interest or "").strip().lower() not in {"", "other"}

    if question.key == "interest":
        service = _service_from_interest(lower)
        if service and not service_known:
            changes["service_interest"] = service
    elif question.key == "process":
        service = _service_from_process(lower)
        if service and not service_known:
            changes["service_interest"] = service
        changes["need_description"] = _set_need_detail(lead, "Process to improve", answer)
    elif question.key == "tools":
        changes["need_description"] = _set_need_detail(lead, "Current tools", answer)
    elif question.key == "budget":
        parsed = parse_budget_range(answer)
        if not parsed:
            low, high = parse_money(answer, bare_numbers=True)
            if high is not None:
                parsed = {"budget_min": low or 0.0, "budget_max": high, "estimated_value": high}
        changes.update(parsed)
    elif question.key == "timeline":
        changes["timeline"] = parse_timeline(answer) or answer[:100]
    elif question.key == "authority":
        changes["decision_authority"] = answer[:100]

    for field, value in changes.items():
        setattr(lead, field, value)
    return changes
