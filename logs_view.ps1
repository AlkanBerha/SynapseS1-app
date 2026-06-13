#Requires -Version 5.1
<#
.SYNOPSIS
    SynapseS1 Log Goruntuleyici.
    Son hata loglarini, backend ciktilarini ve sidecar durumunu gosterir.

.PARAMETER Tail
    Belirtilen satir sayisini her dosyadan goster (varsayilan: 30)

.PARAMETER Live
    Backend logunu canli izle (Ctrl+C ile dur)

.PARAMETER Errors
    Sadece hata iceren satirlari goster
#>
param(
    [int]   $Tail   = 30,
    [switch]$Live,
    [switch]$Errors
)

$ErrorActionPreference = 'SilentlyContinue'
Set-StrictMode -Off

$Root   = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir = Join-Path $Root 'data\logs'

function Write-Header {
    param([string]$Title)
    $sep = '=' * 64
    Write-Host ''
    Write-Host "  $sep" -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host "  $sep" -ForegroundColor Cyan
}

function Write-Sub {
    param([string]$Title)
    Write-Host ''
    Write-Host "  -- $Title --" -ForegroundColor Yellow
}

function Show-LogFile {
    param(
        [string]$Path,
        [string]$Label,
        [int]   $Lines   = 30,
        [bool]  $ErrorsOnly = $false
    )
    if (-not (Test-Path $Path)) {
        Write-Host "  [$Label] Dosya yok: $Path" -ForegroundColor DarkGray
        return
    }
    $fileInfo = Get-Item $Path
    $lastMod = $fileInfo.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
    $sizeKb  = [math]::Round($fileInfo.Length / 1024, 1)
    Write-Host "  [$Label]  $Path" -ForegroundColor Yellow
    Write-Host "  Son degisiklik: $lastMod  |  Boyut: $sizeKb KB" -ForegroundColor DarkGray

    $content = Get-Content $Path -ErrorAction SilentlyContinue
    if (-not $content) {
        Write-Host "  (bos)" -ForegroundColor DarkGray
        return
    }

    if ($ErrorsOnly) {
        $content = $content | Where-Object { $_ -match '(?i)(error|fail|exception|traceback|oom|out of memory|kritik|warn)' }
    }

    $selected = $content | Select-Object -Last $Lines

    foreach ($line in $selected) {
        $trimmed = $line.TrimEnd()
        if ([string]::IsNullOrWhiteSpace($trimmed)) { continue }

        $color = 'DarkGray'
        if ($trimmed -match '(?i)(error|fail|exception|traceback|oom|out of memory|kritik)') { $color = 'Red' }
        elseif ($trimmed -match '(?i)(warn|!!)')    { $color = 'Magenta' }
        elseif ($trimmed -match '(?i)(ok|success|hazir|tamamlandi|started|ready)') { $color = 'Green' }
        elseif ($trimmed -match '(?i)(info|--|>>)')  { $color = 'Gray' }

        Write-Host "    $trimmed" -ForegroundColor $color
    }
}

function Show-DockerLogs {
    param([int]$Lines = 20)
    $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $dockerCmd) {
        Write-Host "  docker bulunamadi." -ForegroundColor DarkGray
        return
    }
    $state = & docker inspect synapses1-trellis-sidecar --format '{{.State.Status}}' 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  Container bulunamadi (synapses1-trellis-sidecar)" -ForegroundColor DarkGray
        return
    }
    $health = & docker inspect synapses1-trellis-sidecar --format '{{.State.Health.Status}}' 2>&1
    Write-Host "  Container: $state  |  Saglik: $health" -ForegroundColor $(if ($state -eq 'running') { 'Green' } else { 'Red' })
    Write-Host "  Son $Lines satir:" -ForegroundColor DarkGray
    & docker logs synapses1-trellis-sidecar --tail $Lines 2>&1 | ForEach-Object {
        $line = "$_".TrimEnd()
        if ([string]::IsNullOrWhiteSpace($line)) { return }
        $color = 'DarkGray'
        if ($line -match '(?i)(error|fail|exception|oom)') { $color = 'Red' }
        elseif ($line -match '(?i)(warn)')  { $color = 'Magenta' }
        elseif ($line -match '(?i)(ok|healthy|ready|started)') { $color = 'Green' }
        Write-Host "    $line" -ForegroundColor $color
    }
}

