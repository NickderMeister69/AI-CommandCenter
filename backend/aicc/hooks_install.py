"""Einrichtung der Claude-Code-Anbindung: HTTP-Hooks (Abläufe) und OpenTelemetry (Tokens, Konto).

Schreibt HTTP-Hooks (dokumentiert unter https://code.claude.com/docs/en/hooks) in die
`settings.json` eines Claude-Code-Konfigurationsordners:

- Standard: `~/.claude/settings.json` (gilt für alle Projekte dieses Windows-Benutzers).
- Für ein zweites Konto mit eigenem Konfigurationsordner: `--config-dir <Ordner>`.

Sicherheit und Robustheit:
- Vorher wird eine Sicherungskopie angelegt; ungültiges JSON wird nicht angefasst.
- Nur eigene Einträge (erkennbar am Header `X-AICC-Client: claude-code-hook`) werden ersetzt
  oder entfernt – fremde Hooks und Einstellungen bleiben unverändert.
- Das Token steht nicht in der Datei, sondern wird über die Umgebungsvariable `AICC_HOOK_TOKEN`
  eingesetzt (`allowedEnvVars`).
- Schreiben atomar (temporäre Datei + Ersetzen), UTF-8 ohne BOM.

Telemetrie (https://code.claude.com/docs/en/monitoring-usage): Im Block `env` der settings.json
werden nur Ereignis-Exporte (Logs) per OTLP/HTTP-JSON an das Command Center eingeschaltet. Inhalte
(Eingaben, Antworten, Werkzeugdetails) bleiben aus – die Schalter OTEL_LOG_* werden nicht gesetzt.
Vorhandene fremde OpenTelemetry-Einstellungen werden nicht überschrieben (Abbruch mit Hinweis).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HOOK_MARKER = "claude-code-hook"
TOKEN_ENV = "AICC_HOOK_TOKEN"  # noqa: S105 - Name der Umgebungsvariable, kein Geheimnis
EVENTS = (
    "SessionStart",
    "SessionEnd",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PermissionRequest",
    "Notification",
    "SubagentStart",
    "SubagentStop",
    "Stop",
    "StopFailure",
)
# Kurzes Zeitlimit: Läuft das Command Center nicht, scheitert die Verbindung sofort und Claude
# Code arbeitet ungestört weiter (nicht blockierender Fehler laut Dokumentation).
HOOK_TIMEOUT_SECONDS = 3


OTEL_MARKER = "AICC_TELEMETRY"
OTEL_PATH = "/api/otel/v1/logs"


def telemetry_env(port: int) -> dict[str, str]:
    return {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": f"http://127.0.0.1:{port}{OTEL_PATH}",
        "OTEL_EXPORTER_OTLP_LOGS_HEADERS": "X-AICC-Client=claude-code-otel",
        OTEL_MARKER: "1",
    }


class HookInstallError(RuntimeError):
    pass


def default_config_dir() -> Path:
    return Path.home() / ".claude"


def _handler(url: str, account: str, capture: str) -> dict[str, Any]:
    return {
        "type": "http",
        "url": url,
        "timeout": HOOK_TIMEOUT_SECONDS,
        "headers": {
            "X-AICC-Client": HOOK_MARKER,
            "X-AICC-Hook-Token": f"${TOKEN_ENV}",
            "X-AICC-Account": account,
            "X-AICC-Capture": capture,
        },
        "allowedEnvVars": [TOKEN_ENV],
    }


def _is_ours(handler: Any) -> bool:
    return (
        isinstance(handler, dict)
        and handler.get("type") == "http"
        and isinstance(handler.get("headers"), dict)
        and handler["headers"].get("X-AICC-Client") == HOOK_MARKER
    )


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HookInstallError(
            f"{path} enthält kein gültiges JSON ({exc}). Es wurde nichts verändert."
        ) from exc
    if not isinstance(data, dict):
        raise HookInstallError(f"{path} ist kein JSON-Objekt. Es wurde nichts verändert.")
    return data


def _write(path: Path, data: dict[str, Any]) -> Path | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if path.exists():
        backup = path.with_name(f"{path.name}.aicc-backup-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".aicc-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup


def remove_ours(settings: dict[str, Any]) -> int:
    """Entfernt nur eigene Hook-Handler. Gibt die Anzahl entfernter Handler zurück."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0
    removed = 0
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                kept_groups.append(group)
                continue
            handlers = [h for h in group["hooks"] if not _is_ours(h)]
            removed += len(group["hooks"]) - len(handlers)
            if handlers:
                kept_groups.append({**group, "hooks": handlers})
            elif len(group["hooks"]) == 0:
                kept_groups.append(group)  # leere fremde Gruppe unverändert lassen
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    if not hooks:
        del settings["hooks"]
    return removed


