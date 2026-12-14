"""Ollama-Adapter: echte HTTP-Kommunikation gegen einen lokalen Test-Server.

Der Test-Server bildet NUR FÜR TESTS das dokumentierte Ollama-Protokoll nach
(https://github.com/ollama/ollama/blob/main/docs/api.md): /api/version, /api/tags und /api/chat mit
gestreamten JSON-Zeilen, deren letzte `done: true`, `prompt_eval_count` und `eval_count` enthält.
Er erzeugt keine echten Modellantworten.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.adapters.base import AdapterConfigError, RunRequest
from aicc.adapters.ollama import OllamaAdapter
from tests.conftest import grant


class FakeOllama:
    def __init__(self) -> None:
        self.models = ["qwen2.5:7b", "llama3.2:latest"]
        self.chunks = ["Ursache: ", "Timeout in der\nDatenbank", "verbindung.\nFertig."]
        self.delay = 0.0
        self.status = 200
        self.active = 0
        self.max_active = 0
        self.requests: list[dict[str, Any]] = []
        # optional: Antwort je Anfrage (z. B. je Modell oder Inhalt) statt fester chunks
        self.reply: Callable[[dict[str, Any]], list[str]] | None = None
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # ruhig bleiben
                return

            def _json(self, code: int, data: Any) -> None:
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path == "/api/version":
                    self._json(200, {"version": "0.9.9-test"})
                elif self.path == "/api/tags":
                    self._json(
                        200,
                        {
                            "models": [
                                {
                                    "name": n,
                                    "model": n,
                                    "size": 4_700_000_000,
                                    "details": {
                                        "family": "qwen2",
                                        "parameter_size": "7.6B",
                                        "quantization_level": "Q4_K_M",
                                    },
                                }
                                for n in fake.models
                            ]
                        },
                    )
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                fake.requests.append(body)
                if fake.status != 200:
                    self._json(fake.status, {"error": f"model '{body.get('model')}' not found"})
                    return
                with fake._lock:
                    fake.active += 1
                    fake.max_active = max(fake.max_active, fake.active)
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    for c in fake.reply(body) if fake.reply else fake.chunks:
                        time.sleep(fake.delay)
                        part = {
                            "model": body["model"],
                            "message": {"role": "assistant", "content": c},
                            "done": False,
                        }
                        self.wfile.write((json.dumps(part) + "\n").encode())
                        self.wfile.flush()
                    final = {
                        "model": body["model"],
                        "message": {"role": "assistant", "content": ""},
                        "done": True,
                        "done_reason": "stop",
                        "prompt_eval_count": 120,
                        "eval_count": 34,
                        "total_duration": 1_500_000_000,
                    }
                    self.wfile.write((json.dumps(final) + "\n").encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with fake._lock:
                        fake.active -= 1

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    yield f
    f.close()


def _agent(client: TestClient, fake: FakeOllama, name: str = "Lokal Qwen", model: str = "qwen2.5:7b") -> dict:
    r = client.post(
        "/api/agents",
        json={
            "name": name,
            "provider": "Ollama",
            "model": model,
            "adapter_type": "ollama",
            "kind": "local",
            "capabilities": ["research", "documentation"],
            "permissions": [],
            "config": {"model": model, "base_url": fake.url, "temperature": 0.2, "timeout_seconds": 30},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _task(client: TestClient, agent: dict, title: str = "Logs zusammenfassen") -> dict:
    t = client.post(
        "/api/tasks", json={"title": title, "description": "Bitte kurz", "category": "research"}
    ).json()
    grant(client, agent, "research")
    r = client.post(
        f"/api/tasks/{t['id']}/assignments", json={"agent_id": agent["id"], "reason": "lokal reicht"}
    )
    assert r.status_code == 201, r.text
    return r.json()


def _wait(client: TestClient, run_id: str, timeout: float = 20) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in {"queued", "running"}:
            client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
            return client.get(f"/api/runs/{run_id}").json()
        time.sleep(0.05)
    raise AssertionError("Lauf wurde nicht rechtzeitig beendet")


# ------------------------------------------------------------------ Konfiguration
@pytest.mark.parametrize(
    ("config", "fragment"),
    [
        ({}, "config.model"),
        ({"model": "a b"}, "config.model"),
        ({"model": "m", "base_url": "http://example.com:11434"}, "lokale http-Adresse"),
        ({"model": "m", "base_url": "https://127.0.0.1:11434"}, "lokale http-Adresse"),
        ({"model": "m", "base_url": "http://127.0.0.1:11434/api"}, "nur aus Schema"),
        ({"model": "m", "temperature": 5}, "temperature"),
        ({"model": "m", "num_ctx": 10}, "num_ctx"),
        ({"model": "m", "evil": 1}, "Unbekannte"),
    ],
)
def test_invalid_config_rejected(config: dict[str, Any], fragment: str) -> None:
    with pytest.raises(AdapterConfigError, match=fragment):
        OllamaAdapter.validate_config(config)


def test_list_models_endpoint(client: TestClient, fake: FakeOllama) -> None:
    r = client.get("/api/adapters/ollama/models", params={"base_url": fake.url})
    assert r.status_code == 200, r.text
    assert [m["name"] for m in r.json()] == ["qwen2.5:7b", "llama3.2:latest"]
    assert r.json()[0]["parameter_size"] == "7.6B"


def test_list_models_unreachable_and_remote_rejected(client: TestClient) -> None:
    r = client.get("/api/adapters/ollama/models", params={"base_url": "http://127.0.0.1:1"})
    assert r.status_code == 503
    assert "ollama serve" in r.json()["detail"]
    assert (
        client.get("/api/adapters/ollama/models", params={"base_url": "http://10.0.0.5:11434"}).status_code
        == 422
    )


def test_health_checks_model_installed(client: TestClient, fake: FakeOllama) -> None:
    ok = _agent(client, fake)
    r = client.post(f"/api/agents/{ok['id']}/health")
    assert r.json()["status"] == "ready", r.text
    assert "0.9.9-test" in r.json()["status_reason"]
    missing = _agent(client, fake, name="Fehlt", model="mistral")
    r = client.post(f"/api/agents/{missing['id']}/health")
    assert r.json()["status"] == "error"
    assert "ollama pull mistral" in r.json()["status_reason"]


def test_llama_latest_alias_counts_as_installed(fake: FakeOllama) -> None:
    adapter = OllamaAdapter({"model": "llama3.2", "base_url": fake.url})
    assert adapter.health().reachable is True


# ------------------------------------------------------------------ Läufe
def test_run_streams_answer_records_tokens_and_needs_no_project(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    task = _task(client, agent)
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 202, r.text
    run = _wait(client, r.json()["id"])
    assert run["status"] == "succeeded", run
    assert run["command"][0] == "Ollama"
    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert detail["status"] == "in_review"  # ein Lauf schließt nie selbst ab – das Gate entscheidet
    assert detail["result"] == "Ursache: Timeout in der\nDatenbankverbindung.\nFertig."
    # Anfrage laut Doku: Systemrolle + Aufgabe, Streaming, Optionen
    sent = fake.requests[-1]
    assert sent["stream"] is True and sent["model"] == "qwen2.5:7b"
    assert sent["messages"][0]["role"] == "system"
    assert "Logs zusammenfassen" in sent["messages"][1]["content"]
    assert sent["options"] == {"temperature": 0.2}
    # Ausgabe zeilenweise live gemeldet
    out = [
        e
        for e in client.get("/api/events", params={"task_id": task["id"]}).json()
        if e["type"] == "run.output"
    ]
    lines = [line for e in out for line in e["data"]["lines"]]
    assert lines == ["Ursache: Timeout in der", "Datenbankverbindung.", "Fertig."]
    # Verbrauch: Tokens vom Anbieter gemeldet, Kosten berechnet (lokal 0)
    usage = client.get("/api/usage/summary").json()[0]
    assert usage["input_tokens"] == {"value": 120, "quality": "provider_reported", "missing_records": 0}
    assert usage["output_tokens"]["value"] == 34
    assert usage["cost"]["quality"] == "calculated" and usage["cost"]["value"] == 0
    assert usage["duration_ms"]["quality"] == "measured"
    # Ergebnis als Nachricht des Agenten an den Orchestrator
    msgs = client.get(f"/api/tasks/{task['id']}/messages").json()
    assert msgs[-1]["sender_kind"] == "agent" and msgs[-1]["message_type"] == "result"


def test_local_models_run_one_after_another(client: TestClient, fake: FakeOllama) -> None:
    fake.delay = 0.15
    a1, a2 = _agent(client, fake, "Qwen A"), _agent(client, fake, "Qwen B")
    t1, t2 = _task(client, a1, "Eins"), _task(client, a2, "Zwei")
    r1 = client.post(f"/api/tasks/{t1['id']}/runs").json()
    r2 = client.post(f"/api/tasks/{t2['id']}/runs").json()
    assert _wait(client, r1["id"])["status"] == "succeeded"
    assert _wait(client, r2["id"])["status"] == "succeeded"
    assert fake.max_active == 1  # nie zwei Modelle gleichzeitig auf der Grafikkarte
    types = [e["type"] for e in client.get("/api/events").json()]
    assert "run.waiting_gpu" in types


def test_cancel_stops_generation(client: TestClient, fake: FakeOllama) -> None:
    fake.delay = 0.5
    agent = _agent(client, fake)
    task = _task(client, agent)
    run = client.post(f"/api/tasks/{task['id']}/runs").json()
    deadline = time.monotonic() + 5
    while client.get(f"/api/runs/{run['id']}").json()["status"] != "running" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.post(f"/api/runs/{run['id']}/cancel").status_code == 202
    done = _wait(client, run["id"])
    assert done["status"] == "cancelled"
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "waiting"


def test_model_error_blocks_task(client: TestClient, fake: FakeOllama) -> None:
    fake.status = 404
    agent = _agent(client, fake)
    task = _task(client, agent)
    run = _wait(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed"
    assert "HTTP 404" in run["error"]
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "blocked"


def test_unreachable_ollama_marks_agent_error(client: TestClient) -> None:
    r = client.post(
        "/api/agents",
        json={
            "name": "Weg",
            "provider": "Ollama",
            "adapter_type": "ollama",
            "kind": "local",
            "permissions": [],
            "config": {"model": "qwen2.5:7b", "base_url": "http://127.0.0.1:1", "timeout_seconds": 10},
        },
    )
    agent = r.json()
    task = _task(client, agent)
    run = _wait(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed"
    assert "nicht erreichbar" in run["error"]
    assert client.get(f"/api/agents/{agent['id']}").json()["status"] == "error"


def test_timeout(fake: FakeOllama) -> None:
    fake.delay = 1.0
    adapter = OllamaAdapter({"model": "qwen2.5:7b", "base_url": fake.url, "timeout_seconds": 10})
    adapter.config["timeout_seconds"] = 1  # nur im Test unter die erlaubte Untergrenze, damit er schnell ist
    res = adapter.execute(
        RunRequest(task_id="t", title="x", description="", category="research", working_directory=""),
        on_line=lambda _line: None,
        cancel=threading.Event(),
    )
    assert res.timed_out is True and res.ok is False


def test_recheck_unready_brings_agents_back_without_click(client: TestClient, fake: FakeOllama) -> None:
    from aicc.services import agents
    from tests.conftest import make_agent

    ok = _agent(client, fake)
    missing = _agent(client, fake, name="Fehlt", model="mistral")
    make_agent(client)  # Adapter ohne Implementierung: darf die Prüfung der anderen nicht abbrechen
    with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        assert agents.recheck_unready(s) == 1
        assert agents.recheck_unready(s) == 0  # bereite Agenten werden nicht erneut geprüft
    assert client.get(f"/api/agents/{ok['id']}").json()["status"] == "ready"
    assert client.get(f"/api/agents/{missing['id']}").json()["status"] == "error"
    events = client.get("/api/events", params={"agent_id": missing["id"]}).json()
    assert [e["type"] for e in events].count("agent.health_checked") == 1  # ohne Wechsel kein neues Ereignis
