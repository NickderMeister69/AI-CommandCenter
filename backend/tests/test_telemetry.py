"""OpenTelemetry-Empfang (OTLP/HTTP, JSON) für Tokens, Kosten und angemeldetes Konto.

Die Ereignisse folgen der Claude-Code-Doku (https://code.claude.com/docs/en/monitoring-usage):
Ereignisname `claude_code.api_request`, Attribute wie `input_tokens`, `cost_usd`, `session.id`,
`user.email`. Alle Werte sind künstliche Testdaten.
"""

from __future__ import annotations

import gzip
import json
from typing import Any

from fastapi.testclient import TestClient

URL = "/api/otel/v1/logs"
HOOK_URL = "/api/observe/claude-code"
SID = "sess-otel-1"
OTEL_HEADERS = {"X-AICC-Client": "claude-code-otel", "Content-Type": "application/json"}


def _kv(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}  # OTLP-JSON: int64 als String
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": str(value)}}


def _record(name: str, **attrs: Any) -> dict[str, Any]:
    base = {
        "event.name": name,
        "event.timestamp": "2026-12-08T09:30:00.000Z",
        "session.id": SID,
        "user.email": "test.person@example.invalid",
        "organization.id": "org-test",
    }
    base.update(attrs)
    return {
        "timeUnixNano": "1796722200000000000",
        "body": {"stringValue": f"claude_code.{name}"},
        "attributes": [_kv(k, v) for k, v in base.items() if v is not None],
    }


def _export(*records: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [_kv("service.name", "claude-code"), _kv("service.version", "2.1.400")]
                },
                "scopeLogs": [{"scope": {"name": "com.anthropic.claude_code"}, "logRecords": list(records)}],
            }
        ]
    }


def _api_request(req_id: str, **overrides: Any) -> dict[str, Any]:
    attrs: dict[str, Any] = {
        "model": "claude-test-model",
        "input_tokens": 1200,
        "output_tokens": 300,
        "cache_read_tokens": 5000,
        "cache_creation_tokens": 800,
        "cost_usd": 0.0125,
        "duration_ms": 2100,
        "client_request_id": req_id,
        "query_source": "repl_main_thread",
    }
    attrs.update(overrides)
    return _record("api_request", **attrs)


def _post(client: TestClient, body: dict[str, Any]) -> int:
    return client.post(URL, content=json.dumps(body), headers=OTEL_HEADERS).status_code


def _detail(client: TestClient) -> dict[str, Any]:
    r = client.get(f"/api/observe/sessions/{SID}")
    assert r.status_code == 200, r.text
    return r.json()


def test_api_requests_are_summed_per_session_and_account_email_is_linked(client: TestClient) -> None:
    assert _post(client, _export(_api_request("r1"), _api_request("r2", output_tokens=100))) == 200
    d = _detail(client)
    assert d["account_email"] == "test.person@example.invalid"
    assert d["claude_version"] == "2.1.400"
    assert (d["input_tokens"], d["output_tokens"]) == (2400, 400)
    assert (d["cache_read_tokens"], d["cache_creation_tokens"]) == (10000, 1600)
    assert d["api_request_count"] == 2
    assert d["cost_usd_micros"] == 25000
    assert d["model"] == "claude-test-model"
    usage = d["usage"]
    assert usage["total"]["total_tokens"] == 2400 + 400 + 10000 + 1600
    assert usage["total"]["cost_complete"] is True
    assert [m["model"] for m in usage["by_model"]] == ["claude-test-model"]
    assert len(usage["recent"]) == 2
    # Ohne Hooks ist über den Arbeitszustand nichts bekannt – das wird so angezeigt.
    assert "nur Verbrauchsdaten" in d["status_detail"]


def test_repeated_export_is_not_counted_twice(client: TestClient) -> None:
    body = _export(_api_request("dup-1"))
    assert _post(client, body) == 200
    assert _post(client, body) == 200  # Exporter wiederholt nach Zeitüberschreitung
    assert _detail(client)["api_request_count"] == 1


