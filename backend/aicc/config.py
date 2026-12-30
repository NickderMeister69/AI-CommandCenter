"""Konfiguration über Umgebungsvariablen (Präfix AICC_) bzw. .env-Datei."""

from __future__ import annotations

import ipaddress
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SHUTDOWN_TIMEOUT = (
    5  # Sekunden, die „Beenden“ (Desktop wie `aicc serve`) auf offene Anfragen/Verbindungen wartet
)
RUNNER_SHUTDOWN_TIMEOUT = 15  # Sekunden, die der Runner danach auf laufende Läufe wartet (separate Frist)
# Ereignisschleife für uvicorn. Die Windows-Standardschleife (Proactor) schließt nach einer beim Annehmen
# abgebrochenen Verbindung (WinError 64) den ganzen Port; der Prozess liefe ohne Port weiter und hielte die
# Datenbanksperre. Die Selector-Schleife verwirft nur diese eine Verbindung (ADR 0009, Punkt 12).
SERVER_LOOP = "asyncio:SelectorEventLoop"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AICC_", env_file=".env", extra="ignore")

    database_url: str = Field(default="sqlite:///./data/aicc.db")
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8765, ge=1, le=65535)
    # Das Backend hat noch keine Authentifizierung. Ohne diese Freigabe darf es
    # nur an Loopback-Adressen lauschen.
    allow_remote: bool = Field(default=False)
    cors_origins: list[str] = Field(default=["http://127.0.0.1:5173", "http://localhost:5173"])
    # Ablage für vollständige Lauf-Protokolle (eine Datei je Lauf).
    runs_dir: str = Field(default="./data/runs")
    # Fertig gebaute Oberfläche (npm run build). Liegt sie vor, liefert das Backend sie aus (Desktop-App).
    frontend_dist: str = Field(default=str(Path(__file__).resolve().parents[2] / "frontend" / "dist"))
    # Monitor für das Desktop-Fenster: left, right, primary oder Nummer (0 = ganz links)
    desktop_monitor: str = Field(default="left", pattern=r"^(left|right|primary|\d{1,2})$")
    # Benchmark-Aufgaben (benchmarks/<kategorie>/<id>/task.json + prompt.md)
    benchmarks_dir: str = Field(default=str(Path(__file__).resolve().parents[2] / "benchmarks"))
    # Benchmark-Arbeitsordner für Agenten mit Ordner (außerhalb des Repositorys, vor jedem Lauf zurückgesetzt)
    benchmark_work_dir: str = Field(default=str(Path(tempfile.gettempdir()) / "aicc-benchmark-work"))
    # Git-Worktrees der Aufgaben (ein Ordner je Aufgabe, außerhalb des Projektordners)
    worktrees_dir: str = Field(default="./data/worktrees")
    # Gleichzeitig laufende Agentenprozesse/Prüfungen. Bewusst niedrig: keine aggressive Parallelisierung.
    max_parallel_runs: int = Field(default=2, ge=1, le=16)
    # Gleichzeitige Läufe lokaler Modelle (Grafikkarte). Standard 1: Modelle nacheinander statt Überlast.
    local_model_parallel: int = Field(default=1, ge=1, le=4)
    # Größe des Ergebnistexts (Ende der Ausgabe), der in Aufgabe und Nachricht übernommen wird.
    result_tail_chars: int = Field(default=20_000, ge=1_000, le=200_000)
    # Gemeinsames Geheimnis zwischen Claude-Code-Hooks und Backend (wird beim ersten Start erzeugt).
    hook_token_file: str = Field(default="./data/hook_token")
    # Beobachtete Werkzeugaufrufe älter als N Tage werden beim Start entfernt (0 = nie).
    observe_retention_days: int = Field(default=30, ge=0, le=3650)
    # Agenten offline/Fehler: beim Start und dann alle N Sekunden prüfen (0 = nie, nur per Klick).
    agent_health_interval_s: int = Field(default=60, ge=0, le=3600)
    # Beobachtete Sitzungen ohne SessionEnd erkennen (ADR 0022): Prozessprüfung alle N Sekunden (0 = aus);
    # ohne bekannten Prozess gilt eine Sitzung nach so vielen Minuten ohne Meldung als beendet.
    observe_watch_interval_s: int = Field(default=15, ge=0, le=3600)
    observe_heartbeat_timeout_min: int = Field(default=120, ge=5, le=10080)
    log_level: str = Field(default="INFO")
    log_json: bool = Field(default=True)

    @model_validator(mode="after")
    def _loopback_only(self) -> Settings:
        if self.allow_remote:
            return self
        if self.host == "localhost":
            return self
        try:
            is_loopback = ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            is_loopback = False
        if not is_loopback:
            raise ValueError(
                f"AICC_HOST={self.host} ist keine Loopback-Adresse. Das Backend besitzt noch keine "
                "Authentifizierung; Fernzugriff ist erst mit Phase 7 (abgesicherter Zugriff) vorgesehen."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
