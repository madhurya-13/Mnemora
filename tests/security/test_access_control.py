"""Security: authentication, session handling and per-resource ownership."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.config import settings
from app.main import app
from app.models.graph import GraphEntity
from app.models.memory import Memory
from app.models.user import User


def request(method: str, path: str, *, cookies: httpx.Cookies | None = None, **kwargs):
    async def run():
        jar = cookies if cookies is not None else httpx.Cookies()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", cookies=jar
        ) as client:
            response = await client.request(method, path, **kwargs)
            jar.update(response.cookies)
            return response

    return asyncio.run(run())


def _jar() -> httpx.Cookies:
    return httpx.Cookies()


def _create_memory(jar: httpx.Cookies, content: str = "I prefer Python for data work.") -> dict:
    result = request(
        "POST",
        "/api/v1/memories",
        cookies=jar,
        json={
            "content": content,
            "category": "preferences",
            "importance": 0.8,
            "confidence": 0.9,
            "memory_type": "stable",
            "explicit": True,
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


# 1-7, 8-9: ownership and session validity
def test_cross_user_memory_access_is_denied():
    owner, attacker = _jar(), _jar()
    memory = _create_memory(owner)
    memory_id = memory["memory_id"]

    assert request("GET", f"/api/v1/memories/{memory_id}", cookies=attacker).status_code == 404
    assert request("PUT", f"/api/v1/memories/{memory_id}", cookies=attacker, json={"content": "hijacked"}).status_code == 404
    assert request("DELETE", f"/api/v1/memories/{memory_id}", cookies=attacker).status_code == 404
    # The attacker's list never contains the owner's memory.
    listing = request("GET", "/api/v1/memories", cookies=attacker)
    assert listing.status_code == 200 and listing.json()["total"] == 0
    # The owner's memory is untouched.
    still_there = request("GET", f"/api/v1/memories/{memory_id}", cookies=owner)
    assert still_there.status_code == 200 and still_there.json()["content"] == memory["content"]


def test_cross_user_conversation_access_is_denied():
    owner, attacker = _jar(), _jar()
    created = request("POST", "/api/v1/conversations", cookies=owner, json={"title": "Private notes"})
    assert created.status_code == 201, created.text
    conversation_id = created.json()["conversation_id"]

    assert request("GET", f"/api/v1/conversations/{conversation_id}", cookies=attacker).status_code == 404
    assert request("GET", f"/api/v1/conversations/{conversation_id}/messages", cookies=attacker).status_code == 404
    assert request("DELETE", f"/api/v1/conversations/{conversation_id}", cookies=attacker).status_code == 404
    assert request("PATCH", f"/api/v1/conversations/{conversation_id}", cookies=attacker, json={"title": "x"}).status_code == 404


def test_cross_user_graph_entity_access_is_denied(temporary_database):
    owner, attacker = _jar(), _jar()
    me = request("GET", "/api/v1/auth/me", cookies=owner).json()
    with temporary_database["factory"]() as db:
        entity = GraphEntity(
            user_id=UUID(me["user_id"]),
            entity_name="Project Atlas",
            normalized_name="project atlas",
            entity_type="project",
            aliases=[],
            source_memory_ids=[],
            status="active",
        )
        db.add(entity)
        db.commit()
        entity_id = str(entity.entity_id)

    assert request("GET", f"/api/v1/graph/entities/{entity_id}", cookies=attacker).status_code == 404
    assert request("DELETE", f"/api/v1/graph/entities/{entity_id}", cookies=attacker).status_code == 404
    assert request("GET", f"/api/v1/graph/entities/{entity_id}", cookies=owner).status_code == 200


def test_cross_user_agent_plan_and_execution_access_is_denied():
    owner, attacker = _jar(), _jar()
    plan = request(
        "POST",
        "/api/v1/agents/plan",
        cookies=owner,
        json={"objective": "Create a plan to learn Python fundamentals."},
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["plan_id"]

    assert request("GET", f"/api/v1/agents/plans/{plan_id}", cookies=attacker).status_code == 404
    assert request("POST", f"/api/v1/agents/plans/{plan_id}/approve", cookies=attacker).status_code in {404, 409}
    assert request("POST", "/api/v1/agents/execute", cookies=attacker, json={"plan_id": plan_id}).status_code == 404


def test_invalid_session_cookie_creates_a_clean_identity():
    owner = _jar()
    _create_memory(owner)
    forged = _jar()
    forged.set(settings.guest_session_cookie, "not-a-real-session-token")
    listing = request("GET", "/api/v1/memories", cookies=forged)
    assert listing.status_code == 200
    assert listing.json()["total"] == 0


def test_deactivated_account_is_rejected(temporary_database):
    jar = _jar()
    registered = request(
        "POST",
        "/api/v1/auth/register",
        cookies=jar,
        json={"email": f"disabled-{uuid4().hex[:8]}@example.com", "password": "StrongPass123", "display_name": "Disabled"},
    )
    assert registered.status_code == 201, registered.text
    user_id = registered.json()["user_id"]
    with temporary_database["factory"]() as db:
        user = db.get(User, __import__("uuid").UUID(user_id))
        user.is_active = False
        db.commit()
    assert request("GET", "/api/v1/memories", cookies=jar).status_code == 403


def test_admin_endpoint_requires_admin_role(temporary_database):
    guest = _jar()
    assert request("GET", "/api/v1/system/admin/overview", cookies=guest).status_code == 403

    admin = _jar()
    email = f"admin-{uuid4().hex[:8]}@example.com"
    registered = request(
        "POST",
        "/api/v1/auth/register",
        cookies=admin,
        json={"email": email, "password": "StrongPass123", "display_name": "Admin"},
    )
    user_id = registered.json()["user_id"]
    with temporary_database["factory"]() as db:
        user = db.get(User, __import__("uuid").UUID(user_id))
        user.role = "admin"
        db.commit()
    overview = request("GET", "/api/v1/system/admin/overview", cookies=admin)
    assert overview.status_code == 200
    body = overview.text
    assert "google_api_key" not in body and "openai_api_key" not in body
    assert settings.database_url not in body


# 2.1: password storage, login, logout and session rotation
def test_registration_hashes_passwords_and_login_rotates_session(temporary_database):
    jar = _jar()
    email = f"user-{uuid4().hex[:8]}@example.com"
    password = "CorrectHorse123"
    registered = request(
        "POST",
        "/api/v1/auth/register",
        cookies=jar,
        json={"email": email, "password": password, "display_name": "Owner"},
    )
    assert registered.status_code == 201, registered.text
    user_id = registered.json()["user_id"]

    with temporary_database["factory"]() as db:
        user = db.get(User, __import__("uuid").UUID(user_id))
        assert user.password_hash is not None
        assert user.password_hash.startswith("pbkdf2_sha256$")
        assert password not in user.password_hash

    old_cookie = jar.get(settings.guest_session_cookie)
    assert old_cookie

    logout = request("POST", "/api/v1/auth/logout", cookies=jar)
    assert logout.status_code == 204
    me = request("GET", "/api/v1/auth/me", cookies=jar)
    assert me.status_code == 200 and me.json()["is_authenticated"] is False
    assert me.json()["user_id"] != user_id

    replay = _jar()
    replay.set(settings.guest_session_cookie, old_cookie)
    assert request("GET", "/api/v1/auth/me", cookies=replay).json()["is_authenticated"] is False

    login = request("POST", "/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    assert login.json()["user_id"] == user_id
    assert login.json()["is_authenticated"] is True

    wrong = request("POST", "/api/v1/auth/login", json={"email": email, "password": "WrongPass123"})
    assert wrong.status_code == 401
    assert "incorrect" in wrong.json()["detail"].lower()


def test_duplicate_registration_and_password_policy():
    jar = _jar()
    email = f"dup-{uuid4().hex[:8]}@example.com"
    payload = {"email": email, "password": "StrongPass123", "display_name": "Dup"}
    assert request("POST", "/api/v1/auth/register", cookies=jar, json=payload).status_code == 201
    assert request("POST", "/api/v1/auth/register", json=payload).status_code == 409

    weak = request(
        "POST",
        "/api/v1/auth/register",
        json={"email": f"weak-{uuid4().hex[:8]}@example.com", "password": "short"},
    )
    assert weak.status_code == 422


def test_account_can_change_password_and_old_password_stops_working(temporary_database):
    jar = _jar()
    email = f"rotate-{uuid4().hex[:8]}@example.com"
    request("POST", "/api/v1/auth/register", cookies=jar, json={"email": email, "password": "OldPass1234"})
    changed = request(
        "POST",
        "/api/v1/auth/password",
        cookies=jar,
        json={"current_password": "OldPass1234", "new_password": "NewPass1234"},
    )
    assert changed.status_code == 200, changed.text
    assert request("POST", "/api/v1/auth/login", json={"email": email, "password": "OldPass1234"}).status_code == 401
    assert request("POST", "/api/v1/auth/login", json={"email": email, "password": "NewPass1234"}).status_code == 200


# 2.3: memory privacy controls
def test_memory_export_is_owner_scoped_and_complete(temporary_database):
    owner, other = _jar(), _jar()
    _create_memory(owner, "I prefer Python for data work.")
    _create_memory(owner, "My goal is to finish the data structures course.")
    export = request("GET", "/api/v1/memories/export", cookies=owner)
    assert export.status_code == 200
    payload = export.json()
    assert payload["counts"]["memories"] == 2
    assert payload["format"] == "mnemora-memory-export"
    assert "attachment" in export.headers.get("content-disposition", "")

    empty = request("GET", "/api/v1/memories/export", cookies=other)
    assert empty.json()["counts"]["memories"] == 0


def test_memory_purge_requires_confirmation_and_removes_rows(temporary_database):
    jar = _jar()
    memory = _create_memory(jar)
    assert request("DELETE", "/api/v1/memories", cookies=jar, params={"confirm": "nope"}).status_code == 400
    deleted = request("DELETE", "/api/v1/memories", cookies=jar, params={"confirm": "DELETE_ALL_MEMORIES"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_memories"] == 1
    assert request("GET", f"/api/v1/memories/{memory['memory_id']}", cookies=jar).status_code == 404
    with temporary_database["factory"]() as db:
        remaining = db.scalar(select(func.count()).select_from(Memory))
        assert remaining == 0


def test_expired_temporary_memory_is_retired_and_deindexed(temporary_database):
    jar = _jar()
    memory = _create_memory(jar, "I am travelling this week.")
    me = request("GET", "/api/v1/auth/me", cookies=jar).json()
    with temporary_database["factory"]() as db:
        row = db.get(Memory, __import__("uuid").UUID(memory["memory_id"]))
        row.memory_type = "temporary"
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    purged = request("POST", "/api/v1/memories/retention/purge", cookies=jar)
    assert purged.status_code == 200
    assert purged.json()["expired"] == 1
    with temporary_database["factory"]() as db:
        row = db.get(Memory, __import__("uuid").UUID(memory["memory_id"]))
        assert row.lifecycle_status == "expired"
        assert row.user_id == __import__("uuid").UUID(me["user_id"])


def test_memory_endpoints_reject_other_users_source_references():
    owner, attacker = _jar(), _jar()
    conversation = request("POST", "/api/v1/conversations", cookies=owner, json={"title": "Owner chat"})
    conversation_id = conversation.json()["conversation_id"]
    forged = request(
        "POST",
        "/api/v1/memories",
        cookies=attacker,
        json={
            "content": "Forged source reference.",
            "category": "other",
            "importance": 0.5,
            "confidence": 0.5,
            "memory_type": "stable",
            "explicit": True,
            "source_conversation_id": conversation_id,
        },
    )
    assert forged.status_code == 404
