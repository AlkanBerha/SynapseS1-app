#Requires -Version 5.1
<#
.SYNOPSIS
    SynapseS1 -- Unified launcher, installer and diagnostic tool.

.PARAMETER SkipDeps
    Python/npm/Docker adimlarini atla (ortam zaten kuruluysa hizli baslat).

.PARAMETER ForceRebuild
    Docker imajini sifirdan derle (--no-cache).

.PARAMETER BrowserMode
    Electron yerine tarayici modu.

.PARAMETER NoBrowser
    BrowserMode'da tarayiciyi otomatik acma.

.PARAMETER Diag
    Servisleri baslatmadan sistem tanisi yap ve cik.
#>
param(
    [switch]$SkipDeps,
    [switch]$ForceRebuild,
    [switch]$BrowserMode,
    [switch]$NoBrowser,
    [switch]$Diag
)

# 'Continue' -- native commands (docker, npm, pip) write progress to stderr;
# PowerShell 5.1 with 'Stop' treats ANY stderr line as a terminating error.
$ErrorActionPreference = 'Continue'
Set-StrictMode -Off

# -----------------------------------------------------------------------------
# PATHS
# -----------------------------------------------------------------------------
$Root        = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir      = Join-Path $Root 'data\logs'
$LaunchLog   = Join-Path $LogDir 'launch.log'
$ComposeFile = Join-Path $Root 'docker-compose.trellis.yml'
$ProjectName = 'synapses1'
$VenvPy      = Join-Path $Root 'venv\Scripts\python.exe'
$NmDir       = Join-Path $Root 'node_modules'
$ReqFile     = Join-Path $Root 'requirements.txt'

$BackendUrl  = 'http://127.0.0.1:8000/health'
$FrontendUrl = 'http://127.0.0.1:5173/'
$SidecarUrl  = 'http://127.0.0.1:8567/health'

$null = Set-Location $Root
$null = New-Item -ItemType Directory -Force -Path $LogDir
$null = New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\docker\huggingface')
$null = New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\outputs')

# -----------------------------------------------------------------------------
# LOG ROTATION -- son 10 launch logu sakla
# -----------------------------------------------------------------------------
if (Test-Path $LaunchLog) {
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $archived = Join-Path $LogDir "launch_$stamp.log"
    Copy-Item $LaunchLog $archived -ErrorAction SilentlyContinue
    # En eski launch_*.log dosyalarini sil (10'dan fazla varsa)
    Get-ChildItem $LogDir -Filter 'launch_*.log' | Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 10 | ForEach-Object { Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue }
}
$null = Set-Content -Path $LaunchLog -Value "=== SynapseS1 Launch $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" -Encoding UTF8

# -----------------------------------------------------------------------------
# LOG / RENK YARDIMCILARI
# -----------------------------------------------------------------------------
$Script:SpinIdx = 0

