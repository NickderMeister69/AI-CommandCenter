<#
.SYNOPSIS
    Read-only-Bestandsaufnahme der lokalen KI-/Entwicklungsumgebung fuer das AI Command Center.

.DESCRIPTION
    Erfasst installierte CLIs (Versionen, nicht-interaktive Modi laut --help), Laufzeiten,
    lokale KI-Dienste (Ollama), GPU-Daten, MCP-Konfigurationsdateien (nur Servernamen und
    Startbefehl, KEINE env-Werte, KEINE Argumente) und Kandidaten fuer den Agentbus.

    Das Skript veraendert nichts: keine Installation, keine Konfigurationsaenderung,
    kein Login, kein Netzwerkzugriff ausser auf 127.0.0.1 (Ollama).

    Ergebnis: docs/inventory/inventory-local.json und .md im Projektordner.
    Rechnername und Benutzerpfad werden ersetzt. Bitte die Ausgabe vor dem Teilen pruefen.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\tools\inventory\Invoke-AiccInventory.ps1
#>
[CmdletBinding()]
param(
    [string]$OutputDir = (Join-Path $PSScriptRoot '..\..\docs\inventory'),
    # Bewusst nur das Benutzerprofil (ohne AppData): Eine Suche ueber ganz C:\ dauert auf
    # verwalteten Geraeten mit Virenscanner sehr lange. Weitere Orte bei Bedarf angeben.
    [string[]]$AgentbusSearchRoots = @($HOME),
    [int]$AgentbusSearchDepth = 3
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'

# Muster, die auf Secrets hindeuten. Treffer werden in jeder Ausgabe ersetzt.
$SecretPattern = '(?i)(api[_-]?key|token|secret|password|passwd|bearer|authorization)\s*[:=]\s*\S+|sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{8,}|xox[abp]-[A-Za-z0-9\-]{8,}'

function Protect-Text([string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return $Text }
    $clean = [regex]::Replace($Text, $SecretPattern, '[ENTFERNT]')
    # Rechnername (Hostname) und Benutzerpfad nicht ausgeben.
    if ($env:COMPUTERNAME) { $clean = $clean -replace [regex]::Escape($env:COMPUTERNAME), '[RECHNER]' }
    $clean = $clean -replace [regex]::Escape($HOME), '~'
    # In JSON sind Backslashes verdoppelt (C:\\Users\\name).
    $clean = $clean.Replace($HOME.Replace('\', '\\'), '~')
    return $clean
}

function Invoke-Probe([string]$Exe, [string[]]$ProbeArgs, [int]$TimeoutSec = 15) {
    # Fuehrt einen harmlosen Befehl (z. B. --version) mit Timeout aus.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = ($ProbeArgs -join ' ')
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    try {
        $p = [System.Diagnostics.Process]::Start($psi)
        $out = $p.StandardOutput.ReadToEndAsync()
        $err = $p.StandardError.ReadToEndAsync()
        if (-not $p.WaitForExit($TimeoutSec * 1000)) {
            try { $p.Kill() } catch {}
            return [pscustomobject]@{ ok = $false; exitCode = $null; output = 'Timeout' }
        }
        $text = ($out.Result + "`n" + $err.Result).Trim()
        if ($text.Length -gt 4000) { $text = $text.Substring(0, 4000) + ' …' }
        return [pscustomobject]@{ ok = ($p.ExitCode -eq 0); exitCode = $p.ExitCode; output = (Protect-Text $text) }
    } catch {
        return [pscustomobject]@{ ok = $false; exitCode = $null; output = "Fehler: $($_.Exception.Message)" }
    }
}

function Resolve-Exe([string]$Name) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $cmd) { return $null }
    # .ps1-Shims von npm lassen sich nicht direkt starten -> .cmd bevorzugen
    if ($cmd.Source -like '*.ps1') {
        $cmdShim = [IO.Path]::ChangeExtension($cmd.Source, '.cmd')
        if (Test-Path $cmdShim) { return $cmdShim }
    }
    return $cmd.Source
}

$report = [ordered]@{
    generatedAt   = (Get-Date).ToString('o')
    os            = (Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber)
    psVersion     = $PSVersionTable.PSVersion.ToString()
    tools         = [ordered]@{}
    ollama        = $null
    gpu           = $null
    memoryGB      = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
    mcpConfigs    = @()
    agentbus      = @()
    notes         = @()
}

# ---------------------------------------------------------------- Werkzeuge
# helpHints: Begriffe, deren Vorkommen in --help auf einen nicht-interaktiven Modus hindeutet.
$tools = @(
    @{ name = 'git';      exe = 'git';      version = @('--version'); help = $null;    hints = @() },
    @{ name = 'gh';       exe = 'gh';       version = @('--version'); help = $null;    hints = @() },
    @{ name = 'python';   exe = 'python';   version = @('--version'); help = $null;    hints = @() },
    @{ name = 'py';       exe = 'py';       version = @('--list');    help = $null;    hints = @() },
    @{ name = 'uv';       exe = 'uv';       version = @('--version'); help = $null;    hints = @() },
    @{ name = 'node';     exe = 'node';     version = @('--version'); help = $null;    hints = @() },
    @{ name = 'npm';      exe = 'npm';      version = @('--version'); help = $null;    hints = @() },
    @{ name = 'pnpm';     exe = 'pnpm';     version = @('--version'); help = $null;    hints = @() },
    @{ name = 'docker';   exe = 'docker';   version = @('--version'); help = $null;    hints = @() },
    @{ name = 'wsl';      exe = 'wsl';      version = @('--status');  help = $null;    hints = @() },
    @{ name = 'claude';   exe = 'claude';   version = @('--version'); help = @('--help'); hints = @('--print', '-p', '--output-format', 'stream-json', 'mcp') },
    @{ name = 'codex';    exe = 'codex';    version = @('--version'); help = @('--help'); hints = @('exec', '--json', 'mcp') },
    @{ name = 'opencode'; exe = 'opencode'; version = @('--version'); help = @('--help'); hints = @('run', 'serve', '--format', 'json') },
    @{ name = 'kiro-cli'; exe = 'kiro-cli'; version = @('--version'); help = @('--help'); hints = @('chat', '--no-interactive', 'mcp') },
    @{ name = 'kiro';     exe = 'kiro';     version = @('--version'); help = $null;    hints = @() },
    @{ name = 'ollama';   exe = 'ollama';   version = @('--version'); help = $null;    hints = @() },
    @{ name = 'nvidia-smi'; exe = 'nvidia-smi'; version = @('--version'); help = $null; hints = @() }
)

Write-Host 'Pruefe Werkzeuge …'
foreach ($t in $tools) {
    $path = Resolve-Exe $t.exe
    $entry = [ordered]@{ found = ($null -ne $path); path = $path; version = $null; helpHints = @{} }
    if ($path) {
        $v = Invoke-Probe $path $t.version
        $entry.version = $v.output
        if ($t.help) {
            $h = Invoke-Probe $path $t.help
            foreach ($hint in $t.hints) {
                $entry.helpHints[$hint] = ($h.output -match [regex]::Escape($hint))
            }
        }
    }
    $report.tools[$t.name] = $entry
}

# ---------------------------------------------------------------- Ollama (nur localhost)
Write-Host 'Pruefe Ollama (127.0.0.1:11434) …'
try {
    $ver  = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 3
    $tags = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5
    $report.ollama = [ordered]@{
        reachable = $true
        version   = $ver.version
        models    = @($tags.models | ForEach-Object {
            [ordered]@{ name = $_.name; sizeGB = [math]::Round($_.size / 1GB, 2)
                        parameterSize = $_.details.parameter_size; quantization = $_.details.quantization_level }
        })
    }
} catch {
    $report.ollama = [ordered]@{ reachable = $false; reason = $_.Exception.Message }
}

# ---------------------------------------------------------------- GPU
if ($report.tools['nvidia-smi'].found) {
    $g = Invoke-Probe $report.tools['nvidia-smi'].path @('--query-gpu=name,memory.total,driver_version', '--format=csv,noheader')
    $report.gpu = $g.output
} else {
    $report.gpu = @(Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name })
}

