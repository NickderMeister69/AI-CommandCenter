# ADR 0028 – Fehlerklassen, Versuchslimits und automatische Wiederholung (R7)

Status: angenommen (2026-12-14) · Bezug: ADR 0004, ADR 0017/0020 (Bewertung), ADR 0026 (Versuche), ADR 0027
(FAILED → CANCELLED) · keine Migration

## Kontext

ADR 0026 hat `Task.attempts` und `Run.failure_kind` eingeführt, aber weder Klassifizierung noch Grenzen. Ein
gescheiterter Lauf blockierte die Aufgabe; der Orchestrator konnte beliebig oft neu starten und beliebig oft per
Review ablehnen. Herunterfahren und Benutzerabbruch ergaben denselben Status (CANCELLED). Eine Aufgabe, die
scheiterte und nach FAILED → PLANNED doch gelang, zählte für die Herabstufung als Erfolg.

## Entscheidung

### 1. Fehlerklassen (Klassifizierung getrennt von der Wiederholungsentscheidung)

Jeder nicht erfolgreiche Lauf bekommt genau eine Klasse, ein erfolgreicher keine:

| Ursache | Run-Status | `failure_kind` | Aufgabe danach |
|---|---|---|---|
| Benutzer bricht ab (`cancel_run`) | CANCELLED | `cancelled` | WAITING |
| Herunterfahren des Backends | INTERRUPTED | `interrupted` | BLOCKED |
| Neustart findet offenen Lauf (`recover_on_startup`) | INTERRUPTED | `interrupted` | BLOCKED |
| Zeitlimit | TIMED_OUT | `timed_out` | BLOCKED (bzw. FAILED, siehe 3) |
| Programm/Dienst startet nicht (kein Prozess, kein Start) | FAILED | `spawn_failed` | BLOCKED |
| Ausnahme im Runner selbst | FAILED | `internal_error` | BLOCKED |
| Agent liefert Fehler bzw. Exitcode ≠ 0 | FAILED | `exit_nonzero` | BLOCKED (bzw. FAILED, siehe 3) |

Benutzerabbruch und Herunterfahren bleiben unterscheidbar: `cancel_run` merkt sich den Lauf; nur dann wird ein
Abbruch zu `cancelled` – auch wenn danach noch heruntergefahren wird. Ein Abbruch allein durch das Herunterfahren
ist `interrupted`. Nur `timed_out` ist automatisch wiederholbar (siehe 4); alle anderen Klassen, auch unbekannte
Fehler, gehen an den Orchestrator zurück.

### 2. Arbeitsrunden und eindeutige Rücksetzpunkte

Eine **Arbeitsrunde** beginnt bei der Anlage der Aufgabe und nach jedem **Rücksetzpunkt**. Rücksetzpunkte sind
ausschließlich Ereignisse `task.status_changed` mit

- `in_review → in_progress` (Nacharbeit nach einem gelieferten Ergebnis: Review-Ablehnung oder Teamnachricht) oder
- `failed → planned` (bewusste Neuplanung durch Benutzer/Orchestrator).

`blocked → in_progress` ist **kein** Rücksetzpunkt – sonst könnte der Orchestrator endlos neu starten.

**Versuche der Runde** = Läufe der Aufgabe mit einem Ereignis `run.started`, dessen Ereignis-ID größer ist als die
ID des **letzten** Rücksetzpunkts, ohne Läufe mit Status CANCELLED oder INTERRUPTED. Gezählt werden Läufe
(eindeutige `run_id`), nicht Ereignisse. Da nur der jeweils letzte Rücksetzpunkt zählt, kann kein mehrfach
ausgelöstes Ereignis eine zusätzliche Runde erzeugen; Ereignis-IDs sind streng steigend, es werden keine
Zeitstempel verschiedener Tabellen verglichen. `spawn_failed` zählt als Versuch (der Lauf wurde RUNNING, ADR 0026).

Abgebrochene und unterbrochene Läufe zählen nicht zum Rundenbudget: Beide werden von Menschen bzw. Neustarts
ausgelöst, nicht vom Agenten. Sonst bliebe nach drei Neustarts nur FAILED → PLANNED, das die Aufgabe dauerhaft als
Agentenfehlschlag markieren würde (siehe 6). `Task.attempts` (ADR 0026) zählt weiterhin **alle** echten Starts.

### 3. Grenzen

- Höchstens **3 Runner-Versuche je Runde** (`MAX_RUN_ATTEMPTS`). `start_run` lehnt den 4. Start mit `409` ab.
- Scheitert der 3. Versuch der Runde mit einer **Agentenursache** (`exit_nonzero`, `timed_out`), geht die Aufgabe
  auf FAILED („Versuchslimit 3/3 erreicht, letzter Fehler: …“). Bei `spawn_failed`/`internal_error` bleibt sie
  BLOCKED – das ist kein nachgewiesener Agentenfehler; der Orchestrator entscheidet (abbrechen oder bewusst FAILED).
