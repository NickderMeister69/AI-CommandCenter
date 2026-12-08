# ADR 0001 – Technologie-Stack

**Status:** angenommen · 08.12.2026

## Kontext
Vorgabe: React, TypeScript, Tailwind, Python, FastAPI, WebSockets, SQLite mit Abstraktion. Zu prüfen gegen die vorhandene
Umgebung (Windows 11, Node.js vorhanden, Python nicht sichtbar).

## Entscheidung
- Backend: Python ≥ 3.10 (empfohlen 3.12), FastAPI, SQLAlchemy 2 (ORM), Alembic (Migrationen), Pydantic v2, uvicorn.
- Paket-/Umgebungsverwaltung: **uv** (installiert auch Python selbst – löst das fehlende Python unter Windows ohne Admin).
- Datenbank: SQLite im WAL-Modus; Zugriff nur über SQLAlchemy; dialektspezifisches nur in `db.py`.
- Enums als VARCHAR + CHECK (`native_enum=False`) → portabel zu PostgreSQL.
- Qualität: pytest, ruff (inkl. Bandit-Regeln `S`), mypy strict.
- Frontend (Phase 1e): Vite + React + TypeScript + Tailwind, Vitest, ESLint.

## Alternativen
- Node/TypeScript-Backend: ein Stack weniger, aber schwächeres Ökosystem für Prozess-Orchestrierung mit Python-Werkzeugen
  und für Agent-SDKs gleichwertig → kein konkreter Grund, von der Vorgabe abzuweichen.
- Alembic weglassen und eigene SQL-Migrationen: weniger Abhängigkeiten, aber kein Autogenerate-Abgleich.

## Konsequenzen
- Ein Test (`test_migrations_match_models`) erzwingt, dass Modelle und Migrationen übereinstimmen.
- Python muss unter Windows bereitgestellt werden (`uv python install 3.12`).