def add_ours(settings: dict[str, Any], *, url: str, account: str, capture: str) -> None:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise HookInstallError("Der Eintrag „hooks“ in settings.json hat ein unerwartetes Format.")
    for event in EVENTS:
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise HookInstallError(f"hooks.{event} hat ein unerwartetes Format – bitte manuell prüfen.")
        # Ohne matcher: gilt für alle Werkzeuge, Agententypen und Benachrichtigungen.
        groups.append({"hooks": [_handler(url, account, capture)]})


def remove_telemetry(settings: dict[str, Any]) -> bool:
    """Entfernt die eigenen Telemetrie-Variablen (nur wenn die Markierung gesetzt ist)."""
    env = settings.get("env")
    if not isinstance(env, dict) or env.get(OTEL_MARKER) != "1":
        return False
    for key in telemetry_env(0):
        env.pop(key, None)
    if not env:
        del settings["env"]
    return True


def add_telemetry(settings: dict[str, Any], *, port: int) -> None:
    env = settings.setdefault("env", {})
    if not isinstance(env, dict):
        raise HookInstallError("Der Eintrag „env“ in settings.json hat ein unerwartetes Format.")
    wanted = telemetry_env(port)
    ours = env.get(OTEL_MARKER) == "1"
    # Ein allgemeiner Endpunkt würde sonst auch fremde Signale umleiten bzw. zeigt eigene Konfiguration.
    conflicts = ["OTEL_EXPORTER_OTLP_ENDPOINT"] if "OTEL_EXPORTER_OTLP_ENDPOINT" in env else []
    conflicts += [k for k, v in wanted.items() if k in env and env[k] != v and not ours]
    if conflicts:
        raise HookInstallError(
            "In settings.json ist bereits eine eigene OpenTelemetry-Konfiguration eingetragen "
            f"({', '.join(sorted(set(conflicts)))}). Sie wird nicht überschrieben – bitte selbst "
            "zusammenführen oder mit --no-telemetry nur die Hooks einrichten."
        )
    env.update(wanted)


def install(
    config_dir: Path, *, url: str, account: str, capture: str, telemetry_port: int | None = None
) -> tuple[Path, Path | None]:
    """Richtet Hooks und – mit `telemetry_port` – die Telemetrie ein (ersetzt eigene Einträge)."""
    if capture not in {"full", "metadata"}:
        raise HookInstallError("capture muss „full“ oder „metadata“ sein.")
    path = config_dir / "settings.json"
    settings = _load(path)
    remove_ours(settings)
    remove_telemetry(settings)
    add_ours(settings, url=url, account=account, capture=capture)
    if telemetry_port is not None:
        add_telemetry(settings, port=telemetry_port)
    return path, _write(path, settings)


def uninstall(config_dir: Path) -> tuple[Path, int, Path | None]:
    path = config_dir / "settings.json"
    settings = _load(path)
    removed = remove_ours(settings)
    removed += 1 if remove_telemetry(settings) else 0
    backup = _write(path, settings) if removed else None
    return path, removed, backup


