# ADR 0026 – Ausführungsversuche und höchstens ein aktiver Lauf je Aufgabe

Status: angenommen (2026-12-13) · Bezug: ADR 0009 (Ausführungsschicht), ADR 0012 (Ollama-Läufe) · Migration 0010

## Kontext

Für die spätere Wiederholungslogik (R7: höchstens 3 Versuche, nur bei sicheren Fehlern) braucht jede Aufgabe einen
belastbaren Zähler ihrer Ausführungsversuche und jeder Lauf eine maschinenlesbare Fehlerart. Außerdem prüfte
`start_run` nur in der Anwendung, ob für eine Aufgabe schon ein Lauf aktiv ist; zwei gleichzeitige Starts konnten
diese Prüfung überholen.

## Entscheidung

1. **`tasks.attempts`** (Integer, NOT NULL, Standard 0) zählt gestartete Ausführungsversuche.
   - Ein Versuch zählt beim Übergang QUEUED → RUNNING im Runner (`RunManager._stream`), also sobald der Runner den
     Auftrag übernommen hat – auch wenn das Programm danach nicht startet (`spawn_failed`). Nicht über die PID, weil
     direkte Adapter (Ollama) nie eine PID haben.
   - Ein Lauf, der noch in der Warteschlange abgebrochen wird, zählt nicht. CLI-interne Wiederholungen zählen nicht.
   - Erhöht wird atomar per SQL (`UPDATE tasks SET attempts = attempts + 1`) in derselben Transaktion wie
     Status RUNNING, `started_at` und das Ereignis `run.started`. Das umgeht `version` (optimistische Sperre) bewusst:
     ein Systemzähler soll keine Versionskonflikte bei Benutzeränderungen auslösen. Die ORM-`update()`-Anweisung
     gleicht die Identity Map der eigenen Sitzung ab; andere Sitzungen sind kurzlebig.
   - `attempts` ist **kein Nachweis eines Fehlschlags** – dafür gelten Laufstatus und Ereignisverlauf.
   - API und Oberfläche zeigen den Wert erst mit R7.
2. **`runs.failure_kind`** (String(32), optional) mit zentraler Prüfung in `Run.failure_kind` (`@validates`) gegen
   `FailureKind` (`aicc/domain/enums.py`). Bewusst kein CHECK-Constraint: neue Werte brauchen keine Migration.
   Die Liste (`spawn_failed`, `exit_nonzero`, `timed_out`, `interrupted`, `internal_error`, `cancelled`) ist
   vorläufig; die endgültige Klassifizierung und das Setzen der Werte kommen mit R7. Alte Läufe behalten `NULL`.
3. **Partieller eindeutiger Index `uq_runs_task_id_active`** auf `runs(task_id) WHERE status IN ('queued', 'running')`:
   höchstens ein aktiver Lauf je Aufgabe. Kein globaler Index je Agent. Verliert ein Start das Rennen gegen die
   Vorprüfung, wird der `IntegrityError` in denselben Konflikt (409) wie die Vorprüfung übersetzt. Alembic vergleicht
   WHERE-Klauseln nicht zuverlässig; ein eigener Test prüft die Klausel in `sqlite_master`.
4. **Migration 0010** prüft **vor jeder Änderung**, ob Aufgaben mehrere aktive Läufe haben, und bricht dann mit einer
   klaren Meldung ab (DDL ist in SQLite/Alembic nicht verlässlich transaktional). Die Datenbank bleibt auf 0009.
   Rückfüllung: `attempts` = Anzahl der Läufe je Aufgabe. Bekannte Abweichung: früher in der Warteschlange
   abgebrochene Läufe würden mitgezählt (in den Live-Daten vom 13.12.2026 gibt es keine).

## Alternativen

- Zählen über `pid IS NOT NULL` – verworfen, direkte Adapter haben keine PID.
- Zählen beim Anlegen des Laufs (QUEUED) – verworfen, abgebrochene Warteschlangen-Läufe wären Versuche.
- `failure_kind` als Enum mit CHECK – verworfen, jede neue Fehlerart bräuchte eine Migration.
- Zählen über das ORM-Attribut – verworfen, erhöht `version` und erzeugt Konflikte.

## Konsequenzen

- Einführung in die Live-Datenbank nur nach Freigabe: Das Backend migriert beim Start automatisch. Vorher bei
  beendetem Backend eine Sicherung mit `sqlite3`-`backup()` nach `data/backups/aicc-vor-0010-JJJJMMTT.db` anlegen.
- Rückweg: Sicherung zurückspielen (bevorzugt) oder `alembic downgrade 0009` (entfernt Index und Spalten).
- R7 muss `spawn_failed` gesondert behandeln (zählt als Versuch, ist aber ein sicherer Fehler).
