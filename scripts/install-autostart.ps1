<#
.SYNOPSIS
    Startet das AI Command Center bei der Windows-Anmeldung (Verknuepfung im Autostart-Ordner) - oder entfernt das.

.DESCRIPTION
    Legt "AI Command Center.lnk" im Autostart-Ordner des aktuellen Benutzers an (shell:startup). Sie startet
    "AI Command Center.exe --autostart" aus dem Projektordner: Das Backend laeuft unsichtbar, es oeffnet sich kein
    Fenster, nur das Symbol in der Taskleiste erscheint. Die Oberflaeche ist dann im Browser unter
    http://127.0.0.1:8765 erreichbar. Es werden keine Systemeinstellungen geaendert; -Remove entfernt die
    Verknuepfung wieder.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1 -Remove
#>
[CmdletBinding()]
param(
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
$shortcut.Arguments = '--autostart'
$shortcut.IconLocation = "$exe,0"
$shortcut.Description = 'AI Command Center - startet bei der Anmeldung unsichtbar'
$shortcut.Save()
Write-Ok "Verknuepfung angelegt: $link"
Write-Host '    Ab der naechsten Anmeldung laeuft das Command Center im Hintergrund: http://127.0.0.1:8765'