def test_tokens_are_attributed_to_subagent_from_hooks(client: TestClient) -> None:
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    headers = {"X-AICC-Hook-Token": token, "X-AICC-Account": "privat", "X-AICC-Capture": "metadata"}
    for payload in (
        {"hook_event_name": "SessionStart", "source": "startup"},
        {"hook_event_name": "SubagentStart", "agent_id": "agent-7", "agent_type": "Explore"},
    ):
        r = client.post(HOOK_URL, json={"session_id": SID, "cwd": "/p", **payload}, headers=headers)
        assert r.status_code == 204
    body = _export(
        _api_request("m1"),
        _api_request("s1", agent_id="agent-7", **{"agent.name": "Explore"}, input_tokens=50, output_tokens=5),
    )
    assert _post(client, body) == 200
    d = _detail(client)
    agents = {a["agent_id"]: a for a in d["agents"]}
    assert agents["main"]["input_tokens"] == 1200
    assert agents["agent-7"]["input_tokens"] == 50
    assert agents["agent-7"]["agent_type"] == "Explore"
    assert d["account_label"] == "privat"
    assert d["input_tokens"] == 1250


def test_cost_missing_marks_totals_incomplete(client: TestClient) -> None:
    assert _post(client, _export(_api_request("c1", cost_usd=None))) == 200
    total = _detail(client)["usage"]["total"]
    assert total["cost_complete"] is False
    assert total["cost_usd_micros"] == 0


def test_cost_micros_attribute_is_preferred(client: TestClient) -> None:
    assert _post(client, _export(_api_request("c2", cost_usd=9.0, cost_usd_micros=4321))) == 200
    assert _detail(client)["cost_usd_micros"] == 4321


def test_api_errors_counted_and_other_events_ignored(client: TestClient) -> None:
    body = _export(
        _record("api_error", error="overloaded", status_code="529"),
        _record("user_prompt", prompt_length=42),
        _record("tool_result", tool_name="Read"),
    )
    assert _post(client, body) == 200
    d = _detail(client)
    assert d["api_error_count"] == 1
    assert d["api_request_count"] == 0


def test_gzip_body_is_accepted(client: TestClient) -> None:
    raw = gzip.compress(json.dumps(_export(_api_request("g1"))).encode())
    r = client.post(URL, content=raw, headers={**OTEL_HEADERS, "Content-Encoding": "gzip"})
    assert r.status_code == 200
    assert _detail(client)["api_request_count"] == 1


def test_protobuf_is_rejected_clearly(client: TestClient) -> None:
    r = client.post(
        URL, content=b"\x0a\x00", headers={"X-AICC-Client": "x", "Content-Type": "application/x-protobuf"}
    )
    assert r.status_code == 415
    assert "http/json" in r.json()["detail"]


