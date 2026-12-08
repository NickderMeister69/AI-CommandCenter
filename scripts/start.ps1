<#
.SYNOPSIS
    Startet Backend (http://127.0.0.1:8765) und Frontend (http://127.0.0.1:5173) in eigenen Fenstern.

.DESCRIPTION
    Beide Dienste lauschen nur lokal. Zum Beenden die beiden Fenster schliessen oder Strg+C druecken.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1 -NoBrowser
#>
[CmdletBinding()]
param([switch]$NoBrowser)

. (Join-Path $PSScriptRoot '_common.ps1')

if (-not (Test-Path (Join-Path $BackendDir '.venv'))) { throw 'Backend nicht eingerichtet – bitte zuerst .\scripts\setup.ps1 ausfuehren.' }
if (-not (Test-Path (Join-Path $FrontendDir 'node_modules'))) { throw 'Frontend nicht eingerichtet – bitte zuerst .\scripts\setup.ps1 ausfuehren.' }

$shell = if (Test-Command 'pwsh') { 'pwsh' } else { 'powershell' }

Write-Step 'Backend starten'
Start-Process $shell -WorkingDirectory $BackendDir -ArgumentList @(
    '-NoExit', '-Command', "`$Host.UI.RawUI.WindowTitle = 'AICC Backend'; uv run --frozen python -m aicc serve"
)

Write-Step 'Auf Backend warten'
$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    try {
        $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/health' -TimeoutSec 2
        if ($h.status -eq 'ok') { $ready = $true; break }
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
if ($ready) { Write-Ok "Backend v$($h.version), Schema $($h.schema_revision)" } else { Write-Warn2 'Backend antwortet noch nicht – bitte das Backend-Fenster pruefen.' }

Write-Step 'Frontend starten'
Start-Process $shell -WorkingDirectory $FrontendDir -ArgumentList @(
    '-NoExit', '-Command', "`$Host.UI.RawUI.WindowTitle = 'AICC Frontend'; npm run dev"
)

if (-not $NoBrowser) {
    Start-Sleep -Seconds 3
    Start-Process 'http://127.0.0.1:5173/'
}
Write-Ok 'Gestartet: Oberflaeche http://127.0.0.1:5173  ·  API-Doku http://127.0.0.1:8765/docs'