function Show-GpuStatus {
    $nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if (-not $nvidiaSmi) { return }
    Write-Host "  GPU Durumu:" -ForegroundColor DarkGray
    $raw = & nvidia-smi --query-gpu=name,memory.used,memory.free,memory.total,temperature.gpu,utilization.gpu `
        --format=csv,noheader 2>&1
    if ($LASTEXITCODE -eq 0) {
        foreach ($line in $raw) {
            Write-Host "    $line" -ForegroundColor Cyan
        }
    }
}

# -----------------------------------------------------------------------------
# LIVE MOD
# -----------------------------------------------------------------------------
if ($Live) {
    $backendLog = Join-Path $LogDir 'backend_live.log'
    if (-not (Test-Path $backendLog)) {
        Write-Host "  Backend log dosyasi yok: $backendLog" -ForegroundColor Red
        Write-Host "  Once SynapseS1'i baslatmak gerekiyor." -ForegroundColor Yellow
        exit 1
    }
    Write-Host ''
    Write-Host "  Backend log canli izleniyor: $backendLog" -ForegroundColor Cyan
    Write-Host "  Durdurmak icin Ctrl+C" -ForegroundColor DarkGray
    Write-Host ''
    Get-Content $backendLog -Wait -ErrorAction SilentlyContinue | ForEach-Object {
        $line = "$_".TrimEnd()
        $color = 'Gray'
        if ($line -match '(?i)(error|fail|exception|traceback|oom)') { $color = 'Red' }
        elseif ($line -match '(?i)(warn)')   { $color = 'Magenta' }
        elseif ($line -match '(?i)(info)')   { $color = 'DarkGray' }
        elseif ($line -match '(?i)(ok|200|startup complete)') { $color = 'Green' }
        Write-Host $line -ForegroundColor $color
    }
    exit 0
}

# -----------------------------------------------------------------------------
# NORMAL MOD
# -----------------------------------------------------------------------------
Clear-Host
$modeStr = if ($Errors) { '(Sadece hatalar)' } else { "(Son $Tail satir)" }
Write-Header "SynapseS1 Log Goruntuleyici  $modeStr"
Write-Host "  Log dizini: $LogDir" -ForegroundColor DarkGray

# GPU
Write-Sub 'GPU / VRAM Durumu'
Show-GpuStatus

# TRELLIS Sidecar
Write-Sub 'TRELLIS Sidecar Container'
Show-DockerLogs -Lines $Tail

# Launch log
Write-Sub 'Son Baslama Logu'
Show-LogFile -Path (Join-Path $LogDir 'launch.log') -Label 'Launch' -Lines $Tail -ErrorsOnly $Errors

# Backend
Write-Sub 'Backend Stdout'
Show-LogFile -Path (Join-Path $LogDir 'backend_live.log') -Label 'Backend OUT' -Lines $Tail -ErrorsOnly $Errors

Write-Sub 'Backend Stderr (Hatalar)'
Show-LogFile -Path (Join-Path $LogDir 'backend_live_err.log') -Label 'Backend ERR' -Lines $Tail -ErrorsOnly $false

# Electron
Write-Sub 'Electron Log'
Show-LogFile -Path (Join-Path $LogDir 'electron_live.log') -Label 'Electron OUT' -Lines ($Tail / 2) -ErrorsOnly $Errors

Write-Sub 'Electron Stderr'
Show-LogFile -Path (Join-Path $LogDir 'electron_live_err.log') -Label 'Electron ERR' -Lines ($Tail / 2) -ErrorsOnly $false

# Arsiv loglar
Write-Sub 'Arsivlenmis Baslama Loglari'
$archived = Get-ChildItem $LogDir -Filter 'launch_*.log' -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 5
if ($archived) {
    foreach ($f in $archived) {
        $ago = [math]::Round(((Get-Date) - $f.LastWriteTime).TotalMinutes, 0)
        Write-Host "  $($f.Name)  ($ago dk once)" -ForegroundColor DarkGray
    }
} else {
    Write-Host "  Arsivlenmis log yok." -ForegroundColor DarkGray
}

# Ozet
Write-Host ''
Write-Host '  +---------------------------------------------------------+' -ForegroundColor DarkCyan
Write-Host '  |  Kullanim ipuclari:                                     |' -ForegroundColor DarkCyan
Write-Host '  |    .\logs_view.ps1 -Errors       Sadece hatalari goster |' -ForegroundColor DarkCyan
Write-Host '  |    .\logs_view.ps1 -Tail 50      Son 50 satiri goster   |' -ForegroundColor DarkCyan
Write-Host '  |    .\logs_view.ps1 -Live          Backend canli izle    |' -ForegroundColor DarkCyan
Write-Host '  |    .\launch_synapses1.ps1 -Diag   Tam sistem tanisi     |' -ForegroundColor DarkCyan
Write-Host '  +---------------------------------------------------------+' -ForegroundColor DarkCyan
Write-Host ''
