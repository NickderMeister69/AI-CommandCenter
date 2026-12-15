<#
.SYNOPSIS
    Richtet die Entwicklungsumgebung des AI Command Centers ein.

.DESCRIPTION
    1. Prueft Voraussetzungen (uv, uv-verwaltetes Python 3.12, Node.js >= 22.12, Git).
    2. Installiert Backend-Abhaengigkeiten exakt nach uv.lock (uv sync --frozen).
    3. Installiert Frontend-Abhaengigkeiten exakt nach package-lock.json (npm ci).
    4. Legt die lokale Datenbank an bzw. migriert sie.

    Jeder Schritt wird protokolliert: logs\setup-<Zeitstempel>.log (enthaelt keine Secrets,
    aber lokale Pfade – vor dem Weitergeben kurz ansehen).

    Firmennetz: Prueft ein Sicherheitsfilter verschluesselte Verbindungen mit eigenen Zertifikaten,
    schlagen Downloads mit TLS-/Zertifikatsfehlern fehl. Das Skript wiederholt den Download dann
    automatisch mit dem Windows-Zertifikatsspeicher (uv --system-certs bzw. node --use-system-ca).

    Ohne -InstallMissing wird nichts installiert; fehlende Werkzeuge werden nur gemeldet.
    Mit -InstallMissing werden uv (per winget) und Python 3.12 (per uv, nur fuer den Benutzer) installiert.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -InstallMissing
#>
[CmdletBinding()]
param([switch]$InstallMissing)

. (Join-Path $PSScriptRoot '_common.ps1')

$log = New-LogFile 'setup'
$missing = @()
$results = [ordered]@{}

# uv-verwaltetes Python bevorzugen: Das Python aus dem Microsoft Store (WindowsApps) verursacht
# wegen seiner Sandbox haeufig Probleme mit virtuellen Umgebungen.
function Get-ManagedPython {
    $ErrorActionPreference = 'Continue'
    $found = & uv python find --managed-python 3.12 2>$null
    if ($LASTEXITCODE -eq 0 -and $found) { return $found }
    return $null
}

function Test-TlsProblem([string]$LogFile) {
    $text = Get-Content -Path $LogFile -Raw
    return $text -match '(?i)certificate|UNABLE_TO_GET_ISSUER|SELF_SIGNED|unknown issuer|invalid peer certificate|tls|ssl'
}

Write-Step 'Voraussetzungen pruefen'

if (-not (Test-Command 'uv')) {
    if ($InstallMissing) {
        if (-not (Test-Command 'winget')) { throw 'winget fehlt – uv bitte manuell installieren: https://docs.astral.sh/uv/' }
        Write-Warn2 'uv fehlt – installiere per winget (astral-sh.uv) …'
        [void](Invoke-Logged -WorkingDirectory $RepoRoot -Exe 'winget' -LogFile $log -Arguments @(
            'install', '--id', 'astral-sh.uv', '-e', '--accept-source-agreements', '--accept-package-agreements'))
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
        if (-not (Test-Command 'uv')) { throw 'uv wurde installiert, ist aber noch nicht im PATH. Bitte neues Terminal oeffnen und erneut starten.' }
    } else {
        $missing += 'uv  ->  winget install --id astral-sh.uv -e   (oder Skript mit -InstallMissing)'
    }
}
if (Test-Command 'uv') { Write-Ok ("uv " + (uv --version)) }

if (Test-Command 'uv') {
    $py = Get-ManagedPython
    if (-not $py) {
        if ($InstallMissing) {
            Write-Warn2 'uv-verwaltetes Python 3.12 fehlt – installiere (nur fuer diesen Benutzer) …'
            $code = Invoke-Logged -WorkingDirectory $RepoRoot -Exe 'uv' -LogFile $log -Arguments @('python', 'install', '3.12')
            if ($code -ne 0 -and (Test-TlsProblem $log)) {
                Write-Warn2 'Download scheiterte vermutlich an der TLS-Pruefung des Firmennetzes – erneuter Versuch mit Windows-Zertifikaten …'
                $code = Invoke-Logged -WorkingDirectory $RepoRoot -Exe 'uv' -LogFile $log -Arguments @('python', 'install', '3.12', '--system-certs')
            }
            if ($code -ne 0) { throw "Python 3.12 konnte nicht installiert werden. Details: $log" }
        } else {
            $missing += 'Python 3.12 (uv-verwaltet)  ->  uv python install 3.12   (oder Skript mit -InstallMissing)'
        }
    }
    $py = Get-ManagedPython
    if ($py) { Write-Ok "Python 3.12: $py" }
}

$nodeVersion = $null
if (Test-Command 'node') {
    $nodeVersion = [version]((node --version).TrimStart('v'))
    if ($nodeVersion -lt [version]'22.12.0') {
        $missing += "Node.js >= 22.12 (gefunden: $nodeVersion)  ->  winget install OpenJS.NodeJS.LTS"
    } else {
        Write-Ok "Node.js $nodeVersion"
    }
} else {
    $missing += 'Node.js LTS  ->  winget install OpenJS.NodeJS.LTS'
}

if (Test-Command 'git') { Write-Ok (git --version) } else { $missing += 'Git  ->  winget install Git.Git' }

