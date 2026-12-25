"""Lead scoring unit tests (no DB)."""

from __future__ import annotations

import pytest

from app.core.enums import LeadTemperature
from app.services.scoring import compute_lead_score, parse_budget_range, temperature_from_score
from app.services.scoring_thresholds import ScoringThresholds


def test_temperature_thresholds():
    defaults = ScoringThresholds()
    assert temperature_from_score(10, defaults) == LeadTemperature.COLD
    assert temperature_from_score(40, defaults) == LeadTemperature.WARM
    assert temperature_from_score(70, defaults) == LeadTemperature.HOT
    assert temperature_from_score(100, defaults) == LeadTemperature.HOT


def test_compute_score_hot_profile():
    data = compute_lead_score(
        {
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "company_name": "Analytical Engines",
            "phone": "+15551212",
            "country": "UK",
            "service_interest": "AI Automation RAG",
            "need_description": "We need a full qualification chatbot with CRM sync.",
            "budget_max": 12000,
            "timeline": "Immediately",
            "decision_authority": "Yes, I decide",
            "company_size": "201-500",
        }
    )
    assert data["total"] >= 70
    assert data["temperature"] == LeadTemperature.HOT
    assert data["budget_fit"] == 25
    assert data["urgency"] == 20


def test_a_lead_nobody_knows_is_cold():
    data = compute_lead_score({})
    assert data["total"] == 0
    assert data["temperature"] == LeadTemperature.COLD


@pytest.mark.parametrize(
    ("answer", "factor", "points"),
    [
        ({}, "budget_fit", 0),
        ({"budget_min": 0, "budget_max": 0}, "budget_fit", 0),
        ({"budget_min": 0, "budget_max": 1000}, "budget_fit", 10),
        ({"budget_min": 1000, "budget_max": 2000}, "budget_fit", 12),
        ({}, "urgency", 0),
        ({"timeline": "Not defined yet"}, "urgency", 0),
        ({"timeline": "More than 3 months"}, "urgency", 8),
        ({"timeline": "Within 3 months"}, "urgency", 10),
        ({"service_interest": ""}, "service_fit", 0),
        ({"service_interest": "Other"}, "service_fit", 14),
        ({"decision_authority": None}, "decision_authority", 0),
        ({"decision_authority": "I don't know, my boss decides"}, "decision_authority", 8),
        ({"decision_authority": "No, I need approval"}, "decision_authority", 8),
        ({"decision_authority": "With my partner"}, "decision_authority", 8),
        ({"company_size": None}, "company_size", 0),
        ({"company_size": "1–10"}, "company_size", 8),
    ],
)
def test_only_an_answer_gives_points(answer: dict, factor: str, points: int):
    assert compute_lead_score(answer)[factor] == points


@pytest.mark.parametrize(
    "words",
    [
        "Not defined yet",
        "I don't know",
        "I don’t know yet.",
        "dont know",
        "I'm not sure yet",
        "Not decided",
        "No idea!",
        "Je ne sais pas encore",
        "Pas encore défini",
        "aucune idee",
    ],
)
def test_not_knowing_is_not_an_answer(words: str):
    data = compute_lead_score({"timeline": words, "decision_authority": words})
    assert (data["urgency"], data["decision_authority"]) == (0, 0)


def test_a_vague_request_is_cold_and_a_complete_one_is_not():
    contact = {
        "first_name": "Nadia",
        "last_name": "Berg",
        "email": "nadia@lumen.example",
        "company_name": "Lumen Studio",
        "phone": "+33142000000",
        "country": "France",
        "service_interest": "Odoo Integration",
        "need_description": "We would like to know what is possible.",
        "company_size": "1–10",
    }
    vague = compute_lead_score({**contact, "timeline": "Not defined yet"})
    assert vague["total"] == 37
    assert vague["temperature"] == LeadTemperature.COLD

    # The least favourable answers are still answers
    complete = compute_lead_score(
        {
            **contact,
            "budget_min": 0,
            "budget_max": 1000,
            "timeline": "More than 3 months",
            "decision_authority": "No, I need approval",
        }
    )
    assert complete["total"] == 63
    assert complete["temperature"] == LeadTemperature.WARM


def test_parse_budget_range():
    assert parse_budget_range("More than $10,000")["budget_min"] == 10000
    assert parse_budget_range("$5,000 – $10,000")["budget_max"] == 10000
    assert parse_budget_range("Less than $1,000")["budget_max"] == 1000
