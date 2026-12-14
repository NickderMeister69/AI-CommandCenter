"""Claude-Code-Konten: Profile, Anmeldestatus, Standardkonto und Starten.

Ein Konto ist ein eigener Konfigurationsordner von Claude Code (`CLAUDE_CONFIG_DIR`, dokumentiert in
https://code.claude.com/docs/en/env-vars). In jedem Ordner meldet man sich einmal selbst mit
`claude auth login` bzw. `/login` an. Das Command Center

- liest den Anmeldestatus nur über den offiziellen Befehl `claude auth status` (JSON),
- schaltet das Standardkonto um, indem es die Benutzer-Umgebungsvariable `CLAUDE_CONFIG_DIR` setzt
  bzw. entfernt (gilt für neu geöffnete Terminals),
- startet auf Wunsch ein neues Terminal mit `claude` und dem gewählten Konto.

Anmeldedaten werden weder gelesen, kopiert noch verändert (keine Manipulation von Anmeldesitzungen).
Plattformabhängiges steckt in `ClaudeHost`; Tests ersetzen es durch eine Attrappe.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aicc.domain.enums import ObservedStatus, ProjectStatus
from aicc.domain.secrets_guard import redact
from aicc.models import ClaudeProfile, ObservedSession, Project, utcnow
from aicc.services.errors import ConflictError, NotFoundError, ServiceError, ValidationFailedError
from aicc.services.observe import STALE_AFTER, normalize_account, normalize_capture

CONFIG_ENV = "CLAUDE_CONFIG_DIR"
AUTH_TIMEOUT_SECONDS = 15
AUTH_CACHE_SECONDS = 60
# Felder aus `claude auth status`, die angezeigt werden dürfen (Whitelist – nie die ganze Ausgabe).
_EMAIL_KEYS = ("email", "emailAddress", "accountEmail", "userEmail")
_ORG_KEYS = ("organizationName", "orgName", "organization")


class UnsupportedError(ServiceError):
    status_code = 501


@dataclass
class AuthStatus:
    state: str  # logged_in | logged_out | unknown | unavailable
    auth_method: str | None = None
    email: str | None = None
    organization: str | None = None
    login_expires_at: str | None = None
    config_directory: str | None = None
    detail: str | None = None
    checked_at: float = field(default_factory=time.time)


class ClaudeHost(Protocol):
    """Zugriff auf das Betriebssystem und die Claude-Code-CLI."""

    def claude_path(self) -> str | None: ...

    def auth_status(self, config_dir: str | None) -> AuthStatus: ...

    def get_default_config_dir(self) -> str | None: ...

    def set_default_config_dir(self, config_dir: str | None) -> None: ...

    def launch(self, config_dir: str | None, cwd: str, extra_env: dict[str, str]) -> None: ...


def _pick(data: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for container in (data, *(v for v in data.values() if isinstance(v, dict))):
        for key in keys:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:320]
    return None


def parse_auth_status(returncode: int, stdout: str) -> AuthStatus:
    """Wertet `claude auth status` aus: Exitcode 0 = angemeldet, 1 = nicht angemeldet (laut Doku)."""
    data: dict[str, Any] = {}
    try:
        parsed = json.loads(stdout) if stdout.strip() else {}
        if isinstance(parsed, dict):
            data = parsed
    except json.JSONDecodeError:
        data = {}
    method = data.get("authMethod")
    expires = data.get("loginExpiresAt")
    directory = data.get("configDirectory")
    if returncode == 0:
        state = "logged_in"
    elif returncode == 1:
        state = "logged_out"
    else:
        state = "unknown"
    return AuthStatus(
        state=state,
        auth_method=method if isinstance(method, str) else None,
        email=_pick(data, _EMAIL_KEYS),
        organization=_pick(data, _ORG_KEYS),
        login_expires_at=expires if isinstance(expires, str) else None,
        config_directory=directory if isinstance(directory, str) else None,
        detail=None if state != "unknown" else f"unerwarteter Exitcode {returncode}",
    )


def _env_for(config_dir: str | None) -> dict[str, str]:
    env = dict(os.environ)
    env.pop(CONFIG_ENV, None)
    if config_dir:
        env[CONFIG_ENV] = config_dir
    return env


class SystemClaudeHost:
    """Echte Umsetzung für Windows (Standardkonto, Terminal) und für alle Systeme (Status)."""

    def claude_path(self) -> str | None:
        return shutil.which("claude")

    def auth_status(self, config_dir: str | None) -> AuthStatus:
        exe = self.claude_path()
        if exe is None:
            return AuthStatus(state="unavailable", detail="Claude Code (Befehl „claude“) nicht gefunden.")
        try:
            result = subprocess.run(  # noqa: S603 - fester Befehl, keine Shell
                [exe, "auth", "status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=AUTH_TIMEOUT_SECONDS,
                env=_env_for(config_dir),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return AuthStatus(state="unknown", detail=redact(f"Abfrage fehlgeschlagen: {exc}")[:200])
        return parse_auth_status(result.returncode, result.stdout)

    def get_default_config_dir(self) -> str | None:
        if sys.platform == "win32":
            import winreg

            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                    value, _kind = winreg.QueryValueEx(key, CONFIG_ENV)
            except FileNotFoundError:
                return None
            return str(value) or None
        return os.environ.get(CONFIG_ENV) or None

    def set_default_config_dir(self, config_dir: str | None) -> None:
        if sys.platform != "win32":
            raise UnsupportedError(
                "Das Standardkonto lässt sich nur unter Windows umschalten. "
                f"Auf anderen Systemen {CONFIG_ENV} in der Shell-Konfiguration setzen."
            )
        import ctypes
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
            if config_dir:
                winreg.SetValueEx(key, CONFIG_ENV, 0, winreg.REG_EXPAND_SZ, config_dir)
            else:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(key, CONFIG_ENV)
        # Geöffneten Programmen (Explorer, Terminal-Startmenü) die Änderung mitteilen.
        hwnd_broadcast, wm_settingchange, smto_abortifhung = 0xFFFF, 0x001A, 0x0002
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            hwnd_broadcast, wm_settingchange, 0, "Environment", smto_abortifhung, 2000, ctypes.byref(result)
        )

    def launch(self, config_dir: str | None, cwd: str, extra_env: dict[str, str]) -> None:
        if sys.platform != "win32":
            raise UnsupportedError("Claude Code lässt sich nur unter Windows per Klick starten.")
        exe = self.claude_path()
        if exe is None:
            raise ValidationFailedError("Claude Code (Befehl „claude“) wurde nicht gefunden.")
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        subprocess.Popen(  # noqa: S603 - feste Programme, keine Benutzereingabe im Befehl
            [comspec, "/k", exe],
            cwd=cwd,
            env={**_env_for(config_dir), **extra_env},
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )


# ------------------------------------------------------------------ Hilfen
def _norm_path(path: str | None) -> str | None:
    if not path:
        return None
    expanded = os.path.expandvars(os.path.expanduser(path.strip()))
    try:
        resolved = str(Path(expanded).resolve())
    except OSError:
        resolved = expanded
    return os.path.normcase(resolved.rstrip("\\/")) or None


def default_dir() -> str:
    return str(Path.home() / ".claude")


def effective_dir(profile: ClaudeProfile) -> str:
    return profile.config_dir or default_dir()


def same_dir(a: str | None, b: str | None) -> bool:
    """Vergleicht Konfigurationsordner; None steht für den Standardordner."""
    return _norm_path(a or default_dir()) == _norm_path(b or default_dir())


class AuthCache:
    """Kurzzeit-Zwischenspeicher für `claude auth status` (der Aufruf dauert spürbar)."""

    def __init__(self, ttl: float = AUTH_CACHE_SECONDS) -> None:
        self.ttl = ttl
        self._data: dict[str, AuthStatus] = {}
        self._lock = threading.Lock()

    def get(self, host: ClaudeHost, config_dir: str | None, *, refresh: bool = False) -> AuthStatus:
        key = _norm_path(config_dir or default_dir()) or ""
        with self._lock:
            cached = self._data.get(key)
        if cached is not None and not refresh and time.time() - cached.checked_at < self.ttl:
            return cached
        status = host.auth_status(config_dir)
        with self._lock:
            self._data[key] = status
        return status

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


# ------------------------------------------------------------------ Profile
def list_profiles(db: Session) -> list[ClaudeProfile]:
    return list(db.scalars(select(ClaudeProfile).order_by(ClaudeProfile.id)))


def get_profile(db: Session, profile_id: int) -> ClaudeProfile:
    profile = db.get(ClaudeProfile, profile_id)
    if profile is None:
        raise NotFoundError(f"Konto {profile_id} nicht gefunden.")
    return profile


def _validate_dir(config_dir: str | None) -> str | None:
    if config_dir is None or not config_dir.strip():
        return None
    raw = config_dir.strip()
    if any(ch in raw for ch in '\r\n\t"<>|'):
        raise ValidationFailedError("Der Konfigurationsordner enthält unzulässige Zeichen.")
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if not os.path.isabs(expanded):
        raise ValidationFailedError("Bitte einen absoluten Pfad für den Konfigurationsordner angeben.")
    return expanded


def create_profile(db: Session, *, label: str, config_dir: str | None, capture: str) -> ClaudeProfile:
    name = normalize_account(label)
    if not name:
        raise ValidationFailedError("Bitte eine Bezeichnung für das Konto angeben.")
    directory = _validate_dir(config_dir)
    for other in list_profiles(db):
        if other.label.casefold() == name.casefold():
            raise ConflictError(f"Ein Konto „{other.label}“ gibt es schon.")
        if same_dir(other.config_dir, directory):
            raise ConflictError(f"Der Konfigurationsordner gehört schon zum Konto „{other.label}“.")
    profile = ClaudeProfile(label=name, config_dir=directory, capture=normalize_capture(capture).value)
    db.add(profile)
    db.commit()
    return profile


def ensure_profile(db: Session, *, label: str, config_dir: str | None, capture: str) -> ClaudeProfile:
    """Für die Einrichtung per Kommandozeile: legt an oder aktualisiert das Konto gleichen Namens."""
    name = normalize_account(label)
    directory = _validate_dir(config_dir)
    existing = db.scalar(select(ClaudeProfile).where(func.lower(ClaudeProfile.label) == name.lower()))
    if existing is None:
        return create_profile(db, label=name, config_dir=directory, capture=capture)
    for other in list_profiles(db):
        if other.id != existing.id and same_dir(other.config_dir, directory):
            raise ConflictError(f"Der Konfigurationsordner gehört schon zum Konto „{other.label}“.")
    existing.config_dir = directory
    existing.capture = normalize_capture(capture).value
    db.commit()
    return existing


def delete_profile(db: Session, profile_id: int) -> None:
    db.delete(get_profile(db, profile_id))
    db.commit()


def default_profile(db: Session, host: ClaudeHost) -> ClaudeProfile | None:
    current = host.get_default_config_dir()
    for profile in list_profiles(db):
        if same_dir(profile.config_dir, current):
            return profile
    return None


def activate(db: Session, host: ClaudeHost, profile_id: int) -> ClaudeProfile:
    profile = get_profile(db, profile_id)
    host.set_default_config_dir(profile.config_dir)
    return profile


def allowed_launch_dirs(db: Session) -> list[str]:
    dirs = [str(Path.home())]
    active = db.scalars(select(Project).where(Project.status == ProjectStatus.ACTIVE))
    dirs += [pp.path for p in active for pp in p.paths]  # alle Ordner aktiver Projekte (ADR 0029)
    return dirs


def launch(
    db: Session, host: ClaudeHost, profile_id: int, *, cwd: str | None, hook_token: str
) -> ClaudeProfile:
    profile = get_profile(db, profile_id)
    target = cwd or str(Path.home())
    if not any(same_dir(target, allowed) for allowed in allowed_launch_dirs(db)):
        raise ValidationFailedError("Starten nur im Benutzerordner oder in einem angelegten Projektordner.")
    if not Path(target).is_dir():
        raise ValidationFailedError(f"Ordner {target} existiert nicht.")
    host.launch(profile.config_dir, target, {"AICC_HOOK_TOKEN": hook_token})
    return profile


def profile_activity(db: Session, label: str) -> dict[str, Any]:
    """Live-Bezug eines Kontos: aktive Sitzungen, zuletzt gemeldete E-Mail, letzte Aktivität."""
    sessions = list(
        db.scalars(
            select(ObservedSession)
            .where(ObservedSession.account_label == label)
            .order_by(ObservedSession.last_event_at.desc())
            .limit(200)
        )
    )
    recent = utcnow() - STALE_AFTER
    active = [
        s
        for s in sessions
        if s.status in {ObservedStatus.ACTIVE, ObservedStatus.WAITING_USER} and s.last_event_at >= recent
    ]
    email = next((s.account_email for s in sessions if s.account_email), None)
    return {
        "active_sessions": len(active),
        "open_sessions": len(
            [s for s in sessions if s.status is not ObservedStatus.ENDED and s.last_event_at >= recent]
        ),
        "last_seen_email": email,
        "last_activity_at": sessions[0].last_event_at if sessions else None,
        "total_tokens": sum(
            s.input_tokens + s.output_tokens + s.cache_read_tokens + s.cache_creation_tokens for s in sessions
        ),
        "cost_usd_micros": sum(s.cost_usd_micros for s in sessions),
    }


# ------------------------------------------------------------------ Anbindung (Hooks + Telemetrie)
def integration_status(profile: ClaudeProfile) -> dict[str, Any]:
    from aicc import hooks_install

    try:
        info = hooks_install.status(Path(effective_dir(profile)))
    except hooks_install.HookInstallError as exc:
        return {
            "hooks": False,
            "telemetry": False,
            "account_matches": False,
            "mcp": bool(profile.mcp_registered),
            "problem": str(exc),
        }
    accounts = {e["account"] for e in info["events"].values()}
    return {
        "hooks": bool(info["events"]) and not info["missing"],
        "telemetry": bool(info["telemetry"]),
        "account_matches": accounts == {profile.label},
        "mcp": bool(profile.mcp_registered),
        "problem": None,
    }


def setup_integration(
    profile: ClaudeProfile, *, port: int, hook_token: str, telemetry: bool = True, mcp: bool = True
) -> str:
    """Trägt Hooks (und Telemetrie) im Konfigurationsordner des Kontos ein; Sicherung inklusive.

    Mit ``mcp`` wird zusätzlich der MCP-Server „aicc“ über ``claude mcp add`` eingetragen, damit
    Claude Code Agenten des Command Centers steuern kann. Scheitert nur dieser Schritt (z. B. weil
    der Befehl „claude“ fehlt), bleiben Hooks und Telemetrie eingerichtet und der Grund wird genannt.
    """
    from aicc import hooks_install

    try:
        path, backup = hooks_install.install(
            Path(effective_dir(profile)),
            url=f"http://127.0.0.1:{port}/api/observe/claude-code",
            account=profile.label,
            capture=profile.capture,
            telemetry_port=port if telemetry else None,
        )
        token_note = hooks_install.set_token_env(hook_token)
    except hooks_install.HookInstallError as exc:
        raise ValidationFailedError(str(exc)) from exc
    note = f"Eingetragen in {path}." + (f" Sicherung: {backup.name}." if backup else "")
    mcp_note = ""
    if mcp:
        try:
            mcp_note = " " + hooks_install.register_mcp(Path(effective_dir(profile)))
            profile.mcp_registered = True
        except hooks_install.HookInstallError as exc:
            profile.mcp_registered = False
            mcp_note = f" MCP-Server nicht eingetragen: {exc}"
    return f"{note} {token_note}{mcp_note}"


def remove_integration(profile: ClaudeProfile) -> str:
    from aicc import hooks_install

    try:
        path, removed, backup = hooks_install.uninstall(Path(effective_dir(profile)))
    except hooks_install.HookInstallError as exc:
        raise ValidationFailedError(str(exc)) from exc
    message = f"{removed} Einträge aus {path} entfernt." + (f" Sicherung: {backup.name}." if backup else "")
    if profile.mcp_registered:
        try:
            message += " " + hooks_install.unregister_mcp(Path(effective_dir(profile)))
            profile.mcp_registered = False
        except hooks_install.HookInstallError as exc:
            message += f" MCP-Server nicht entfernt: {exc}"
    return message
