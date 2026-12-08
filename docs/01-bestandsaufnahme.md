# 01 – Bestandsaufnahme

Stand: 08.12.2026 · Erstellt durch Claude (Cowork-Sitzung) · Status: **teilweise verifiziert**

## 1. Wie untersucht wurde – und wo die Grenzen liegen

| Zugriff | Möglich? | Bemerkung |
|---|---|---|
| Projektordner `C:\AI CommandCenter` lesen/schreiben | ja | über die Cowork-Ordnerfreigabe |
| Befehle **unter Windows** ausführen (PowerShell, `claude`, `codex`, `ollama` …) | **nein** | Die Shell dieser Sitzung ist eine Linux-VM, kein Windows-Terminal |
| Inhalte außerhalb des Projektordners lesen | **nein** | nur Ordner*namen* sichtbar (ohne Dateien) |
| Dienste auf `localhost` des PCs (z. B. Ollama :11434) | **nein** | aus der VM nicht erreichbar |
| Paketquellen (PyPI, npm) | ja | |
| Dateien löschen im Projektordner / `git commit` | noch nicht | Löschrecht ist standardmäßig aus; Git benötigt es für Lock-Dateien |

Deshalb gibt es das read-only Skript `tools/inventory/Invoke-AiccInventory.ps1`. Es erfasst unter Windows,
was hier nicht sichtbar ist (CLIs, Versionen, MCP-Konfigurationen ohne Secrets, Ollama, GPU, Agentbus-Ordner).

## 2. Projektordner

`C:\AI CommandCenter` war **leer** (keine Dateien, kein Git-Repository, keine `CLAUDE.md`).
Hinweis: In der Projektanweisung steht `C:\AI Command Center` (mit Leerzeichen) – der tatsächliche Ordner hieß
`C:\AI CommandCenter`.

**Nachtrag 08.12.2026:** Der Projektordner liegt jetzt unter `Desktop\AI CommandCenter` im Benutzerprofil.
Alle Skripte arbeiten mit relativen Pfaden und sind vom Speicherort unabhängig.

## 3. Beobachtungen auf dem verbundenen Rechner (nur Ordnernamen)

**Verifiziert vorhanden** (Installationsordner sichtbar):

- Git (`C:\Program Files\Git`), Node.js (`C:\Program Files\nodejs`), WSL, Hyper-V
- Docker Desktop (inkl. `~/.config/cagent`)
- VS Code, Notepad++, Amazon Corretto (Java)
- Claude Desktop (`AppData\Roaming\Claude`)

**Nicht gefunden** an den üblichen Installationsorten (Versionen/Pfade können abweichen → Inventur-Skript):

| Werkzeug | geprüfter Ort | Befund |
|---|---|---|
| Python | `AppData\Local\Programs\Python`, `Program Files` | nicht gefunden (evtl. Microsoft-Store-Version) |
| Claude Code CLI / Codex / OpenCode (npm global) | `AppData\Roaming\npm` | Ordner existiert nicht |
| Kiro / Kiro CLI | `AppData\Local\Programs` | nicht gefunden |
| Ollama | `AppData\Local\Programs`, `AppData\Local` | nicht gefunden |
| Agentbus | Benutzerordner (Namen) | kein passender Ordner sichtbar |

**Wichtige Beobachtung:** Der verbundene Rechner trägt die Merkmale eines verwalteten Firmengeräts
(u. a. Sophos, Defender ATP, GLPI-Agent, SafeNet/Versasec, Yubico). Die in der Projektanweisung genannten Agenten
(Codex, OpenCode, Kiro, Ollama, Agentbus) sind dort nicht sichtbar. Entweder sind sie anders installiert, oder sie
befinden sich auf einem anderen Rechner (z. B. privater PC). → **Offener Punkt O-1** in `05-umsetzungsplan.md`.

## 4. Entwicklungsumgebung dieser Sitzung (zum Testen)

- Python 3.10 und 3.12, uv, Node 22 – darin wurde das Backend gebaut und getestet.
- Die Tests laufen unter Linux; unter Windows sind sie noch **nicht** ausgeführt (siehe README → Prüfungen).

## 5. Organisatorischer Rahmen

Für die petaFuel-Organisation gelten verbindliche KI-Regeln (KI-Richtlinie, Konnektoren-AA). Relevant für dieses Projekt:

- Neue KI-Tools und weitere MCP-Server nur nach Prüfschema, GF-Freigabe und Inventar-Eintrag.
- Keine personenbezogenen oder vertraulichen Firmendaten, keine Secrets in Cloud-Agenten.
- KI-Ergebnisse sind Entwürfe; Entscheidungen trifft ein Mensch.

Konzept und Neuentwicklung ohne echte Zugangsdaten sind davon gedeckt. Die **Anbindung realer Agenten
auf einem Firmengerät** (Codex, OpenCode, Kiro, Ollama, Agentbus als MCP-Server) ist es ohne Freigabe nicht.
Falls das Command Center privat auf einem eigenen Rechner betrieben wird, gilt das so nicht – das muss geklärt sein,
bevor Phase 2 beginnt (**O-2**).
