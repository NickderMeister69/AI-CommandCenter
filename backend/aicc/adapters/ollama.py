"""Ollama-Adapter: lokale Modelle als Agenten.

Schnittstelle: lokale HTTP-API von Ollama (https://github.com/ollama/ollama/blob/main/docs/api.md)
- `GET /api/version`, `GET /api/tags` → Erreichbarkeit und installierte Modelle
- `POST /api/chat` mit `stream: true` → Antwort als Strom von JSON-Zeilen; der letzte Teil enthält
  `prompt_eval_count` (Eingabe-Tokens) und `eval_count` (Ausgabe-Tokens).

Konfiguration (Agent → config):

    {
      "model": "qwen2.5:7b",                    # Pflicht, muss installiert sein (ollama pull …)
      "base_url": "http://127.0.0.1:11434",     # optional, nur lokale Adressen
      "system_prompt": "…",                     # optional, Rolle des Agenten
      "temperature": 0.2,                       # optional, 0 … 2
      "num_ctx": 8192,                          # optional, Kontextlänge 512 … 262144
      "timeout_seconds": 900                    # optional, 10 … 86400
    }

Ein lokales Modell liest und schreibt keine Dateien und führt nichts aus – es beantwortet die
Aufgabe als Text. Deshalb braucht es keine Berechtigung `exec.shell` und keinen Arbeitsordner.
Läufe auf der Grafikkarte laufen nacheinander (eigene Warteschlange im Runner).
"""

from __future__ import annotations

import http.client
import json
import queue
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from aicc.adapters.base import (
    AdapterCapabilities,
    AdapterConfigError,
    DirectAdapter,
    DirectOutcome,
    HealthResult,
    Measured,
    RunRequest,
    UsageReport,
)
from aicc.domain.enums import MeasurementQuality
from aicc.domain.secrets_guard import redact

DEFAULT_URL = "http://127.0.0.1:11434"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_SYSTEM_PROMPT = (
    "Du bist ein Agent im AI Command Center. Bearbeite die Aufgabe sorgfältig und antworte auf Deutsch. "
    "Kennzeichne Annahmen und Unsicherheiten ausdrücklich. Erfinde keine Fakten, Quellen oder Werte."
)
_KEYS = {"model", "base_url", "system_prompt", "temperature", "num_ctx", "timeout_seconds"}
_CONNECT_TIMEOUT = 5.0


def parse_base_url(raw: str | None) -> tuple[str, int]:
    """Prüft die Adresse: nur http und nur lokale Hosts (keine Anfragen ins Netz)."""
    url = urlparse(raw or DEFAULT_URL)
    if url.scheme != "http" or url.hostname not in LOCAL_HOSTS:
        raise AdapterConfigError(
            "config.base_url muss eine lokale http-Adresse sein, z. B. http://127.0.0.1:11434."
        )
    if url.path not in {"", "/"} or url.query or url.username or url.password:
        raise AdapterConfigError("config.base_url darf nur aus Schema, Host und Port bestehen.")
    return url.hostname, url.port or 11434


def _request(base_url: str | None, method: str, path: str, *, timeout: float = 10.0) -> Any:
    host, port = parse_base_url(base_url)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, headers={"Accept": "application/json"})
        resp = conn.getresponse()
        body = resp.read()
        if resp.status != 200:
            raise OSError(
                f"Ollama antwortet mit HTTP {resp.status}: {redact(body.decode('utf-8', 'replace'))[:200]}"
            )
        return json.loads(body or b"{}")
    finally:
        conn.close()


def list_models(base_url: str | None = None) -> list[dict[str, Any]]:
    """Installierte Modelle laut `GET /api/tags` (Name, Größe, Parameter, Quantisierung)."""
    data = _request(base_url, "GET", "/api/tags")
    result = []
    for m in data.get("models", []) if isinstance(data, dict) else []:
        if not isinstance(m, dict) or not isinstance(m.get("name"), str):
            continue
        raw_details = m.get("details")
        details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
        result.append(
            {
                "name": m["name"],
                "size_bytes": m.get("size") if isinstance(m.get("size"), int) else None,
                "family": details.get("family"),
                "parameter_size": details.get("parameter_size"),
                "quantization": details.get("quantization_level"),
            }
        )
    return result