function _Log {
    param([string]$Line)
    try { Add-Content -Path $LaunchLog -Value $Line -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

function Write-Banner {
    param([string]$Title, [string]$Phase = '')
    $sep = '-' * 62
    Write-Host ''
    Write-Host "  $sep" -ForegroundColor DarkCyan
    if ($Phase) {
        Write-Host "  $Phase  $Title" -ForegroundColor Cyan
    } else {
        Write-Host "  $Title" -ForegroundColor Cyan
    }
    Write-Host "  $sep" -ForegroundColor DarkCyan
    _Log "=== $Title ==="
}

function Write-Step {
    param([string]$Msg)
    $ts  = Get-Date -Format 'HH:mm:ss'
    $out = "[$ts] >> $Msg"
    Write-Host "  $out" -ForegroundColor Yellow
    _Log $out
    $Host.UI.RawUI.WindowTitle = "SynapseS1 -- $Msg"
}

function Write-OK   {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    $o = "[$ts] OK  $Msg"
    Write-Host "  $o" -ForegroundColor Green
    _Log $o
}

function Write-Info {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    $o = "[$ts] --  $Msg"
    Write-Host "  $o" -ForegroundColor DarkGray
    _Log $o
}

function Write-Warn {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    $o = "[$ts] !!  $Msg"
    Write-Host "  $o" -ForegroundColor Magenta
    _Log $o
}

function Write-Fail {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    $o = "[$ts] XX  $Msg"
    Write-Host "  $o" -ForegroundColor Red
    _Log $o
}

function Write-Fix {
    param([string]$Msg)
    Write-Host "       COZUM: $Msg" -ForegroundColor Yellow
    _Log "       FIX: $Msg"
}

function Write-Line {
    param([string]$Line, [string]$Color = 'DarkGray')
    $trimmed = $Line.TrimEnd()
    if ([string]::IsNullOrEmpty($trimmed)) { return }
    $color = $Color
    if ($trimmed -match '(?i)(Downloading|Pulling|Fetching|Extracting|bytes|KB|MB|%|Step \d+/\d+|layer|digest)') { $color = 'Cyan' }
    elseif ($trimmed -match '(?i)(Successfully|Complete|Finished|done|installed|built|cached|already|OK)') { $color = 'Green' }
    elseif ($trimmed -match '(?i)(warning|warn)') { $color = 'Magenta' }
    elseif ($trimmed -match '(?i)(error|failed|fail|exception|traceback|oom|out of memory)') { $color = 'Red' }
    Write-Host "    | $trimmed" -ForegroundColor $color
    _Log "    | $trimmed"
}

function Write-Spinner {
    param([string]$Label)
    $chars = @('|', '/', '-', '\')
    $c = $chars[$Script:SpinIdx % 4]
    $Script:SpinIdx++
    $pad = ' ' * 12
    Write-Host ("`r  [$c] $Label...$pad") -NoNewline -ForegroundColor DarkCyan
}

function Clear-Spin {
    Write-Host ("`r" + (' ' * 80) + "`r") -NoNewline
}

# -----------------------------------------------------------------------------
# HTTP YARDIMCILARI
# -----------------------------------------------------------------------------
function Test-Http {
    param([string]$Url)
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 4 -ErrorAction Stop
        return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500)
    } catch { return $false }
}

function Wait-Http {
    param(
        [string]$Url,
        [string]$Label,
        [int]$Max = 120,
        [int]$Delay = 3,
        [string]$LogFile = '',     # Docker container log ya da dosya log icin
        [string]$ContainerName = '' # Docker container adi (logs icin)
    )
    for ($i = 1; $i -le $Max; $i++) {
        if (Test-Http $Url) { Clear-Spin; Write-OK "$Label hazir"; return $true }
        Write-Spinner "$Label bekleniliyor ($i/$Max)"

        # Her 10 denemede bir container logunu goster
        if ($i % 10 -eq 0) {
            Clear-Spin
            Write-Info "$Label henuz hazir degil ($i/$Max) -- son loglar:"
            if ($ContainerName) {
                $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
                if ($dockerCmd) {
                    & $dockerCmd.Source 'logs' $ContainerName '--tail' '8' 2>&1 |
                        ForEach-Object { Write-Line "$_" }
                }
            } elseif ($LogFile -and (Test-Path $LogFile)) {
                Get-Content $LogFile -ErrorAction SilentlyContinue | Select-Object -Last 5 |
                    ForEach-Object { Write-Line "$_" }
            }
        }
        Start-Sleep -Seconds $Delay
    }
    Clear-Spin
    return $false
}

# -----------------------------------------------------------------------------
# KOMUT CALISTIRICI  (gercek zamanli renkli cikti)
# -----------------------------------------------------------------------------
function Invoke-Stream {
    param(
        [string]   $Label,
        [string]   $Exe,
        [string[]] $CmdArgs,
        [string]   $Dir       = $Root,
        [switch]   $AllowFail
    )
    Write-Step $Label
    Push-Location $Dir
    try {
        & $Exe @CmdArgs 2>&1 | ForEach-Object {
            # PS 5.1: native stderr satirlari ErrorRecord olur ve "$_" bazen
            # "System.Management.Automation.RemoteException" basar; gercek
            # mesaj Exception.Message icindedir. tqdm tarzi \r-ilerleme
            # satirlarini da ayri satirlara bol.
            $text = if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message } else { "$_" }
            foreach ($segment in ($text -split "`r")) {
                $line = $segment.TrimEnd()
                if ($line) { Write-Line $line }
            }
        }
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($code -ne 0 -and -not $AllowFail) {
        Write-Fail "$Label basarisiz (exit $code)"
        throw "$Label basarisiz (exit $code)"
    }
    if ($code -eq 0) { Write-OK "$Label tamamlandi" }
    else             { Write-Warn "$Label uyariyla bitti (exit $code)" }
    return $code
}

# -----------------------------------------------------------------------------
# PORT -> PID
# -----------------------------------------------------------------------------
function Stop-Port {
    param([int]$Port, [string]$Label)
    try {
        $listeners = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($procId in $listeners) {
            if ($procId -and $procId -gt 0) {
                try { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue } catch {}
            }
        }
        if ($listeners) { Write-Info "$Label (port $Port) kapatildi" }
        else             { Write-Info "$Label port $Port zaten bos" }
    } catch {
        Write-Info "$Label port $Port kontrol edilemedi (devam ediliyor)"
    }
}

# -----------------------------------------------------------------------------
# GPU DURUM
# -----------------------------------------------------------------------------
function Get-GpuStatus {
    $nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if (-not $nvidiaSmi) { return $null }
    try {
        $raw = & nvidia-smi --query-gpu=name,memory.used,memory.free,memory.total --format=csv,noheader 2>&1
        return ($raw -join '').Trim()
    } catch { return $null }
}

# -----------------------------------------------------------------------------
# TANI MODU  (-Diag)
# -----------------------------------------------------------------------------
function Invoke-Diagnostics {
    # Diag modunda native command hatalari script'i oldurmesin
    $ErrorActionPreference = 'Continue'
    Write-Banner 'SISTEM TANISI  --  SynapseS1' ''
    $ok = $true

    # -- Docker --------------------------------------------------------------
    Write-Step 'Docker kontrol ediliyor'
    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        Write-Fail 'Docker bulunamadi'
        Write-Fix  'Docker Desktop kur: https://www.docker.com/products/docker-desktop'
        $ok = $false
    } else {
        $ver = $null
        try { $ver = & docker version --format '{{.Server.Version}}' 2>&1 } catch {}
        $dockerOk = ($LASTEXITCODE -eq 0)
        if ($dockerOk) { Write-OK "Docker Engine $($ver -join '')" }
        else {
            $errMsg = ($ver -join ' ').Trim()
            if ($errMsg -match 'paused') {
                Write-Fail 'Docker Desktop DURAKLATILMIS (paused)!'
                Write-Fix  'Sistem tepsisindeki Docker balinasina sag tikla -> "Resume" / "Devam Et"'
                Write-Fix  'Veya Docker Desktop ana ekranini ac ve Play tusuna bas'
            } elseif ($errMsg -match 'daemon') {
                Write-Fail 'Docker daemon calismiyor'
                Write-Fix  'Docker Desktop uygulamasini ac ve hazir olana kadar bekle'
            } else {
                Write-Fail "Docker hatasi: $errMsg"
                Write-Fix  'Docker Desktop dur/basla yap veya bilgisayari yeniden baslat'
            }
            $ok = $false
        }
    }

    # -- TRELLIS container ----------------------------------------------------
    Write-Step 'TRELLIS sidecar container durumu'
    if ($docker -and $LASTEXITCODE -eq 0) {
        $containerState = & docker inspect synapses1-trellis-sidecar --format '{{.State.Status}}' 2>&1
        $containerHealth = & docker inspect synapses1-trellis-sidecar --format '{{.State.Health.Status}}' 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Fail 'Container bulunamadi veya hic olusturulmamis'
            Write-Fix  'LAUNCH.bat menusu [1] ile normal baslat'
            $ok = $false
        } else {
            if ($containerState -eq 'running') {
                Write-OK "Container: $containerState / saglik: $containerHealth"
                if ($containerHealth -eq 'unhealthy') {
                    Write-Warn 'Container calisiyor ama saglikli degil'
                    Write-Fix  'LAUNCH.bat [7] ile yeniden derle, ya da Docker Desktop uygulamasinda container restart et'
                }
            } else {
                Write-Fail "Container durumu: $containerState"
                Write-Fix  'LAUNCH.bat [1] ile basla, container otomatik kalkar'
                $ok = $false
            }
        }

        # Son container loglari
        Write-Step 'TRELLIS sidecar son loglari (son 15 satir)'
        & docker logs synapses1-trellis-sidecar --tail 15 2>&1 | ForEach-Object { Write-Line "$_" }
    }

    # -- TRELLIS HTTP ---------------------------------------------------------
    Write-Step 'TRELLIS sidecar HTTP saglik kontrolu'
    if (Test-Http $SidecarUrl) {
        Write-OK "TRELLIS sidecar cevap veriyor ($SidecarUrl)"
    } else {
        Write-Fail "TRELLIS sidecar cevap vermiyor ($SidecarUrl)"
        Write-Fix  'Container calisiyor ama porta erisilemiyorsa: docker restart synapses1-trellis-sidecar'
        $ok = $false
    }

    # -- Backend --------------------------------------------------------------
    Write-Step 'FastAPI backend kontrolu'
    if (Test-Http $BackendUrl) {
        Write-OK "Backend cevap veriyor ($BackendUrl)"
    } else {
        Write-Fail "Backend cevap vermiyor ($BackendUrl)"
        Write-Fix  'Backend baslatmak icin: LAUNCH.bat [1]'
        Write-Fix  "Manuel test: cd $(Split-Path $Root -Leaf) && venv\Scripts\python.exe forge_backend.py"
        $ok = $false
    }

    # -- venv + Python --------------------------------------------------------
    Write-Step 'Python ortami kontrolu'
    if (Test-Path $VenvPy) {
        $pyVer = (& $VenvPy --version 2>&1) -join ''
        Write-OK "venv: $pyVer"
    } else {
        Write-Fail "venv\Scripts\python.exe bulunamadi"
        Write-Fix  'LAUNCH.bat [1] ile kurulum yapilacak (otomatik olusturulur)'
        $ok = $false
    }

    # -- node_modules ---------------------------------------------------------
    Write-Step 'Frontend bagimliliklar kontrolu'
    if (Test-Path $NmDir) {
        Write-OK 'node_modules mevcut'
    } else {
        Write-Fail 'node_modules bulunamadi'
        Write-Fix  'LAUNCH.bat [1] ile npm install otomatik calisacak'
        $ok = $false
    }

    # -- GPU ------------------------------------------------------------------
    Write-Step 'GPU / VRAM kontrolu'
    $gpuStatus = Get-GpuStatus
    if ($gpuStatus) {
        Write-OK "GPU: $gpuStatus"
        # VRAM dusukse uyari
        if ($gpuStatus -match '(\d+)\s*MiB.*?(\d+)\s*MiB.*?(\d+)\s*MiB') {
            $free = [int]$Matches[2]
            if ($free -lt 2000) {
                Write-Warn "Dusuk VRAM ($free MiB bos) -- uretim sirasinda OOM olabilir"
                Write-Fix  'Diger GPU kullanan uygulamalari kapat (oyunlar, tarayici WebGL vs.)'
            }
        }
    } else {
        Write-Warn 'nvidia-smi bulunamadi veya GPU bilgisi alinamadi'
        Write-Fix  'NVIDIA surucusu yuksek surum gerekmeyebilir; GPU yoksa TRELLIS calismi'
    }

    # -- Log son hatalar ------------------------------------------------------
    Write-Banner 'SON LOG HATALARI' ''
    $logFiles = @(
        @{ Path = (Join-Path $LogDir 'launch.log');             Label = 'Launch' }
        @{ Path = (Join-Path $LogDir 'backend_live_err.log');   Label = 'Backend STDERR' }
        @{ Path = (Join-Path $LogDir 'electron_live_err.log');  Label = 'Electron STDERR' }
    )
    foreach ($lf in $logFiles) {
        if (Test-Path $lf.Path) {
            $errors = Get-Content $lf.Path -ErrorAction SilentlyContinue |
                Where-Object { $_ -match '(?i)(error|fail|exception|traceback|oom|out of memory|kritik)' } |
                Select-Object -Last 5
            if ($errors) {
                Write-Host "  [$($lf.Label)]" -ForegroundColor Yellow
                $errors | ForEach-Object { Write-Host "    $_" -ForegroundColor Red }
                _Log "[$($lf.Label)] SON HATALAR: $($errors -join ' | ')"
            }
        }
    }

    # -- Ozet -----------------------------------------------------------------
    Write-Host ''
    if ($ok) {
        Write-Host '  +-------------------------------------------------+' -ForegroundColor Green
        Write-Host '  |  Tum kontroller BASARILI -- sistem hazir gibi   |' -ForegroundColor Green
        Write-Host '  +-------------------------------------------------+' -ForegroundColor Green
    } else {
        Write-Host '  +-------------------------------------------------+' -ForegroundColor Red
        Write-Host '  |  BAZI KONTROLLER BASARISIZ -- yukaridaki        |' -ForegroundColor Red
        Write-Host '  |  COZUM satirlarini takip et                     |' -ForegroundColor Red
        Write-Host '  +-------------------------------------------------+' -ForegroundColor Red
    }
    Write-Host "  Log: $LaunchLog" -ForegroundColor DarkGray
    Write-Host ''
}

