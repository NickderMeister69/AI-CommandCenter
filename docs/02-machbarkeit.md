# 02 – Technische Machbarkeit der Agenten-Integration

Legende: ✅ verifiziert · 🟡 laut Herstellerdokumentation, auf der Zielmaschine **nicht** verifiziert · ❓ offen

Keine Zeile dieser Tabelle gilt als „verfügbar“, bevor das Inventur-Skript und ein Probelauf auf der Zielmaschine
sie bestätigt haben. Flags und Ausgabeformate ändern sich zwischen Versionen.

| Agent | Vorgesehene Schnittstelle | Aufgabe starten / Ergebnis | Live-Aktivität | Tokens / Kosten | Status |
|---|---|---|---|---|---|
| **Claude Code** | CLI im Print-Modus (`claude -p … --output-format stream-json`) oder Claude Agent SDK | 🟡 ja, nicht-interaktiv mit Exit-Code | 🟡 JSON-Ereignisstrom (Tool-Aufrufe, Text) | 🟡 Usage-Felder und Kosten im Abschlussereignis → *vom Anbieter gemeldet* | ❓ Installation nicht gesehen |
| **Codex CLI** | `codex exec` mit JSON-Ausgabe | 🟡 ja | 🟡 JSONL-Ereignisse | 🟡 Token-Usage in Ereignissen; Kosten nur *berechnet* (Preisliste) | ❓ nicht gefunden |
| **OpenCode** | `opencode run` bzw. lokaler Server `opencode serve` (HTTP) | 🟡 ja | 🟡 über Server-Ereignisse | 🟡 modellabhängig | ❓ nicht gefunden |
| **Kiro CLI** | nicht-interaktiver Chat-Modus | 🟡 vermutlich | ❓ | ❓ unbekannt → bis Nachweis *nicht verfügbar* | ❓ nicht gefunden |
| **Kiro (IDE)** | keine dokumentierte Fernsteuerungs-API bekannt | ❓ | ❓ | ❓ | ❓ – Anbindung ggf. nur über MCP/Agentbus |
| **Ollama** | lokale HTTP-API `127.0.0.1:11434` (`/api/chat`, `/api/tags`, `/api/ps`) | 🟡 ja | 🟡 Streaming-Antworten | 🟡 `prompt_eval_count`/`eval_count` → *exakt gemessen* (lokal), Kosten 0 € *berechnet* | ❓ nicht gefunden |
| **Agentbus** | unbekannt | ❓ | ❓ | ❓ | ❓ Quellcode liegt nicht vor |

## Was ist zuverlässig möglich (nach Verifikation)?

1. **Aufgaben starten und Ergebnisse zurückholen** bei CLIs mit nicht-interaktivem Modus: Prozess mit festem
   Arbeitsverzeichnis, Timeout und Abbruch; Ergebnis = tatsächliche Ausgabe + Exit-Code.
2. **Live-Aktivität** nur, wenn die CLI einen strukturierten Ereignisstrom liefert. Sonst zeigt die Oberfläche
   „Keine Live-Daten von diesem Agenten“ – es wird nichts vorgetäuscht.
3. **Agent-zu-Agent-Kommunikation** läuft immer *über den Orchestrator*: Ein Agent schreibt eine Nachricht
   (Ausgabe oder MCP-Werkzeug), der Orchestrator speichert sie und übergibt sie dem Empfänger im nächsten Lauf.
   Echte Gleichzeitigkeit („zwei Agenten chatten live“) ist mit CLIs im Batch-Modus nicht gegeben.

## Was ist noch nicht zuverlässig möglich?

- Zustellung von Nachrichten in einen **laufenden** CLI-Prozess (außer über MCP-Werkzeuge, die der Agent aktiv abfragt).
- Kostenangaben für Abonnement-Nutzung (z. B. Claude Max/Team): Die CLI meldet ggf. rechnerische Kosten, die nicht
  den tatsächlich gezahlten entsprechen → als *vom Anbieter gemeldet* kennzeichnen, mit Hinweis.
- Fortschritt in Prozent: Kein bekannter Agent meldet ihn. Feld bleibt „unbekannt“.

## Technische Risiken

| Nr. | Risiko | Auswirkung | Gegenmaßnahme |
|---|---|---|---|
| R-1 | CLI-Flags/Ausgabeformate ändern sich | Adapter bricht | Versionsprüfung im Adapter, Kontrakttests mit aufgezeichneten Ausgaben |
| R-2 | Parallele Agenten ändern dieselben Dateien | inkonsistenter Code | Git-Worktree je Schreibaufgabe, kontrolliertes Mergen (Phase 5) |
| R-3 | Agent führt destruktive Befehle aus | Datenverlust | Berechtigungsmodell + CLI-eigene Permission-Modi, Freigabeworkflow, kein `--dangerously-*` |
| R-4 | Prompt-Injection über Dateien/Nachrichten anderer Agenten | Fehlverhalten | Nachrichten als Daten kennzeichnen, Berechtigungen nicht über Nachrichten erweiterbar |
| R-5 | Secrets in Ausgaben | Leck in Logs/DB | Secret-Guard (bereits umgesetzt) vor jeder Speicherung, Redaktion in Logs |
| R-6 | Lokale Modelle überlasten GPU/RAM | System hängt | Ressourcen-Warteschlange, max. 1 lokales Modell gleichzeitig (konfigurierbar) |
| R-7 | Unterschiedliche Rechner (Firmen- vs. Privatgerät) | falsche Annahmen | O-1 klären, Inventur je Rechner |
| R-8 | Organisationsrichtlinie | Anbindung unzulässig | O-2 klären, ggf. Inventar-Eintrag/Freigabe vor Phase 2 |
