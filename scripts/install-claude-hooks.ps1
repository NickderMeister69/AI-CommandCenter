<#
.SYNOPSIS
    Richtet die Live-Beobachtung von Claude Code im AI Command Center ein (oder entfernt sie):
    Ablaeufe ueber Hooks, Tokens/Kosten und angemeldetes Konto ueber OpenTelemetry.

.DESCRIPTION
    Traegt HTTP-Hooks in die settings.json von Claude Code ein. Danach meldet jede Claude-Code-Sitzung
    dieses Windows-Benutzers Ereignisse (Eingaben, Werkzeugaufrufe, Subagenten, Freigaben) an das lokal
    laufende Command Center. Laeuft das Command Center nicht, arbeitet Claude Code ungestoert weiter.

    - Vorher wird eine Sicherungskopie der settings.json angelegt.
    - Fremde Hooks und Einstellungen bleiben unveraendert.
    - Das Token steht nicht in der Datei, sondern in der Benutzer-Umgebungsvariable AICC_HOOK_TOKEN.
    - Tokens, geschaetzte Kosten und die E-Mail des angemeldeten Kontos kommen ueber die offizielle
      OpenTelemetry-Ausgabe von Claude Code (nur Verbrauchsdaten, keine Eingaben oder Antworten).
      Mit -NoTelemetry wird das weggelassen.
    - Zusaetzlich wird der MCP-Server "aicc" per "claude mcp add --scope user" eingetragen. Damit kann
      Claude Code lokale Agenten (z. B. Ollama-Modelle) anlegen, Aufgaben delegieren und Ergebnisse
      pruefen (Werkzeuge mcp__aicc__...). Mit -NoMcp wird das weggelassen.
    - Das Konto wird im Command Center hinterlegt; dort laesst es sich per Klick als Standardkonto
      setzen oder Claude Code direkt damit starten.
    - Claude Code danach neu starten.

    Zwei Konten (empfohlen: je Konto ein eigener Konfigurationsordner):
    - Konto 1 im Standardordner (~/.claude): ohne -ConfigDir.
    - Konto 2 in eigenem Ordner: mit -ConfigDir. Einmalig dort anmelden:
        $env:CLAUDE_CONFIG_DIR = "$HOME\.claude-arbeit"; claude auth login
    Danach im Command Center per Klick zwischen den Konten wechseln.

    -Capture metadata (Standard): nur Ablaeufe (Werkzeuge, Dateipfade, Agenten, Zeiten), keine Texte.
    -Capture full: zusaetzlich gekuerzte, auf Secrets bereinigte Eingaben, Antworten und Befehle.
    Fuer ein Firmenkonto wird metadata empfohlen.

.EXAMPLE
    .\scripts\install-claude-hooks.ps1 -Account privat -Capture full
    .\scripts\install-claude-hooks.ps1 -Account petaFuel -Capture metadata -ConfigDir "$HOME\.claude-arbeit"
    .\scripts\install-claude-hooks.ps1 -Status
    .\scripts\install-claude-hooks.ps1 -Uninstall
#>
[CmdletBinding(DefaultParameterSetName = 'Install')]
param(
    [Parameter(ParameterSetName = 'Install')] [string]$Account = '',
    [Parameter(ParameterSetName = 'Install')] [ValidateSet('metadata', 'full')] [string]$Capture = 'metadata',
    [Parameter(ParameterSetName = 'Install')] [switch]$NoTelemetry,
    [Parameter(ParameterSetName = 'Install')] [switch]$NoMcp,
    [string]$ConfigDir,
    [Parameter(ParameterSetName = 'Uninstall')] [switch]$Uninstall,
    [Parameter(ParameterSetName = 'Status')] [switch]$Status
)

. (Join-Path $PSScriptRoot '_common.ps1')

if (-not (Test-Path (Join-Path $BackendDir '.venv'))) {
    throw 'Backend nicht eingerichtet – bitte zuerst .\scripts\setup.ps1 ausfuehren.'
}

$action = if ($Uninstall) { 'uninstall' } elseif ($Status) { 'status' } else { 'install' }
$cliArgs = @('run', '--frozen', 'python', '-m', 'aicc', 'hooks', $action)
if ($ConfigDir) { $cliArgs += @('--config-dir', $ConfigDir) }
if ($action -eq 'install') {
    $cliArgs += @('--capture', $Capture)
    if ($Account) { $cliArgs += @('--account', $Account) }
    if ($NoTelemetry) { $cliArgs += '--no-telemetry' }
    if ($NoMcp) { $cliArgs += '--no-mcp' }
}

Invoke-Checked -WorkingDirectory $BackendDir -Exe 'uv' -Arguments $cliArgs

if ($action -eq 'install') {
    Write-Host ''
    Write-Ok 'Fertig. Naechste Schritte:'
    Write-Host '  1. Command Center starten:   .\scripts\start.ps1'
    Write-Host '  2. Claude Code NEU starten (damit AICC_HOOK_TOKEN und die Telemetrie wirken)'
    Write-Host '  3. Im Browser: http://127.0.0.1:5173/claude-code'
    Write-Host '     Konto wechseln: oben rechts im Kontowaehler'

}
