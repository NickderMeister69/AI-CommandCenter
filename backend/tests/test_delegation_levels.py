"""Durchsetzung der Freigabestufen bei Delegation, Zuweisung und Laufstart (ADR 0017, 0031).

Alle Läufe gehen an den Ollama-Test-Server aus test_ollama.py; die Datenbank ist je Test eine eigene Datei.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, AssignmentRole, ReleaseLevel, RiskLevel, TaskCategory
from aicc.models import Agent, Task
from aicc.schemas import AssignmentCreate
from aicc.services import release, tasks
from aicc.services.errors import ConflictError, ValidationFailedError
from tests.test_ollama import FakeOllama, _agent

ORCH = "/api/orchestrator/tasks"


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    yield f
    f.close()


def _h(client: TestClient) -> dict[str, str]:
    return {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]


def _delegate(client: TestClient, agent: str = "Lokal Qwen", **body: Any) -> Any:
    data = {"agent": agent, "title": "t", "description": "d", "start": False}
    data.update(body)
    return client.post(ORCH, json=data, headers=_h(client))


def _level(client: TestClient, agent: dict, category: str, level: str) -> None:
    url = f"/api/agents/{agent['id']}/levels/{category}"
    r = client.put(url, json={"level": level, "reason": "Testfreigabe"})
    assert r.status_code == 200, r.text


def _task_count(client: TestClient) -> int:
    return len(client.get("/api/tasks").json())


def _rest_task(client: TestClient, category: str = "research", risk: str = "low") -> dict:
    r = client.post("/api/tasks", json={"title": "t", "category": category, "risk_level": risk})
    assert r.status_code == 201, r.text
    return r.json()


def _patch(client: TestClient, task_id: str, **fields: Any) -> None:
    version = client.get(f"/api/tasks/{task_id}").json()["version"]
    r = client.patch(f"/api/tasks/{task_id}", json={**fields, "expected_version": version})
    assert r.status_code == 200, r.text


def _assign(client: TestClient, task: dict, agent: dict) -> Any:
    return client.post(
        f"/api/tasks/{task['id']}/assignments", json={"agent_id": agent["id"], "reason": "test"}
    )


# ------------------------------------------------------------------ Mindeststufe (eine Quelle)
@pytest.mark.parametrize(
    ("risk", "complexity"), list(itertools.product(list(RiskLevel), list(release.COMPLEXITIES)))
)
def test_required_level_never_demands_or_grants_autonomous(risk: RiskLevel, complexity: Any) -> None:
    needed = release.required_level(risk, complexity)
    assert needed is not ReleaseLevel.AUTONOMOUS
    high = risk in (RiskLevel.HIGH, RiskLevel.CRITICAL) or complexity == "complex"
    assert needed is (ReleaseLevel.REVIEW if high else ReleaseLevel.ASSISTED)


def test_policy_and_benchmark_use_the_same_source() -> None:
    from aicc.services import benchmark, policy

    assert policy.required_level is release.required_level
    assert benchmark.level_of is release.level_of
    assert policy.required_level(RiskLevel.CRITICAL, "simple") is ReleaseLevel.REVIEW


# ------------------------------------------------------------------ Gesperrte Kategorien
def test_locked_category_rejected_on_every_path(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    r = _delegate(client, category="programming", risk_level="low", complexity="simple")
    assert r.status_code == 409 and "gesperrt" in r.text
    assert _task_count(client) == 0  # abgelehnte Delegation hinterlässt keine Aufgabe
    task = _rest_task(client, category="programming")
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "gesperrt" in r.text
    assert client.get(f"/api/tasks/{task['id']}").json()["responsible_agent_id"] is None


# ------------------------------------------------------------------ Unzureichende Stufe, Risiko
@pytest.mark.parametrize("risk", ["high", "critical"])
def test_high_and_critical_risk_need_review(client: TestClient, fake: FakeOllama, risk: str) -> None:
    agent = _agent(client, fake)  # research: Startwert assisted
    r = _delegate(client, category="research", risk_level=risk, complexity="simple")
    assert r.status_code == 409 and "mindestens review" in r.text, r.text
    assert _task_count(client) == 0
    r = _assign(client, _rest_task(client, risk=risk), agent)
    assert r.status_code == 409 and "mindestens review" in r.text
    _level(client, agent, "research", "review")
    assert _delegate(client, category="research", risk_level=risk, complexity="simple").status_code == 201
    _level(client, agent, "research", "autonomous")
    assert _delegate(client, category="research", risk_level=risk, complexity="complex").status_code == 201


def test_complex_task_needs_review(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    r = _delegate(client, category="research", risk_level="low", complexity="complex")
    assert r.status_code == 409 and "Komplexität complex" in r.text
    assert _task_count(client) == 0
    _level(client, agent, "research", "review")
    assert _delegate(client, category="research", risk_level="low", complexity="complex").status_code == 201


def test_allowed_delegation_starts_run(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)  # research: assisted – reicht für „complex“ nicht (ADR 0031)
    r = _delegate(client, category="research", risk_level="medium", complexity="complex", start=True)
    assert r.status_code == 409 and "Komplexität complex" in r.text, r.text
    assert _task_count(client) == 0
    _level(client, agent, "research", "review")
    r = _delegate(client, category="research", risk_level="medium", complexity="complex", start=True)
    assert r.status_code == 201, r.text
    assert r.json()["run_id"] is not None


# ------------------------------------------------------------------ Fehlende oder ungültige Angaben
@pytest.mark.parametrize(
    "body",
    [
        {"complexity": "normal"},  # Risiko fehlt
        {"risk_level": "low"},  # Komplexität fehlt
        {},
        {"risk_level": "unbekannt", "complexity": "normal"},
        {"risk_level": "low", "complexity": "trivial"},
        {"risk_level": None, "complexity": "normal"},
        {"risk_level": "LOW", "complexity": "normal"},
    ],
)
def test_missing_or_invalid_risk_is_never_a_silent_release(
    client: TestClient, fake: FakeOllama, body: dict
) -> None:
    _agent(client, fake)
    r = _delegate(client, category="research", **body)
    assert r.status_code == 422, r.text
    assert _task_count(client) == 0


@pytest.mark.parametrize(
    ("risk", "complexity"), [(None, "normal"), ("hoch", "normal"), ("low", None), ("low", "")]
)
def test_service_rejects_invalid_risk_information(
    client: TestClient, fake: FakeOllama, session: Session, risk: Any, complexity: Any
) -> None:
    agent = session.get(Agent, _agent(client, fake)["id"])
    assert agent is not None
    with pytest.raises(ValidationFailedError):
        release.ensure_release(session, agent, TaskCategory.RESEARCH, risk, complexity)


# ---------------------------------------------------------------- Ungültige Agenten- und Stufenkonfiguration
def test_unknown_and_disabled_agent(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    assert _delegate(client, "Gibt es nicht", risk_level="low", complexity="simple").status_code == 404
    assert client.post(f"/api/agents/{agent['id']}/disable").status_code in (200, 204)
    assert _delegate(client, risk_level="low", complexity="simple").status_code == 409


@pytest.mark.parametrize("broken", ["kaputt", None, ValueError("Stufe unlesbar"), LookupError("fehlt")])
def test_unreadable_level_fails_closed(
    client: TestClient, fake: FakeOllama, monkeypatch: pytest.MonkeyPatch, broken: Any
) -> None:
    _agent(client, fake)

    def level_of(*_: Any) -> Any:
        if isinstance(broken, Exception):
            raise broken
        return broken

    monkeypatch.setattr(release, "level_of", level_of)
    r = _delegate(client, category="research", risk_level="low", complexity="simple")
    assert r.status_code == 409 and "gesperrt" in r.text
    assert _task_count(client) == 0


# ------------------------------------------------------------------ Umgehungsversuche
def test_raising_risk_after_assignment_blocks_the_run(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    r = _delegate(client, category="research", risk_level="low", complexity="simple")
    task_id = r.json()["task_id"]
    _patch(client, task_id, risk_level="critical")
    _level(client, agent, "research", "assisted")
    # Der Start prüft das aktuelle Risiko, nicht das bei der Zuweisung.
    r = client.post(f"/api/tasks/{task_id}/runs")
    assert r.status_code == 409 and "Risiko critical" in r.text and "mindestens review" in r.text
    r = client.post(f"{ORCH}/{task_id}/runs", headers=_h(client))
    assert r.status_code == 409 and "Risiko critical" in r.text


def test_changing_category_after_assignment_blocks_the_run(client: TestClient, fake: FakeOllama) -> None:
    _level(client, _agent(client, fake), "research", "review")
    task_id = _delegate(client, category="research", risk_level="low", complexity="simple").json()["task_id"]
    _patch(client, task_id, category="architecture")
    r = client.post(f"/api/tasks/{task_id}/runs")
    assert r.status_code == 409 and "gesperrt" in r.text


def test_lowered_level_blocks_later_run(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    task_id = _delegate(client, category="research", risk_level="high", complexity="simple").json()["task_id"]
    _level(client, agent, "research", "assisted")  # z. B. Abstufung über die Korrekturquote (ADR 0020)
    assert client.post(f"/api/tasks/{task_id}/runs").status_code == 409


def test_reassignment_is_checked(client: TestClient, fake: FakeOllama) -> None:
    good = _agent(client, fake)
    weak = _agent(client, fake, name="Schwach")
    _level(client, good, "research", "review")
    task = _rest_task(client, risk="high")
    assert _assign(client, task, good).status_code == 201
    r = _assign(client, task, weak)
    assert r.status_code == 409 and "mindestens review" in r.text
    assert client.get(f"/api/tasks/{task['id']}").json()["responsible_agent_id"] == good["id"]


def test_non_responsible_roles_do_not_grant_runs(client: TestClient, fake: FakeOllama) -> None:
    good = _agent(client, fake)
    weak = _agent(client, fake, name="Schwach")
    _level(client, good, "research", "review")
    task = _rest_task(client, risk="high")
    r = client.post(
        f"/api/tasks/{task['id']}/assignments",
        json={"agent_id": weak["id"], "role": "reviewer", "reason": "nur lesen"},
    )
    assert r.status_code == 201  # Prüfer führen keinen Lauf aus
    assert client.post(f"/api/tasks/{task['id']}/runs").status_code == 409  # kein verantwortlicher Agent


def test_internal_benchmark_flags_do_not_exempt_real_tasks(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    agent = _agent(client, fake)
    task = _rest_task(client, category="programming")
    with pytest.raises(ConflictError, match="gesperrt"):
        tasks.assign(
            session, task["id"], AssignmentCreate(agent_id=agent["id"], reason="Test"), benchmark=True
        )
    # Zustand direkt in der Datenbank setzen (wie nach einer früheren, gültigen Zuweisung)
    row = session.get(Task, task["id"])
    assert row is not None
    row.responsible_agent_id = agent["id"]
    row.status = tasks.S.ASSIGNED
    session.commit()
    runner = client.app.state.runner  # type: ignore[attr-defined]
    for kwargs in ({"benchmark": True}, {"retry_of": "irgendein-lauf", "actor": ActorKind.SYSTEM}, {}):
        with pytest.raises(ConflictError) as exc:
            runner.start_run(session, task["id"], **kwargs)
        assert any("gesperrt" in d for d in exc.value.details), exc.value.details
        session.rollback()


def test_team_subtask_run_is_checked(client: TestClient, fake: FakeOllama, session: Session) -> None:
    """team.advance startet Teilaufgaben über start_run – dieselbe Prüfung greift."""
    from aicc.services import team

    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    parent = client.post(
        f"{ORCH.rsplit('/', 1)[0]}/team-tasks",
        json={"title": "Team", "complexity": "simple"},
        headers=_h(client),
    ).json()["task_id"]
    task_id = _delegate(
        client, category="research", risk_level="low", complexity="simple", parent=parent
    ).json()["task_id"]
    _patch(client, task_id, risk_level="high")
    _level(client, agent, "research", "assisted")
    runner = client.app.state.runner  # type: ignore[attr-defined]
    with pytest.raises(ConflictError) as exc:
        runner.start_run(session, task_id, actor=ActorKind.SYSTEM)
    assert "Risiko high" in " ".join(exc.value.details), exc.value.details
    session.rollback()
    assert task_id not in team.advance(session, runner)


def test_assign_role_default_is_responsible() -> None:
    assert AssignmentCreate(agent_id="a", reason="Test").role is AssignmentRole.RESPONSIBLE


# ------------------------------------------------------------------ REST: abgelehnte Zuweisungen
def _snapshot(client: TestClient, task_id: str) -> tuple[Any, Any]:
    """Aufgabe samt Zuweisungen und ihre Ereignisse – eine Ablehnung darf beides nicht verändern."""
    detail = client.get(f"/api/tasks/{task_id}").json()
    evts = client.get("/api/events", params={"task_id": task_id, "limit": 1000}).json()
    return detail, evts


def _post_assign(client: TestClient, task_id: str, **body: Any) -> Any:
    return client.post(f"/api/tasks/{task_id}/assignments", json={"reason": "test", **body})


def test_rest_assign_unknown_agent_is_404(client: TestClient) -> None:
    task = _rest_task(client)
    before = _snapshot(client, task["id"])
    r = _post_assign(client, task["id"], agent_id="gibt-es-nicht")
    assert r.status_code == 404
    assert _snapshot(client, task["id"]) == before


def test_rest_assign_unknown_task_is_404(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    assert _post_assign(client, "gibt-es-nicht", agent_id=agent["id"]).status_code == 404
    assert _task_count(client) == 0


def test_rest_assign_disabled_agent_is_409(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    assert client.post(f"/api/agents/{agent['id']}/disable").status_code == 200
    task = _rest_task(client)
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "deaktiviert" in r.text
    assert _snapshot(client, task["id"]) == before


def test_rest_assign_locked_category_leaves_no_trace(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    task = _rest_task(client, category="architecture")
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "gesperrt" in r.text
    after = _snapshot(client, task["id"])
    assert after == before
    assert after[0]["responsible_agent_id"] is None and after[0]["assignments"] == []


@pytest.mark.parametrize("risk", ["high", "critical"])
def test_rest_assign_too_low_level_leaves_no_trace(client: TestClient, fake: FakeOllama, risk: str) -> None:
    agent = _agent(client, fake)  # research: assisted
    task = _rest_task(client, risk=risk)
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "mindestens review" in r.text
    assert _snapshot(client, task["id"]) == before


@pytest.mark.parametrize("broken", [ValueError("kaputt"), LookupError("unbekannt")])
def test_rest_assign_unreadable_level_fails_closed(
    client: TestClient, fake: FakeOllama, monkeypatch: pytest.MonkeyPatch, broken: Exception
) -> None:
    agent = _agent(client, fake)
    task = _rest_task(client)

    def level_of(*_: Any) -> Any:
        raise broken

    monkeypatch.setattr(release, "level_of", level_of)
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "gesperrt" in r.text
    assert _snapshot(client, task["id"]) == before


def test_rest_assign_invalid_stored_level_fails_closed(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    """Ungültiger Wert in agent_category_levels (nur in der Test-Datenbank, CHECK umgangen)."""
    from sqlalchemy import text

    agent = _agent(client, fake)
    _level(client, agent, "research", "assisted")  # legt die Zeile an (sonst gilt der Startwert)
    task = _rest_task(client)
    session.execute(text("PRAGMA ignore_check_constraints = ON"))
    done = session.execute(
        text("UPDATE agent_category_levels SET level = 'unsinn' WHERE agent_id = :a"),
        {"a": agent["id"]},
    )
    assert done.rowcount == 1  # type: ignore[attr-defined]
    session.commit()
    session.execute(text("PRAGMA ignore_check_constraints = OFF"))
    session.expire_all()
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "gesperrt" in r.text
    assert _snapshot(client, task["id"]) == before


@pytest.mark.parametrize(
    "body",
    [
        {"role": "chef"},  # unbekannte Rolle
        {"reason": "ab"},  # Begründung zu kurz
        {"reason": "x" * 2001},  # Begründung zu lang
    ],
)
def test_rest_assign_invalid_payload_is_422(client: TestClient, fake: FakeOllama, body: dict) -> None:
    agent = _agent(client, fake)
    task = _rest_task(client)
    before = _snapshot(client, task["id"])
    assert _post_assign(client, task["id"], agent_id=agent["id"], **body).status_code == 422
    assert _snapshot(client, task["id"]) == before


def test_rest_assign_missing_agent_id_is_422(client: TestClient) -> None:
    task = _rest_task(client)
    assert _post_assign(client, task["id"]).status_code == 422


def test_rest_assign_completed_task_is_409(client: TestClient, fake: FakeOllama, session: Session) -> None:
    agent = _agent(client, fake)
    task = _rest_task(client)
    row = session.get(Task, task["id"])
    assert row is not None
    row.status = tasks.S.CANCELLED
    session.commit()
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "Abgeschlossene" in r.text
    assert _snapshot(client, task["id"]) == before


def test_rest_assign_duplicate_role_is_409(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    task = _rest_task(client)
    assert _assign(client, task, agent).status_code == 201
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "bereits" in r.text
    assert _snapshot(client, task["id"]) == before


def test_rest_benchmark_flag_in_body_is_ignored(client: TestClient, fake: FakeOllama) -> None:
    """Die Benchmark-Ausnahme ist über die API nicht erreichbar."""
    agent = _agent(client, fake)
    task = _rest_task(client, category="programming")
    before = _snapshot(client, task["id"])
    r = _post_assign(client, task["id"], agent_id=agent["id"], benchmark=True)
    assert r.status_code == 409 and "gesperrt" in r.text
    assert _snapshot(client, task["id"]) == before


@pytest.mark.parametrize("role", ["reviewer", "contributor"])
def test_rest_non_responsible_roles_are_not_level_checked(
    client: TestClient, fake: FakeOllama, role: str
) -> None:
    """Bekannte Lücke (Entscheidung 4, ADR 0031): Prüfer und Mitwirkende werden nicht stufengeprüft.
    Sie bekommen aber keinen Lauf – der Status bleibt, kein verantwortlicher Agent."""
    agent = _agent(client, fake)
    task = _rest_task(client, category="architecture")  # für den Agenten gesperrt
    r = _post_assign(client, task["id"], agent_id=agent["id"], role=role)
    assert r.status_code == 201
    detail = r.json()
    assert detail["responsible_agent_id"] is None and detail["status"] == task["status"]
    assert client.post(f"/api/tasks/{task['id']}/runs").status_code == 409


# ------------------------------------------------------------------ Oberaufgaben-Kette (ADR 0031, Nachtrag)
def _rest_subtask(client: TestClient, parent: str, risk: str = "low", category: str = "research") -> Any:
    return client.post(
        "/api/tasks", json={"title": "t", "category": category, "risk_level": risk, "parent_id": parent}
    )


def _chain(client: TestClient, *risks: str) -> list[str]:
    """Kette von Aufgaben, jede die Oberaufgabe der nächsten."""
    ids: list[str] = []
    for risk in risks:
        r = (
            _rest_subtask(client, ids[-1], risk)
            if ids
            else client.post("/api/tasks", json={"title": "t", "category": "research", "risk_level": risk})
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    return ids


def test_effective_risk_is_max_over_whole_chain(client: TestClient, session: Session) -> None:
    top, _mid, leaf = _chain(client, "low", "low", "low")
    _patch(client, top, risk_level="critical")  # Oberaufgabe nachträglich hochgestuft
    task = session.get(Task, leaf)
    assert task is not None
    assert release.effective_risk(session, task) is RiskLevel.CRITICAL
    assert release.effective_requirement(session, task, "normal") is ReleaseLevel.REVIEW
    own = session.get(Task, top)
    assert own is not None and release.effective_risk(session, own) is RiskLevel.CRITICAL


def test_effective_risk_without_parent_is_own_risk(client: TestClient, session: Session) -> None:
    task = session.get(Task, _rest_task(client, risk="medium")["id"])
    assert task is not None and release.effective_risk(session, task) is RiskLevel.MEDIUM
    assert release.effective_requirement(session, task, "complex") is ReleaseLevel.REVIEW


def test_effective_risk_cycle_fails_closed(client: TestClient, session: Session) -> None:
    a, b = _chain(client, "low", "low")
    row = session.get(Task, a)
    assert row is not None
    row.parent_id = b  # Zyklus a → b → a (nur in der Test-Datenbank)
    session.commit()
    leaf = session.get(Task, b)
    assert leaf is not None
    with pytest.raises(ConflictError, match="zyklisch"):
        release.effective_risk(session, leaf)


def test_effective_risk_self_parent_fails_closed(client: TestClient, session: Session) -> None:
    row = session.get(Task, _rest_task(client)["id"])
    assert row is not None
    row.parent_id = row.id
    session.commit()
    with pytest.raises(ConflictError, match="zyklisch"):
        release.effective_risk(session, row)


def test_effective_risk_too_deep_fails_closed(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(release, "MAX_PARENT_DEPTH", 2)
    leaf = session.get(Task, _chain(client, "low", "low", "low", "low")[-1])
    assert leaf is not None
    with pytest.raises(ConflictError, match="zu tief"):
        release.effective_risk(session, leaf)


def test_effective_risk_missing_parent_fails_closed(session: Session) -> None:
    orphan = Task(title="t", category=TaskCategory.RESEARCH, risk_level=RiskLevel.LOW, parent_id="fehlt")
    with pytest.raises(ConflictError, match="fehlt"):
        release.effective_risk(session, orphan)


def test_effective_risk_unreadable_risk_fails_closed(session: Session) -> None:
    broken = Task(title="t", category=TaskCategory.RESEARCH, risk_level="unsinn")  # type: ignore[arg-type]
    with pytest.raises(ConflictError, match="unlesbar"):
        release.effective_risk(session, broken)


def test_rest_weaker_subtask_is_rejected_without_trace(client: TestClient) -> None:
    top, mid = _chain(client, "low", "high")  # mittlere Ebene trägt das höhere Risiko
    before = _task_count(client)
    for risk in ("low", "medium"):
        r = _rest_subtask(client, mid, risk)
        assert r.status_code == 422 and "Oberaufgabe" in r.text
    assert _task_count(client) == before
    assert _rest_subtask(client, mid, "high").status_code == 201
    assert _rest_subtask(client, mid, "critical").status_code == 201
    _patch(client, top, risk_level="critical")
    assert _rest_subtask(client, mid, "high").status_code == 422  # Kette, nicht nur direkte Oberaufgabe


def test_delegate_weaker_subtask_is_rejected_without_trace(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    parent = _rest_task(client, risk="high")["id"]
    _patch(client, parent, complexity="simple")  # nur das Risiko soll hier ablehnen
    before = _task_count(client)
    r = _delegate(client, category="research", risk_level="low", complexity="simple", parent=parent)
    assert r.status_code == 422 and "Risiko low liegt unter" in r.text, r.text
    assert _task_count(client) == before
    r = _delegate(client, category="research", risk_level="high", complexity="simple", parent=parent)
    assert r.status_code == 201, r.text


def test_lowering_subtask_risk_below_parent_is_rejected(client: TestClient) -> None:
    _, leaf = _chain(client, "high", "critical")
    version = client.get(f"/api/tasks/{leaf}").json()["version"]
    r = client.patch(f"/api/tasks/{leaf}", json={"risk_level": "medium", "expected_version": version})
    assert r.status_code == 422 and "Oberaufgabe" in r.text
    detail = client.get(f"/api/tasks/{leaf}").json()
    assert detail["risk_level"] == "critical" and detail["version"] == version
    _patch(client, leaf, risk_level="high")  # bis auf das Risiko der Oberaufgabe erlaubt


def test_raised_parent_risk_blocks_assign_and_run_of_subtask(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    top, leaf = _chain(client, "low", "low")
    assert _assign(client, {"id": leaf}, agent).status_code == 201
    _patch(client, top, risk_level="high")
    _level(client, agent, "research", "assisted")
    # Das Risiko der Oberaufgabe zählt (Kette), das eigene bleibt „low“.
    r = client.post(f"/api/tasks/{leaf}/runs")
    assert r.status_code == 409 and "Risiko high" in r.text and "mindestens review" in r.text
    r = client.post(f"{ORCH}/{leaf}/runs", headers=_h(client))
    assert r.status_code == 409 and "Risiko high" in r.text
    runner = client.app.state.runner  # type: ignore[attr-defined]
    with pytest.raises(ConflictError):
        runner.start_run(session, leaf, retry_of="irgendein-lauf", actor=ActorKind.SYSTEM)
    session.rollback()
    other = _agent(client, fake, name="Zweiter")
    before = _snapshot(client, leaf)
    r = _assign(client, {"id": leaf}, other)
    assert r.status_code == 409 and "Risiko high" in r.text and "mindestens review" in r.text
    assert _snapshot(client, leaf) == before


def test_team_subtask_blocked_by_raised_team_risk(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    from aicc.services import team

    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    parent = client.post(
        f"{ORCH.rsplit('/', 1)[0]}/team-tasks",
        json={"title": "Team", "complexity": "simple"},
        headers=_h(client),
    ).json()["task_id"]
    task_id = _delegate(
        client, category="research", risk_level="low", complexity="simple", parent=parent
    ).json()["task_id"]
    _patch(client, parent, risk_level="critical")
    _level(client, agent, "research", "assisted")
    runner = client.app.state.runner  # type: ignore[attr-defined]
    with pytest.raises(ConflictError) as exc:
        runner.start_run(session, task_id, actor=ActorKind.SYSTEM)
    assert "Risiko critical" in " ".join(exc.value.details), exc.value.details
    session.rollback()
    assert task_id not in team.advance(session, runner)


def test_quality_gate_uses_effective_risk(client: TestClient, session: Session) -> None:
    top, leaf = _chain(client, "low", "low")
    row = session.get(Task, leaf)
    assert row is not None
    row.result = "Ergebnis"
    session.commit()
    assert tasks.evaluate(session, row).passed  # niedriges Risiko: keine Pflichtprüfung nötig
    _patch(client, top, risk_level="critical")
    session.expire_all()
    row = session.get(Task, leaf)
    assert row is not None and row.risk_level is RiskLevel.LOW  # eigenes Risiko unverändert
    gate = tasks.evaluate(session, row)
    assert not gate.passed and any("critical" in r for r in gate.reasons), gate.reasons


def test_benchmark_exemption_unchanged_for_subtasks() -> None:
    """effective_risk ändert die Benchmark-Ausnahme nicht: ensure_release wird dort nicht aufgerufen."""
    import inspect

    from aicc.runner import manager

    guard = "if not (benchmark and attempts.is_benchmark_task(session, task.id)):"
    for fn in (tasks.assign, manager.RunManager.start_run):
        lines = [line.strip() for line in inspect.getsource(fn).splitlines()]
        calls = [i for i, line in enumerate(lines) if "release.ensure_task_release(" in line]
        assert len(calls) == 1, fn.__qualname__
        # Prüfung sitzt direkt (bzw. im try) unter der unveränderten Benchmark-Ausnahme.
        assert guard in lines[calls[0] - 2 : calls[0]], fn.__qualname__


# ---------------------------------------- Fehlende Komplexität = „complex“ (ADR 0031, Entscheidung 1)
def test_null_complexity_with_assisted_rejects_rest_assign(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)  # research: Startwert assisted
    task = _rest_task(client, risk="low")
    before = _snapshot(client, task["id"])
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "Komplexität complex" in r.text and "mindestens review" in r.text
    assert _snapshot(client, task["id"]) == before


def test_null_complexity_with_assisted_rejects_internal_assign(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    agent = _agent(client, fake)
    task = _rest_task(client, risk="low")
    with pytest.raises(ConflictError) as exc:
        tasks.assign(session, task["id"], AssignmentCreate(agent_id=agent["id"], reason="Test"))
    assert "Komplexität complex" in str(exc.value), str(exc.value)


def test_null_complexity_with_assisted_rejects_run_start(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    task = _rest_task(client, risk="low")
    assert _assign(client, task, agent).status_code == 201
    _level(client, agent, "research", "assisted")
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409 and "Komplexität complex" in r.text
    r = client.post(f"{ORCH}/{task['id']}/runs", headers=_h(client))
    assert r.status_code == 409 and "Komplexität complex" in r.text
    assert client.get(f"/api/tasks/{task['id']}/runs").json() == []


def test_null_complexity_with_review_allows_assign_and_run(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    task = _rest_task(client, risk="low")
    assert _assign(client, task, agent).status_code == 201
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 202, r.text
    assert client.app.state.runner.wait_idle(20)  # type: ignore[attr-defined]


def test_delegated_as_complex_cannot_start_after_demotion(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    task_id = _delegate(client, category="research", risk_level="low", complexity="complex").json()["task_id"]
    _level(client, agent, "research", "assisted")
    r = client.post(f"/api/tasks/{task_id}/runs")
    assert r.status_code == 409 and "mindestens review" in r.text


def test_team_round_keeps_null_complexity_rule(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    from aicc.services import team

    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    parent = client.post(
        f"{ORCH.rsplit('/', 1)[0]}/team-tasks", json={"title": "Team"}, headers=_h(client)
    ).json()["task_id"]
    # Team ohne Einstufung gilt als complex: eine leichtere Teilaufgabe wird abgelehnt (422) …
    weaker = _delegate(client, category="research", risk_level="low", complexity="simple", parent=parent)
    assert weaker.status_code == 422 and "Komplexität simple" in weaker.text
    # … eine gleich schwere angelegt, und nach Herabstufung startet die Teamrunde sie nicht.
    task_id = _delegate(
        client, category="research", risk_level="low", complexity="complex", parent=parent
    ).json()["task_id"]
    _level(client, agent, "research", "assisted")
    runner = client.app.state.runner  # type: ignore[attr-defined]
    assert task_id not in team.advance(session, runner)
    assert client.get(f"/api/tasks/{task_id}/runs").json() == []


@pytest.mark.parametrize(
    ("complexity", "allowed_with_assisted"), [("simple", True), ("normal", True), ("complex", False)]
)
def test_explicit_complexity_keeps_its_requirement(
    client: TestClient, fake: FakeOllama, session: Session, complexity: Any, allowed_with_assisted: bool
) -> None:
    agent = session.get(Agent, _agent(client, fake)["id"])  # research: assisted
    assert agent is not None
    expected = ReleaseLevel.ASSISTED if allowed_with_assisted else ReleaseLevel.REVIEW
    assert release.required_level(RiskLevel.LOW, complexity) is expected
    if allowed_with_assisted:
        release.ensure_release(session, agent, TaskCategory.RESEARCH, RiskLevel.LOW, complexity)
    else:
        with pytest.raises(ConflictError):
            release.ensure_release(session, agent, TaskCategory.RESEARCH, RiskLevel.LOW, complexity)
    # Delegation: seit Migration 0014 gespeichert, die Angabe zählt also wie bei ensure_release.
    if allowed_with_assisted:
        release.ensure_delegation(session, agent, TaskCategory.RESEARCH, RiskLevel.LOW, complexity)
    else:
        with pytest.raises(ConflictError):
            release.ensure_delegation(session, agent, TaskCategory.RESEARCH, RiskLevel.LOW, complexity)


def test_delegation_with_invalid_complexity_is_422_before_level_check(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    agent = session.get(Agent, _agent(client, fake)["id"])
    assert agent is not None
    with pytest.raises(ValidationFailedError):
        release.ensure_delegation(session, agent, TaskCategory.RESEARCH, RiskLevel.LOW, "trivial")


# ------------------------------------------------------------------ Gespeicherte Komplexität (Migration 0014)
COMPLEXITY_VALUES = ["simple", "normal", "complex"]


def _ctask(client: TestClient, complexity: str) -> dict:
    r = client.post("/api/tasks", json={"title": "t", "category": "research", "complexity": complexity})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("value", COMPLEXITY_VALUES)
def test_rest_create_stores_complexity(client: TestClient, value: str) -> None:
    r = client.post("/api/tasks", json={"title": "t", "category": "research", "complexity": value})
    assert r.status_code == 201, r.text
    assert r.json()["complexity"] == value
    assert client.get(f"/api/tasks/{r.json()['id']}").json()["complexity"] == value
    created = client.get("/api/events", params={"task_id": r.json()["id"], "limit": 100}).json()
    assert any(e["type"] == "task.created" and e["data"].get("complexity") == value for e in created)


def test_rest_create_without_complexity_stays_null(client: TestClient) -> None:
    assert _rest_task(client)["complexity"] is None


def test_rest_invalid_complexity_is_422_and_creates_nothing(client: TestClient) -> None:
    before = _task_count(client)
    r = client.post("/api/tasks", json={"title": "t", "category": "research", "complexity": "trivial"})
    assert r.status_code == 422
    assert _task_count(client) == before


@pytest.mark.parametrize("value", COMPLEXITY_VALUES)
def test_patch_sets_and_resets_complexity(client: TestClient, value: str) -> None:
    task = _rest_task(client)
    _patch(client, task["id"], complexity=value)
    assert client.get(f"/api/tasks/{task['id']}").json()["complexity"] == value
    _patch(client, task["id"], complexity=None)  # explizit zurück auf „nicht eingestuft“
    assert client.get(f"/api/tasks/{task['id']}").json()["complexity"] is None


def test_patch_invalid_complexity_is_422_and_changes_nothing(client: TestClient) -> None:
    task = _rest_task(client)
    _patch(client, task["id"], complexity="normal")
    version = client.get(f"/api/tasks/{task['id']}").json()["version"]
    r = client.patch(f"/api/tasks/{task['id']}", json={"complexity": "trivial", "expected_version": version})
    assert r.status_code == 422
    after = client.get(f"/api/tasks/{task['id']}").json()
    assert after["complexity"] == "normal" and after["version"] == version


@pytest.mark.parametrize("value", COMPLEXITY_VALUES)
def test_delegation_stores_complexity(client: TestClient, fake: FakeOllama, value: str) -> None:
    agent = _agent(client, fake)
    _level(client, agent, "research", "review")
    r = _delegate(client, category="research", risk_level="low", complexity=value)
    assert r.status_code == 201, r.text
    assert client.get(f"/api/tasks/{r.json()['task_id']}").json()["complexity"] == value


@pytest.mark.parametrize("value", ["simple", "normal"])
def test_simple_and_normal_run_with_assisted(client: TestClient, fake: FakeOllama, value: str) -> None:
    agent = _agent(client, fake)  # research: assisted (Startwert)
    r = client.post("/api/tasks", json={"title": "t", "category": "research", "complexity": value})
    task = r.json()
    assert _assign(client, task, agent).status_code == 201
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 202, r.text
    assert client.app.state.runner.wait_idle(20)  # type: ignore[attr-defined]


def test_complex_needs_review_for_assign(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)  # research: assisted
    task = _ctask(client, "complex")
    r = _assign(client, task, agent)
    assert r.status_code == 409 and "mindestens review" in r.text


def test_demotion_blocks_assign_and_run_for_stored_complexity(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    simple = _ctask(client, "simple")
    assert _assign(client, simple, agent).status_code == 201
    _level(client, agent, "research", "locked")
    assert client.post(f"/api/tasks/{simple['id']}/runs").status_code == 409
    other = _ctask(client, "simple")
    assert _assign(client, other, agent).status_code == 409
    # complex mit review → assisted: Lauf-Start blockiert.
    _level(client, agent, "research", "review")
    hard = _ctask(client, "complex")
    assert _assign(client, hard, agent).status_code == 201
    _level(client, agent, "research", "assisted")
    r = client.post(f"/api/tasks/{hard['id']}/runs")
    assert r.status_code == 409 and "mindestens review" in r.text
    assert client.get(f"/api/tasks/{hard['id']}/runs").json() == []


def test_rest_subtask_lower_complexity_than_parent_is_422(client: TestClient) -> None:
    parent = _ctask(client, "normal")
    body = {"title": "t", "category": "research", "parent_id": parent["id"]}
    assert client.post("/api/tasks", json={**body, "complexity": "simple"}).status_code == 422
    assert client.post("/api/tasks", json={**body, "complexity": "normal"}).status_code == 201
    assert client.post("/api/tasks", json={**body, "complexity": "complex"}).status_code == 201


def test_team_task_keeps_complexity_and_raised_parent_blocks_subtask(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    from aicc.services import orchestrator

    _agent(client, fake)  # research: assisted
    team_url = f"{ORCH.rsplit('/', 1)[0]}/team-tasks"
    parent = client.post(team_url, json={"title": "Team", "complexity": "simple"}, headers=_h(client))
    assert parent.status_code == 201, parent.text
    parent_id = parent.json()["task_id"]
    assert client.get(f"/api/tasks/{parent_id}").json()["complexity"] == "simple"
    sub = _delegate(client, category="research", risk_level="low", complexity="simple", parent=parent_id)
    assert sub.status_code == 201, sub.text
    sub_id = sub.json()["task_id"]
    session.expire_all()
    task = session.get(Task, sub_id)
    assert task is not None and orchestrator.summary(session, task)["complexity"] == "simple"
    # Oberaufgabe auf complex angehoben → Teilaufgabe verlangt review, keine Herabstufung der Teilaufgabe.
    _patch(client, parent_id, complexity="complex")
    r = client.post(f"/api/tasks/{sub_id}/runs")
    assert r.status_code == 409 and "Komplexität complex" in r.text
    assert client.get(f"/api/tasks/{sub_id}").json()["complexity"] == "simple"
