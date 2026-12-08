# ADR 0019 – Agent-zu-Agent-Kommunikation über Marker im gemeinsamen Aufgabenbereich

Status: angenommen (2026-12-08) · Löst beim Transportweg ADR 0007 ab (Grundsatz „alles über das Command Center“
bleibt) · Bezug: ADR 0004, ADR 0013, ADR 0014, ADR 0018

## Kontext

Die Projektanweisung verlangt echten Informationsaustausch: Agenten stellen einander Rückfragen, beantworten sie
und teilen Erkenntnisse, jeweils einer Aufgabe zugeordnet. Bisher lief alles sternförmig über den Orchestrator.
ADR 0007 schlug einen MCP-Server für die Agenten vor. Das trägt nicht: Lokale Modelle (Ollama) rufen keine
Werkzeuge auf, der Claude-Code-Arbeiter hat absichtlich keine MCP-Werkzeuge (ADR 0014), und ein neuer MCP-Server
bräuchte eine eigene Freigabe.

## Entscheidung

1. **Gemeinsamer Aufgabenbereich** = Oberaufgabe (`create_team_task` / `POST /api/orchestrator/team-tasks`).
   Teilaufgaben entstehen mit `delegate_task(parent=…)`; jede gehört einem Agenten. Die Policy (ADR 0018) und die
   Sperren (ADR 0017) gelten für jede Teilaufgabe unverändert.
2. **Marker in der Antwort** (je Zeilenanfang, Groß-/Kleinschreibung und Markdown-Fettdruck egal):
   `FRAGE an <Agent>: …`, `ANTWORT an <Agent>: …`, `ERKENNTNIS: …`. Der Inhalt reicht bis zur nächsten Leerzeile.
   Jeder Agent einer Teilaufgabe bekommt im Aufgabentext die Liste der anderen Teammitglieder und diese Regeln.
3. **Zustellung** nach dem Lauf durch das System: Frage/Antwort als Nachricht an den Agenten in dessen
   Teilaufgabe, Erkenntnis an das Team in der Oberaufgabe. Unbekannte Empfänger gehen als Notiz an den
   Orchestrator. Inhalte werden wörtlich übernommen (ADR 0004) und wie alle Nachrichten auf Geheimnisse geprüft.
4. **Folgeläufe:** Eine zugestellte Frage oder Antwort startet automatisch einen Lauf beim Empfänger, sobald er frei
   ist (Teilaufgabe `in_review` → `in_progress`, Akteur „system“). Je Oberaufgabe höchstens 6 automatische Läufe;
   danach entscheidet der Orchestrator. Fäden älter als 2 Tage werden nicht mehr automatisch fortgesetzt.
5. Der Orchestrator sieht über `get_task` auf der Oberaufgabe alle Teilaufgaben und den Austausch (Absender und
   Empfänger mit Namen) und führt die Ergebnisse zusammen.

## Folgen

- Funktioniert für lokale Modelle und Claude-Code-Arbeiter gleich, ohne zusätzlichen MCP-Server.
- Ob ein Modell die Marker zuverlässig nutzt, ist nicht belegt – das zeigt erst der Einsatz (ggf. als Benchmark).
- Agenten können Marker auch „aus Versehen“ schreiben (z. B. in zitiertem Text); das Rundenbudget begrenzt die
  Folgen.
- Echtzeit-Dialog innerhalb eines Laufs gibt es nicht; jede Rückfrage kostet einen weiteren Lauf.