# -----------------------------------------------------------------------------
# TANI MODU ERKEN CIK
# -----------------------------------------------------------------------------
if ($Diag) {
    Clear-Host
    Invoke-Diagnostics
    exit 0
}

# -----------------------------------------------------------------------------
# BASLIK
# -----------------------------------------------------------------------------
Clear-Host
Write-Host ''
Write-Host '  +============================================================+' -ForegroundColor Cyan
Write-Host '  |   SynapseS1  --  Text-to-3D  Yerel AI Launcher            |' -ForegroundColor Cyan
Write-Host '  |   TRELLIS sidecar  +  FastAPI backend  +  React UI         |' -ForegroundColor Cyan
Write-Host '  +============================================================+' -ForegroundColor Cyan
Write-Host ''
Write-Host "  Log: $LaunchLog" -ForegroundColor DarkGray
Write-Host ''

# -----------------------------------------------------------------------------
# FAZ 0 -- CALISANLARI KAPAT
# -----------------------------------------------------------------------------
Write-Banner '[FAZ 0/5]  Onceden Calisan Surecleri Kapat' ''

Stop-Port 8000 'Backend'
Stop-Port 5173 'Frontend / Vite'

Write-Info 'Bu projeye ait Electron surecleri kontrol ediliyor...'
Get-Process -Name 'electron' -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        $cmdLine = (Get-WmiObject Win32_Process -Filter "ProcessId = $($_.Id)" -ErrorAction SilentlyContinue).CommandLine
        if ($cmdLine -and ($cmdLine -match 'SynapseS1' -or $cmdLine -match 'electron-main')) {
            Write-Info "Electron kapatiliyor (PID $($_.Id))"
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
    } catch {}
}

$dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
if ($dockerCmd) {
    Write-Info 'TRELLIS sidecar durduruluyor...'
    & docker compose -f $ComposeFile -p $ProjectName stop trellis-sidecar 2>&1 |
        ForEach-Object { Write-Line "$_" }
}

Start-Sleep -Seconds 1

# -----------------------------------------------------------------------------
# FAZ 1 -- ON KONTROLLER
# -----------------------------------------------------------------------------
Write-Banner '[FAZ 1/5]  On Kontroller' ''

# Docker
Write-Step 'Docker CLI'
$docker = Get-Command docker -ErrorAction SilentlyContinue
if (-not $docker) {
    Write-Fail 'Docker bulunamadi!'
    Write-Fix  'Ilk kurulum icin INSTALL.bat calistirin (Docker Desktop otomatik kurulur)'
    Read-Host  '  ENTER ile cikis'
    exit 1
}
Write-OK "Docker: $($docker.Source)"

Write-Step 'Docker daemon'
$dockerVer = & docker version --format '{{.Server.Version}}' 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Fail 'Docker daemon calismiyor!'
    Write-Fix  'Docker Desktop uygulamasini ac ve hazir olana kadar bekle'
    Write-Fix  'Sistem tepsisindeki Docker balinasinin animasyonu bitince hazirdir'
    Read-Host  '  ENTER ile cikis'
    exit 1
}
Write-OK "Docker Engine $dockerVer"

