#Requires -Version 5.1
<#
.SYNOPSIS
    SynapseS1 -- Tum servisleri durdurur.
    Backend (8000), Frontend (5173), Electron ve TRELLIS sidecar container.
#>

$ErrorActionPreference = 'SilentlyContinue'
Set-StrictMode -Off

$Root        = Split-Path -Parent $MyInvocation.MyCommand.Path
$null        = Set-Location $Root
$ComposeFile = Join-Path $Root 'docker-compose.trellis.yml'
$ProjectName = 'synapses1'

function Write-OK   { param([string]$M); Write-Host "  [ OK ] $M" -ForegroundColor Green }
function Write-Info { param([string]$M); Write-Host "  [    ] $M" -ForegroundColor DarkGray }
function Write-Fail { param([string]$M); Write-Host "  [HATA] $M" -ForegroundColor Red }

Clear-Host
Write-Host ''
Write-Host '  +--------------------------------------------------+' -ForegroundColor Yellow
Write-Host '  |   SynapseS1  --  Servisler Durduruluyor          |' -ForegroundColor Yellow
Write-Host '  +--------------------------------------------------+' -ForegroundColor Yellow
Write-Host ''

# -- Backend portu (8000) -----------------------------------------------------
Write-Info 'Backend (port 8000) kapatiliyor...'
try {
    $pids = Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction Stop |
        Select-Object -ExpandProperty OwningProcess -Unique
    if ($pids) {
        foreach ($p in $pids) { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue }
        Write-OK 'Backend durduruldu'
    } else {
        Write-Info 'Backend zaten kapali'
    }
} catch {
    Write-Info 'Backend kontrol edilemedi (muhtemelen zaten kapali)'
}

# -- Frontend portu (5173) ----------------------------------------------------
Write-Info 'Frontend/Vite (port 5173) kapatiliyor...'
try {
    $pids = Get-NetTCPConnection -State Listen -LocalPort 5173 -ErrorAction Stop |
        Select-Object -ExpandProperty OwningProcess -Unique
    if ($pids) {
        foreach ($p in $pids) { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue }
        Write-OK 'Frontend durduruldu'
    } else {
        Write-Info 'Frontend zaten kapali'
    }
} catch {
    Write-Info 'Frontend kontrol edilemedi (muhtemelen zaten kapali)'
}

# -- Electron -----------------------------------------------------------------
Write-Info 'Bu projeye ait Electron surecleri kapatiliyor...'
$electronProcs = Get-Process -Name 'electron' -ErrorAction SilentlyContinue
$killedElectron = 0
foreach ($proc in $electronProcs) {
    try {
        $cmdLine = (Get-WmiObject Win32_Process -Filter "ProcessId = $($proc.Id)" -ErrorAction SilentlyContinue).CommandLine
        if ($cmdLine -and ($cmdLine -match 'SynapseS1' -or $cmdLine -match 'electron-main')) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
            $killedElectron++
        }
    } catch {}
}
if ($killedElectron -gt 0) { Write-OK "$killedElectron Electron sureci durduruldu" }
else                        { Write-Info 'Electron sureci bulunamadi' }

# -- TRELLIS Docker sidecar ---------------------------------------------------
Write-Info 'TRELLIS sidecar container durduruluyor...'
$docker = Get-Command docker -ErrorAction SilentlyContinue
if ($docker) {
    $out = & $docker.Source 'compose' '-f' $ComposeFile '-p' $ProjectName 'stop' 'trellis-sidecar' 2>&1
    if ($LASTEXITCODE -eq 0) { Write-OK 'TRELLIS sidecar durduruldu' }
    else                     { Write-Info "Sidecar durumu: $($out -join ' ')" }
} else {
    Write-Info 'Docker bulunamadi -- sidecar atlandi'
}

# -- Ozet ---------------------------------------------------------------------
Write-Host ''
Write-Host '  +--------------------------------------------------+' -ForegroundColor Green
Write-Host '  |   Tum servisler kapatildi.                       |' -ForegroundColor Green
Write-Host '  |   Yeniden baslatmak icin: LAUNCH.bat             |' -ForegroundColor Green
Write-Host '  +--------------------------------------------------+' -ForegroundColor Green
Write-Host ''
