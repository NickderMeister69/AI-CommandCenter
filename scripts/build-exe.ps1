<#
.SYNOPSIS
    Baut "AI Command Center.exe" im Projektordner (Oberflaeche + Starter) und richtet optional den Autostart ein.

.DESCRIPTION
    1. Baut die Oberflaeche (npm run build) - das Backend liefert sie danach selbst aus.
    2. Kompiliert den kleinen Starter (tools\launcher\AiccLauncher.cs) mit dem C#-Compiler von
       .NET Framework 4.x, der auf jedem Windows 10/11 vorhanden ist. Es wird nichts heruntergeladen.
    3. Mit -Autostart: Verknuepfung im Autostart-Ordner, damit das Command Center bei der Anmeldung startet.

    Die .exe startet das Backend ohne Konsolenfenster und oeffnet die Oberflaeche als eigenes App-Fenster
    (Microsoft Edge im App-Modus) - standardmaessig maximiert auf dem Monitor ganz links.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -Autostart
    powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -Autostart -Monitor right
#>
[CmdletBinding()]
param(
    [switch]$Autostart,
    [ValidatePattern('^(left|right|primary|\d{1,2})$')] [string]$Monitor = 'left'
)

. (Join-Path $PSScriptRoot '_common.ps1')

if (-not (Test-Path (Join-Path $BackendDir '.venv'))) { throw 'Backend nicht eingerichtet - bitte zuerst .\scripts\setup.ps1 ausfuehren.' }
if (-not (Test-Path (Join-Path $FrontendDir 'node_modules'))) { throw 'Frontend nicht eingerichtet - bitte zuerst .\scripts\setup.ps1 ausfuehren.' }

Write-Step 'Oberflaeche bauen (npm run build)'
Invoke-Checked -WorkingDirectory $FrontendDir -Exe 'npm' -Arguments @('run', 'build')
if (-not (Test-Path (Join-Path $FrontendDir 'dist\index.html'))) { throw 'frontend\dist\index.html fehlt nach dem Build.' }
Write-Ok 'frontend\dist erstellt'

Write-Step 'Starter kompilieren'
$csc = @(
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $csc) { throw 'C#-Compiler von .NET Framework 4 nicht gefunden (csc.exe unter Windows\Microsoft.NET).' }
$launcherDir = Join-Path $RepoRoot 'tools\launcher'
$exe = Join-Path $RepoRoot 'AI Command Center.exe'
Invoke-Checked -WorkingDirectory $launcherDir -Exe $csc -Arguments @(
    '/nologo', '/codepage:65001', '/optimize+', '/target:winexe',
    '/reference:System.Windows.Forms.dll',
    "/win32icon:$(Join-Path $launcherDir 'aicc.ico')",
    "/out:$exe",
    (Join-Path $launcherDir 'AiccLauncher.cs')
)
Write-Ok "Erstellt: $exe"

if ($Autostart) {
    & (Join-Path $PSScriptRoot 'install-autostart.ps1') -Monitor $Monitor
}

Write-Host ''
Write-Ok 'Fertig. Doppelklick auf "AI Command Center.exe" startet alles.'
if (-not $Autostart) { Write-Host '    Autostart bei der Anmeldung: .\scripts\install-autostart.ps1' }