# NVIDIA GPU -- testi yerel sidecar imajiyla yap; internetten ayri bir test
# imaji cekmek bazi aglarda basarisiz olup yaniltici "GPU yok" uyarisi veriyordu.
Write-Step 'NVIDIA GPU + Docker runtime'
$null = & docker image inspect 'synapses1-trellis-sidecar:latest' 2>$null
if ($LASTEXITCODE -eq 0) {
    $gpuTest = & docker run --rm --gpus all --entrypoint '' `
        'synapses1-trellis-sidecar:latest' `
        nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-OK "GPU Docker: $($gpuTest -join ', ')"
    } else {
        Write-Warn 'GPU Docker runtime dogrulanamadi'
        Write-Warn 'Docker Desktop WSL2 backend + guncel NVIDIA surucusu gerekir -- TRELLIS GPU desteksiz calisabilir'
    }
} else {
    Write-Info 'Sidecar imaji henuz derlenmedi -- GPU dogrulamasi sidecar baslarken yapilacak'
}

# npm
Write-Step 'npm'
$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $npm) { $npm = Get-Command npm -ErrorAction SilentlyContinue }
if (-not $npm) {
    Write-Fail 'npm bulunamadi!'
    Write-Fix  'Ilk kurulum icin INSTALL.bat calistirin (Node.js LTS otomatik kurulur)'
    Read-Host  '  ENTER ile cikis'
    exit 1
}
$npmVer = (& npm --version 2>&1) -join ''
Write-OK "npm $npmVer"

