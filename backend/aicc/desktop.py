"""Desktop-Start: Backend im Hintergrund, Oberfläche als eigenes App-Fenster auf dem gewünschten Monitor.

Gestartet von ``AI Command Center.exe`` (siehe tools/launcher) bzw. ``python -m aicc desktop``:

1. Läuft das Backend schon (z. B. zweiter Klick auf die .exe), wird nur das Fenster geöffnet.
   Sonst startet das Backend in diesem Prozess und läuft weiter, auch wenn das Fenster geschlossen wird
   (Hooks, Telemetrie und Läufe brauchen es).
2. Das Fenster ist Microsoft Edge (oder Chrome) im App-Modus (``--app``) mit eigenem Profil, damit es
   ohne Tabs/Adressleiste erscheint und keine Sitzungen des normalen Browsers berührt.
3. Ziel-Monitor laut Einstellung ``AICC_DESKTOP_MONITOR`` (Standard: ``left`` = der Monitor ganz links).
   Unter Windows wird das Fenster nach dem Öffnen über die Win32-API auf diesen Monitor gelegt und maximiert.

Ohne Windows (z. B. Tests) gibt es keine Monitorliste – dann öffnet sich nur der Standardbrowser.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from aicc.config import Settings

log = logging.getLogger(__name__)
WINDOW_TITLE = "AI Command Center"


@dataclass(frozen=True)
class Monitor:
    left: int
    top: int
    right: int
    bottom: int
    # Arbeitsbereich ohne Taskleiste
    work_left: int
    work_top: int
    work_right: int
    work_bottom: int
    primary: bool

    @property
    def width(self) -> int:
        return self.work_right - self.work_left

    @property
    def height(self) -> int:
        return self.work_bottom - self.work_top


def pick_monitor(monitors: list[Monitor], choice: str) -> Monitor | None:
    """left = kleinste x-Position, right = größte, primary = Hauptmonitor, Zahl = Index von links."""
    if not monitors:
        return None
    ordered = sorted(monitors, key=lambda m: (m.left, m.top))
    if choice == "right":
        return ordered[-1]
    if choice == "primary":
        return next((m for m in ordered if m.primary), ordered[0])
    if choice.isdigit():
        index = int(choice)
        return ordered[index] if index < len(ordered) else ordered[-1]
    return ordered[0]


# ------------------------------------------------------------------ Windows (Win32 über ctypes)
def _windll() -> Any:
    # getattr: gleiche Typprüfung unter Windows und Linux (windll gibt es nur unter Windows)
    import ctypes

    return getattr(ctypes, "windll")  # noqa: B009


def _winfunctype() -> Any:
    import ctypes

    return getattr(ctypes, "WINFUNCTYPE")  # noqa: B009


def _win_dpi_aware() -> None:
    import ctypes

    windll = _windll()
    try:  # Pro-Monitor-DPI (v2): Koordinaten in echten Pixeln, auch bei unterschiedlicher Skalierung
        windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        with contextlib.suppress(AttributeError, OSError):
            windll.shcore.SetProcessDpiAwareness(2)


def list_monitors() -> list[Monitor]:
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    user32 = _windll().user32
    found: list[Monitor] = []
    callback_type = _winfunctype()(
        ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )

    def _cb(hmon: int, _hdc: int, _rect: object, _data: int) -> int:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r, w = info.rcMonitor, info.rcWork
            found.append(
                Monitor(
                    r.left, r.top, r.right, r.bottom, w.left, w.top, w.right, w.bottom, bool(info.dwFlags & 1)
                )
            )
        return 1

    user32.EnumDisplayMonitors(None, None, callback_type(_cb), 0)
    return found


def _find_window(title: str, timeout: float) -> int | None:
    import ctypes
    from ctypes import wintypes

    user32 = _windll().user32
    enum_type = _winfunctype()(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    hits: list[int] = []

    def _cb(hwnd: int, _l: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if title in buf.value:
                hits.append(hwnd)
        return True

    callback = enum_type(_cb)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hits.clear()
        user32.EnumWindows(callback, 0)
        if hits:
            return hits[0]
        time.sleep(0.25)
    return None


def _place_window(hwnd: int, mon: Monitor) -> None:
    user32 = _windll().user32
    sw_restore, sw_maximize = 9, 3
    swp_nozorder, swp_showwindow = 0x0004, 0x0040
    # Erst wiederherstellen und verschieben, dann maximieren – maximiert wird auf dem Monitor des Fensters.
    user32.ShowWindow(hwnd, sw_restore)
    user32.SetWindowPos(
        hwnd, None, mon.work_left, mon.work_top, mon.width, mon.height, swp_nozorder | swp_showwindow
    )
    user32.ShowWindow(hwnd, sw_maximize)
    user32.SetForegroundWindow(hwnd)


# ------------------------------------------------------------------ Browser im App-Modus
def find_browser() -> str | None:
    candidates = [shutil.which("msedge"), shutil.which("chrome")]
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates += [
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
            ]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def browser_args(browser: str, url: str, profile_dir: Path, mon: Monitor | None) -> list[str]:
    args = [
        browser,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if mon is not None:
        args += [
            f"--window-position={mon.work_left},{mon.work_top}",
            f"--window-size={mon.width},{mon.height}",
        ]
    return args


def open_window(settings: Settings, url: str) -> str:
    """Öffnet das App-Fenster und legt es auf den gewünschten Monitor. Gibt eine Beschreibung zurück."""
    if sys.platform == "win32":
        _win_dpi_aware()
    monitors = list_monitors()
    mon = pick_monitor(monitors, settings.desktop_monitor)
    browser = find_browser()
    if browser is None:
        webbrowser.open(url)
        return "Kein Edge/Chrome gefunden – Standardbrowser geöffnet (ohne Monitorwahl)."
    profile = Path(settings.runs_dir).resolve().parent / "desktop-profile"
    profile.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(  # noqa: S603 - fester Programmpfad, Argumentliste ohne Shell
        browser_args(browser, url, profile, mon),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    if sys.platform != "win32" or mon is None:
        return f"Fenster geöffnet ({os.path.basename(browser)})."
    hwnd = _find_window(WINDOW_TITLE, timeout=20)
    if hwnd is None:
        return "Fenster geöffnet, aber nicht gefunden – Position konnte nicht gesetzt werden."
    _place_window(hwnd, mon)
    where = f"Monitor bei x={mon.left} ({mon.right - mon.left}×{mon.bottom - mon.top})"
    return f"Fenster auf {where} geöffnet ({len(monitors)} Monitor(e) erkannt)."


# ------------------------------------------------------------------ Backend
def backend_running(settings: Settings, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{settings.port}/api/health", timeout=timeout) as resp:
            return bool(resp.status == 200)
    except OSError:
        return False


def _file_logging(settings: Settings) -> None:
    log_dir = Path(settings.runs_dir).resolve().parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / "desktop.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)


EXIT_SCHEMA = 3  # wie `aicc migrate`/`serve`: Schema fehlt, ist veraltet oder unbekannt
EXIT_LOCKED = 4  # wie `aicc migrate`/`serve`: Sperre belegt (Migration oder anderes Backend läuft)
READY_TIMEOUT = 60  # Sekunden bis zur Bereitschaft des eigenen Servers
SHUTDOWN_TIMEOUT = 5  # Sekunden, die „Beenden“ auf offene Anfragen/Verbindungen wartet


def run(settings: Settings, *, show_window: bool = True) -> int:
    _file_logging(settings)
    url = f"http://127.0.0.1:{settings.port}/"
    if backend_running(settings):
        if show_window:
            log.info("Backend läuft bereits – öffne nur das Fenster")
            log.info(open_window(settings, url))
        else:
            log.info("Backend läuft bereits – nichts zu tun")
        return 0

    from aicc.db import SchemaError
    from aicc.main import create_app

    try:
        app = create_app(settings)
    except SchemaError as exc:
        log.error("Start verweigert (Datenbankschema, ADR 0032): %s", exc)
        return EXIT_SCHEMA
    if not app.state.ui_available:
        log.error(
            "Oberfläche nicht gebaut (%s fehlt) – bitte scripts\\build-exe.ps1 ausführen",
            settings.frontend_dist,
        )
        return 2

    import uvicorn

    # Ohne Zeitlimit wartet uvicorn beim Beenden unbegrenzt auf Verbindungen – der Prozess hielte die Sperre.
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        log_config=None,
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT,
    )
    server = uvicorn.Server(config)

    def _stop() -> None:
        # Kurz verzögert, damit die Antwort auf „Beenden“ noch beim Fenster ankommt
        threading.Timer(0.5, lambda: setattr(server, "should_exit", True)).start()

    app.state.shutdown = (
        _stop  # nur in der Desktop-App: Health meldet desktop=true, /api/system/shutdown geht
    )
    thread = threading.Thread(target=server.run, name="aicc-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + READY_TIMEOUT
    while not backend_running(settings, timeout=1):
        if not thread.is_alive():
            if app.state.startup_locked:
                log.error("Start verweigert (Sperre belegt, ADR 0032): %s", app.state.startup_error)
                return EXIT_LOCKED
            if app.state.startup_error:  # Schema, nicht der Port
                log.error("Start verweigert (Datenbankschema, ADR 0032): %s", app.state.startup_error)
                return EXIT_SCHEMA
            log.error("Backend konnte nicht starten (Port %s belegt?)", settings.port)
            return 1
        if time.monotonic() >= deadline:
            # Nicht beenden (ADR 0032): der Server-Thread läuft weiter; der Launcher meldet den Fehler.
            log.error("Backend antwortet nach %s s nicht auf %s – Start hängt", READY_TIMEOUT, url)
            thread.join()
            return 1
        time.sleep(0.3)
    if show_window:
        log.info(open_window(settings, url))
    else:
        log.info("Backend läuft ohne Fenster: %s", url)
    thread.join()  # Backend läuft weiter, bis „Beenden“ gewählt oder der Prozess beendet wird
    log.info("Command Center beendet")
    return 0
