<#
.SYNOPSIS
  Start the gravure agent and publish it over HTTPS so the deployed dashboard can
  reach it.

.DESCRIPTION
  The dashboard is served from https://...pages.dev, and an https:// page is not
  allowed to call an http:// agent (mixed content). The agent is also on a
  private network. A Cloudflare tunnel solves both: cloudflared dials out to
  Cloudflare, and the agent gets a normal https:// hostname.

  This machine already has a tunnel for the dashboard itself (KT-PC ->
  kt.kreativgravures.com). The agent gets its own tunnel ("gravure-agent" ->
  agent.kreativgravures.com) so the two never share ingress rules.

  The script verifies the result by calling https://<hostname>/health through
  the tunnel - it does not just report that a process started.

.PARAMETER Port
  Local agent port. Default 8081. Must match the ingress rule in the config.

.PARAMETER TunnelName
  Tunnel to run. Default gravure-agent.

.PARAMETER Hostname
  Public hostname for the agent. Default agent.kreativgravures.com.

.PARAMETER Config
  Tunnel config file. Default agent\cloudflared.yml.

.PARAMETER NoTunnel
  Start only the agent (same-machine or LAN use).

.PARAMETER NoAgent
  Start only the tunnel (the agent is already running elsewhere).

.EXAMPLE
  .\scripts\start_agent_tunnel.ps1

.EXAMPLE
  .\scripts\start_agent_tunnel.ps1 -Port 8081 -Hostname agent.kreativgravures.com
#>
param(
    [int]$Port = 8081,
    [string]$TunnelName = 'gravure-agent',
    [string]$Hostname = 'agent.kreativgravures.com',
    [string]$Config = '',
    [switch]$NoTunnel,
    [switch]$NoAgent
)

$ErrorActionPreference = 'Stop'

$Repo = Split-Path -Parent $PSScriptRoot
$AgentEnv = Join-Path $Repo 'agent\.env'
if (-not $Config) { $Config = Join-Path $Repo 'agent\cloudflared.yml' }

function Read-DotEnv([string]$Path) {
    $map = @{}
    if (Test-Path $Path) {
        Get-Content $Path | ForEach-Object {
            if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
                $map[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'")
            }
        }
    }
    return $map
}

# Process environment wins over .env (that is how the agent itself resolves it),
# so report the value that is actually in force.
$envMap = Read-DotEnv $AgentEnv
$apiKey = if ($env:AGENT_API_KEY) { $env:AGENT_API_KEY } else { $envMap['AGENT_API_KEY'] }

function Get-AgentConfig {
    $headers = @{}
    if ($apiKey) { $headers['X-Agent-Key'] = $apiKey }
    $base = "http://127.0.0.1:$Port"
    try {
        return Invoke-RestMethod -Uri "$base/api/config" -Headers $headers -TimeoutSec 5
    } catch {
        if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 401) {
            return [pscustomobject]@{ auth_failed = $true }
        }
        throw
    }
}

function Show-Settings([string]$Url) {
    Write-Host ''
    Write-Host '  Dashboard -> Settings -> ERP' -ForegroundColor Cyan
    Write-Host '  ------------------------------------------------------------'
    Write-Host "  Agent URL          : $Url"
    if ($apiKey) {
        Write-Host '  Agent API key      : (the AGENT_API_KEY value from agent/.env)'
    } else {
        Write-Host '  Agent API key      : NOT SET - anyone who can reach this URL can create folders' -ForegroundColor Yellow
    }
    try {
        $cfg = Get-AgentConfig
        if ($cfg.auth_failed) {
            Write-Host '  Agent says         : 401 - the key this script has does not match the agent' -ForegroundColor Red
        } elseif ($cfg.output_root_error) {
            Write-Host "  Agent says         : REFUSING to write - $($cfg.output_root_error)" -ForegroundColor Red
        } else {
            Write-Host "  Agent sees it as   : $($cfg.output_root)"
            Write-Host "  Agent key required : $(if ($cfg.auth_required) { 'yes' } else { 'NO - set AGENT_API_KEY' })"
        }
    } catch {
        Write-Host "  Agent says         : could not read /api/config ($($_.Exception.Message))" -ForegroundColor Red
    }
    Write-Host '  You open it as     : the same folder as you see it in Explorer'
    Write-Host '                       e.g. \\100.114.232.106\KGAUTOMATION'
    Write-Host '  ------------------------------------------------------------'
    Write-Host ''
}

