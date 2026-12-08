from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aicc.config import Settings
from aicc.domain.enums import AgentStatus
from aicc.main import create_app
from aicc.models import Agent
from tests.conftest import BASE_URL, CLIENT_HEADERS, make_agent


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "example.org"])  # noqa: S104
def test_non_loopback_host_rejected(host: str) -> None:
    with pytest.raises(ValidationError, match="Loopback"):
        Settings(host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
def test_loopback_host_allowed(host: str) -> None:
    assert Settings(host=host).host == host


def test_restart_resets_stale_agent_status(settings: Settings) -> None:
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        a = make_agent(client)
        factory = client.app.state.session_factory  # type: ignore[attr-defined]
        with factory() as s:
            agent = s.get(Agent, a["id"])
            agent.status = AgentStatus.BUSY
            s.commit()
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        after = client.get(f"/api/agents/{a['id']}").json()
        assert after["status"] == "offline"
        assert "neu gestartet" in after["status_reason"]
        types = [e["type"] for e in client.get("/api/events", params={"agent_id": a["id"]}).json()]
        assert "agent.status_reset" in types
