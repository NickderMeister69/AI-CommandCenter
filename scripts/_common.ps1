# Gemeinsame Hilfsfunktionen fuer die Projektskripte. Wird per Dot-Sourcing geladen.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$script:BackendDir = Join-Path $script:RepoRoot 'backend'
$script:FrontendDir = Join-Path $script:RepoRoot 'frontend'

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host "    OK  $Text" -ForegroundColor Green }
function Write-Warn2([string]$Text) { Write-Host "    !!  $Text" -ForegroundColor Yellow }
function Write-Fail([string]$Text) { Write-Host "    XX  $Text" -ForegroundColor Red }

function Test-Command([string]$Name) {
    return $null -ne (Get-Command $Name -ErrorAction SilentlyContinue)
}

# Fuehrt ein externes Programm aus und bricht bei Fehler-Exitcode ab.
function Invoke-Checked {
    param(
        [Parameter(Mandatory)] [string]$WorkingDirectory,
        [Parameter(Mandatory)] [string]$Exe,
        [string[]]$Arguments = @()
    )
    Push-Location $WorkingDirectory
    try {
        & $Exe @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "'$Exe $($Arguments -join ' ')' endete mit Exitcode $LASTEXITCODE (in $WorkingDirectory)."
        }
    } finally {
        Pop-Location
    }
}

# Fuehrt ein externes Programm aus, zeigt die Ausgabe an und schreibt sie zusaetzlich ins Protokoll.
# Gibt den Exitcode zurueck (bricht NICHT ab). stderr wird mitprotokolliert, ohne dass Windows
# PowerShell 5.1 ihn als Abbruchfehler wertet.
function Invoke-Logged {
    param(
        [Parameter(Mandatory)] [string]$WorkingDirectory,
        [Parameter(Mandatory)] [string]$Exe,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory)] [string]$LogFile
    )
    $ErrorActionPreference = 'Continue'
    Add-Content -Path $LogFile -Value ("`n>>> [$WorkingDirectory] $Exe " + ($Arguments -join ' '))
    Push-Location $WorkingDirectory
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $LogFile -Append | Out-Host
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    Add-Content -Path $LogFile -Value "<<< Exitcode $code"
    return $code
}

function New-LogFile([string]$Name) {
    $dir = Join-Path $script:RepoRoot 'logs'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $file = Join-Path $dir ("{0}-{1}.log" -f $Name, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    Set-Content -Path $file -Value ("{0} – {1} – PowerShell {2}" -f $Name, (Get-Date -Format 'o'), $PSVersionTable.PSVersion)
    return $file
}
