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
