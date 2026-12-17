"""R2: Runner-Shutdown mit Deadline – Prozess-Registry, begrenztes Beenden, späte Worker.

Alle Prozesse stammen aus diesen Tests (sys.executable); nie wird anhand einer fremden oder
gespeicherten PID beendet.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.config import RUNNER_SHUTDOWN_TIMEOUT, SHUTDOWN_TIMEOUT, Settings
from aicc.runner import process
from aicc.runner.manager import RunManager
from aicc.runner.process import ProcessOutcome, ProcessSpec, run_process
from tests.test_runner import _cli_agent, _project, _task, _wait_run
from tests.test_runner_shutdown import _add, _manager

SLEEP_CODE = "import time; time.sleep(60)"


def _spawn(code: str = SLEEP_CODE) -> subprocess.Popen[str]:
    """Startet einen eigenen Test-Kindprozess in neuer Gruppe/Sitzung (wie run_process)."""
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        **kwargs,
    )


@pytest.fixture
def children() -> Iterator[list[subprocess.Popen[str]]]:
    procs: list[subprocess.Popen[str]] = []
    yield procs
    for p in procs:  # Aufräumen: nur selbst gestartete Prozesse
        if p.poll() is None:
            p.kill()
        p.wait(timeout=10)


def _wait_for(path: Path, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert path.exists()


# --------------------------------------------------------------------------- Konfiguration
def test_runner_deadline_is_separate_and_longer_than_request_deadline() -> None:
    assert SHUTDOWN_TIMEOUT == 5
    assert RUNNER_SHUTDOWN_TIMEOUT == 15


# --------------------------------------------------------------------------- Registry / Shutdown
def test_shutdown_kills_late_worker_process_via_registry(
    settings: Settings, children: list[subprocess.Popen[str]], caplog: pytest.LogCaptureFixture
) -> None:
    m = _manager(settings)
    child = _spawn()
    children.append(child)
    _add(m, "stur", honours_cancel=False, sleep_s=3)
    m._register_process("stur", child)

    with caplog.at_level(logging.INFO, logger="aicc.runner.manager"):
        late = m.shutdown(timeout=0.3)

    assert late == ["run-stur"]
    assert child.poll() is not None  # über das Popen-Objekt beendet
    msgs = [r for r in caplog.records if getattr(r, "run_id", None) == "stur"]
    assert msgs
    assert any(getattr(r, "pid", None) == child.pid for r in msgs)  # Run-ID, PID und Ergebnis im Log
    assert any(getattr(r, "kill_result", None) == "beendet" for r in msgs)


def test_shutdown_does_not_kill_already_finished_process(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, children: list[subprocess.Popen[str]]
) -> None:
    m = _manager(settings)
    child = _spawn("pass")
    children.append(child)
    child.wait(timeout=15)
    calls: list[object] = []
    monkeypatch.setattr("aicc.runner.manager.kill_tree", lambda p, **kw: calls.append(p))
    _add(m, "stur", honours_cancel=False, sleep_s=3)
    m._register_process("stur", child)
    assert m.shutdown(timeout=0.3) == ["run-stur"]
    assert calls == []  # poll() is not None → kein Kill-Aufruf


def test_shutdown_never_kills_unregistered_process_by_pid(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, children: list[subprocess.Popen[str]]
) -> None:
    """Ein fremder Prozess (hier mit „gespeicherter“ PID) bleibt unberührt: ohne Popen-Objekt kein Kill."""
    m = _manager(settings)
    foreign = _spawn()
    children.append(foreign)
    calls: list[object] = []
    monkeypatch.setattr("aicc.runner.manager.kill_tree", lambda p, **kw: calls.append(p))
    _add(m, "stur", honours_cancel=False, sleep_s=3)  # später Worker ohne registrierten Prozess
    assert m.shutdown(timeout=0.3) == ["run-stur"]
    assert calls == []
    assert foreign.poll() is None


def test_registry_holds_the_popen_during_run_and_is_empty_afterwards(
    client: TestClient, tmp_path: Path
) -> None:
    marker = tmp_path / "gestartet.txt"
    code = f"import time; open(r'{marker}', 'w').write('x'); print('läuft', flush=True); time.sleep(60)"
    task = _task(client, _project(client, tmp_path), _cli_agent(client, code))
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    _wait_for(marker)
    with runner._lock:
        proc = runner._procs[run_id]
    assert client.get(f"/api/runs/{run_id}").json()["pid"] == proc.pid  # dieselbe Identität wie die DB-PID
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    assert _wait_run(client, run_id)["status"] == "cancelled"
    assert runner.wait_idle(15)
    assert runner._procs == {}


def test_hanging_cancel_is_ended_by_shutdown_and_run_is_interrupted(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Normaler Abbruchweg versagt (kill_tree wirkungslos): shutdown beendet über die Registry."""
    marker = tmp_path / "gestartet.txt"
    code = f"import time; open(r'{marker}', 'w').write('x'); print('läuft', flush=True); time.sleep(60)"
    task = _task(client, _project(client, tmp_path), _cli_agent(client, code))
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    follow_ups: list[object] = []
    runner.after_run.append(follow_ups.append)
    monkeypatch.setattr(process, "kill_tree", lambda proc, **kw: None)  # nur der Pfad in run_process

    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    _wait_for(marker)
    with runner._lock:
        proc = runner._procs[run_id]
    late = runner.shutdown(timeout=0.5)
    assert len(late) == 1
    assert proc.poll() is not None or proc.wait(timeout=10) is not None
    run = _wait_run(client, run_id)
    assert run["status"] == "interrupted"
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "blocked"
    assert follow_ups == []


