<#
.SYNOPSIS
    Kompiliert und startet die Launcher-Tests (tools/launcher/LauncherTests.cs).

.DESCRIPTION
    Baut AiccLauncher.cs zusammen mit LauncherTests.cs zu einem Testprogramm im Temp-Ordner.
    Die echte "AI Command Center.exe" wird nicht angefasst. Exitcode 0 nur, wenn alles bestanden ist.
#>
[CmdletBinding()]
param()

. (Join-Path $PSScriptRoot '_common.ps1')

$csc = @(
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $csc) { Write-Fail 'C#-Compiler von .NET Framework 4 nicht gefunden.'; exit 1 }

$launcherDir = Join-Path $RepoRoot 'tools\launcher'
$outDir = Join-Path $env:TEMP 'aicc-launcher-tests'
New-Item -ItemType Directory -Force $outDir | Out-Null
$exe = Join-Path $outDir 'launcher-tests.exe'

& $csc /nologo /codepage:65001 /target:exe /main:LauncherTests `
    /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
    "/out:$exe" (Join-Path $launcherDir 'AiccLauncher.cs') (Join-Path $launcherDir 'LauncherTests.cs')
if ($LASTEXITCODE -ne 0) { Write-Fail 'Kompilierung fehlgeschlagen.'; exit 1 }

& $exe
exit $LASTEXITCODE
