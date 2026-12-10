param(
    [ValidateSet('demo', 'test', 'full')][string]$Dataset = 'full',
    [switch]$Check,
    [switch]$SkipBuild,
    [ValidateRange(15, 900)][int]$TimeoutSeconds = 360
)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$null = Get-Command docker, python
& docker info --format '{{.ServerVersion}}' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is unavailable. Open Docker Desktop and wait for the engine to start.' }

$local = (New-Item -ItemType Directory -Force '.local/mcp').FullName
$python = Join-Path $local 'venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python)) {
    & python -m venv (Join-Path $local 'venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python virtual environment' }
}
& $python -c "from importlib.metadata import version; import mcp; assert version('mcp')=='1.30.0'" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install -r scripts/retail/requirements-mcp.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the official Python MCP SDK' }
}
if (!$env:RETAIL_HTTP_PORT) { $env:RETAIL_HTTP_PORT = '28088' }
$port = $env:RETAIL_HTTP_PORT
if ($port -notmatch '^\d{1,5}$' -or [int]$port -lt 1 -or [int]$port -gt 65535) {
    throw 'RETAIL_HTTP_PORT must be a valid TCP port number'
}
$base = "http://127.0.0.1:$port"
function Test-Workbench {
    try {
        $page = Invoke-WebRequest -Uri "$base/retail.html" -UseBasicParsing -TimeoutSec 2
        return $page.StatusCode -eq 200 -and $page.Content.Contains('id="signin"')
    } catch { return $false }
}
if (!(Test-Workbench)) {
    if ($Check) { throw "Retail MCP server is not running at $base" }
    $env:RETAIL_MCP_ENABLED = 'true'
    $appArgs = @('-Dataset', $Dataset)
    if ($SkipBuild) { $appArgs += '-SkipBuild' }
    $log = Join-Path $local 'server.stdout.log'
    $errors = Join-Path $local 'server.stderr.log'
    $app = Start-Process -FilePath (Resolve-Path '.\start-retail.bat').Path -ArgumentList $appArgs `
        -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -RedirectStandardOutput $log `
        -RedirectStandardError $errors -PassThru
    $started = [Diagnostics.Stopwatch]::StartNew()
    while (!(Test-Workbench)) {
        if ($app.HasExited -or $started.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
            throw "Retail startup did not complete. See $log and $errors"
        }
        Start-Sleep -Seconds 2
    }
    Write-Host "Retail launcher PID $($app.Id). Logs: $log"
}
$config = '.local/retail.env'
if (!(Test-Path -LiteralPath $config)) { throw "Project-local settings file is missing: $config" }
$compose = @('compose', '--project-name', 'enterprise-retail-upgrade', '--env-file', $config,
    '-f', 'deploy/retail-compose.yml')
$services = @('mysql', 'pgvector', 'redis')

function Get-RetailDependencyState([string]$Service) {
    # Read only ASCII IDs and states so Windows PowerShell need not decode Compose's display fields.
    $ids = @(& docker @compose ps --all --quiet $Service)
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose could not list the container for $Service (exit $LASTEXITCODE)." }
    if (!$ids.Count) { throw "No container exists for retail dependency $Service." }
    if ($ids.Count -ne 1 -or $ids[0] -cnotmatch '^[0-9a-f]{12,64}$') {
        throw "Expected one valid container ID for retail dependency $Service."
    }

    $state = @(& docker inspect --type container --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' $ids[0])
    if ($LASTEXITCODE -ne 0) { throw "Docker could not inspect the container for $Service (exit $LASTEXITCODE)." }
    if ($state.Count -ne 1 -or $state[0] -cnotmatch '^(created|running|paused|restarting|removing|exited|dead) (none|starting|healthy|unhealthy)$') {
        throw "Docker returned an unrecognized container state for $Service."
    }
    return [pscustomobject]@{ Service=$Service; Status=$Matches[1]; Health=$Matches[2] }
}

$healthTimer = [Diagnostics.Stopwatch]::StartNew()
$canRestart = !$Check
do {
    $pending = @()
    $stopped = @()
    foreach ($service in $services) {
        $state = Get-RetailDependencyState $service
        if ($canRestart -and $state.Status -in 'created','exited') {
            $stopped += $service
        } elseif ($state.Status -eq 'restarting' -or ($state.Status -eq 'running' -and $state.Health -eq 'starting')) {
            $pending += "$service ($($state.Status)/$($state.Health))"
        } elseif ($state.Status -ne 'running') {
            throw "Retail dependency $service is not running (status: $($state.Status))."
        } elseif ($state.Health -eq 'none') {
            throw "Retail dependency $service is running without a configured healthcheck."
        } elseif ($state.Health -ne 'healthy') {
            throw "Retail dependency $service is running but $($state.Health). See Docker health logs."
        }
    }
    if ($stopped.Count) {
        # Start the existing containers without creating or replacing them.
        & docker @compose start @stopped
        if ($LASTEXITCODE -ne 0) { throw "Docker Compose could not start retail dependencies: $($stopped -join ', ')." }
        $canRestart = $false
    }
    if (!$pending.Count -and !$stopped.Count) { break }
    if ($healthTimer.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
        throw "Retail dependencies did not become healthy in time: $(($pending + $stopped) -join ', ')."
    }
    Start-Sleep -Seconds 2
} while ($true)

Write-Host "Retail dependencies healthy: $($services -join ', ')"
& $python scripts/retail/mcp_client.py --url "$base/api/retail/mcp" check
if ($LASTEXITCODE -ne 0) { throw 'MCP readiness check failed. Use a finance/admin account and enable MCP on this port.' }
Write-Host "MCP ready at $base/api/retail/mcp"