# --------------------------------------------------------------------------- run_process
def test_on_process_receives_the_popen_before_on_start(tmp_path: Path) -> None:
    seen: list[str] = []
    got: list[subprocess.Popen[str]] = []
    spec = ProcessSpec(argv=[sys.executable, "-c", "print('hi')"], cwd=str(tmp_path), timeout_seconds=30)
    out = run_process(
        spec,
        on_process=lambda p: (seen.append("process"), got.append(p)),
        on_start=lambda pid: seen.append("start"),
    )
    assert out.succeeded
    assert seen == ["process", "start"]
    assert got[0].pid == out.pid


def _tree_code(heartbeat: Path, started: Path) -> str:
    """Eltern startet ein Kind-Programm, das einen Herzschlag schreibt (läuft, solange der Baum lebt)."""
    child = (
        "import time,pathlib\n"
        f"p=pathlib.Path(r'{heartbeat}')\n"
        "while True:\n"
        "    p.write_text(str(time.time()))\n"
        "    time.sleep(0.05)\n"
    )
    return (
        "import subprocess,sys,time,pathlib\n"
        f"subprocess.Popen([sys.executable,'-c',{child!r}])\n"
        f"pathlib.Path(r'{started}').write_text('x')\n"
        "time.sleep(60)\n"
    )


def _kill_tree_check(tmp_path: Path) -> None:
    heartbeat, started = tmp_path / "herzschlag.txt", tmp_path / "gestartet.txt"
    cancel = threading.Event()
    spec = ProcessSpec(
        argv=[sys.executable, "-c", _tree_code(heartbeat, started)], cwd=str(tmp_path), timeout_seconds=60
    )
    result: list[ProcessOutcome] = []
    t = threading.Thread(target=lambda: result.append(run_process(spec, cancel=cancel)), daemon=True)
    t.start()
    _wait_for(started)
    _wait_for(heartbeat)
    cancel.set()
    t.join(timeout=30)
    assert not t.is_alive()
    assert result[0].cancelled
    time.sleep(0.3)  # letzte Schreibvorgänge abklingen lassen
    before = heartbeat.read_text()
    time.sleep(0.5)
    assert heartbeat.read_text() == before  # Enkelprozess schreibt nicht mehr → ganzer Baum beendet


@pytest.mark.skipif(sys.platform != "win32", reason="Prozessbaum über taskkill /T nur unter Windows")
def test_windows_process_tree_is_killed(tmp_path: Path) -> None:
    _kill_tree_check(tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="Prozessgruppe (killpg) nur unter POSIX")
