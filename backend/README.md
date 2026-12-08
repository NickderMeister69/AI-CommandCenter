# AI Command Center – Backend

Python/FastAPI-Kern: Persistenz (SQLite über SQLAlchemy, Alembic-Migrationen), Agentenregister,
Aufgabenverwaltung mit Zustandsautomat und Qualitätsgate, Nachrichten, Ereignisprotokoll und
WebSocket-Ereignisstrom.

## Voraussetzungen (Windows 11)

- Python 3.12 (empfohlen; getestet wird zusätzlich gegen 3.10)
- [uv](https://docs.astral.sh/uv/) als Paket- und Umgebungsverwaltung

```powershell
winget install --id astral-sh.uv -e
uv python install 3.12
```

## Einrichten und Starten

```powershell
cd backend
uv sync                       # legt .venv an und installiert alle Abhängigkeiten inkl. dev
uv run python -m aicc migrate # Datenbankschema anlegen/aktualisieren (data/aicc.db)
uv run python -m aicc serve   # startet auf http://127.0.0.1:8765
```

API-Dokumentation (OpenAPI): <http://127.0.0.1:8765/docs>

## Prüfungen

```powershell
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

Alle vier müssen grün sein, bevor committet wird (siehe `../CLAUDE.md`).

## Konfiguration

Umgebungsvariablen mit Präfix `AICC_` oder eine `.env` im Ordner `backend` (siehe `.env.example`).
Das Backend lauscht ausschließlich auf Loopback-Adressen, solange es keine Authentifizierung gibt.
`AICC_LOCAL_MODEL_PARALLEL` (Standard 1) legt fest, wie viele Läufe lokaler Modelle gleichzeitig laufen.
`AICC_DESKTOP_MONITOR` (Standard `left`) wählt den Monitor für das App-Fenster, `AICC_WORKTREES_DIR` den Ablageort
der Git-Worktrees.

## Befehle

| Befehl | Zweck |
|---|---|
| `uv run python -m aicc serve` | Backend starten |
| `uv run python -m aicc migrate` | Datenbankschema aktualisieren |
| `uv run python -m aicc hooks install --account privat` | Claude-Code-Anbindung: Hooks, Telemetrie, MCP-Server `aicc` (`--no-telemetry`, `--no-mcp`, `--config-dir`) |
| `uv run python -m aicc desktop [--monitor left]` | Backend + Oberfläche als App-Fenster auf dem gewählten Monitor (nutzt die .exe) |
| `uv run python -m aicc mcp` | MCP-Server für Claude Code (stdio). Wird von Claude Code gestartet, nicht von Hand |
