<#
.SYNOPSIS
    Legt das Git-Repository an und erstellt den ersten Commit – nur wenn alle Pruefungen gruen sind.

.DESCRIPTION
    - Bricht ab, wenn bereits ein Repository existiert (nichts wird ueberschrieben).
    - Setzt Name und E-Mail nur fuer DIESES Repository (git config --local).
    - Fuehrt scripts\check.ps1 aus; bei einem Fehler wird nicht committet.
    - Prueft, dass keine .env-, Schluessel- oder Datenbankdateien im Commit landen.
    - Commit ohne Co-Authored-By-Zeile; Autor ist ausschliesslich die angegebene Person.
    - Push nur, wenn -RemoteUrl angegeben ist (das Remote-Repository muss bereits existieren).

.EXAMPLE
    .\scripts\init-git.ps1 -Name "Vorname Nachname" -Email "name@example.org"
    .\scripts\init-git.ps1 -Name "…" -Email "…" -RemoteUrl "https://github.com/<konto>/ai-command-center.git"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$Name,
    [Parameter(Mandatory)] [string]$Email,
    [string]$RemoteUrl,
    [switch]$SkipChecks
)

. (Join-Path $PSScriptRoot '_common.ps1')

if (-not (Test-Command 'git')) { throw 'Git ist nicht installiert.' }
if (Test-Path (Join-Path $RepoRoot '.git')) { throw 'Hier existiert bereits ein Git-Repository – es wird nichts veraendert.' }

if (-not $SkipChecks) {
    Write-Step 'Pruefungen ausfuehren (Voraussetzung fuer den Commit)'
    & (Join-Path $PSScriptRoot 'check.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Pruefungen fehlgeschlagen – kein Commit.' }
} else {
    Write-Warn2 'Pruefungen uebersprungen (-SkipChecks). Das widerspricht den Projektregeln und sollte die Ausnahme sein.'
}

Write-Step 'Repository anlegen'
Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('init', '-b', 'main')
Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('config', '--local', 'user.name', $Name)
Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('config', '--local', 'user.email', $Email)
Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('add', '-A')

Write-Step 'Inhalt des Commits pruefen'
Push-Location $RepoRoot
try {
    $staged = @(git diff --cached --name-only)
} finally { Pop-Location }
$forbidden = $staged | Where-Object { $_ -match '(^|/)\.env($|\.)(?!example)|\.pem$|\.key$|\.db$|\.db-(wal|shm)$|inventory-.*\.json$' }
if ($forbidden) {
    Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('reset', '-q')
    throw "Nicht erlaubte Dateien waeren committet worden: $($forbidden -join ', ')"
}
Write-Ok "$($staged.Count) Dateien vorgemerkt"

if (Test-Command 'gitleaks') {
    Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'gitleaks' -Arguments @('protect', '--staged', '--redact')
    Write-Ok 'gitleaks: keine Secrets gefunden'
} else {
    Write-Warn2 'gitleaks nicht installiert – nur die Dateinamenpruefung wurde ausgefuehrt (empfohlen: winget install gitleaks).'
}

Write-Step 'Ersten Commit erstellen'
$msg = @'
Projektgrundlage: Backend-Kern, Frontend-Grundgeruest, Dokumentation

- backend: FastAPI-Kern mit Agentenregister, Aufgaben (Zustandsautomat, Qualitaetsgate),
  Nachrichten, Ereignisprotokoll, WebSocket-Livestrom, Verbrauch mit Herkunftskennzeichnung,
  Secret-Guard, Alembic-Migrationen
- frontend: Dashboard, Agent Manager, Task Manager, Live Monitor, Usage & Economy
- docs: Bestandsaufnahme, Machbarkeit, Architektur, Benchmark-Konzept, Umsetzungsplan, ADRs
- scripts/tools: Einrichtung, Pruefungen, Start, Read-only-Inventur
'@
Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('commit', '-q', '-m', $msg)
Push-Location $RepoRoot
try { git log --oneline -1 } finally { Pop-Location }

if ($RemoteUrl) {
    Write-Step "Remote setzen und pushen ($RemoteUrl)"
    Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('remote', 'add', 'origin', $RemoteUrl)
    Invoke-Checked -WorkingDirectory $RepoRoot -Exe 'git' -Arguments @('push', '-u', 'origin', 'main')
    Write-Ok 'Gepusht.'
} else {
    Write-Host "`nKein Push (kein -RemoteUrl angegeben)." -ForegroundColor Yellow
}