# ---------------------------------------------------------------- MCP-Konfigurationen
Write-Host 'Lese MCP-Konfigurationen (nur Servernamen) …'
# Es werden NUR Servernamen, Transporttyp und der Name des Startprogramms ausgegeben.
$mcpCandidates = @(
    "$HOME\.claude.json",
    "$HOME\.claude\settings.json",
    "$HOME\.claude\settings.local.json",
    "$env:APPDATA\Claude\claude_desktop_config.json",
    "$HOME\.codex\config.toml",
    "$HOME\.config\opencode\opencode.json",
    "$HOME\.kiro\settings\mcp.json",
    "$HOME\.aws\amazonq\mcp.json",
    "$HOME\.cursor\mcp.json",
    "$env:APPDATA\Code\User\mcp.json"
)

function Get-McpServersFromJson($obj) {
    $result = @()
    foreach ($key in @('mcpServers', 'mcp', 'servers')) {
        if ($obj.PSObject.Properties.Name -contains $key) {
            $servers = $obj.$key
            if ($null -eq $servers) { continue }
            foreach ($s in $servers.PSObject.Properties) {
                $cmd = $null; $type = $null
                if ($s.Value.PSObject.Properties.Name -contains 'command') {
                    $c = $s.Value.command
                    if ($c -is [array]) { $c = $c[0] }
                    $cmd = [IO.Path]::GetFileName([string]$c)
                }
                if ($s.Value.PSObject.Properties.Name -contains 'type') { $type = $s.Value.type }
                if ($s.Value.PSObject.Properties.Name -contains 'url') { $type = if ($type) { $type } else { 'http' } }
                $result += [ordered]@{ server = $s.Name; transport = $type; command = $cmd }
            }
        }
    }
    # Projektbezogene Server in ~/.claude.json (projects.<pfad>.mcpServers)
    if ($obj.PSObject.Properties.Name -contains 'projects') {
        foreach ($p in $obj.projects.PSObject.Properties) {
            if ($p.Value.PSObject.Properties.Name -contains 'mcpServers' -and $p.Value.mcpServers) {
                foreach ($s in $p.Value.mcpServers.PSObject.Properties) {
                    $result += [ordered]@{ server = $s.Name; scope = "projekt: $($p.Name)"; transport = $null; command = $null }
                }
            }
        }
    }
    return $result
}