- Höchstens **3 Review-Ablehnungen** je Aufgabe (`MAX_REVIEW_REJECTIONS`), getrennt von den Läufen gezählt. Eine
  Ablehnung ist ein Ereignis `in_review → in_progress`, ausgelöst von Benutzer oder Orchestrator (nicht SYSTEM –
  Teamnachrichten sind keine Ablehnung), seit dem letzten `failed → planned`. Die 3. Ablehnung über `review_task`
  setzt die Aufgabe auf FAILED („Review-Limit 3/3 erreicht“); ein manueller 3. Übergang zurück in Bearbeitung
  wird mit `409` abgelehnt. Ein Statusübergang geschieht je Zyklus genau einmal; wiederholte Prüfmeldungen
  (`check.reported`) zählen nicht.
- Kein Wechsel von Agent oder Modell (keine stillen Fallbacks).

### 4. Automatische Wiederholung

Nur wenn **alle** gelten: Klasse `timed_out`; Agent mit direktem Adapter ohne Arbeitsordner (lokales Modell);
keine Benchmark-Aufgabe; weniger als 3 Versuche in der Runde; Backend fährt nicht herunter. Dann startet der Runner
denselben Agenten erneut (Akteur SYSTEM, Ereignis `run.retry`). Der Übergang BLOCKED → IN_PROGRESS geschieht in
**derselben Transaktion** wie das Anlegen des neuen Laufs: scheitert der Start (Agent belegt, Limit, paralleler
Start), bleibt die Aufgabe BLOCKED und es wird `run.retry_skipped` mit Grund protokolliert.

### 5. Gleichzeitige Starts

Limitprüfung und Anlegen des Laufs geschehen in einer Transaktion in `start_run`; `attempts` wird atomar per SQL
erhöht, wenn der Lauf RUNNING wird (zusammen mit `run.started`). Das genügt, weil:

- ist ein anderer Lauf der Aufgabe noch QUEUED/RUNNING, scheitert das Einfügen am Index
  `uq_runs_task_id_active` → `409`;
- ist er schon beendet, ist sein `run.started` bereits festgeschrieben (vor dem Abschluss) und wird mitgezählt;
- SQLite serialisiert Schreibtransaktionen; eine Transaktion mit veraltetem Lesestand kann nicht schreiben
  (`SQLITE_BUSY_SNAPSHOT`), zählt also nie auf einem überholten Stand.

Eine zweite Prüfung beim Übergang nach RUNNING entfällt bewusst: Es gibt keinen erreichbaren Wettlauf, sie wäre
ein zusätzlicher Fehlerpfad ohne Nutzen.

### 6. Bewertung: „jemals FAILED“

Für die Herabstufung (`_real_failures`) zählt eine **echte** Aufgabe als Fehlschlag, wenn sie jemals ein Ereignis
`task.status_changed` mit `to = failed` hatte – auch nach FAILED → PLANNED und späterem SUCCEEDED oder
Abbruch. In die Auswahl der abgeschlossenen Aufgaben kommt eine solche Aufgabe erst, wenn sie wieder
abgeschlossen ist (SUCCEEDED, FAILED oder CANCELLED); eine neu geplante, noch laufende Aufgabe zählt bis dahin
nicht. Benchmark-Aufgaben (mit `BenchmarkRun`) sind wie bisher ausgeschlossen. `interrupted` und `cancelled`
setzen die Aufgabe nie auf FAILED und gehen deshalb nicht als Agentenfehler ein.

## Alternativen

- Rundenzählung über Zeitstempel oder einen Zähler in `tasks`: verworfen – Zeitstempel verschiedener Tabellen sind
  nicht eindeutig geordnet, ein Zähler bräuchte eine Migration und wäre gegen doppelte Ereignisse nicht robust.
- Review-Ablehnungen über `check.reported`: verworfen – Prüfmeldungen können je Zyklus mehrfach entstehen.
- Unterbrochene Läufe mitzählen: verworfen (siehe 2).

## Konsequenzen

- Herunterfahren liefert jetzt INTERRUPTED/BLOCKED statt CANCELLED/WAITING (Vertragsänderung, Test angepasst).
- Die Korrektheit hängt weiter am unveränderlichen Ereignisprotokoll (wie ADR 0027).
- Bestehende Daten (alle Läufe erfolgreich, keine Ablehnungsserien) ändern keine Bewertung.
