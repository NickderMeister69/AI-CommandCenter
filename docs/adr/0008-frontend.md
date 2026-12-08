# ADR 0008 – Frontend-Aufbau

**Status:** angenommen · 08.12.2026

## Kontext
Die Oberfläche muss jede Anzeige aus echten Backend-Daten beziehen, live aktualisieren und fehlende Daten als
„nicht verfügbar“ zeigen. Sie soll später um viele Bereiche wachsen.

## Entscheidung
- Vite + React 19 + TypeScript (strict) + Tailwind 4, React Router für die Bereiche.
- Kein globaler State-Store. Ein einziger WebSocket (`LiveProvider`) liefert Ereignisse; jedes Ereignis erhöht eine
  Revisionsnummer, und `useLiveQuery` lädt die betroffenen Daten per REST neu. Die Wahrheit bleibt im Backend.
- Nach Verbindungsabbruch Wiederverbindung mit Backoff und `after_id`, damit kein Ereignis verloren geht.
- Typen in `src/api/types.ts` spiegeln `backend/aicc/schemas.py` (manuell; später Generierung aus OpenAPI).
- Nicht umgesetzte Bereiche sind in der Navigation sichtbar, aber als „geplant“ markiert – keine Platzhalterseiten,
  die fertig wirken.
- Test-Attrappen (fetch, WebSocket) liegen ausschließlich unter `src/test/`.

## Alternativen
- Next.js: Server-Rendering bringt lokal keinen Vorteil, mehr Komplexität.
- TanStack Query: sinnvoll, sobald Caching/Paginierung nötig werden; aktuell nicht erforderlich.

## Konsequenzen
Neu laden bei jedem Ereignis ist bei vielen gleichzeitigen Ereignissen ineffizient. Bei Bedarf gezielt nach
Ereignistyp filtern oder auf TanStack Query umstellen (neue ADR).

## Nachtrag 08.12.2026 – Gestaltung (v0.5.0, ab v0.6.0 ersetzt, siehe unten)
- Windows-11-Stil (Fluent): neutrale Flächen, Windows-Akzentblau, Segoe UI Variable, abgerundete Flächen.
  Begründung: Das Command Center ist eine lokale Windows-Anwendung; native Optik statt generischem Dashboard-Look.
- Hell/Dunkel folgt `prefers-color-scheme`. Umsetzung über CSS-Variablen, auf die die Tailwind-Skalen zeigen –
  die Seiten nutzen weiter dieselben Klassen.
- Agentennetz als eigene Seite: radiale Baumanordnung ohne Zusatzbibliothek, deterministisch; Animationen nur
  für arbeitende Knoten/Verbindungen, abgeschaltet bei „Bewegung reduzieren“.

## Nachtrag 08.12.2026 – dunkles, futuristisches Design und Mindmap (v0.6.0)
- Auf Wunsch des Benutzers immer dunkel: Nachtblau, Glasflächen (halbtransparent mit Unschärfe), Leuchtfarben
  für Zustände und Äste, feines Punktraster im Hintergrund. Der helle Modus entfällt.
- Agentennetz als orbitale Mindmap: Kern „Du“, Hauptäste (Konten, Command Center) als Kugeln rechts und links,
  Sitzungen und Worker als Kapseln fächerförmig nach außen; Äste einer Seite werden entzerrt, damit sich nichts
  überlappt (durch Test abgesichert). Details, Legende und Filter schweben als Glasflächen über dem Netz.

## Nachtrag 08.12.2026 – Mindmap überarbeitet (v0.7.0)
- Zwei Ebenen statt Ketten: Kern „Du“ → Kugeln (je Sitzung bzw. Command-Center-Agent) → Kapseln (Worker bzw.
  Aufgabe). Das Konto ist die Farbe der Kugel; Farbschlüssel oben links.
- Kugeln gleichmäßig auf einer elliptischen Umlaufbahn (rechts/links ausgeglichen), Kapseln einheitlich breit als
  Spalte an der Außenseite; Äste einer Seite werden bei Bedarf senkrecht entzerrt (Test: keine Überlappung).
- Zoomen (Mausrad, Knöpfe) und Verschieben (Ziehen); Details als schwebende Glasfläche auf der Gegenseite des
  gewählten Knotens.
