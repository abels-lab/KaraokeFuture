<#
.SYNOPSIS
Starts the Tailscale Docker sidecar, the standalone OAuth 2.1 MCP server, and the AI Karaoke app,
streaming server logs to this console.
#>
param(
    [int]$Port = 8000,
    [int]$McpPort = 8020,
    [switch]$NoSidecar
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

# Refresh PATH from Machine + User registry so newly installed tools (ffmpeg, docker, deno) are found
$machinePath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
$userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
$env:PATH = "$machinePath;$userPath"

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

$env:PYTHONUNBUFFERED = "1"
$env:KARAOKE_PORT = "$Port"
$env:MCP_PORT = "$McpPort"
if (-not $env:KARAOKE_APP_URL) {
    $env:KARAOKE_APP_URL = "http://127.0.0.1:$Port"
}

# 1. Start Tailscale Docker sidecar (custom app name + HTTPS Funnel)
$composeFile = Join-Path $Root "docker\tailscale\compose.yml"
$tsEnvFile = Join-Path $Root "docker\tailscale\.env"
if (-not $NoSidecar -and (Test-Path $composeFile)) {
    if (-not (Test-Path $tsEnvFile)) {
        Write-Warning "docker\tailscale\.env not found - skipping Tailscale sidecar (copy .env.example to .env)."
    } elseif (Get-Command docker -ErrorAction SilentlyContinue) {
        docker info *> $null
        if ($LASTEXITCODE -ne 0) {
            $dockerDesktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
            if (Test-Path $dockerDesktop) {
                Write-Host "[Sidecar] Docker daemon not running — starting Docker Desktop..." -ForegroundColor Yellow
                Start-Process -FilePath $dockerDesktop
                for ($i = 0; $i -lt 30; $i++) {
                    Start-Sleep -Seconds 2
                    docker info *> $null
                    if ($LASTEXITCODE -eq 0) { break }
                }
            }
        }
        docker info *> $null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Docker daemon is not running (start Docker Desktop first). Continuing without sidecar."
        } else {
            Write-Host "[Sidecar] Starting Tailscale Docker sidecar..." -ForegroundColor Cyan
            docker compose -f $composeFile up -d
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "Tailscale sidecar failed to start (exit $LASTEXITCODE). Continuing without sidecar."
            } else {
                Start-Sleep -Seconds 2
                $container = if ($env:TS_SIDECAR_CONTAINER) { $env:TS_SIDECAR_CONTAINER } else { "ai-karaoke-tailscale" }
                $status = docker exec $container tailscale status --self --peers=false 2>$null
                if ($LASTEXITCODE -eq 0 -and $status) {
                    Write-Host "[Sidecar] $status" -ForegroundColor Green
                }
            }
        }
    } else {
        Write-Warning "Docker CLI not found - skipping Tailscale sidecar."
    }
}

# 2. Start standalone OAuth 2.1 MCP server in the same console
Write-Host "[MCP] Starting standalone OAuth 2.1 MCP server on port $McpPort..." -ForegroundColor Cyan
$mcpProc = Start-Process -FilePath $Python -ArgumentList "-u", "mcp_server.py" -WorkingDirectory $Root -NoNewWindow -PassThru

try {
    # 3. Run main AI Karaoke app in foreground (Ctrl+C stops both)
    Write-Host "[App] Starting AI Karaoke on port $Port..." -ForegroundColor Cyan
    & $Python -u main.py
} finally {
    if ($mcpProc -and -not $mcpProc.HasExited) {
        Write-Host "`n[MCP] Stopping MCP server (PID $($mcpProc.Id))..." -ForegroundColor Yellow
        Stop-Process -Id $mcpProc.Id -Force -ErrorAction SilentlyContinue
    }
}
