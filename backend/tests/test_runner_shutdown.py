"""Herunterfahren des RunManagers: eine gemeinsame Frist für alle Threads, nie „erfolgreich“ durch Abbruch."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aicc.config import Settings
from aicc.runner.manager import RunManager
from tests.test_runner import _cli_agent, _project, _task, _wait_run

TOLERANCE_S = 0.5


def _manager(settings: Settings) -> RunManager:
    return RunManager(None, settings)  # type: ignore[arg-type]  # shutdown() braucht keine Datenbank


def _add(manager: RunManager, key: str, *, honours_cancel: bool, sleep_s: float) -> threading.Thread:
    """Hängt einen Thread wie einen Lauf an: reagiert auf Abbruch oder schläft stur weiter."""
    cancel = threading.Event()

    def work() -> None:
        if honours_cancel:
            cancel.wait(sleep_s)
        else:
            time.sleep(sleep_s)

    t = threading.Thread(target=work, name=f"run-{key}", daemon=True)
    manager._cancel[key] = cancel
    manager._threads[key] = t
    t.start()
    return t


def test_single_thread_stops_on_cancel(settings: Settings) -> None:
    m = _manager(settings)
    t = _add(m, "a", honours_cancel=True, sleep_s=30)
    start = time.monotonic()
    assert m.shutdown(timeout=5) == []
    assert time.monotonic() - start < 1
    assert not t.is_alive()


def test_several_threads_stop_in_time(settings: Settings) -> None:
    m = _manager(settings)
    threads = [_add(m, k, honours_cancel=True, sleep_s=30) for k in "abc"]
    assert m.shutdown(timeout=5) == []
    assert not any(t.is_alive() for t in threads)


def test_threads_share_one_deadline(settings: Settings) -> None:
    """Drei Threads, die je 0,6 s brauchen: zusammen ~0,6 s, nicht 3 × 0,6 s."""
    m = _manager(settings)
    threads = [_add(m, k, honours_cancel=False, sleep_s=0.6) for k in "abc"]
    start = time.monotonic()
    assert m.shutdown(timeout=5) == []
    assert time.monotonic() - start < 0.6 + TOLERANCE_S
    assert not any(t.is_alive() for t in threads)


def test_thread_exceeding_deadline_is_reported(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    m = _manager(settings)
    _add(m, "fix", honours_cancel=True, sleep_s=30)
    _add(m, "stur", honours_cancel=False, sleep_s=3)
    start = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="aicc.runner.manager"):
        late = m.shutdown(timeout=0.5)
    assert late == ["run-stur"]
    assert time.monotonic() - start < 0.5 + TOLERANCE_S
    assert any("Frist" in r.getMessage() and r.threads == ["run-stur"] for r in caplog.records)  # type: ignore[attr-defined]


def test_total_time_bounded_with_several_late_threads(settings: Settings) -> None:
    m = _manager(settings)
    for k in "abcd":
        _add(m, k, honours_cancel=False, sleep_s=3)
    start = time.monotonic()
    late = m.shutdown(timeout=0.5)
    assert sorted(late) == ["run-a", "run-b", "run-c", "run-d"]
    assert time.monotonic() - start < 0.5 + TOLERANCE_S


def test_shutdown_cancels_running_run_and_starts_no_follow_up(client: TestClient, tmp_path: Path) -> None:
    marker = tmp_path / "gestartet.txt"
    code = f"import time; open(r'{marker}', 'w').write('x'); print('läuft', flush=True); time.sleep(60)"
    agent = _cli_agent(client, code)
    task = _task(client, _project(client, tmp_path), agent)
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    follow_ups: list[object] = []
    runner.after_run.append(follow_ups.append)

    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    deadline = time.monotonic() + 15
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.exists()

    assert runner.shutdown(timeout=15) == []
    run = _wait_run(client, run_id)
    # ADR 0028: Herunterfahren ist kein Benutzerabbruch und kein Agentenfehler, sondern „unterbrochen“
    assert run["status"] == "interrupted"  # nicht erfolgreich und nicht „abgebrochen“
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "blocked"
    assert follow_ups == []  # keine Folgeläufe während des Herunterfahrens


def test_user_cancel_before_shutdown_stays_cancelled(client: TestClient, tmp_path: Path) -> None:
    marker = tmp_path / "gestartet.txt"
    code = f"import time; open(r'{marker}', 'w').write('x'); print('läuft', flush=True); time.sleep(60)"
    task = _task(client, _project(client, tmp_path), _cli_agent(client, code))
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    deadline = time.monotonic() + 15
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    assert runner.shutdown(timeout=15) == []
    assert _wait_run(client, run_id)["status"] == "cancelled"
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "waiting"
