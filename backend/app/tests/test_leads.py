"""Lead API tests."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient

from app.tests.conftest import requires_db


async def _token(client: AsyncClient, email: str = "admin@aisales.demo") -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "Demo123!"},
    )
    return resp.json()["token"]


@requires_db
@pytest.mark.asyncio
async def test_create_and_list_leads(client: AsyncClient):
    token = await _token(client)
    headers = {"Authorization": f"Bearer {token}"}
    create = await client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "firstName": "Jane",
            "lastName": "Doe",
            "companyName": "Acme",
            "email": "jane.doe@example.com",
            "country": "USA",
            "serviceInterest": "AI Automation",
            "needDescription": "Need help qualifying inbound leads automatically.",
            "consentGiven": True,
        },
    )
    assert create.status_code == 200, create.text
    lead = create.json()
    assert lead["email"] == "jane.doe@example.com"
    assert "score" in lead

    listed = await client.get("/api/v1/leads", headers=headers)
    assert listed.status_code == 200
    assert isinstance(listed.json(), list)
    assert any(l["id"] == lead["id"] for l in listed.json())


@requires_db
@pytest.mark.asyncio
async def test_duplicate_lead(client: AsyncClient):
    token = await _token(client)
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "firstName": "Dup",
        "lastName": "User",
        "companyName": "DupCo",
        "email": "dup@example.com",
        "country": "USA",
        "serviceInterest": "CRM",
        "needDescription": "Duplicate detection test payload here.",
    }
    r1 = await client.post("/api/v1/leads", headers=headers, json=payload)
    assert r1.status_code == 200
    r2 = await client.post("/api/v1/leads", headers=headers, json=payload)
    assert r2.status_code == 409


async def _new_lead(client: AsyncClient, headers: dict[str, str], **data) -> dict:
    response = await client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "firstName": "Nadia",
            "lastName": "Berg",
            "companyName": "Lumen Studio",
            "email": f"{uuid.uuid4().hex[:10]}@lumen.example",
            "serviceInterest": "AI Automation",
            **data,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@requires_db
@pytest.mark.asyncio
async def test_the_score_follows_the_answers_added_by_a_salesperson(client: AsyncClient):
    headers = {"Authorization": f"Bearer {await _token(client)}"}
    lead = await _new_lead(client, headers)
    assert (lead["score"], lead["temperature"]) == (28, "COLD")

    async def edit(**data) -> dict:
        url = f"/api/v1/leads/{lead['id']}"
        response = await client.patch(url, headers=headers, json=data)
        assert response.status_code == 200, response.text
        return response.json()

    assert (await edit(tags=["Fair"], priority="Low"))["score"] == 28
    warm = await edit(budgetMin=3000, budgetMax=5000)
    assert (warm["score"], warm["temperature"]) == (48, "WARM")
    hot = await edit(timeline="Within 30 days", decisionAuthority="Yes, I decide")
    assert (hot["score"], hot["temperature"], hot["priority"]) == (79, "HOT", "High")

    activities = await client.get(f"/api/v1/activities?leadId={lead['id']}", headers=headers)
    updates = [a["description"] for a in activities.json() if a["type"] == "scored"]
    assert sorted(updates) == ["Score updated to 48 (WARM)", "Score updated to 79 (HOT)"]


@requires_db
@pytest.mark.asyncio
async def test_a_score_sent_on_purpose_is_kept(client: AsyncClient):
    headers = {"Authorization": f"Bearer {await _token(client)}"}
    lead = await _new_lead(client, headers, phone="+33142000001", score=55, temperature="WARM")
    assert (lead["score"], lead["temperature"]) == (55, "WARM")

    url = f"/api/v1/leads/{lead['id']}"
    # Another phone number changes no point
    other_phone = await client.patch(url, headers=headers, json={"phone": "+33142000002"})
    assert other_phone.json()["score"] == 55
    explicit = await client.patch(url, headers=headers, json={"budgetMax": 9000, "score": 60})
    assert explicit.json()["score"] == 60


@requires_db
@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["score", "archive", "assign"])
async def test_lead_actions_answer_with_the_saved_lead(client: AsyncClient, action: str):
    headers = {"Authorization": f"Bearer {await _token(client)}"}
    seller = str(uuid.uuid5(uuid.NAMESPACE_DNS, "sales@aisales.demo"))
    lead = await _new_lead(client, headers, score=5, temperature="COLD")
    response = await client.post(
        f"/api/v1/leads/{lead['id']}/{action}", headers=headers, json={"userId": seller}
    )
    assert response.status_code == 200, response.text
    saved = (await client.get(f"/api/v1/leads/{lead['id']}", headers=headers)).json()
    assert saved == response.json()
    if action == "score":
        assert saved["score"] == 28
    elif action == "archive":
        assert saved["status"] == "ARCHIVED"
    else:
        assert saved["assignedUserId"] == seller


@requires_db
@pytest.mark.asyncio
async def test_a_team_member_can_be_renamed(client: AsyncClient):
    headers = {"Authorization": f"Bearer {await _token(client)}"}
    seller = uuid.uuid5(uuid.NAMESPACE_DNS, "sales@aisales.demo")
    response = await client.patch(
        f"/api/v1/users/{seller}", headers=headers, json={"firstName": "Samira"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["firstName"] == "Samira"