# Python
Write-Step 'Python'
$sysPy = Get-Command python -ErrorAction SilentlyContinue
if (-not $sysPy) { $sysPy = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $sysPy) {
    Write-Fail 'Python bulunamadi!'
    Write-Fix  'Ilk kurulum icin INSTALL.bat calistirin (Python 3.12 otomatik kurulur)'
    Read-Host  '  ENTER ile cikis'
    exit 1
}
$pyVer = (& python --version 2>&1) -join ''
Write-OK $pyVer

# -----------------------------------------------------------------------------
# SKIPDEPS KONTROL
# -----------------------------------------------------------------------------
if ($SkipDeps) {
    Write-Warn '-SkipDeps aktif -- Python/npm/Docker build atlaniyor'
    if (-not (Test-Path $VenvPy)) {
        Write-Fail 'venv bulunamadi!'
        Write-Fix  '-SkipDeps olmadan bir kez [1] Normal Basla ile calistir'
        Read-Host  '  ENTER ile cikis'
        exit 1
    }
    if (-not (Test-Path $NmDir)) {
        Write-Fail 'node_modules bulunamadi!'
        Write-Fix  '-SkipDeps olmadan bir kez [1] Normal Basla ile calistir'
        Read-Host  '  ENTER ile cikis'
        exit 1
    }
}

# -----------------------------------------------------------------------------
# FAZ 2 -- PYTHON ORTAMI
# -----------------------------------------------------------------------------
if (-not $SkipDeps) {
    Write-Banner '[FAZ 2/5]  Python Ortami' ''

    if (Test-Path $VenvPy) {
        $existingVer = (& $VenvPy --version 2>&1) -join ''
        Write-Info "venv mevcut ($existingVer) -- pip guncelleniyor"
    } else {
        Write-Step 'Python sanal ortami (venv) olusturuluyor'
        & python -m venv venv 2>&1 | ForEach-Object { Write-Line "$_" }
        if (-not (Test-Path $VenvPy)) {
            Write-Fail 'venv olusturulamadi!'
            Write-Fix  'Python kurulumunu kontrol et (PATH icinde mi?)'
            Write-Fix  'Antivirus yazilimi engel olabilir -- gecici kapat ve tekrar dene'
            Write-Fix  '"python -m venv venv" komutunu manuel calistir'
            Read-Host  '  ENTER ile cikis'
            exit 1
        }
        Write-OK 'venv olusturuldu'
    }

    $null = Invoke-Stream `
        -Label 'pip / setuptools / wheel guncelleniyor' `
        -Exe   $VenvPy `
        -CmdArgs @('-m','pip','install','--upgrade','pip','setuptools','wheel')

    $null = Invoke-Stream `
        -Label 'Python paketleri kuruluyor (requirements.txt)' `
        -Exe   $VenvPy `
        -CmdArgs @('-m','pip','install','--upgrade','--prefer-binary','--progress-bar','on','-r','requirements.txt')
} else {
    Write-Info 'FAZ 2 atlandi (-SkipDeps)'
}