def _norm_model(name: str) -> str:
    # „qwen2.5“ ist bei Ollama gleichbedeutend mit „qwen2.5:latest“
    return name if ":" in name else f"{name}:latest"


def _same_model(wanted: str, installed: str) -> bool:
    return _norm_model(wanted) == _norm_model(installed)


class OllamaAdapter(DirectAdapter):
    type_name = "ollama"
    display_name = "Ollama (lokales Modell)"
    capabilities = AdapterCapabilities(
        can_health_check=True,
        can_start_task=True,
        can_stream_output=True,
        can_cancel=True,
        reports_tokens=True,
        reports_cost=True,  # lokal: keine API-Kosten (Strom nicht berücksichtigt)
    )
    required_permission = None
    uses_local_gpu = True

    @classmethod
    def validate_config(cls, config: dict[str, Any]) -> None:
        unknown = set(config) - _KEYS
        if unknown:
            raise AdapterConfigError(f"Unbekannte Konfigurationsschlüssel: {', '.join(sorted(unknown))}")
        model = config.get("model")
        if (
            not isinstance(model, str)
            or not model.strip()
            or len(model) > 200
            or any(c.isspace() for c in model)
        ):
            raise AdapterConfigError("config.model muss ein Modellname sein, z. B. „qwen2.5:7b“.")
        if "base_url" in config and not isinstance(config["base_url"], str):
            raise AdapterConfigError("config.base_url muss eine Zeichenkette sein.")
        parse_base_url(config.get("base_url"))
        prompt = config.get("system_prompt")
        if prompt is not None and (not isinstance(prompt, str) or len(prompt) > 8000):
            raise AdapterConfigError("config.system_prompt muss Text mit höchstens 8000 Zeichen sein.")
        temp = config.get("temperature")
        if temp is not None and (
            isinstance(temp, bool) or not isinstance(temp, (int, float)) or not 0 <= temp <= 2
        ):
            raise AdapterConfigError("config.temperature muss eine Zahl zwischen 0 und 2 sein.")
        ctx = config.get("num_ctx")
        if ctx is not None and (
            isinstance(ctx, bool) or not isinstance(ctx, int) or not 512 <= ctx <= 262_144
        ):
            raise AdapterConfigError("config.num_ctx muss eine ganze Zahl zwischen 512 und 262144 sein.")
        timeout = config.get("timeout_seconds", 900)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 10 <= timeout <= 86_400:
            raise AdapterConfigError(
                "config.timeout_seconds muss eine ganze Zahl zwischen 10 und 86400 sein."
            )

    @property
    def model(self) -> str:
        return str(self.config["model"])

    def describe(self) -> list[str]:
        return ["Ollama", f"{self.config.get('base_url', DEFAULT_URL)}/api/chat", f"Modell {self.model}"]

    def health(self) -> HealthResult:
        try:
            version = _request(self.config.get("base_url"), "GET", "/api/version", timeout=_CONNECT_TIMEOUT)
            models = list_models(self.config.get("base_url"))
        except (OSError, ValueError) as exc:
            return HealthResult(
                False, f"Ollama nicht erreichbar ({exc}). Läuft „ollama serve“ bzw. die Ollama-App?"
            )
        ver = version.get("version") if isinstance(version, dict) else None
        if not any(_same_model(self.model, m["name"]) for m in models):
            installed = ", ".join(m["name"] for m in models[:8]) or "keine"
            return HealthResult(
                False,
                f"Modell „{self.model}“ ist nicht installiert (ollama pull {self.model}). "
                f"Installiert: {installed}",
                ver,
            )
        return HealthResult(
            True, f"Ollama {ver or ''} erreichbar, Modell {self.model} installiert".replace("  ", " "), ver
        )

    def _body(self, request: RunRequest) -> bytes:
        options: dict[str, Any] = {}
        if self.config.get("temperature") is not None:
            options["temperature"] = self.config["temperature"]
        if self.config.get("num_ctx") is not None:
            options["num_ctx"] = self.config["num_ctx"]
        body: dict[str, Any] = {
            "model": self.model,
            "stream": True,
            "messages": [
                {"role": "system", "content": self.config.get("system_prompt") or DEFAULT_SYSTEM_PROMPT},
                {"role": "user", "content": request.as_prompt()},
            ],
        }
        if options:
            body["options"] = options
        return json.dumps(body).encode()

    def execute(
        self,
        request: RunRequest,
        *,
        on_line: Callable[[str], None],
        cancel: threading.Event,
    ) -> DirectOutcome:
        start = time.monotonic()
        timeout = int(self.config.get("timeout_seconds", 900))
        host, port = parse_base_url(self.config.get("base_url"))
        conn = http.client.HTTPConnection(host, port, timeout=None)
        chunks: queue.Queue[tuple[str, Any]] = queue.Queue()

        def reader() -> None:
            # Liest den Antwortstrom; Abbruch/Zeitlimit schließen die Verbindung von außen.
            try:
                conn.request(
                    "POST",
                    "/api/chat",
                    body=self._body(request),
                    headers={"Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                if resp.status != 200:
                    detail = resp.read().decode("utf-8", "replace")
                    chunks.put(("error", f"Ollama antwortet mit HTTP {resp.status}: {redact(detail)[:300]}"))
                    return
                for raw in resp:
                    line = raw.strip()
                    if line:
                        chunks.put(("data", json.loads(line)))
                chunks.put(("end", None))
            except Exception as exc:  # noqa: BLE001 - jede Störung wird zum Laufergebnis
                chunks.put(("error", f"{type(exc).__name__}: {exc}"))

        thread = threading.Thread(target=reader, name="aicc-ollama", daemon=True)
        thread.start()
        text: list[str] = []
        pending = ""
        final: dict[str, Any] = {}
        error: str | None = None
        cancelled = timed_out = False
        started = False
        delivered = False
        while True:
            if cancel.is_set():
                cancelled = True
                break
            if time.monotonic() - start > timeout:
                timed_out = True
                break
            try:
                kind, payload = chunks.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "error":
                error = str(payload)
                break
            if kind == "end":
                break
            started = True
            if isinstance(payload, dict) and payload.get("error"):
                error = f"Ollama meldet: {redact(str(payload['error']))[:300]}"
                break
            if not delivered and request.on_delivered is not None:
                delivered = True  # erster gültiger Antwort-Chunk (HTTP 200, kein Fehlerfeld)
                request.on_delivered()
            content = (
                ((payload.get("message") or {}).get("content") or "") if isinstance(payload, dict) else ""
            )
            if content:
                text.append(content)
                pending += content
                *complete, pending = pending.split("\n")
                for line in complete:
                    on_line(redact(line))
            if isinstance(payload, dict) and payload.get("done"):
                final = payload
                break
        if pending:
            on_line(redact(pending))
        if cancelled or timed_out or error:
            conn.close()  # beendet den Lesevorgang; Ollama bricht die Erzeugung ab
        thread.join(timeout=2)
        conn.close()

        answer = redact("".join(text))
        duration = int((time.monotonic() - start) * 1000)
        if not error and not cancelled and not timed_out and not final:
            error = "Antwortstrom endete ohne Abschlussmeldung von Ollama."
        # "ConnectionRefusedError" deckt Windows ab (WinError 10061 ohne englischen Text)
        if error and ("Connection refused" in error or "ConnectionRefusedError" in error):
            error = "Ollama nicht erreichbar – läuft „ollama serve“ bzw. die Ollama-App?"
            started = False
        if not error and not cancelled and not timed_out and not answer.strip():
            error = "Das Modell hat keine Antwort geliefert."
        return DirectOutcome(
            ok=error is None and not cancelled and not timed_out,
            text=answer,
            duration_ms=duration,
            cancelled=cancelled,
            timed_out=timed_out,
            error=error,
            started=started or bool(final),
            usage=self._usage(final),
        )

    def _usage(self, final: dict[str, Any]) -> UsageReport:
        def count(key: str) -> Measured:
            v = final.get(key)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                return Measured(v, MeasurementQuality.PROVIDER_REPORTED)
            return Measured.unavailable()

        return UsageReport(
            model=str(final.get("model") or self.model),
            input_tokens=count("prompt_eval_count"),
            output_tokens=count("eval_count"),
            # Lokales Modell: keine API-Kosten. Berechnet (0), Strom nicht berücksichtigt.
            cost=Measured(0, MeasurementQuality.CALCULATED) if final else Measured.unavailable(),
            currency="EUR" if final else None,
        )
