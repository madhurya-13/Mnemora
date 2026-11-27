"""Milestone 10 end-to-end workflows across the whole MNEMORA stack.

Each test drives the real FastAPI app with a temporary SQLite database. External
AI providers are mocked; persistence, ownership, retrieval, graph construction,
adaptive learning, agent execution and voice/image plumbing are real.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select

from app.api import voice as voice_api
from app.main import app
from app.memory import embeddings, vector_store
from app.models.memory import Memory, MemoryVectorOutbox
from app.services import llm_service
from app.services.adaptive_memory import preference_learner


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


@pytest.fixture
def stub_llm(monkeypatch):
    recorder: list[str] = []

    async def fake_generate(messages):
        recorder.append(repr(messages))
        return "Stub assistant reply."

    monkeypatch.setattr(llm_service, "generate", fake_generate)
    return recorder


@pytest.fixture
def stub_vector_layer(monkeypatch):
    """Deterministic in-memory stand-in for the embedding + Chroma calls."""

    async def fake_embed_texts(texts, *, task_type="RETRIEVAL_QUERY"):
        return [[1.0, 0.0] for _ in texts]

    async def fake_embed_text(text, *, task_type="RETRIEVAL_QUERY"):
        return [1.0, 0.0]

    async def fake_embed_document(text):
        return [1.0, 0.0]

    monkeypatch.setattr(embeddings, "embed_texts", fake_embed_texts)
    monkeypatch.setattr(embeddings, "embed_text", fake_embed_text)
    monkeypatch.setattr(embeddings, "embed_document", fake_embed_document)
    monkeypatch.setattr(vector_store, "upsert_memory", lambda *a, **k: None)
    monkeypatch.setattr(vector_store, "delete_memory", lambda *a, **k: None)
    monkeypatch.setattr(vector_store, "query_user", lambda *a, **k: [])


def _create_memory(jar, content: str, category: str = "preferences") -> dict:
    response = request(
        "POST",
        "/api/v1/memories",
        cookies=jar,
        json={
            "content": content,
            "category": category,
            "importance": 0.9,
            "confidence": 0.9,
            "memory_type": "stable",
            "explicit": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Workflow 1: new user, conversation persistence, logout and login
# --------------------------------------------------------------------------- #
def test_workflow_new_user_registration_and_conversation_persistence(stub_llm):
    jar = _jar()
    email = "workflow-one@example.com"
    registered = request(
        "POST",
        "/api/v1/auth/register",
        cookies=jar,
        json={"email": email, "password": "WorkflowPass123", "display_name": "Workflow One"},
    )
    assert registered.status_code == 201
    user_id = registered.json()["user_id"]

    conversation = request("POST", "/api/v1/conversations", cookies=jar, json={"title": "First chat"})
    assert conversation.status_code == 201
    conversation_id = conversation.json()["conversation_id"]

    reply = request("POST", "/api/v1/chat", cookies=jar, json={"conversation_id": conversation_id, "message": "Hello MNEMORA"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["response"] == "Stub assistant reply."

    messages = request("GET", f"/api/v1/conversations/{conversation_id}/messages", cookies=jar).json()
    assert [item["role"] for item in messages["items"]] == ["user", "assistant"]

    assert request("POST", "/api/v1/auth/logout", cookies=jar).status_code == 204
    login = request(
        "POST",
        "/api/v1/auth/login",
        cookies=jar,
        json={"email": email, "password": "WorkflowPass123"},
    )
    assert login.status_code == 200 and login.json()["user_id"] == user_id
    messages_again = request("GET", f"/api/v1/conversations/{conversation_id}/messages", cookies=jar)
    assert messages_again.status_code == 200, messages_again.text
    assert len(messages_again.json()["items"]) == 2


# --------------------------------------------------------------------------- #
# Workflow 2: long-term memory extraction, approval, retrieval and personalization
# --------------------------------------------------------------------------- #
def test_workflow_memory_approval_and_retrieval_personalization(stub_llm, stub_vector_layer):
    jar = _jar()
    memory = _create_memory(jar, "I prefer Python for data analysis.")
    approved = request("POST", f"/api/v1/memories/{memory['memory_id']}/approve", cookies=jar)
    assert approved.status_code == 200, approved.text
    assert approved.json()["vector_sync_status"] == "synced"

    conversation = request("POST", "/api/v1/conversations", cookies=jar, json={"title": "Retrieval check"}).json()
    reply = request(
        "POST",
        "/api/v1/chat",
        cookies=jar,
        json={"conversation_id": conversation["conversation_id"], "message": "Which programming language do I prefer?"},
    )
    assert reply.status_code == 200, reply.text
    used = reply.json()["memories_used"]
    assert any("Python" in item for item in used)
    # The model received the approved memory as labelled context.
    assert any("Python" in message for message in stub_llm)


# --------------------------------------------------------------------------- #
# Workflow 3: memory modification and history
# --------------------------------------------------------------------------- #
def test_workflow_memory_modification_preserves_history(stub_vector_layer):
    jar = _jar()
    memory = _create_memory(jar, "I prefer Python for data analysis.")
    request("POST", f"/api/v1/memories/{memory['memory_id']}/approve", cookies=jar)

    updated = request(
        "PUT",
        f"/api/v1/memories/{memory['memory_id']}",
        cookies=jar,
        json={"content": "I prefer Python and SQL for data analysis."},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["content"] == "I prefer Python and SQL for data analysis."

    history = request("GET", f"/api/v1/memories/{memory['memory_id']}/history", cookies=jar)
    assert history.status_code == 200
    contents = [item["content"] for item in history.json()]
    assert "I prefer Python for data analysis." in contents


# --------------------------------------------------------------------------- #
# Workflow 4: memory deletion removes relational and index state
# --------------------------------------------------------------------------- #
def test_workflow_memory_deletion_is_not_retrievable(stub_vector_layer):
    jar = _jar()
    memory = _create_memory(jar, "I prefer Python for data analysis.")
    request("POST", f"/api/v1/memories/{memory['memory_id']}/approve", cookies=jar)

    deleted = request("DELETE", f"/api/v1/memories/{memory['memory_id']}", cookies=jar)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert request("GET", f"/api/v1/memories/{memory['memory_id']}", cookies=jar).status_code == 404

    search = request("POST", "/api/v1/memories/search", cookies=jar, json={"query": "Python data analysis"})
    assert search.status_code == 200
    assert all("Python" not in item["memory"]["content"] for item in search.json()["results"])


# --------------------------------------------------------------------------- #
# Workflow 5: adaptive learning, confirmation and rejection
# --------------------------------------------------------------------------- #
def test_workflow_adaptive_preference_learning_and_rejection(temporary_database):
    jar = _jar()
    me = request("GET", "/api/v1/auth/me", cookies=jar).json()
    user_id = UUID(me["user_id"])
    with temporary_database["factory"]() as db:
        for text in (
            "Please explain this step by step.",
            "I prefer step-by-step explanations.",
            "Keep it step-by-step for me please.",
        ):
            preference_learner.learn_from_message(
                db,
                user_id,
                text,
                conversation_id=None,
                message_id=None,
                confidence_threshold=0.6,
                evidence_threshold=3,
                require_user_review=False,
            )
        db.commit()

    page = request("GET", "/api/v1/memories/preferences", cookies=jar)
    assert page.status_code == 200, page.text
    items = page.json()["items"]
    preference = next(item for item in items if "step-by-step" in item["description"].lower())
    assert preference["status"] == "confirmed"
    assert preference["evidence_count"] >= 3

    rejected = request("POST", f"/api/v1/memories/preferences/{preference['preference_id']}/reject", cookies=jar)
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    with temporary_database["factory"]() as db:
        preference_learner.learn_from_message(
            db,
            user_id,
            "Please explain this step by step again.",
            conversation_id=None,
            message_id=None,
            confidence_threshold=0.6,
            evidence_threshold=3,
            require_user_review=False,
        )
        db.commit()
    page_again = request("GET", "/api/v1/memories/preferences", cookies=jar).json()
    still = next(item for item in page_again["items"] if item["preference_id"] == preference["preference_id"])
    assert still["status"] == "rejected"


# --------------------------------------------------------------------------- #
# Workflow 6: knowledge graph construction, dedupe and multi-hop retrieval
# --------------------------------------------------------------------------- #
def test_workflow_knowledge_graph_build_and_multihop(stub_vector_layer):
    jar = _jar()
    memory = _create_memory(
        jar, "I am building a project called Atlas using FastAPI and React.", category="projects"
    )
    approved = request("POST", f"/api/v1/memories/{memory['memory_id']}/approve", cookies=jar)
    assert approved.status_code == 200

    entities = request("GET", "/api/v1/graph/entities", cookies=jar, params={"limit": 50})
    assert entities.status_code == 200
    names = {item["entity_name"] for item in entities.json()["items"]}
    assert {"Atlas", "FastAPI", "React"}.issubset(names)

    search = request(
        "POST",
        "/api/v1/graph/search",
        cookies=jar,
        json={"query": "Which technologies does my Atlas project use?", "max_depth": 2},
    )
    assert search.status_code == 200, search.text
    body = search.json()
    assert body["paths"], "expected at least one graph path"
    assert max(path["depth"] for path in body["paths"]) >= 2

    # Rebuild is idempotent: no duplicate entities.
    before = len(names)
    rebuild = request("POST", "/api/v1/graph/rebuild", cookies=jar, json={})
    assert rebuild.status_code == 200
    after = request("GET", "/api/v1/graph/entities", cookies=jar, params={"limit": 50}).json()["items"]
    assert len({item["normalized_name"] for item in after}) == len(after)
    assert len(after) >= before


# --------------------------------------------------------------------------- #
# Workflow 7: voice and multimodal input
# --------------------------------------------------------------------------- #
def test_workflow_voice_transcription_and_image_input(stub_llm, monkeypatch):
    jar = _jar()

    async def fake_transcribe(data, *, filename=None, content_type=None):
        assert data
        return "What is on my desk?"

    async def fake_analyze(data, *, prompt, filename, content_type):
        assert data.startswith(b"\x89PNG")
        return "A laptop, a notebook and a cup."

    monkeypatch.setattr(voice_api, "transcribe_audio", fake_transcribe)
    voice = request(
        "POST",
        "/api/v1/voice/transcribe-upload",
        cookies=jar,
        files={"file": ("note.webm", b"fake-audio-bytes", "audio/webm")},
    )
    assert voice.status_code == 200, voice.text
    assert voice.json()["text"] == "What is on my desk?"

    from app.api import chat as chat_api

    monkeypatch.setattr(chat_api, "analyze_image", fake_analyze)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    image_reply = request(
        "POST",
        "/api/v1/chat/new/message-with-image",
        cookies=jar,
        files={"image": ("desk.png", png, "image/png")},
        data={"message": "What is this?"},
    )
    assert image_reply.status_code == 200, image_reply.text
    assert image_reply.json()["response"] == "Stub assistant reply."

    # Malformed upload fails safely rather than reaching the model.
    bad = request(
        "POST",
        "/api/v1/chat/new/message-with-image",
        cookies=jar,
        files={"image": ("bad.png", b"definitely not an image", "image/png")},
    )
    assert bad.status_code in {400, 502}


# --------------------------------------------------------------------------- #
# Workflow 8: agent plan, dependencies, approval and execution
# --------------------------------------------------------------------------- #
def test_workflow_agent_plan_execution_and_approval(temporary_database):
    jar = _jar()
    plan = request(
        "POST",
        "/api/v1/agents/plan",
        cookies=jar,
        json={"objective": "Please calculate 12 * 12 for me."},
    )
    assert plan.status_code == 201, plan.text
    plan_body = plan.json()
    task_types = [task["task_type"] for task in plan_body["tasks"]]
    assert "calculate" in task_types
    for task in plan_body["tasks"]:
        for dependency in task["dependencies"]:
            assert dependency < task["sequence"]

    assert request("POST", f"/api/v1/agents/plans/{plan_body['plan_id']}/approve", cookies=jar).status_code == 200
    execution = request("POST", "/api/v1/agents/execute", cookies=jar, json={"plan_id": plan_body["plan_id"]})
    assert execution.status_code == 201, execution.text
    execution_body = execution.json()
    assert execution_body["status"] in {"completed", "partially_completed"}
    assert execution_body["progress"] == 100

    verification = request(
        "GET", f"/api/v1/agents/executions/{execution_body['execution_id']}/verification", cookies=jar
    )
    assert verification.status_code == 200
    assert verification.json()["total"] >= 1

    sensitive = request(
        "POST",
        "/api/v1/agents/plan",
        cookies=jar,
        json={"objective": "Remember this: I use FastAPI for MNEMORA."},
    ).json()
    request("POST", f"/api/v1/agents/plans/{sensitive['plan_id']}/approve", cookies=jar)
    blocked = request("POST", "/api/v1/agents/execute", cookies=jar, json={"plan_id": sensitive["plan_id"]})
    assert blocked.json()["status"] == "awaiting_approval"
    approvals = request("GET", "/api/v1/agents/approvals", cookies=jar, params={"status": "pending"}).json()
    assert approvals["total"] >= 1


# --------------------------------------------------------------------------- #
# Workflow 9: security isolation (cross-workflow)
# --------------------------------------------------------------------------- #
def test_workflow_security_isolation_across_features():
    owner, other = _jar(), _jar()
    memory = _create_memory(owner, "Owner-only preference.")
    conversation = request("POST", "/api/v1/conversations", cookies=owner, json={"title": "Owner"}).json()
    assert request("GET", f"/api/v1/memories/{memory['memory_id']}", cookies=other).status_code == 404
    assert request("GET", f"/api/v1/conversations/{conversation['conversation_id']}", cookies=other).status_code == 404
    oversized_page = request("GET", "/api/v1/memories", cookies=other, params={"limit": 1_000_000})
    assert oversized_page.status_code == 422


# --------------------------------------------------------------------------- #
# Workflow 10: deployment configuration readiness
# --------------------------------------------------------------------------- #
def test_workflow_deployment_configuration_and_migrations():
    from pathlib import Path

    from app.config import settings

    root = Path(__file__).resolve().parents[1]
    revisions = sorted((root / "backend/alembic/versions").glob("*.py"))
    assert any(path.name.startswith("0007_milestone10") for path in revisions)
    assert isinstance(settings.startup_warnings(), list)
    assert settings.application_version
    # Metrics and health are available without exposing configuration values.
    live = request("GET", "/api/v1/system/health")
    assert live.status_code == 200
    metrics_response = request("GET", "/metrics")
    assert "http_requests" in metrics_response.text
