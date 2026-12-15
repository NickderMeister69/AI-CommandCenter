<#
.SYNOPSIS
    Fuehrt alle Qualitaetspruefungen aus (Backend und Frontend).

.DESCRIPTION
    Backend:  pytest, ruff check, ruff format --check, mypy
    Frontend: Typpruefung, ESLint, Vitest, Produktions-Build
    Launcher: Kompilierung und Tests (scripts/test-launcher.ps1)
    Bricht nicht beim ersten Fehler ab, sondern zeigt am Ende eine Uebersicht.
    Exitcode 0 nur, wenn ALLE Pruefungen bestanden sind (Voraussetzung fuer jeden Commit).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
#>
[CmdletBinding()]
param()

. (Join-Path $PSScriptRoot '_common.ps1')
$ErrorActionPreference = 'Continue'

$checks = @(
    @{ Name = 'Backend: pytest';            Dir = $BackendDir;  Exe = 'uv';  Args = @('run', '--frozen', 'pytest') },
    @{ Name = 'Backend: ruff check';        Dir = $BackendDir;  Exe = 'uv';  Args = @('run', '--frozen', 'ruff', 'check', '.') },
    @{ Name = 'Backend: ruff format';       Dir = $BackendDir;  Exe = 'uv';  Args = @('run', '--frozen', 'ruff', 'format', '--check', '.') },
    @{ Name = 'Backend: mypy';              Dir = $BackendDir;  Exe = 'uv';  Args = @('run', '--frozen', 'mypy') },
    @{ Name = 'Frontend: Typpruefung';      Dir = $FrontendDir; Exe = 'npm'; Args = @('run', 'typecheck') },
    @{ Name = 'Frontend: ESLint';           Dir = $FrontendDir; Exe = 'npm'; Args = @('run', 'lint') },
    @{ Name = 'Frontend: Vitest';           Dir = $FrontendDir; Exe = 'npm'; Args = @('test') },
    @{ Name = 'Frontend: Build';            Dir = $FrontendDir; Exe = 'npm'; Args = @('run', 'build') },
    @{ Name = 'Launcher: Tests';            Dir = $RepoRoot;    Exe = 'powershell'; Args = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'test-launcher.ps1')) }
)

$results = @()
foreach ($c in $checks) {
    Write-Step $c.Name
    Push-Location $c.Dir
    try {
        & $c.Exe @($c.Args)
        $ok = ($LASTEXITCODE -eq 0)
    } catch {
        Write-Fail $_.Exception.Message
        $ok = $false
    } finally {
        Pop-Location
    }
    $results += [pscustomobject]@{ Pruefung = $c.Name; Ergebnis = $(if ($ok) { 'bestanden' } else { 'FEHLGESCHLAGEN' }) }
}

Write-Host ''
$results | Format-Table -AutoSize | Out-Host
$failed = @($results | Where-Object { $_.Ergebnis -ne 'bestanden' })
if ($failed.Count -gt 0) {
    Write-Fail "$($failed.Count) Pruefung(en) fehlgeschlagen – kein Commit."
    exit 1
}
Write-Ok 'Alle Pruefungen bestanden.'
exit 0
