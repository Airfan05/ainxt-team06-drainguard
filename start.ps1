# Starts the live demo: the API on 8001 and the randomised telemetry feed.
# The dashboard keeps running separately; it proxies /api/v1 to 8001.
#
#   .\start.ps1              start with one sample every 5 seconds
#   .\start.ps1 -Interval 1  compress the demo
#   .\start.ps1 -Stop        stop both
#   .\start.ps1 -Gateway     route the feed through the spooling gateway on 8005
#   .\start.ps1 -NoSimulator start only the API

param(
    [int]$Interval = 5,
    [switch]$Stop,
    [switch]$Gateway,
    [switch]$NoSimulator
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"

function Stop-DrainGuard {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -match 'backend\.main:app' -or
            $_.CommandLine -match 'iot_simulator\.live' -or
            $_.CommandLine -match 'durable\.py'
        } |
        ForEach-Object {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            Write-Host "stopped $($_.ProcessId)"
        }
}

Stop-DrainGuard

if ($Stop) {
    exit 0
}

if (-not (Test-Path $py)) {
    throw "No virtual environment at $py. Run: python -m venv .venv; pip install -r requirements.txt"
}

$logs = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

if (-not (Test-Path (Join-Path $root ".env"))) {
    Write-Warning "No .env found. The API will start in demo mode and reject the feed."
}

Start-Process -FilePath $py `
    -ArgumentList "-m", "uvicorn", "backend.main:app", "--port", "8001" `
    -WorkingDirectory $root `
    -RedirectStandardOutput (Join-Path $logs "api.log") `
    -RedirectStandardError (Join-Path $logs "api.err.log") `
    -WindowStyle Hidden | Out-Null

$health = $null

for ($i = 0; $i -lt 40; $i++) {
    try {
        $health = Invoke-RestMethod "http://127.0.0.1:8001/api/v1/health" -TimeoutSec 2
        break
    } catch {
        Start-Sleep -Milliseconds 500
    }
}

if (-not $health) {
    Get-Content (Join-Path $logs "api.err.log") -Tail 20 -ErrorAction SilentlyContinue
    throw "The API did not start on 8001."
}

Write-Host "API   http://localhost:8001  mode=$($health.mode)"

if ($health.mode -ne "live" -and $health.mode -ne "gateway") {
    Write-Warning "Mode is $($health.mode). Set DRAINGUARD_MODE=live in .env or the feed will be refused."
}

$feedUrl = "http://127.0.0.1:8001"

if ($Gateway) {
    Start-Process -FilePath $py `
        -ArgumentList "5g-gateway\durable.py", "--port", "8005", "--upstream", "http://127.0.0.1:8001" `
        -WorkingDirectory $root `
        -RedirectStandardOutput (Join-Path $logs "gateway.log") `
        -RedirectStandardError (Join-Path $logs "gateway.err.log") `
        -WindowStyle Hidden | Out-Null
    $feedUrl = "http://127.0.0.1:8005"
    Write-Host "Gate  http://127.0.0.1:8005 -> 8001"
}

if ($NoSimulator) {
    Write-Host "Feed  disabled (-NoSimulator)"
    Write-Host "Logs  $logs"
    Write-Host "Stop  .\start.ps1 -Stop"
    exit 0
}

Start-Process -FilePath $py `
    -ArgumentList "-m", "iot_simulator.live", "--interval", $Interval, "--url", $feedUrl `
    -WorkingDirectory $root `
    -RedirectStandardOutput (Join-Path $logs "sim.log") `
    -RedirectStandardError (Join-Path $logs "sim.err.log") `
    -WindowStyle Hidden | Out-Null

Write-Host "Feed  one sample per pump every $Interval s"
Write-Host "Logs  $logs"
Write-Host "Stop  .\start.ps1 -Stop"