def test_missing_client_header_is_rejected(client: TestClient) -> None:
    bare = TestClient(client.app, base_url="http://127.0.0.1")  # ohne Standard-Header X-AICC-Client
    r = bare.post(
        URL, content=json.dumps(_export(_api_request("h1"))), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 403


def test_invalid_payload_is_rejected(client: TestClient) -> None:
    r = client.post(URL, content=b"{not json", headers=OTEL_HEADERS)
    assert r.status_code == 422
    r = client.post(URL, content=json.dumps({"resourceLogs": "x"}), headers=OTEL_HEADERS)
    assert r.status_code == 422


def test_usage_overview_groups_by_account_model_and_day(client: TestClient) -> None:
    from aicc.models import utcnow

    stamp = utcnow().isoformat()
    assert (
        _post(
            client,
            _export(
                _api_request("u1", **{"event.timestamp": stamp}),
                _api_request("u2", model="claude-other", **{"event.timestamp": stamp}),
            ),
        )
        == 200
    )
    r = client.get("/api/observe/usage", params={"days": 7})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["today"]["api_request_count"] == 2
    assert data["total"]["total_tokens"] == 2 * (1200 + 300 + 5000 + 800)
    assert data["by_account"][0]["account_email"] == "test.person@example.invalid"
    assert {m["model"] for m in data["by_model"]} == {"claude-test-model", "claude-other"}
    assert len(data["by_day"]) == 7
    assert data["by_day"][-1]["api_request_count"] == 2


def test_usage_overview_days_zero_covers_everything(client: TestClient) -> None:
    from datetime import timedelta

    from aicc.models import utcnow

    old = utcnow() - timedelta(days=100)
    body = _export(
        _api_request("a1", **{"event.timestamp": old.isoformat()}),
        _api_request("a2", **{"event.timestamp": utcnow().isoformat()}),
    )
    assert _post(client, body) == 200

    week = client.get("/api/observe/usage", params={"days": 7}).json()
    assert week["total"]["api_request_count"] == 1

    data = client.get("/api/observe/usage", params={"days": 0}).json()
    assert data["total"]["api_request_count"] == 2
    assert data["since"].startswith(old.date().isoformat())
    assert data["days"] == 101
    assert len(data["by_day"]) == 101
    assert data["by_day"][0]["api_request_count"] == 1


def test_usage_event_is_published(client: TestClient) -> None:
    assert _post(client, _export(_api_request("e1"))) == 200
    types = [e["type"] for e in client.get("/api/events").json()]
    assert "observed.usage" in types


def test_old_sessions_purge_includes_api_requests(client: TestClient) -> None:
    from datetime import timedelta

    from sqlalchemy import func, select

    from aicc.models import ObservedApiRequest, ObservedSession, utcnow
    from aicc.services import observe

    assert _post(client, _export(_api_request("p1"))) == 200
    with client.app.state.session_factory() as db:  # type: ignore[attr-defined]
        obs = db.get(ObservedSession, SID)
        assert obs is not None
        obs.last_event_at = utcnow() - timedelta(days=40)
        db.commit()
        assert observe.purge_old(db, 30) == 1
        assert db.scalar(select(func.count()).select_from(ObservedApiRequest)) == 0


def test_purge_keeps_daily_usage(client: TestClient) -> None:
    from datetime import timedelta

    from sqlalchemy import func, select

    from aicc.models import ObservedApiRequest, ObservedSession, ObservedUsageDay, utcnow
    from aicc.services import observe, telemetry

    def purge(db, sid: str) -> None:  # type: ignore[no-untyped-def]
        obs = db.get(ObservedSession, sid)
        assert obs is not None
        obs.last_event_at = utcnow() - timedelta(days=40)
        db.commit()
        assert observe.purge_old(db, 30) == 1

    old = utcnow() - timedelta(days=45)
    assert _post(client, _export(_api_request("k1"))) == 200
    assert _post(client, _export(_api_request("k2", **{"session.id": "zweite"}))) == 200
    with client.app.state.session_factory() as db:  # type: ignore[attr-defined]
        for req in db.scalars(select(ObservedApiRequest)):
            req.occurred_at = old
        db.commit()
        before = telemetry.usage_overview(db, days=0)
        purge(db, SID)
        purge(db, "zweite")  # gleicher Tag, gleiches Konto und Modell: eine Zeile
        assert db.scalar(select(func.count()).select_from(ObservedApiRequest)) == 0
        assert db.scalar(select(func.count()).select_from(ObservedUsageDay)) == 1
        after = telemetry.usage_overview(db, days=0)
        for key in ("total", "by_account", "by_model", "by_day", "since"):
            assert after[key] == before[key]
        assert after["total"]["api_request_count"] == 2
        assert telemetry.usage_overview(db, days=7)["total"]["api_request_count"] == 0


def test_session_without_hooks_gets_label_from_same_email(client: TestClient) -> None:
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    headers = {"X-AICC-Hook-Token": token, "X-AICC-Account": "privat", "X-AICC-Capture": "metadata"}
    client.post(HOOK_URL, json={"session_id": SID, "hook_event_name": "SessionStart"}, headers=headers)
    assert _post(client, _export(_api_request("l1"))) == 200
    other = _api_request("l2", **{"session.id": "ohne-hooks"})
    assert _post(client, _export(other)) == 200
    r = client.get("/api/observe/sessions/ohne-hooks")
    assert r.json()["account_label"] == "privat"


def test_old_sessions_are_not_listed_as_open(client: TestClient) -> None:
    from datetime import timedelta

    from aicc.models import ObservedSession, utcnow

    # aktueller Zeitstempel: ein fester wäre nach 12 h nicht mehr "offen"
    assert _post(client, _export(_api_request("o1", **{"event.timestamp": utcnow().isoformat()}))) == 200
    assert [s["id"] for s in client.get("/api/observe/sessions", params={"active_only": True}).json()] == [
        SID
    ]
    with client.app.state.session_factory() as db:  # type: ignore[attr-defined]
        obs = db.get(ObservedSession, SID)
        assert obs is not None
        obs.last_event_at = utcnow() - timedelta(hours=13)
        db.commit()
    assert client.get("/api/observe/sessions", params={"active_only": True}).json() == []
    assert len(client.get("/api/observe/sessions").json()) == 1
