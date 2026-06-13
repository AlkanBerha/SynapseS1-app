param(
    [switch]$OpenBrowser = $true,
    [switch]$BrowserOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$null = Set-Location $Root
$LogDir = Join-Path $Root 'data\logs'
$ComposeFile = Join-Path $Root 'docker-compose.trellis.yml'
$ProjectName = 'synapses1'
$BackendUrl = 'http://127.0.0.1:8000/health'
$FrontendUrl = 'http://127.0.0.1:5173/'
$SidecarUrl = 'http://127.0.0.1:8567/health'

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Step {
    param([string]$Message)
    Write-Host "[START] $Message"
}

function Test-HttpReady {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 4
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500)
    } catch {
        return $false
    }
}

function Wait-HttpReady {
    param(
        [string]$Url,
        [int]$Attempts = 90,
        [int]$DelaySeconds = 2
    )
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        if (Test-HttpReady -Url $Url) {
            return $true
        }
        Start-Sleep -Seconds $DelaySeconds
    }
    return $false
}

$docker = Get-Command docker -ErrorAction Stop
$npm = Get-Command npm.cmd -ErrorAction Stop
$hostPython = Join-Path $Root 'venv\Scripts\python.exe'
if (-not (Test-Path $hostPython)) {
    throw "Missing host Python environment. Run INSTALL.bat (or LAUNCH.bat option [1]) first."
}
if (-not (Test-Path (Join-Path $Root 'node_modules'))) {
    throw "Missing node_modules. Run INSTALL.bat (or LAUNCH.bat option [1]) first."
}

$env:SYNAPSES1_TRELLIS_TRANSPORT = 'docker'
$env:SYNAPSES1_TRELLIS_CONTAINER_WORKSPACE = '/workspace'
if (Test-Path Env:ELECTRON_RUN_AS_NODE) {
    Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
}

Write-Step 'Ensuring TRELLIS sidecar container is running'
& $docker.Source 'compose' '-f' $ComposeFile '-p' $ProjectName 'up' '-d' 'trellis-sidecar' | Out-Null

Write-Step 'Waiting for TRELLIS sidecar health'
if (-not (Wait-HttpReady -Url $SidecarUrl -Attempts 300 -DelaySeconds 3)) {
    throw "TRELLIS sidecar is not healthy. Run INSTALL.bat (or LAUNCH.bat option [1]) first."
}

$electronStdout = Join-Path $LogDir 'electron_live_stdout.txt'
$electronStderr = Join-Path $LogDir 'electron_live_stderr.txt'

if (-not $BrowserOnly) {
    Write-Step 'Starting Electron desktop app'
    $electronProcess = Start-Process -FilePath $npm.Source `
        -ArgumentList 'run', 'electron' `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $electronStdout `
        -RedirectStandardError $electronStderr `
        -PassThru

    Write-Host ''
    Write-Host "TRELLIS sidecar: http://127.0.0.1:8567/health"
    Write-Host "Electron PID:    $($electronProcess.Id)"
    Write-Host "Logs:            $LogDir"
    return
}

$backendStdout = Join-Path $LogDir 'backend_live_stdout.txt'
$backendStderr = Join-Path $LogDir 'backend_live_stderr.txt'
$frontendStdout = Join-Path $LogDir 'frontend_live_stdout.txt'
$frontendStderr = Join-Path $LogDir 'frontend_live_stderr.txt'

$backendProcess = $null
if (-not (Test-HttpReady -Url $BackendUrl)) {
    Write-Step 'Starting backend'
    $backendProcess = Start-Process -FilePath $hostPython `
        -ArgumentList 'forge_backend.py' `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $backendStdout `
        -RedirectStandardError $backendStderr `
        -PassThru
} else {
    Write-Step 'Backend already running'
}

if (-not (Wait-HttpReady -Url $BackendUrl -Attempts 90 -DelaySeconds 2)) {
    throw "Backend did not become ready."
}

$frontendProcess = $null
if (-not (Test-HttpReady -Url $FrontendUrl)) {
    Write-Step 'Starting frontend'
    $frontendProcess = Start-Process -FilePath 'npm.cmd' `
        -ArgumentList 'run', 'dev', '--', '--host', '127.0.0.1', '--port', '5173' `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $frontendStdout `
        -RedirectStandardError $frontendStderr `
        -PassThru
} else {
    Write-Step 'Frontend already running'
}

if (-not (Wait-HttpReady -Url $FrontendUrl -Attempts 90 -DelaySeconds 2)) {
    throw "Frontend did not become ready."
}

Write-Host ''
Write-Host "TRELLIS sidecar: http://127.0.0.1:8567/health"
Write-Host "Backend:         http://127.0.0.1:8000/"
Write-Host "Frontend:        http://127.0.0.1:5173/"
if ($backendProcess) {
    Write-Host "Backend PID:     $($backendProcess.Id)"
}
if ($frontendProcess) {
    Write-Host "Frontend PID:    $($frontendProcess.Id)"
}
Write-Host "Logs:            $LogDir"

if ($OpenBrowser) {
    Start-Process $FrontendUrl | Out-Null
}
