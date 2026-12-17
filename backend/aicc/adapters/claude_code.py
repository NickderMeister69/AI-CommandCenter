"""Claude Code als ausführender Agent (Print-Modus mit Ereignisstrom).

Grundlage ist ausschließlich die offizielle Dokumentation (https://code.claude.com/docs/en/headless,
/cli-reference, /agent-sdk/typescript):

- Aufruf: ``claude -p "<Anweisung>" --output-format stream-json --verbose``. Die eigentliche Aufgabe kommt
  über die Standardeingabe (dokumentiert: „Non-interactive mode reads stdin“).
- Jede Ausgabezeile ist ein JSON-Ereignis: ``system`` (``init``: Modell, Werkzeuge, Version; ``api_retry``),
  ``assistant`` (Text- und ``tool_use``-Blöcke), ``user`` (``tool_result``), ``result`` (Ergebnis,
  ``is_error``, ``total_cost_usd``, ``usage``, ``num_turns``, ``permission_denials``, bei Fehlern ``errors``).
- Rechte: ``--tools`` legt fest, welche eingebauten Werkzeuge es überhaupt gibt, ``--allowedTools`` gibt sie
  ohne Rückfrage frei, ``--permission-mode dontAsk`` verweigert alles andere. ``--disallowedTools mcp__*``
  entfernt alle MCP-Werkzeuge (kein Zugriff auf Konnektoren, keine Rück-Delegation an das Command Center).
- Konto: ``CLAUDE_CONFIG_DIR`` (dokumentierte Umgebungsvariable), wie bei den Kontoprofilen (ADR 0011).
  Mit ``follow_account: true`` setzt das Command Center ``config_dir`` vor jedem Lauf auf das Konto der
  zuletzt aktiven beobachteten Claude-Code-Sitzung (``services.agents.effective_config``).

Die Werkzeuge ergeben sich aus den Berechtigungen des Agenten im Command Center
(siehe ``TOOLS_BY_PERMISSION``).
Gespeichert werden nur lesbare Zusammenfassungen der Ereignisse, keine Werkzeugausgaben.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any

from aicc.adapters.base import (
    AdapterCapabilities,
    AdapterConfigError,
    HealthResult,
    Measured,
    OutputParser,
    ProcessAdapter,
    ProcessPlan,
    RunRequest,
    UsageReport,
)
from aicc.domain.enums import MeasurementQuality
from aicc.runner.process import resolve_executable

CONFIG_ENV = "CLAUDE_CONFIG_DIR"
INSTRUCTION = (
    "Bearbeite die Aufgabe aus der Standardeingabe im aktuellen Arbeitsordner. Beende deine Arbeit mit einer "
    "knappen Zusammenfassung des Ergebnisses: was du geändert oder herausgefunden hast und was offen bleibt."
)
# Berechtigung im Command Center → eingebaute Werkzeuge von Claude Code (Namen laut tools-reference)
TOOLS_BY_PERMISSION: dict[str, tuple[str, ...]] = {
    "fs.read": ("Read", "Glob", "Grep"),
    "fs.write": ("Edit", "Write", "NotebookEdit"),
    "fs.create": ("Write",),
    "exec.shell": ("Bash",),
    "net.access": ("WebFetch", "WebSearch"),
}
PERMISSION_MODES = ("dontAsk", "acceptEdits", "plan", "default")
_KEYS = {
    "command",
    "model",
    "config_dir",
    "follow_account",
    "permission_mode",
    "max_turns",
    "max_budget_usd",
    "append_system_prompt",
    "timeout_seconds",
}
_MODEL_RE = re.compile(r"^[A-Za-z0-9._:\-\[\]]{1,100}$")
_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_HEALTH_TIMEOUT = 20


def tools_for(permissions: list[str] | tuple[str, ...]) -> list[str]:
    tools: list[str] = []
    for perm in permissions:
        for tool in TOOLS_BY_PERMISSION.get(perm, ()):
            if tool not in tools:
                tools.append(tool)
    return tools


class ClaudeCodeAdapter(ProcessAdapter):
    type_name = "claude_code"
    display_name = "Claude Code"
    capabilities = AdapterCapabilities(
        can_health_check=True,
        can_start_task=True,
        can_stream_events=True,
        can_stream_output=True,
        can_cancel=True,
        reports_tokens=True,
        reports_cost=True,
        supports_working_directory=True,
    )
    # Werkzeuge begrenzt Claude Code selbst anhand der Berechtigungen (--tools / dontAsk)
    required_permission = None

    @classmethod
    def validate_config(cls, config: dict[str, Any]) -> None:
        unknown = set(config) - _KEYS
        if unknown:
            raise AdapterConfigError(f"Unbekannte Konfigurationsschlüssel: {', '.join(sorted(unknown))}")
        command = config.get("command", ["claude"])
        if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
            raise AdapterConfigError('config.command muss eine nicht leere Liste sein, z. B. ["claude"].')
        model = config.get("model")
        if model is not None and (not isinstance(model, str) or not _MODEL_RE.match(model)):
            raise AdapterConfigError("config.model: Modellname oder Alias wie sonnet, opus, haiku.")
        config_dir = config.get("config_dir")
        if config_dir is not None and (not isinstance(config_dir, str) or not os.path.isabs(config_dir)):
            raise AdapterConfigError("config.config_dir muss ein absoluter Pfad sein (Konfigurationsordner).")
        if not isinstance(config.get("follow_account", False), bool):
            raise AdapterConfigError("config.follow_account muss true oder false sein.")
        mode = config.get("permission_mode", "dontAsk")
        if mode not in PERMISSION_MODES:
            raise AdapterConfigError(
                f"config.permission_mode muss eines von {', '.join(PERMISSION_MODES)} sein "
                "(bypassPermissions und auto sind bewusst nicht erlaubt)."
            )
        turns = config.get("max_turns")
        if turns is not None and (
            isinstance(turns, bool) or not isinstance(turns, int) or not 1 <= turns <= 500
        ):
            raise AdapterConfigError("config.max_turns muss eine ganze Zahl zwischen 1 und 500 sein.")
        budget = config.get("max_budget_usd")
        if budget is not None and (
            isinstance(budget, bool) or not isinstance(budget, int | float) or not 0.01 <= budget <= 1000
        ):
            raise AdapterConfigError("config.max_budget_usd muss zwischen 0.01 und 1000 liegen.")
        prompt = config.get("append_system_prompt")
        if prompt is not None and (not isinstance(prompt, str) or len(prompt) > 8000):
            raise AdapterConfigError("config.append_system_prompt: Text mit höchstens 8000 Zeichen.")
        timeout = config.get("timeout_seconds", 3600)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 30 <= timeout <= 86_400:
            raise AdapterConfigError("config.timeout_seconds muss zwischen 30 und 86400 liegen.")

    # ------------------------------------------------------------------ Hilfen
    def _command(self) -> list[str]:
        return list(self.config.get("command", ["claude"]))

    def _env(self) -> dict[str, str] | None:
        config_dir = self.config.get("config_dir")
        return {CONFIG_ENV: str(config_dir)} if config_dir else None

    def health(self) -> HealthResult:
        command = self._command()
        exe = resolve_executable(command[0])
        if exe is None:
            return HealthResult(False, f"Claude Code („{command[0]}“) wurde nicht gefunden (PATH prüfen).")
        env = {**os.environ, **(self._env() or {})}
        try:
            version = subprocess.run(  # noqa: S603 - fester Befehl, keine Shell
                [exe, *command[1:], "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_HEALTH_TIMEOUT,
                env=env,
                check=False,
            )
            auth = subprocess.run(  # noqa: S603
                [exe, *command[1:], "auth", "status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_HEALTH_TIMEOUT,
                env=env,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return HealthResult(False, f"Claude Code antwortet nicht ({exc}).")
        match = _VERSION_RE.search(version.stdout or "")
        ver = match.group(1) if match else None
        from aicc.services.claude_accounts import parse_auth_status

        status = parse_auth_status(auth.returncode, auth.stdout or "")
        if status.state != "logged_in":
            return HealthResult(
                False,
                "Claude Code ist nicht angemeldet – im passenden Konto „claude auth login“ ausführen.",
                ver,
            )
        who = f" als {status.email}" if status.email else ""
        return HealthResult(True, f"Claude Code {ver or ''} bereit, angemeldet{who}".replace("  ", " "), ver)

    def plan(self, request: RunRequest) -> ProcessPlan:
        tools = tools_for(request.permissions)
        argv = [
            *self._command(),
            "-p",
            INSTRUCTION,
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            str(self.config.get("permission_mode", "dontAsk")),
            "--tools",
            ",".join(tools),
            "--disallowedTools",
            "mcp__*",
        ]
        if tools:
            argv += ["--allowedTools", ",".join(tools)]
        if self.config.get("model"):
            argv += ["--model", str(self.config["model"])]
        if self.config.get("max_turns"):
            argv += ["--max-turns", str(self.config["max_turns"])]
        if self.config.get("max_budget_usd"):
            argv += ["--max-budget-usd", str(self.config["max_budget_usd"])]
        if self.config.get("append_system_prompt"):
            argv += ["--append-system-prompt", str(self.config["append_system_prompt"])]
        return ProcessPlan(
            argv=argv,
            stdin=request.as_prompt(),
            timeout_seconds=int(self.config.get("timeout_seconds", 3600)),
            env=self._env(),
        )

    def output_parser(self) -> OutputParser:
        return StreamJsonParser()


# ------------------------------------------------------------------ Ereignisstrom
def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _tool_summary(name: str, data: Any) -> str:
    if not isinstance(data, dict):
        return name
    for key in ("file_path", "path", "pattern", "command", "url", "query", "description", "notebook_path"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return f"{name} {_clip(value, 160)}"
    return name


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


class StreamJsonParser(OutputParser):
    """Wertet die stream-json-Ausgabe eines Laufs aus (ein Parser je Lauf)."""

    def __init__(self) -> None:
        self.model: str | None = None
        self.version: str | None = None
        self.result: dict[str, Any] | None = None
        self.lines = 0
        self.texts: list[str] = []  # Texte des Haupt-Agenten (Ersatz, falls kein Ergebnis kommt)

    def _out(self, lines: list[str]) -> list[str]:
        self.lines += len(lines)
        return lines

    def feed(self, raw: str) -> list[str]:
        stripped = raw.strip()
        if not stripped:
            return []
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            return self._out([stripped])  # z. B. Fehlermeldung auf stderr
        if not isinstance(event, dict):
            return self._out([stripped])
        kind = event.get("type")
        if kind == "system":
            return self._out(self._system(event))
        if kind == "assistant":
            self.delivered = True  # erste Modellantwort = Kontext wurde verarbeitet
            return self._out(self._assistant(event))
        if kind == "user":
            return self._out(self._user(event))
        if kind == "result":
            self.result = event
            return self._out(self._result_lines(event))
        return []  # weitere Ereignistypen (z. B. stream_event) werden nicht angezeigt

    def _system(self, event: dict[str, Any]) -> list[str]:
        sub = event.get("subtype")
        if sub == "init":
            self.model = _str(event.get("model"))
            self.version = _str(event.get("claude_code_version"))
            tools = ", ".join(map(str, _list(event.get("tools")))) or "keine"
            return [
                f"▶ Claude Code {self.version or '?'} · Modell {self.model or '?'} · "
                f"Modus {event.get('permissionMode', '?')} · Werkzeuge: {tools}"
            ]
        if sub == "api_retry":
            return [
                f"… API-Wiederholung {event.get('attempt', '?')}/{event.get('max_retries', '?')} "
                f"({event.get('error', 'unbekannt')})"
            ]
        return []

    def _assistant(self, event: dict[str, Any]) -> list[str]:
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            return []
        sub = event.get("parent_tool_use_id") is not None
        prefix = "  ↳ " if sub else ""
        out: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                text = block["text"].strip()
                if not text:
                    continue
                if not sub:
                    self.texts.append(text)
                out += [prefix + line for line in text.splitlines() if line.strip()]
            elif block.get("type") == "tool_use":
                out.append(f"{prefix}→ {_tool_summary(str(block.get('name', '?')), block.get('input'))}")
        return out

    def _user(self, event: dict[str, Any]) -> list[str]:
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            return []
        out: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error"):
                detail = block.get("content")
                if isinstance(detail, list):
                    detail = " ".join(str(d.get("text", "")) for d in detail if isinstance(d, dict))
                out.append(f"  ✗ Werkzeug abgelehnt/fehlgeschlagen: {_clip(str(detail or ''), 200)}")
        return out

    def _result_lines(self, event: dict[str, Any]) -> list[str]:
        usage = _dict(event.get("usage"))
        tokens_in = (
            _int(usage.get("input_tokens"))
            + _int(usage.get("cache_read_input_tokens"))
            + _int(usage.get("cache_creation_input_tokens"))
        )
        cost = event.get("total_cost_usd")
        lines = [
            f"■ {'Fehler' if event.get('is_error') else 'Fertig'} ({event.get('subtype', '?')}): "
            f"{_int(event.get('num_turns'))} Schritte, {tokens_in} Input-/{_int(usage.get('output_tokens'))} "
            f"Output-Tokens"
            + (f", ca. {cost:.4f} USD (Schätzung von Claude Code)" if isinstance(cost, int | float) else "")
        ]
        denials = event.get("permission_denials")
        if isinstance(denials, list) and denials:
            names = sorted({str(d.get("tool_name")) for d in denials if isinstance(d, dict)})
            lines.append(f"■ Verweigert (fehlende Berechtigung): {', '.join(names)}")
        return lines

    # ------------------------------------------------------------------ Abschluss
    def finish(self, outcome: Any) -> None:
        outcome.line_count = self.lines
        res = self.result
        if res is None:
            if outcome.error is None and not outcome.cancelled and not outcome.timed_out:
                outcome.error = "Claude Code hat kein Ergebnis gemeldet (kein result-Ereignis)."
            outcome.tail = "\n\n".join(self.texts)[-20_000:] if self.texts else outcome.tail
            outcome.tail_truncated = False
            return
        text = res.get("result") if isinstance(res.get("result"), str) else ""
        outcome.tail = text or "\n\n".join(self.texts)[-20_000:]
        outcome.tail_truncated = False
        if res.get("is_error") or res.get("subtype") != "success":
            errors = _list(res.get("errors"))
            detail = "; ".join(map(str, errors)) or text or str(res.get("subtype"))
            outcome.error = outcome.error or f"Claude Code meldet einen Fehler: {_clip(detail, 500)}"
        outcome.usage = self.usage()

    def usage(self) -> UsageReport | None:
        res = self.result
        if res is None:
            return None
        usage = res.get("usage") if isinstance(res.get("usage"), dict) else None
        if usage is None:
            tokens_in = tokens_out = Measured.unavailable()
        else:
            # Input = alle verarbeiteten Eingabe-Tokens (normal + Cache-Lesen + Cache-Schreiben). Beide Werte
            # haben dieselbe Herkunft „berechnet“ (aus den von Claude Code gemeldeten Teilwerten).
            tokens_in = Measured(
                _int(usage.get("input_tokens"))
                + _int(usage.get("cache_read_input_tokens"))
                + _int(usage.get("cache_creation_input_tokens")),
                MeasurementQuality.CALCULATED,
            )
            tokens_out = Measured(_int(usage.get("output_tokens")), MeasurementQuality.CALCULATED)
        cost_value = res.get("total_cost_usd")
        cost = (
            Measured(float(cost_value), MeasurementQuality.ESTIMATED)
            if isinstance(cost_value, int | float) and not isinstance(cost_value, bool)
            else Measured.unavailable()
        )
        return UsageReport(
            model=self.model,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            cost=cost,
            currency="USD" if cost.value is not None else None,
        )
