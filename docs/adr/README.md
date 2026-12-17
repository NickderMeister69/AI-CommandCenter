# Architekturentscheidungen (ADR)

| Nr. | Titel | Status |
|---|---|---|
| [0001](0001-technologie-stack.md) | Technologie-Stack | angenommen |
| [0002](0002-orchestrator-austauschbar.md) | Orchestrator als austauschbares Modul, Adaptermodell | angenommen |
| [0003](0003-ereignisprotokoll.md) | Append-only-Ereignisprotokoll, Verteilung nach Commit | angenommen |
| [0004](0004-ehrlichkeit-der-daten.md) | Ehrlichkeit der Daten: keine simulierten Agenten, Herkunft jedes Messwerts | angenommen |
| [0005](0005-qualitaetsgate.md) | Risikobasiertes Qualitätsgate im Domänenkern | angenommen |
| [0006](0006-lokaler-betrieb-sicherheit.md) | Lokaler Betrieb, Loopback-Bindung, Secret-Guard | angenommen |
| [0007](0007-agent-kommunikation-ueber-orchestrator.md) | Agentenkommunikation über den Orchestrator (Mailbox, später MCP) | vorgeschlagen |
| [0008](0008-frontend.md) | Frontend-Aufbau (Vite, React, Live-Revision statt Store) | angenommen |
| [0009](0009-ausfuehrungsschicht.md) | Ausführungsschicht (Runner), CLI-Adapter, API-Schutz | angenommen |
| [0010](0010-claude-code-beobachtung.md) | Live-Beobachtung normal gestarteter Claude-Code-Sitzungen (Hooks, zwei Konten) | angenommen |
| [0011](0011-claude-code-konten-und-verbrauch.md) | Claude-Code-Konten, Kontowechsel per Klick, Tokenverbrauch über OpenTelemetry | angenommen |
| [0012](0012-lokale-modelle-ollama.md) | Lokale Modelle (Ollama) als Agenten, direkter Adapter, GPU-Warteschlange | angenommen |
| [0013](0013-claude-code-als-orchestrator-mcp.md) | Claude Code steuert Agenten über den MCP-Server des Command Centers | angenommen |
| [0014](0014-claude-code-adapter.md) | Claude Code als ausführender Agent (Print-Modus, Ereignisstrom, Rechte → Werkzeuge) | angenommen |
| [0015](0015-worktrees-und-freigaben.md) | Git-Worktree je schreibender Aufgabe, Freigaben für Übernehmen/Verwerfen | angenommen |
| [0016](0016-desktop-app.md) | Desktop-Start als .exe mit Autostart und fester Monitorwahl (links) | angenommen |
| [0017](0017-benchmark-und-freigabestufen.md) | Benchmark und Freigabestufen je Agent × Kategorie | angenommen |
| [0018](0018-orchestrator-policy.md) | Orchestrator-Policy: selbst erledigen, delegieren, zerlegen oder Rückfrage | angenommen |
| [0019](0019-agent-zu-agent-kommunikation.md) | Agent-zu-Agent-Kommunikation über Marker im gemeinsamen Aufgabenbereich | angenommen |
| [0020](0020-korrekturquote-als-stufenkriterium.md) | Korrekturquote als Kriterium der Freigabestufe | angenommen |
| [0021](0021-kosten-und-laufzeit-in-der-policy.md) | Kosten und Laufzeit in der Orchestrator-Policy | angenommen |
| [0022](0022-beendete-claude-code-sitzungen-erkennen.md) | Beendete Claude-Code-Sitzungen erkennen | angenommen |
| [0023](0023-tageswerte-des-verbrauchs-dauerhaft.md) | Tageswerte des Verbrauchs dauerhaft speichern | angenommen |
| [0024](0024-sitzung-nach-sessionend-other-fortsetzen.md) | Sitzung nach `SessionEnd` mit Grund „other“ fortsetzen | angenommen |
| [0025](0025-abgeleitete-sitzungszustaende.md) | Abgeleitete Zustände beobachteter Claude-Code-Sitzungen | angenommen |
| [0026](0026-ausfuehrungsversuche-und-aktive-laeufe.md) | Ausführungsversuche und höchstens ein aktiver Lauf je Aufgabe | angenommen |
| [0027](0027-abbruch-fehlgeschlagener-aufgaben.md) | Abbruch fehlgeschlagener Aufgaben (FAILED → CANCELLED) | angenommen |
| [0028](0028-wiederholung-und-versuchslimits.md) | Fehlerklassen, Versuchslimits und automatische Wiederholung (R7) | angenommen |
| [0029](0029-projektpfade-und-archivierung.md) | Mehrere Projektordner, Archivierung und Sitzungszuordnung (R9) | angenommen |
| [0030](0030-unteragenten-als-arbeit-des-koordinators.md) | Unteragenten der Sitzung gelten als Arbeit des Koordinators | angenommen |
| [0031](0031-rollenmodell-und-rechtequellen.md) | Rollenmodell, Rechtequellen und Ergebnisformat der Agenten | angenommen |
| [0032](0032-migrationen-nur-nach-freigabe.md) | Migrationen nur nach ausdrücklicher Freigabe | angenommen |

Vorlage: Kontext · Entscheidung · Alternativen · Konsequenzen.
