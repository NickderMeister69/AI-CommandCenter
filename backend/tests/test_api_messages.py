from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, MessageType, RecipientKind
from aicc.models import Message
from aicc.services import messages
from tests.conftest import grant, make_agent, make_task


def _setup(client: TestClient) -> tuple[dict, dict]:
    agent = make_agent(client)
    task = make_task(client)
    grant(client, agent)
    client.post(f"/api/tasks/{task['id']}/assignments", json={"agent_id": agent["id"], "reason": "test"})
    return agent, task


def test_user_message_to_assigned_agent(client: TestClient) -> None:
    agent, task = _setup(client)
    r = client.post(
        f"/api/tasks/{task['id']}/messages",
        json={"recipient_kind": "agent", "recipient_agent_id": agent["id"], "content": "Bitte Logs prüfen"},
    )
    assert r.status_code == 201
    m = r.json()
    assert m["sender_kind"] == "user"
    assert m["status"] == "stored"  # nicht „delivered“ – es gibt noch keinen Adapter
    assert client.get(f"/api/tasks/{task['id']}/messages").json()[0]["id"] == m["id"]


def test_api_cannot_impersonate_agent(client: TestClient) -> None:
    agent, task = _setup(client)
    r = client.post(
        f"/api/tasks/{task['id']}/messages",
        json={
            "recipient_kind": "team",
            "content": "Ich bin der Agent",
            "sender_kind": "agent",
            "sender_agent_id": agent["id"],
        },
    )
    assert r.status_code == 201
    assert r.json()["sender_kind"] == "user"
    assert r.json()["sender_agent_id"] is None


def test_recipient_must_be_assigned(client: TestClient) -> None:
    other = make_agent(client, "Andere")
    _, task = _setup(client)
    r = client.post(
        f"/api/tasks/{task['id']}/messages",
        json={"recipient_kind": "agent", "recipient_agent_id": other["id"], "content": "x"},
    )
    assert r.status_code == 422


def test_secret_in_message_rejected(client: TestClient) -> None:
    _, task = _setup(client)
    r = client.post(
        f"/api/tasks/{task['id']}/messages", json={"recipient_kind": "team", "content": "sk-" + "q" * 30}
    )
    assert r.status_code == 422
    assert client.get(f"/api/tasks/{task['id']}/messages").json() == []


def test_adapter_path_records_agent_message(client: TestClient, session: Session) -> None:
    agent, task = _setup(client)
    msg = messages.record_agent_message(
        session,
        task_id=task["id"],
        sender_agent_id=agent["id"],
        recipient_kind=RecipientKind.ORCHESTRATOR,
        recipient_agent_id=None,
        message_type=MessageType.FINDING,
        content="Timeout in Modul X",
    )
    assert msg.sender_kind is ActorKind.AGENT


def test_db_rejects_agent_sender_without_agent_id(client: TestClient, session: Session) -> None:
    _, task = _setup(client)
    session.add(
        Message(
            task_id=task["id"],
            sender_kind=ActorKind.AGENT,
            sender_agent_id=None,
            recipient_kind=RecipientKind.TEAM,
            message_type=MessageType.NOTE,
            content="x",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
