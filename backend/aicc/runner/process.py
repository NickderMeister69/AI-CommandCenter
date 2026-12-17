"""Ausführung externer Prozesse mit Timeout, Abbruch und zeilenweiser Ausgabe.

Bewusst mit Threads statt asyncio-Subprozessen: funktioniert unabhängig von der Event-Loop
(unter Windows unterstützt nur die Proactor-Loop Subprozesse).

- stdout und stderr werden zusammengeführt und zeilenweise gemeldet.
- Jede Zeile wird vor der Weitergabe auf Secrets geprüft und bereinigt.
- Abbruch/Timeout beenden den **gesamten Prozessbaum** (Windows: taskkill /T, POSIX: Prozessgruppe).
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from aicc.domain.secrets_guard import redact

log = logging.getLogger(__name__)

_TERMINATE_GRACE_SECONDS = 3.0
_TASKKILL_TIMEOUT_SECONDS = 8.0  # taskkill darf das Herunterfahren nicht unbegrenzt blockieren
_WAIT_AFTER_KILL_SECONDS = 10.0


@dataclass(frozen=True)
class ProcessSpec:
    argv: list[str]
    cwd: str
    stdin: str | None = None
    timeout_seconds: int = 1800
    env: dict[str, str] | None = None


@dataclass
class ProcessOutcome:
    exit_code: int | None
    timed_out: bool
    cancelled: bool
    duration_ms: int
    line_count: int
    tail: str
    error: str | None = None
    pid: int | None = None
    tail_truncated: bool = field(default=False)
    # Direkt ausgeführte Agenten (z. B. Ollama): Verbindung kam zustande / gelieferte Verbrauchsdaten
    started: bool = False
    usage: Any = None
    internal: bool = False  # Ausnahme im Runner selbst (failure_kind internal_error, ADR 0028)

    @property
    def succeeded(self) -> bool:
        return self.error is None and not self.timed_out and not self.cancelled and self.exit_code == 0


def resolve_executable(name: str) -> str | None:
    """Findet ein Programm im PATH (unter Windows auch .cmd/.bat-Shims, z. B. von npm)."""
    if os.path.isabs(name):
        return name if os.path.isfile(name) else None
    return shutil.which(name)


def kill_tree(proc: subprocess.Popen[str], *, taskkill_timeout: float = _TASKKILL_TIMEOUT_SECONDS) -> None:
    """Beendet den Prozessbaum von `proc` (nur über das übergebene Popen-Objekt, nie über eine fremde PID).

    Wirft nicht: Ein fehlgeschlagener oder zu langsamer Versuch wird protokolliert; unter Windows
    folgt dann `proc.kill()` für den Elternprozess. Das Ergebnis prüft der Aufrufer über `proc.poll()`.
    """
    if proc.poll() is not None:
        return
    if sys.platform == "win32":  # direkte Prüfung, damit mypy den POSIX-Zweig plattformgerecht ausblendet
        try:
            subprocess.run(  # noqa: S603 - fester Befehl, PID ist eine Zahl
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],  # noqa: S607
                capture_output=True,
                check=False,
                timeout=taskkill_timeout,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            log.warning(
                "taskkill fehlgeschlagen, Rückfall auf Popen.kill() (nur Elternprozess)",
                extra={"pid": proc.pid, "reason": type(exc).__name__},
            )
            with contextlib.suppress(OSError):
                proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except OSError as exc:
            log.warning("killpg fehlgeschlagen", extra={"pid": proc.pid, "reason": type(exc).__name__})
            return
        deadline = time.monotonic() + _TERMINATE_GRACE_SECONDS
        while time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)


def run_process(
    spec: ProcessSpec,
    *,
    on_line: Callable[[str], None] | None = None,
    on_start: Callable[[int], None] | None = None,
    on_process: Callable[[subprocess.Popen[str]], None] | None = None,
    cancel: threading.Event | None = None,
    tail_chars: int = 20_000,
) -> ProcessOutcome:
    """Führt `spec` aus und blockiert bis zum Ende. Wirft keine Ausnahmen für Prozessfehler."""
    started = time.monotonic()
    cancel = cancel or threading.Event()

    executable = resolve_executable(spec.argv[0]) if spec.argv else None
    if executable is None:
        return ProcessOutcome(
            exit_code=None,
            timed_out=False,
            cancelled=False,
            duration_ms=0,
            line_count=0,
            tail="",
            error=f"Programm nicht gefunden: {spec.argv[0] if spec.argv else '(leer)'}",
        )
    if not os.path.isdir(spec.cwd):
        return ProcessOutcome(
            None, False, False, 0, 0, "", error=f"Arbeitsordner existiert nicht: {spec.cwd}"
        )

    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True

    env = {**os.environ, **(spec.env or {})}
    env.setdefault("PYTHONIOENCODING", "utf-8")

    try:
        proc = subprocess.Popen(  # noqa: S603 - argv vom Benutzer konfiguriert, kein Shell-Aufruf
            [executable, *spec.argv[1:]],
            cwd=spec.cwd,
            stdin=subprocess.PIPE if spec.stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            **kwargs,  # type: ignore[call-overload]
        )
    except OSError as exc:
        return ProcessOutcome(None, False, False, 0, 0, "", error=f"Start fehlgeschlagen: {exc}")

    if on_process:
        on_process(proc)  # Manager merkt sich das Handle, um beim Herunterfahren gezielt zu beenden
    if on_start:
        on_start(proc.pid)

    tail: deque[str] = deque()
    tail_len = 0
    truncated = False
    line_count = 0
    lock = threading.Lock()

    def _reader() -> None:
        nonlocal tail_len, truncated, line_count
        if proc.stdout is None:  # durch stdout=PIPE ausgeschlossen
            return
        for raw in proc.stdout:
            line = redact(raw.rstrip("\r\n"))
            with lock:
                line_count += 1
                tail.append(line)
                tail_len += len(line) + 1
                while tail_len > tail_chars and len(tail) > 1:
                    tail_len -= len(tail.popleft()) + 1
                    truncated = True
            if on_line:
                on_line(line)

    reader = threading.Thread(target=_reader, name=f"aicc-out-{proc.pid}", daemon=True)
    reader.start()

    if spec.stdin is not None:

        def _writer() -> None:
            if proc.stdin is None:  # durch stdin=PIPE ausgeschlossen
                return
            try:
                proc.stdin.write(spec.stdin or "")
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass  # Prozess liest stdin nicht vollständig – kein Fehler des Runners

        threading.Thread(target=_writer, name=f"aicc-in-{proc.pid}", daemon=True).start()

    deadline = started + spec.timeout_seconds
    timed_out = cancelled = False
    while proc.poll() is None:
        if cancel.is_set():
            cancelled = True
            kill_tree(proc)
            break
        if time.monotonic() > deadline:
            timed_out = True
            kill_tree(proc)
            break
        time.sleep(0.05)

    stuck_error: str | None = None
    try:
        proc.wait(timeout=_WAIT_AFTER_KILL_SECONDS)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            proc.wait(timeout=_WAIT_AFTER_KILL_SECONDS)
        except subprocess.TimeoutExpired:
            stuck_error = f"Prozess ließ sich nicht beenden (PID {proc.pid})"
            log.warning(stuck_error, extra={"pid": proc.pid})
    reader.join(timeout=5)
    if cancel.is_set() and not timed_out and not cancelled and stuck_error is None and proc.returncode != 0:
        cancelled = True  # von außen beendet (z. B. Herunterfahren), nachdem der Abbruch gesetzt wurde

    with lock:
        text = "\n".join(tail)
        count = line_count
    return ProcessOutcome(
        exit_code=proc.returncode,
        timed_out=timed_out,
        cancelled=cancelled,
        duration_ms=int((time.monotonic() - started) * 1000),
        line_count=count,
        tail=text,
        pid=proc.pid,
        tail_truncated=truncated,
        error=stuck_error,
    )
