<#
.SYNOPSIS
    Startet das AI Command Center bei der Windows-Anmeldung (Verknuepfung im Autostart-Ordner) - oder entfernt das.

.DESCRIPTION
    Legt "AI Command Center.lnk" im Autostart-Ordner des aktuellen Benutzers an (shell:startup). Sie startet
    "AI Command Center.exe" aus dem Projektordner. Das Fenster oeffnet sich maximiert auf dem gewaehlten Monitor
    (Standard: ganz links). Es werden keine Systemeinstellungen geaendert; -Remove entfernt die Verknuepfung wieder.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1 -Monitor right
    powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1 -Remove
#>
[CmdletBinding()]
param(
    [ValidatePattern('^(left|right|primary|\d{1,2})$')] [string]$Monitor = 'left',
    [switch]$Remove
)

. (Join-Path $PSScriptRoot '_common.ps1')

$startup = [Environment]::GetFolderPath('Startup')
$link = Join-Path $startup 'AI Command Center.lnk'

if ($Remove) {
    if (Test-Path $link) {
        Remove-Item -LiteralPath $link
        Write-Ok "Autostart entfernt ($link)."
    } else {
        Write-Ok 'Kein Autostart eingerichtet.'
    }
    return
}

$exe = Join-Path $RepoRoot 'AI Command Center.exe'
if (-not (Test-Path $exe)) { throw 'AI Command Center.exe fehlt - bitte zuerst .\scripts\build-exe.ps1 ausfuehren.' }

Write-Step 'Autostart einrichten'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $exe
$shortcut.WorkingDirectory = $RepoRoot
$shortcut.Arguments = "--monitor $Monitor"
$shortcut.IconLocation = "$exe,0"
$shortcut.Description = 'AI Command Center - startet bei der Anmeldung'
$shortcut.Save()
Write-Ok "Verknuepfung angelegt: $link (Monitor: $Monitor)"
Write-Host '    Ab der naechsten Anmeldung oeffnet sich das Command Center automatisch.'