def status(config_dir: Path) -> dict[str, Any]:
    path = config_dir / "settings.json"
    settings = _load(path)
    found: dict[str, dict[str, str]] = {}
    for event, groups in (settings.get("hooks") or {}).items():
        for group in groups if isinstance(groups, list) else []:
            for h in group.get("hooks", []) if isinstance(group, dict) else []:
                if _is_ours(h):
                    found[event] = {
                        "url": h.get("url", ""),
                        "account": h["headers"].get("X-AICC-Account", ""),
                        "capture": h["headers"].get("X-AICC-Capture", ""),
                    }
    raw_env = settings.get("env")
    env: dict[str, Any] = raw_env if isinstance(raw_env, dict) else {}
    return {
        "settings": str(path),
        "events": found,
        "missing": [e for e in EVENTS if e not in found],
        "telemetry": bool(env) and env.get(OTEL_MARKER) == "1",
        "telemetry_endpoint": env.get("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT") if env else None,
        "token_env_set": bool(os.environ.get(TOKEN_ENV)),
    }


def set_token_env(token: str) -> str:
    """Setzt AICC_HOOK_TOKEN dauerhaft für den Windows-Benutzer. Auf anderen Systemen: Hinweis."""
    if sys.platform == "win32":
        result = subprocess.run(  # noqa: S603 - fester Befehl
            ["setx", TOKEN_ENV, token],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise HookInstallError(f"setx fehlgeschlagen: {result.stderr.strip() or result.stdout.strip()}")
        return "Umgebungsvariable AICC_HOOK_TOKEN gesetzt (gilt für neu gestartete Programme)."
    return (
        "Nicht unter Windows: bitte AICC_HOOK_TOKEN in der Shell-Konfiguration setzen, "
        "z. B. export AICC_HOOK_TOKEN=… (Wert steht in der Datei hook_token im Datenordner)."
    )


# ------------------------------------------------------------------ MCP-Server in Claude Code eintragen
MCP_NAME = "aicc"
BACKEND_DIR = Path(__file__).resolve().parents[1]


def mcp_command(backend_dir: Path = BACKEND_DIR) -> list[str]:
    """Startbefehl des MCP-Servers (uv sorgt für die richtige Umgebung)."""
    uv = shutil.which("uv")
    if uv is None:
        raise HookInstallError("uv wurde nicht gefunden – bitte zuerst .\\scripts\\setup.ps1 ausführen.")
    return [uv, "run", "--directory", str(backend_dir), "--frozen", "python", "-m", "aicc", "mcp"]


def _claude(args: list[str], config_dir: Path | None) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("claude")
    if exe is None:
        raise HookInstallError("Claude Code (Befehl „claude“) wurde nicht gefunden.")
    env = dict(os.environ)
    env.pop("CLAUDE_CONFIG_DIR", None)
    if config_dir is not None and config_dir.resolve() != default_config_dir().resolve():
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    return subprocess.run(  # noqa: S603 - fester Befehl, Argumente als Liste, keine Shell
        [exe, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env=env,
        check=False,
    )


def register_mcp(config_dir: Path | None, backend_dir: Path = BACKEND_DIR) -> str:
    """Trägt den MCP-Server „aicc“ für den Benutzer ein (claude mcp add --scope user …)."""
    command = mcp_command(backend_dir)
    _claude(["mcp", "remove", MCP_NAME, "--scope", "user"], config_dir)  # vorhandenen Eintrag ersetzen
    result = _claude(
        ["mcp", "add", "--scope", "user", "--transport", "stdio", MCP_NAME, "--", *command], config_dir
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:300]
        raise HookInstallError(f"claude mcp add ist fehlgeschlagen: {detail}")
    return f"MCP-Server „{MCP_NAME}“ in Claude Code eingetragen (Werkzeuge mcp__{MCP_NAME}__…)."


def unregister_mcp(config_dir: Path | None) -> str:
    result = _claude(["mcp", "remove", MCP_NAME, "--scope", "user"], config_dir)
    if result.returncode != 0:
        return f"MCP-Server „{MCP_NAME}“ war nicht eingetragen."
    return f"MCP-Server „{MCP_NAME}“ aus Claude Code entfernt."
