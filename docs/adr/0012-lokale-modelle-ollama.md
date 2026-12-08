# ADR 0012 – Lokale Modelle (Ollama) als Agenten, direkter Adapter, GPU-Warteschlange

**Status:** angenommen, 08.12.2026
**Ergänzt:** ADR 0002 (Adaptermodell), ADR 0009 (Ausführungsschicht)

## Kontext
Der Benutzer will ausdrücklich „auch lokale Modelle als Agenten“. Auf dem Heim-PC (O-1 geklärt, privat, O-2 geklärt)
läuft Ollama. Lokale Modelle sind kostenlos, aber langsamer und schwächer. Sie eignen sich laut Projektanweisung
(Abschnitt 5) zunächst für Recherche, Dokumentenanalyse, Log-Analyse und unabhängige Vorschläge, nicht für komplexe
Programmierung. Mehrere Modelle gleichzeitig würden die Grafikkarte überlasten (Abschnitt 18).

## Geprüfte Grundlage (offizielle Ollama-API-Dokumentation)
- `POST /api/chat` mit `model`, `messages`, `stream`, `options` (z. B. `temperature`, `num_ctx`), `keep_alive`.
  Die Antwort kommt als JSON-Zeilen. Das letzte Objekt hat `done: true` und enthält `prompt_eval_count`,
  `eval_count` sowie Dauern in Nanosekunden.
- `GET /api/tags` liefert installierte Modelle (`name`, `size`, `details.family`, `details.parameter_size`,
  `details.quantization_level`). `GET /api/version` liefert die Version.

## Entscheidung
1. **Neuer Adaptertyp `DirectAdapter`** neben `ProcessAdapter`. Er führt einen Lauf selbst aus (HTTP statt
   Prozess) und gibt `DirectOutcome` mit Text, Dauer, Abbruch/Timeout und Verbrauch zurück. Der Runner behandelt
   beide Typen einheitlich: gleiches Protokoll, gleiche Ereignisse, gleiches Qualitätsgate.
2. **`OllamaAdapter`** mit den Konfigurationsschlüsseln `model`, `base_url`, `system_prompt`, `temperature`,
   `num_ctx` und `timeout_seconds`. Unbekannte Schlüssel werden abgelehnt. `base_url` darf nur eine lokale
   http-Adresse sein (Loopback), denn die Daten bleiben auf dem Rechner.
3. **Keine Berechtigungen nötig.** Das Modell liest keine Dateien und führt nichts aus (`required_permission =
   None`). Ein Projekt (Arbeitsordner) ist ebenfalls nicht nötig (`supports_working_directory = False`). Den
   Kontext muss die Aufgabe mitbringen. Der Adapterkatalog liefert beides (`required_permission`, `capabilities`),
   damit die Oberfläche nur die tatsächlichen Voraussetzungen nennt.
4. **Verbrauch:** `prompt_eval_count` → Input-Tokens, `eval_count` → Output-Tokens, Herkunft „vom Anbieter
   gemeldet“. Kosten 0 EUR mit Herkunft „berechnet“ (keine API-Kosten; Strom wird nicht berücksichtigt und so
   benannt).
5. **GPU-Warteschlange:** Läufe von Adaptern mit `uses_local_gpu` teilen sich ein Semaphor mit
   `AICC_LOCAL_MODEL_PARALLEL` Plätzen (Standard 1, erlaubt 1–4). Ein wartender Lauf erzeugt das Ereignis
   `run.waiting_gpu`. Er bleibt „in der Warteschlange“ und wird nicht als fehlgeschlagen gewertet.
6. **Ehrliche Zustände:** Ist Ollama nicht erreichbar, steht der Agent auf „Fehler“ mit Grund. Fehlt das Modell,
   wird `ollama pull <modell>` genannt. Die Modellliste in der Oberfläche kommt ausschließlich aus `/api/tags`.
7. Ein Lauf schließt eine Aufgabe nie selbst ab. Sie geht nach „In Prüfung“, die Entscheidung trifft das Gate.

## Alternativen
- **Ollama als CLI-Agent (`ollama run`):** Es gäbe keine Tokenzahlen, Abbrechen wäre unsauber, und das Shell-Recht
  wäre unnötig. Verworfen.
- **OpenAI-kompatibler Endpunkt von Ollama:** Er ist möglich, bringt aber keinen Vorteil, und die Felder für den
  Verbrauch unterscheiden sich. Die native API ist dokumentiert und genügt.
- **Mehrere Modelle parallel:** Laut Projektanweisung nicht ohne Hardwareprüfung. Die Grenze ist einstellbar,
  Standard 1.

## Konsequenzen
- Lokale Agenten sind ohne Arbeitsordner, ohne Shell-Recht und ohne Kosten nutzbar und im Agentennetz sichtbar.
- Für Benchmark (Phase 4) liegen damit echte Tokenzahlen und Laufzeiten je lokalem Modell vor.
- Getestet wird gegen einen Ollama-Test-Server im Testcode. Er bildet nur das dokumentierte Protokoll nach und ist
  als Test-Server gekennzeichnet. Mit einem echten Ollama auf dem Heim-PC ist der Adapter noch nicht abgenommen.