# -----------------------------------------------------------------------------
# FAZ 3 -- FRONTEND (npm install)
# -----------------------------------------------------------------------------
if (-not $SkipDeps) {
    Write-Banner '[FAZ 3/5]  Frontend Bagimliliklar' ''

    if (Test-Path $NmDir) {
        Write-Info 'node_modules mevcut -- atlaniyor'
    } else {
        $null = Invoke-Stream `
            -Label 'npm install (frontend bagimliliklar)' `
            -Exe   ($npm.Source) `
            -CmdArgs @('install','--legacy-peer-deps','--no-audit','--no-fund','--prefer-offline')
    }
} else {
    Write-Info 'FAZ 3 atlandi (-SkipDeps)'
}

# -----------------------------------------------------------------------------
# FAZ 4 -- DOCKER IMAJI
# -----------------------------------------------------------------------------
Write-Banner '[FAZ 4/5]  TRELLIS Docker Imaji' ''

# BuildKit: paralel katman indirme + daha iyi cache (yeni Docker'larda varsayilan,
# eski kurulumlar icin acikca garanti ediyoruz).
$env:DOCKER_BUILDKIT = '1'
$env:COMPOSE_DOCKER_CLI_BUILD = '1'

if ($ForceRebuild) {
    Write-Warn '-ForceRebuild: Imaj --no-cache ile derleniyor (uzun surer)'
    $buildArgs = @('compose','-f',$ComposeFile,'-p',$ProjectName,'build','--no-cache','--progress','plain','trellis-sidecar')
} else {
    $buildArgs = @('compose','-f',$ComposeFile,'-p',$ProjectName,'build','--progress','plain','trellis-sidecar')
}

Write-Host ''
Write-Host '  NOT: ilk calistirmada Docker imaji buyuk (PyTorch + CUDA).' -ForegroundColor Yellow
Write-Host '  Ilk seferinde 10-30 dk surebilir. Sonraki calistirmalar cok hizli.' -ForegroundColor Yellow
Write-Host ''

$null = Invoke-Stream `
    -Label 'TRELLIS Docker imaji derleniyor' `
    -Exe   ($docker.Source) `
    -CmdArgs $buildArgs

$null = Invoke-Stream `
    -Label     'Bagimlilik ozeti (check_dependencies.py)' `
    -Exe       $VenvPy `
    -CmdArgs     @('check_dependencies.py') `
    -AllowFail

# -----------------------------------------------------------------------------
# FAZ 5 -- SERVISLERI BASLAT
# -----------------------------------------------------------------------------
Write-Banner '[FAZ 5/5]  Servisler Baslatiliyor' ''

# -- TRELLIS sidecar ----------------------------------------------------------
Write-Step 'TRELLIS sidecar baslatiliyor'
& $docker.Source 'compose' '-f' $ComposeFile '-p' $ProjectName 'up' '-d' 'trellis-sidecar' 2>&1 |
    ForEach-Object { Write-Line "$_" }

Write-Host ''
Write-Host '  NOT: Asagida container loglarini canli gosteriyoruz...' -ForegroundColor DarkGray
Write-Host ''

if (-not (Wait-Http -Url $SidecarUrl -Label 'TRELLIS sidecar' -Max 360 -Delay 5 -ContainerName 'synapses1-trellis-sidecar')) {
    Write-Fail 'TRELLIS sidecar saglikli hale gelemedi!'
    Write-Host ''
    Write-Fix 'docker logs synapses1-trellis-sidecar --tail 40  komutunu calistir'
    Write-Fix 'LAUNCH.bat [4] Sistem Tanisi secenegini kullan'
    Write-Fix 'Docker Desktop > Settings > Resources > WSL integration acik mi? Host NVIDIA surucusu guncel mi?'
    Write-Host ''
    Write-Host '  Son container loglari:' -ForegroundColor Yellow
    & docker logs synapses1-trellis-sidecar --tail 25 2>&1 | ForEach-Object { Write-Host "    $_" -ForegroundColor Red }
    Read-Host '  ENTER ile cikis'
    exit 1
}

# -- Model onbellegi (prewarm) -------------------------------------------------
# Ilk seferde HuggingFace modelini simdi indirir (~4-8 GB, hf_transfer ile hizli);
# onbellek doluysa saniyeler icinde gecer. Basarisiz olursa uretim aninda
# tembel indirme devreye girer, bu yuzden hata olumcul degil.
Write-Host ''
Write-Host '  NOT: Model onbellegi ilk seferde indirilir (~4-8 GB), sonraki' -ForegroundColor Yellow
Write-Host '  calistirmalarda bu adim saniyeler icinde tamamlanir.' -ForegroundColor Yellow
Write-Host ''
$null = Invoke-Stream `
    -Label     'TRELLIS model onbellegi (prewarm)' `
    -Exe       ($docker.Source) `
    -CmdArgs   @('compose','-f',$ComposeFile,'-p',$ProjectName,'exec','-T','trellis-sidecar','python3','/workspace/docker/trellis/prewarm_model.py') `
    -AllowFail

# -- Backend ------------------------------------------------------------------
$backendLogOut = Join-Path $LogDir 'backend_live.log'
$backendLogErr = Join-Path $LogDir 'backend_live_err.log'

$env:SYNAPSES1_TRELLIS_TRANSPORT           = 'docker'
$env:SYNAPSES1_TRELLIS_CONTAINER_WORKSPACE = '/workspace'

if (Test-Http $BackendUrl) {
    Write-Info 'Backend zaten calisiyor'
} else {
    Write-Step 'FastAPI backend baslatiliyor'

    $backendProc = Start-Process `
        -FilePath         $VenvPy `
        -ArgumentList     'forge_backend.py' `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $backendLogOut `
        -RedirectStandardError  $backendLogErr `
        -PassThru

    if (-not (Wait-Http -Url $BackendUrl -Label 'Backend' -Max 60 -Delay 2 -LogFile $backendLogErr)) {
        Write-Fail 'Backend saglikli hale gelemedi!'
        Write-Fix  "Backend hata logi: $backendLogErr"
        Write-Fix  'LAUNCH.bat [4] Sistem Tanisi ile detayli bak'
        Write-Host ''
        if (Test-Path $backendLogErr) {
            Write-Host '  Son backend hatalari:' -ForegroundColor Yellow
            Get-Content $backendLogErr -ErrorAction SilentlyContinue | Select-Object -Last 20 |
                ForEach-Object { Write-Host "    $_" -ForegroundColor Red }
        }
        Read-Host '  ENTER ile cikis'
        exit 1
    }
    Write-OK "Backend hazir (PID $($backendProc.Id))"
    Write-Info "Stdout: $backendLogOut"
    Write-Info "Stderr: $backendLogErr"
}

# -- Electron / Browser -------------------------------------------------------
$npmSrc = $npm.Source

if (-not $BrowserMode) {
    Write-Step 'Electron masaustu uygulamasi baslatiliyor'
    if (Test-Path Env:ELECTRON_RUN_AS_NODE) { Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue }

    $eLogOut = Join-Path $LogDir 'electron_live.log'
    $eLogErr = Join-Path $LogDir 'electron_live_err.log'

    $eProc = Start-Process `
        -FilePath         $npmSrc `
        -ArgumentList     'run','electron' `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $eLogOut `
        -RedirectStandardError  $eLogErr `
        -PassThru

    Write-OK "Electron baslatildi (PID $($eProc.Id))"
    Write-Info "Log: $eLogOut"

} else {
    Write-Step 'Vite dev server baslatiliyor'
    $fLogOut = Join-Path $LogDir 'frontend_live.log'
    $fLogErr = Join-Path $LogDir 'frontend_live_err.log'

    if (Test-Http $FrontendUrl) {
        Write-Info 'Frontend zaten calisiyor'
    } else {
        $fProc = Start-Process `
            -FilePath         $npmSrc `
            -ArgumentList     'run','dev','--','--host','127.0.0.1','--port','5173' `
            -WorkingDirectory $Root `
            -RedirectStandardOutput $fLogOut `
            -RedirectStandardError  $fLogErr `
            -PassThru

        if (-not (Wait-Http -Url $FrontendUrl -Label 'Vite dev server' -Max 60 -Delay 2 -LogFile $fLogErr)) {
            Write-Fail 'Frontend saglikli hale gelemedi!'
            if (Test-Path $fLogErr) {
                Get-Content $fLogErr -ErrorAction SilentlyContinue | Select-Object -Last 10 |
                    ForEach-Object { Write-Host "    $_" -ForegroundColor Red }
            }
            Read-Host '  ENTER ile cikis'
            exit 1
        }
        Write-OK "Frontend hazir (PID $($fProc.Id))"
    }

    if (-not $NoBrowser) { Start-Process $FrontendUrl | Out-Null }
}

# -----------------------------------------------------------------------------
# OZET
# -----------------------------------------------------------------------------
$gpuLine = Get-GpuStatus
Write-Host ''
Write-Host '  +============================================================+' -ForegroundColor Green
Write-Host '  |   SynapseS1 HAZIR!                                         |' -ForegroundColor Green
Write-Host '  +============================================================+' -ForegroundColor Green
if ($BrowserMode) {
    Write-Host "  Frontend  : $FrontendUrl" -ForegroundColor Cyan
}
Write-Host "  Backend   : http://127.0.0.1:8000/" -ForegroundColor Cyan
Write-Host "  Sidecar   : $SidecarUrl"             -ForegroundColor Cyan
if ($gpuLine) {
    Write-Host "  GPU       : $gpuLine" -ForegroundColor DarkGray
}
Write-Host "  Log dizini: $LogDir" -ForegroundColor DarkGray
Write-Host ''
Write-Host '  Kullanim ipuclari:' -ForegroundColor DarkGray
Write-Host "    Durdur           : .\stop_synapses1.ps1"                      -ForegroundColor DarkGray
Write-Host "    Tani modu        : .\launch_synapses1.ps1 -Diag"              -ForegroundColor DarkGray
Write-Host "    Loglar           : .\logs_view.ps1"                           -ForegroundColor DarkGray
Write-Host "    Sidecar loglari  : docker logs -f synapses1-trellis-sidecar"  -ForegroundColor DarkGray
Write-Host "    Backend loglari  : Get-Content '$backendLogOut' -Wait"        -ForegroundColor DarkGray
Write-Host ''