$env:AGENT_PORT = "$Port"

$agentProc = $null
$cfProc = $null

try {
    if (-not $NoAgent) {
        $python = Get-Command python -ErrorAction SilentlyContinue
        if (-not $python) { throw 'python is not on PATH' }

        Write-Host "Starting agent on 127.0.0.1:$Port ..." -ForegroundColor Cyan
        $agentProc = Start-Process -FilePath $python.Source `
            -ArgumentList '-m', 'agent.main' `
            -WorkingDirectory $Repo -PassThru -WindowStyle Hidden

        $up = $false
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 500
            if ($agentProc.HasExited) { throw 'agent exited immediately - see its output above' }
            try {
                $h = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
                if ($h.status -eq 'ok') { $up = $true; break }
            } catch { }
        }
        if (-not $up) { throw "agent did not answer /health on port $Port" }
        Write-Host "Agent is up (version $($h.version))." -ForegroundColor Green
    }

    if ($NoTunnel) {
        Show-Settings "http://127.0.0.1:$Port"
        if ($agentProc) {
            Write-Host "Agent still running in the background (PID $($agentProc.Id))."
            Write-Host ('Stop it with:  Stop-Process -Id ' + $agentProc.Id)
        }
        return
    }

    $cf = Get-Command cloudflared -ErrorAction SilentlyContinue
    if (-not $cf) { throw 'cloudflared is not installed:  winget install --id Cloudflare.cloudflared' }
    if (-not (Test-Path $Config)) { throw "Tunnel config not found: $Config" }

    $log = Join-Path $env:TEMP "cloudflared-$TunnelName.log"
    Remove-Item $log -ErrorAction SilentlyContinue

    Write-Host "Starting tunnel '$TunnelName' -> https://$Hostname ..." -ForegroundColor Cyan
    $cfProc = Start-Process -FilePath $cf.Source `
        -ArgumentList @('tunnel', '--config', $Config, '--no-autoupdate', '--logfile', $log, '--loglevel', 'info', 'run', $TunnelName) `
        -PassThru -WindowStyle Hidden

    $connected = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Seconds 1
        if ($cfProc.HasExited) { throw "cloudflared exited. Log: $log" }
        if ((Test-Path $log) -and (Select-String -Path $log -Pattern 'Registered tunnel connection' -Quiet)) {
            $connected = $true
            break
        }
    }
    if (-not $connected) { throw "tunnel did not register within 40s. Log: $log" }

    # Verify through the tunnel, not just the process list.
    $publicUrl = "https://$Hostname"
    $verified = $false
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $r = Invoke-RestMethod -Uri "$publicUrl/health" -TimeoutSec 8
            if ($r.status -eq 'ok') { $verified = $true; break }
        } catch { }
        Start-Sleep -Seconds 2
    }
    if ($verified) {
        Write-Host "Verified: $publicUrl/health answers through the tunnel." -ForegroundColor Green
    } else {
        Write-Host "Tunnel is up but $publicUrl/health did not answer yet (DNS/edge warm-up)." -ForegroundColor Yellow
    }

    Show-Settings $publicUrl
    Write-Host 'Press Ctrl+C to stop the tunnel (and the agent).' -ForegroundColor Cyan
    Wait-Process -Id $cfProc.Id
}
finally {
    if ($cfProc -and -not $cfProc.HasExited) {
        Stop-Process -Id $cfProc.Id -Force -ErrorAction SilentlyContinue
        Write-Host 'Tunnel stopped.' -ForegroundColor DarkGray
    }
    if ($agentProc -and -not $agentProc.HasExited) {
        Stop-Process -Id $agentProc.Id -Force -ErrorAction SilentlyContinue
        Write-Host 'Agent stopped.' -ForegroundColor DarkGray
    }
}