if ($missing.Count -gt 0) {
    Write-Fail 'Es fehlen Voraussetzungen:'
    $missing | ForEach-Object { Write-Host "       - $_"; Add-Content -Path $log -Value "FEHLT: $_" }
    Write-Host "`nProtokoll: $log"
    exit 1
}

# ---------------------------------------------------------------- Backend
Write-Step 'Backend-Abhaengigkeiten (uv sync --frozen)'
# Eine frueher mit dem Microsoft-Store-Python erzeugte Umgebung ersetzen. .venv wird ausschliesslich von
# diesem Skript erzeugt und enthaelt keine eigenen Daten.
$venvCfg = Join-Path $BackendDir '.venv\pyvenv.cfg'
if ((Test-Path $venvCfg) -and ((Get-Content $venvCfg -Raw) -match 'WindowsApps')) {
    Write-Warn2 'Vorhandene .venv nutzt das Microsoft-Store-Python – wird durch eine uv-verwaltete Umgebung ersetzt.'
    Remove-Item -Recurse -Force (Join-Path $BackendDir '.venv')
}
$syncArgs = @('sync', '--frozen', '--managed-python', '--python', '3.12')
$code = Invoke-Logged -WorkingDirectory $BackendDir -Exe 'uv' -LogFile $log -Arguments $syncArgs
if ($code -ne 0 -and (Test-TlsProblem $log)) {
    Write-Warn2 'Download scheiterte vermutlich an der TLS-Pruefung des Firmennetzes – erneuter Versuch mit Windows-Zertifikaten …'
    $code = Invoke-Logged -WorkingDirectory $BackendDir -Exe 'uv' -LogFile $log -Arguments ($syncArgs + '--system-certs')
}
$results['Backend-Abhaengigkeiten'] = ($code -eq 0)

# ---------------------------------------------------------------- Frontend
Write-Step 'Frontend-Abhaengigkeiten (npm ci)'
$code = Invoke-Logged -WorkingDirectory $FrontendDir -Exe 'npm' -LogFile $log -Arguments @('ci', '--no-audit', '--no-fund')
if ($code -ne 0 -and (Test-TlsProblem $log)) {
    if ($nodeVersion -ge [version]'22.15.0') {
        Write-Warn2 'Download scheiterte vermutlich an der TLS-Pruefung des Firmennetzes – erneuter Versuch mit Windows-Zertifikaten …'
        $previous = $env:NODE_OPTIONS
        $env:NODE_OPTIONS = '--use-system-ca'
        try {
            $code = Invoke-Logged -WorkingDirectory $FrontendDir -Exe 'npm' -LogFile $log -Arguments @('ci', '--no-audit', '--no-fund')
        } finally {
            $env:NODE_OPTIONS = $previous
        }
    } else {
        Write-Warn2 "Node $nodeVersion kann den Windows-Zertifikatsspeicher nicht nutzen (ab 22.15). Bitte Node.js LTS aktualisieren."
    }
}
$results['Frontend-Abhaengigkeiten'] = ($code -eq 0)

# ---------------------------------------------------------------- Datenbank
# ADR 0032: Nur eine leere Datenbank wird hier angelegt. Eine bestehende wird nie automatisch migriert.
Write-Step 'Datenbank pruefen'
if ($results['Backend-Abhaengigkeiten']) {
    $code = Invoke-Logged -WorkingDirectory $BackendDir -Exe 'uv' -LogFile $log -Arguments @('run', '--frozen', 'python', '-m', 'aicc', 'migrate', '--status')
    if ($code -eq 0) {
        Write-Ok 'Datenbank ist aktuell (nicht migriert)'
    } else {
        # --fresh-only lehnt jede nicht leere Datenbank ab und veraendert sie dann nicht.
        $code = Invoke-Logged -WorkingDirectory $BackendDir -Exe 'uv' -LogFile $log -Arguments @('run', '--frozen', 'python', '-m', 'aicc', 'migrate', '--fresh-only', '--target', 'head')
        if ($code -eq 0) {
            Write-Ok 'Neue Datenbank angelegt'
        } else {
            Write-Warn2 'Bestehende Datenbank ist nicht aktuell. Nach Pruefung ausdruecklich migrieren: uv run python -m aicc migrate --target <revision> (Status: uv run python -m aicc migrate --status)'
        }
    }
    $results['Datenbank'] = ($code -eq 0)
} else {
    Write-Warn2 'uebersprungen – Backend-Abhaengigkeiten fehlen'
    $results['Datenbank'] = $false
}

# ---------------------------------------------------------------- Zusammenfassung
Write-Host ''
foreach ($k in $results.Keys) {
    if ($results[$k]) { Write-Ok $k } else { Write-Fail $k }
    Add-Content -Path $log -Value ("ERGEBNIS {0}: {1}" -f $k, $(if ($results[$k]) { 'ok' } else { 'FEHLER' }))
}
Write-Host "`nProtokoll: $log"

if ($results.Values -contains $false) {
    Write-Fail 'Einrichtung unvollstaendig. Bitte die Protokolldatei weitergeben.'
    exit 1
}
Write-Host "`nFertig. Naechste Schritte:" -ForegroundColor Green
Write-Host '  .\scripts\check.ps1   – alle Pruefungen ausfuehren'
Write-Host '  .\scripts\start.ps1   – Backend und Frontend starten'