def test_posix_process_group_is_killed(tmp_path: Path) -> None:
    _kill_tree_check(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill nur unter Windows")
def test_taskkill_timeout_is_handled_and_falls_back_to_the_popen_handle(
    monkeypatch: pytest.MonkeyPatch, children: list[subprocess.Popen[str]]
) -> None:
    child = _spawn()
    children.append(child)

    def hang(*args: object, **kwargs: object) -> None:
        assert kwargs.get("timeout")  # begrenzt
        raise subprocess.TimeoutExpired(cmd="taskkill", timeout=1)

    monkeypatch.setattr(process.subprocess, "run", hang)
    process.kill_tree(child)  # wirft nicht
    assert child.wait(timeout=10) is not None  # Rückfall: Popen.kill() trifft zumindest den Elternprozess


class _StuckProc:
    """Prozess, der sich nie beenden lässt (poll() None, wait() läuft ab)."""

    pid = 424242
    returncode: int | None = None
    stdout = None
    stdin = None

    def poll(self) -> None:
        return None

    def wait(self, timeout: float | None = None) -> int:
        raise subprocess.TimeoutExpired(cmd="stuck", timeout=timeout or 0)

    def kill(self) -> None:
        pass


def test_wait_timeout_gives_a_controlled_outcome_instead_of_an_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    killed: list[object] = []
    monkeypatch.setattr(process.subprocess, "Popen", lambda *a, **k: _StuckProc())
    monkeypatch.setattr(process, "kill_tree", lambda proc, **kw: killed.append(proc))
    cancel = threading.Event()
    cancel.set()
    spec = ProcessSpec(argv=[sys.executable, "-c", "pass"], cwd=str(tmp_path), timeout_seconds=30)
    start = time.monotonic()
    out = run_process(spec, cancel=cancel)
    assert time.monotonic() - start < 30  # zwei begrenzte wait()-Versuche
    assert len(killed) == 2  # Abbruch + zweiter Versuch
    assert out.cancelled
    assert out.error and "nicht beenden" in out.error
    assert not out.internal  # kein INTERNAL_ERROR
    assert not out.succeeded


def test_external_kill_while_cancel_is_set_counts_as_cancelled(tmp_path: Path) -> None:
    """Von außen beendet (z. B. durch shutdown), während der Abbruch gesetzt ist: gilt als abgebrochen,
    nicht als Fehler."""
    cancel = threading.Event()

    def on_process(p: subprocess.Popen[str]) -> None:
        p.kill()
        p.wait(timeout=10)
        cancel.set()

    spec = ProcessSpec(argv=[sys.executable, "-c", SLEEP_CODE], cwd=str(tmp_path), timeout_seconds=60)
    out = run_process(spec, cancel=cancel, on_process=on_process)
    assert out.cancelled
    assert not out.succeeded


# --------------------------------------------------------------------------- späte Finalisierung
def test_late_finalize_after_engine_dispose_is_interrupted_without_follow_up(
    client: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "gestartet.txt"
    code = f"import time; open(r'{marker}', 'w').write('x'); print('läuft', flush=True); time.sleep(60)"
    task = _task(client, _project(client, tmp_path), _cli_agent(client, code))
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    follow_ups: list[object] = []
    runner.after_run.append(follow_ups.append)
    release = threading.Event()
    original = runner._finalize_run

    def slow_finalize(run_id: str, outcome: ProcessOutcome) -> None:
        release.wait(30)  # der Worker erreicht _finalize_run erst nach Ablauf der Frist und dispose()
        original(run_id, outcome)

    monkeypatch.setattr(runner, "_finalize_run", slow_finalize)
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    _wait_for(marker)

    with caplog.at_level(logging.ERROR):
        late = runner.shutdown(timeout=0.5)
        assert len(late) == 1  # Worker hängt vor _finalize_run
        client.app.state.engine.dispose()  # type: ignore[attr-defined]  # wie im Lifespan-finally
        release.set()
        assert runner.wait_idle(30)

    run = _wait_run(client, run_id)
    assert run["status"] == "interrupted"
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "blocked"
    assert follow_ups == []
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