foreach ($f in $mcpCandidates) {
    if (-not (Test-Path $f)) { continue }
    $entry = [ordered]@{ file = $f; servers = @(); parseError = $null }
    try {
        if ($f -like '*.toml') {
            # Nur Tabellenkoepfe [mcp_servers.<name>] auslesen, keine Werte.
            $entry.servers = @(Select-String -Path $f -Pattern '^\s*\[mcp_servers\.([^\]]+)\]' |
                ForEach-Object { [ordered]@{ server = $_.Matches[0].Groups[1].Value } })
        } else {
            $json = Get-Content $f -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            $entry.servers = @(Get-McpServersFromJson $json)
        }
    } catch {
        $entry.parseError = $_.Exception.Message
    }
    $report.mcpConfigs += $entry
}

# ---------------------------------------------------------------- Agentbus-Kandidaten
Write-Host 'Suche Agentbus-Ordner …'
foreach ($root in $AgentbusSearchRoots) {
    if (-not (Test-Path $root)) { continue }
    $starts = @(Get-ChildItem -Path $root -Directory -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notin @('AppData', 'node_modules', '.git') })
    foreach ($start in $starts) {
        try {
            $candidates = @($start) + @(Get-ChildItem -Path $start.FullName -Directory -Recurse -Depth $AgentbusSearchDepth -ErrorAction SilentlyContinue)
            $candidates |
                Where-Object { $_.Name -match '(?i)agent[-_ ]?bus' -and $_.FullName -notmatch '(?i)\\node_modules\\|\\\.git\\' } |
                Select-Object -First 20 |
                ForEach-Object {
                    $files = @(Get-ChildItem $_.FullName -File -ErrorAction SilentlyContinue | Select-Object -First 40 -ExpandProperty Name)
                    $report.agentbus += [ordered]@{ path = $_.FullName; topLevelFiles = $files }
                }
        } catch {
            $report.notes += "Agentbus-Suche in $($start.FullName): $($_.Exception.Message)"
        }
    }
}
$report.agentbus = @($report.agentbus | Sort-Object { $_.path } -Unique)

# ---------------------------------------------------------------- Ausgabe
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$base = Join-Path $OutputDir "inventory-local"
$report | ConvertTo-Json -Depth 8 | ForEach-Object { Protect-Text $_ } | Set-Content -Encoding UTF8 "$base.json"

$md = New-Object System.Text.StringBuilder
[void]$md.AppendLine("# Inventur – $($report.generatedAt)")
[void]$md.AppendLine("")
[void]$md.AppendLine("| Werkzeug | gefunden | Version |")
[void]$md.AppendLine("|---|---|---|")
foreach ($k in $report.tools.Keys) {
    $t = $report.tools[$k]
    $v = if ($t.version) { ($t.version -split "`n")[0] } else { '' }
    [void]$md.AppendLine("| $k | $(if ($t.found) {'ja'} else {'nein'}) | $v |")
}
[void]$md.AppendLine("")
[void]$md.AppendLine("Ollama erreichbar: $($report.ollama.reachable)")
[void]$md.AppendLine("MCP-Konfigurationsdateien: $($report.mcpConfigs.Count)")
[void]$md.AppendLine("Agentbus-Kandidaten: $($report.agentbus.Count)")
Set-Content -Encoding UTF8 "$base.md" -Value (Protect-Text $md.ToString())

Write-Host "Inventur geschrieben: $base.json / $base.md"
Write-Host "Bitte die Datei vor dem Teilen pruefen. Es wurden keine Systemaenderungen vorgenommen."
