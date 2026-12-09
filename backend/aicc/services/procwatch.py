"""Lokale Prozessüberwachung für beobachtete Claude-Code-Sitzungen (Windows, nur Standardbibliothek).

Die HTTP-Hooks von Claude Code enthalten keine Prozess-ID. Der Hook-Aufruf kommt aber über eine lokale
TCP-Verbindung vom Claude-Code-Prozess selbst – über die TCP-Tabelle des Systems lässt sich der Besitzer
dieser Verbindung ermitteln. Später genügt ein lokaler Blick, ob der Prozess noch läuft: so wird ein
geschlossenes VS-Code-Fenster (oder ein Absturz) erkannt, auch wenn kein SessionEnd mehr ankommt.

Die Startzeit des Prozesses wird mitgespeichert, damit eine wiederverwendete PID nicht als „lebt noch“ gilt.
shortcut: nur Windows; andere Systeme liefern None und fallen auf den Heartbeat-Timeout zurück.
"""

from __future__ import annotations

import ctypes
import socket
import sys
from ctypes import wintypes
from typing import Any

_AF_INET, _AF_INET6 = 2, 23
_TCP_TABLE_OWNER_PID_ALL = 5
_ERROR_INSUFFICIENT_BUFFER = 122
_ERROR_ACCESS_DENIED = 5
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


class _Row4(ctypes.Structure):
    _fields_ = [
        ("state", wintypes.DWORD),
        ("local_addr", wintypes.DWORD),
        ("local_port", wintypes.DWORD),
        ("remote_addr", wintypes.DWORD),
        ("remote_port", wintypes.DWORD),
        ("pid", wintypes.DWORD),
    ]


class _Row6(ctypes.Structure):
    _fields_ = [
        ("local_addr", ctypes.c_ubyte * 16),
        ("local_scope", wintypes.DWORD),
        ("local_port", wintypes.DWORD),
        ("remote_addr", ctypes.c_ubyte * 16),
        ("remote_scope", wintypes.DWORD),
        ("remote_port", wintypes.DWORD),
        ("state", wintypes.DWORD),
        ("pid", wintypes.DWORD),
    ]


def _rows(family: int, row_type: type[ctypes.Structure]) -> list[Any]:
    iphlpapi = ctypes.WinDLL("iphlpapi")
    size = wintypes.DWORD(0)
    buf = ctypes.create_string_buffer(0)
    for _ in range(5):  # die Tabelle kann zwischen Größenabfrage und Abruf wachsen
        err = iphlpapi.GetExtendedTcpTable(
            buf, ctypes.byref(size), False, family, _TCP_TABLE_OWNER_PID_ALL, 0
        )
        if err == 0:
            break
        if err != _ERROR_INSUFFICIENT_BUFFER:
            return []
        buf = ctypes.create_string_buffer(size.value)
    else:
        return []
    count = wintypes.DWORD.from_buffer(buf).value
    # Aufbau: DWORD dwNumEntries, danach die Zeilen (beide Zeilentypen sind auf 4 Byte ausgerichtet)
    return list((row_type * count).from_buffer(buf, ctypes.sizeof(wintypes.DWORD)))


def connection_owner(client_port: int, server_port: int) -> int | None:
    """PID des Prozesses, der die lokale Verbindung client_port → server_port geöffnet hat."""
    if sys.platform != "win32":
        return None
    for family, row_type in ((_AF_INET, _Row4), (_AF_INET6, _Row6)):
        for row in _rows(family, row_type):
            local = socket.ntohs(row.local_port & 0xFFFF)
            remote = socket.ntohs(row.remote_port & 0xFFFF)
            if local == client_port and remote == server_port and row.pid:
                return int(row.pid)
    return None


def _kernel32() -> ctypes.WinDLL:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def process_started(pid: int) -> int | None:
    """Startzeit (Windows-FILETIME) eines laufenden Prozesses; None, wenn er nicht (mehr) läuft.
    PermissionError, wenn Windows die Abfrage verweigert (Zustand unbekannt)."""
    if sys.platform != "win32":
        return None
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        if ctypes.get_last_error() == _ERROR_ACCESS_DENIED:
            raise PermissionError(pid)
        return None
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != _STILL_ACTIVE:
            return None
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def is_alive(pid: int, started: int | None) -> bool | None:
    """True/False, ob genau dieser Prozess noch läuft; None, wenn sich das nicht feststellen lässt."""
    if sys.platform != "win32":
        return None
    try:
        now_started = process_started(pid)
    except PermissionError:
        return None
    if now_started is None:
        return False
    return started is None or now_started == started
