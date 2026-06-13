#Requires -Version 5.1
<#
.SYNOPSIS
    SynapseS1 -- Ilk kurulum / First-run installer.
    Temiz bir Windows makinesinde tum on gereksinimleri otomatik kurar:
    Python 3.12, Node.js LTS, Docker Desktop (winget ile), ardindan
    launch_synapses1.ps1'e devrederek proje kurulumunu (venv, npm,
    Docker imaji, TRELLIS sidecar) tamamlar ve uygulamayi baslatir.

.PARAMETER Elevated
    Dahili: script kendini yonetici olarak yeniden baslattiginda set edilir.

.PARAMETER NoLaunch
    Kurulumu bitir ama uygulamayi baslatma (launch_synapses1.ps1'i cagirma).

.PARAMETER SimulateMissing
    Test: virgul ile ayrilmis liste ('winget,python,node,docker,nvidia').
    Listedeki araclar "eksik" gibi davranilir.

.PARAMETER DryRunInstalls
    Test: winget komutlarini calistirmak yerine ekrana yazdir.

.NOTES
    Cikis kodlari:
      0 = basarili
      1 = kalici hata, COZUM satirlarindaki adimlari elle yapin
      2 = yeniden baslatma / oturum yenileme gerekli, sonra INSTALL.bat'i
          tekrar calistirin (kurulum kaldigi yerden devam eder)
#>
param(
    [switch]$Elevated,
    [switch]$NoLaunch,
    [string]$SimulateMissing = '',
    [switch]$DryRunInstalls
)

# 'Continue' -- native commands (winget, docker) write progress to stderr;
# PowerShell 5.1 with 'Stop' treats ANY stderr line as a terminating error.
$ErrorActionPreference = 'Continue'
Set-StrictMode -Off

# -----------------------------------------------------------------------------
# PATHS / LOG
# -----------------------------------------------------------------------------
$Root       = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir     = Join-Path $Root 'data\logs'
$InstallLog = Join-Path $LogDir 'install.log'

$null = New-Item -ItemType Directory -Force -Path $LogDir

if (Test-Path $InstallLog) {
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    Copy-Item $InstallLog (Join-Path $LogDir "install_$stamp.log") -ErrorAction SilentlyContinue
    Get-ChildItem $LogDir -Filter 'install_*.log' | Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 10 | ForEach-Object { Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue }
}
$null = Set-Content -Path $InstallLog -Value "=== SynapseS1 Install $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" -Encoding UTF8

# -----------------------------------------------------------------------------
# LOG / RENK YARDIMCILARI (launch_synapses1.ps1 ile ayni stil)
# -----------------------------------------------------------------------------
function _Log {
    param([string]$Line)
    try { Add-Content -Path $InstallLog -Value $Line -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

function Write-Banner {
    param([string]$Title, [string]$Phase = '')
    $sep = '-' * 62
    Write-Host ''
    Write-Host "  $sep" -ForegroundColor DarkCyan
    if ($Phase) { Write-Host "  $Phase  $Title" -ForegroundColor Cyan }
    else        { Write-Host "  $Title" -ForegroundColor Cyan }
    Write-Host "  $sep" -ForegroundColor DarkCyan
    _Log "=== $Title ==="
}

function Write-Step {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    Write-Host "  [$ts] >> $Msg" -ForegroundColor Yellow
    _Log "[$ts] >> $Msg"
    $Host.UI.RawUI.WindowTitle = "SynapseS1 Kurulum -- $Msg"
}

function Write-OK {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    Write-Host "  [$ts] OK  $Msg" -ForegroundColor Green
    _Log "[$ts] OK  $Msg"
}

function Write-Info {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    Write-Host "  [$ts] --  $Msg" -ForegroundColor DarkGray
    _Log "[$ts] --  $Msg"
}

function Write-Warn {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    Write-Host "  [$ts] !!  $Msg" -ForegroundColor Magenta
    _Log "[$ts] !!  $Msg"
}

function Write-Fail {
    param([string]$Msg)
    $ts = Get-Date -Format 'HH:mm:ss'
    Write-Host "  [$ts] XX  $Msg" -ForegroundColor Red
    _Log "[$ts] XX  $Msg"
}

function Write-Fix {
    param([string]$Msg)
    Write-Host "       COZUM: $Msg" -ForegroundColor Yellow
    _Log "       FIX: $Msg"
}

function Update-SessionPath {
    # winget kurulumlari Machine/User PATH'e yazar; mevcut oturuma yansit.
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

# -----------------------------------------------------------------------------
# ADIM 0 -- ON KONTROL (yonetici gerektirmez)
# -----------------------------------------------------------------------------
Write-Banner 'SynapseS1 Ilk Kurulum / First-Run Installer'
Write-Info "Proje dizini: $Root"
Write-Info "Kurulum logu: $InstallLog"

$Simulated = @{}
foreach ($name in ($SimulateMissing -split ',')) {
    $trimmed = $name.Trim().ToLower()
    if ($trimmed) { $Simulated[$trimmed] = $true }
}
if ($Simulated.Count -gt 0) {
    Write-Warn "TEST MODU: eksik simule edilenler -> $($Simulated.Keys -join ', ')"
}

function Test-RealPython {
    # Microsoft Store'un sahte python.exe stub'ina karsi koruma:
    # WindowsApps altindaki alias gercek kurulum sayilmaz.
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch 'WindowsApps') {
        $ver = (& python --version 2>&1 | Out-String).Trim()
        if ($ver -match '^Python 3\.1[0-9]') { return $ver }
    }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        $ver = (& py -3.12 --version 2>&1 | Out-String).Trim()
        if ($ver -match '^Python 3\.1[0-9]') { return $ver }
    }
    return $null
}

function Test-Tool {
    param([string]$Key)
    if ($Simulated[$Key]) { return $null }
    switch ($Key) {
        'winget' { if (Get-Command winget -ErrorAction SilentlyContinue) { return 'winget' } }
        'python' { return (Test-RealPython) }
        'node'   {
            $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
            if (-not $npm) { $npm = Get-Command npm -ErrorAction SilentlyContinue }
            if ($npm) { return "npm $((& $npm.Source --version 2>$null | Out-String).Trim())" }
        }
        'docker' { if (Get-Command docker -ErrorAction SilentlyContinue) { return 'docker' } }
        'nvidia' {
            if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { return 'nvidia-smi' }
            if (Test-Path "$env:windir\System32\nvidia-smi.exe") { return 'nvidia-smi (System32)' }
        }
    }
    return $null
}

Write-Step 'Sistem araclari kontrol ediliyor...'
# Kontrol oncesi PATH'i Machine+User kayitlarindan tazele; kirpilmis bir
# kabuktan baslatildiginda gereksiz yonetici yukseltmesini onler.
Update-SessionPath
$Missing = @{}
foreach ($key in @('winget', 'python', 'node', 'docker', 'nvidia')) {
    $found = Test-Tool $key
    if ($found) { Write-OK "$key : $found" }
    else {
        Write-Warn "$key : bulunamadi"
        $Missing[$key] = $true
    }
}

# -----------------------------------------------------------------------------
# ADIM 1 -- GEREKIRSE YONETICI OLARAK YENIDEN BASLAT
# -----------------------------------------------------------------------------
$NeedsInstall = $Missing['python'] -or $Missing['node'] -or $Missing['docker']
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if ($NeedsInstall -and -not $IsAdmin -and -not $Elevated -and -not $DryRunInstalls) {
    Write-Step 'Eksik araclarin kurulumu icin yonetici izni gerekiyor...'
    Write-Info 'UAC penceresi acilacak; lutfen onaylayin.'
    $fwd = @('-ExecutionPolicy', 'Bypass', '-NoProfile', '-File', "`"$($MyInvocation.MyCommand.Path)`"", '-Elevated')
    if ($NoLaunch)            { $fwd += '-NoLaunch' }
    if ($SimulateMissing)     { $fwd += @('-SimulateMissing', "`"$SimulateMissing`"") }
    try {
        Start-Process powershell -Verb RunAs -ArgumentList ($fwd -join ' ')
        Write-Info 'Kurulum yonetici penceresinde devam ediyor. Bu pencereyi kapatabilirsiniz.'
        exit 0
    } catch {
        Write-Fail 'Yonetici izni reddedildi veya baslatilamadi.'
        Write-Fix  'INSTALL.bat dosyasina sag tiklayip "Yonetici olarak calistir" secin.'
        exit 1
    }
}

# -----------------------------------------------------------------------------
# ADIM 2 -- WINGET KAPISI
# -----------------------------------------------------------------------------
if ($Missing['winget'] -and $NeedsInstall) {
    Write-Banner 'winget bulunamadi' 'ADIM 2'
    Write-Fail 'Otomatik kurulum icin winget (Windows Paket Yoneticisi) gerekli.'
    Write-Fix  'Microsoft Store''u acin ve "App Installer" uygulamasini kurun.'
    Write-Fix  'Veya tarayicida acin: https://aka.ms/getwinget'
    Write-Fix  'Kurduktan sonra INSTALL.bat''i tekrar calistirin.'
    exit 1
}

# -----------------------------------------------------------------------------
# ADIM 3 -- EKSIK ARACLARI WINGET ILE KUR
# -----------------------------------------------------------------------------
$WingetTargets = @(
    @{ Key = 'python'; Id = 'Python.Python.3.12';  Name = 'Python 3.12';     Url = 'https://www.python.org/downloads/' },
    @{ Key = 'node';   Id = 'OpenJS.NodeJS.LTS';   Name = 'Node.js LTS';     Url = 'https://nodejs.org/' },
    @{ Key = 'docker'; Id = 'Docker.DockerDesktop'; Name = 'Docker Desktop'; Url = 'https://www.docker.com/products/docker-desktop/' }
)

$ToInstall = $WingetTargets | Where-Object { $Missing[$_.Key] }
if ($ToInstall) {
    Write-Banner 'Eksik araclar kuruluyor (winget)' 'ADIM 3'
    foreach ($target in $ToInstall) {
        $wingetArgs = @('install', '--id', $target.Id, '-e', '--silent',
                        '--accept-source-agreements', '--accept-package-agreements')
        if ($DryRunInstalls) {
            Write-Info "DRY-RUN: winget $($wingetArgs -join ' ')"
            continue
        }
        $attempt = 0
        $installed = $false
        while (-not $installed -and $attempt -lt 2) {
            $attempt++
            Write-Step "$($target.Name) kuruluyor (deneme $attempt/2)... Bu birkac dakika surebilir."
            & winget @wingetArgs 2>&1 | ForEach-Object {
                $line = "$_".TrimEnd()
                if ($line) { Write-Host "       $line" -ForegroundColor DarkGray; _Log "       $line" }
            }
            $code = $LASTEXITCODE
            Update-SessionPath
            # Kurulum sonrasi gercek kontrol: komut artik bulunuyor mu?
            $Simulated.Remove($target.Key)
            if (Test-Tool $target.Key) {
                Write-OK "$($target.Name) kuruldu ve PATH'te bulundu."
                $Missing.Remove($target.Key)
                $installed = $true
            } elseif ($code -ne 0) {
                Write-Warn "$($target.Name) winget cikis kodu: $code"
            }
        }
        if (-not $installed) {
            Write-Fail "$($target.Name) otomatik kurulamadi."
            Write-Fix  "Elle kurun: $($target.Url)"
            Write-Fix  "Sonra INSTALL.bat'i tekrar calistirin (kurulum kaldigi yerden devam eder)."
            exit 1
        }
    }
    if ($DryRunInstalls) { Write-OK 'DRY-RUN tamamlandi; gercek kurulum yapilmadi.' }
}

# -----------------------------------------------------------------------------
# ADIM 4 -- NVIDIA GPU / SURUCU KONTROLU (yalnizca yonlendirme)
# -----------------------------------------------------------------------------
Write-Banner 'NVIDIA GPU kontrolu' 'ADIM 4'
if ($Missing['nvidia']) {
    Write-Warn 'nvidia-smi bulunamadi -- NVIDIA surucusu kurulu degil gorunuyor.'
    Write-Host ''
    Write-Host '  +------------------------------------------------------------+' -ForegroundColor Yellow
    Write-Host '  |  TRELLIS 3D uretimi NVIDIA GPU ve guncel surucu gerektirir. |' -ForegroundColor Yellow
    Write-Host '  |  Surucu otomatik kurulamaz; lutfen elle kurun:               |' -ForegroundColor Yellow
    Write-Host '  |    https://www.nvidia.com/Download/index.aspx                |' -ForegroundColor Yellow
    Write-Host '  |  Surucu kurulumundan sonra INSTALL.bat''i tekrar calistirin. |' -ForegroundColor Yellow
    Write-Host '  +------------------------------------------------------------+' -ForegroundColor Yellow
    Write-Host ''
    $answer = Read-Host '  GPU olmadan devam edilsin mi? Kurulum biter ama uretim calismaz [E/H]'
    if ($answer -notmatch '^[Ee]') {
        Write-Info 'Kurulum durduruldu. Surucuyu kurup INSTALL.bat''i tekrar calistirin.'
        exit 2
    }
    Write-Warn 'GPU olmadan devam ediliyor -- uretim ozellikleri calismayacak.'
} else {
    $gpuInfo = (& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null | Out-String).Trim()
    if ($gpuInfo) { Write-OK "GPU: $gpuInfo" } else { Write-OK 'NVIDIA surucusu bulundu.' }
}

# -----------------------------------------------------------------------------
# ADIM 5 -- DOCKER MOTORUNU BASLAT
# -----------------------------------------------------------------------------
Write-Banner 'Docker motoru kontrolu' 'ADIM 5'

function Test-DockerDaemon {
    $null = & docker version --format '{{.Server.Version}}' 2>$null
    return ($LASTEXITCODE -eq 0)
}

if ($DryRunInstalls -and $Simulated['docker']) {
    Write-Info 'DRY-RUN: Docker daemon kontrolu atlandi.'
} elseif (Test-DockerDaemon) {
    Write-OK 'Docker motoru calisiyor.'
} else {
    $dockerExe = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (-not (Test-Path $dockerExe)) {
        Write-Fail "Docker Desktop bulunamadi: $dockerExe"
        Write-Fix  'INSTALL.bat''i tekrar calistirin; Docker Desktop kurulumu tekrar denenecek.'
        Write-Fix  'Veya elle kurun: https://www.docker.com/products/docker-desktop/'
        exit 1
    }
    Write-Step 'Docker Desktop baslatiliyor... Ilk acilis birkac dakika surebilir.'
    Start-Process $dockerExe -ErrorAction SilentlyContinue

    $deadline   = (Get-Date).AddSeconds(240)
    $hintShown  = $false
    $wslUpdated = $false
    $ready      = $false
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $probe = (& docker info 2>&1 | Out-String)
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }

        if ($probe -match 'access is denied') {
            Write-Fail 'Docker''a erisim reddedildi (docker-users grubu henuz etkin degil).'
            Write-Fix  'Oturumu kapatip tekrar acin (veya bilgisayari yeniden baslatin).'
            Write-Fix  'Sonra INSTALL.bat''i tekrar calistirin -- kurulum kaldigi yerden devam eder.'
            exit 2
        }
        if (-not $wslUpdated -and ($probe -match 'WSL' -and $probe -match 'update|kernel')) {
            Write-Step 'WSL cekirdegi guncelleniyor (wsl --update)...'
            & wsl --update 2>&1 | ForEach-Object { Write-Host "       $_" -ForegroundColor DarkGray }
            $wslUpdated = $true
            if ((& wsl --status 2>&1 | Out-String) -match 'restart|yeniden') {
                Write-Fail 'WSL guncellemesi yeniden baslatma istiyor.'
                Write-Fix  'Bilgisayari yeniden baslatin, sonra INSTALL.bat''i tekrar calistirin.'
                exit 2
            }
        }
        if (-not $hintShown -and ((Get-Date) -gt $deadline.AddSeconds(-120))) {
            Write-Warn 'Docker Desktop penceresi acildiysa lisans sozlesmesini kabul edin.'
            $hintShown = $true
        }
        Write-Info 'Docker motoru bekleniyor...'
    }
    if ($ready) {
        Write-OK 'Docker motoru hazir.'
    } else {
        Write-Fail 'Docker motoru zaman asimina ugradi (240 sn).'
        Write-Fix  'Docker Desktop''i elle acin, lisansi kabul edin ve balina simgesinin yesil olmasini bekleyin.'
        Write-Fix  'Gerekirse bilgisayari yeniden baslatin.'
        Write-Fix  'Sonra INSTALL.bat''i tekrar calistirin -- kurulum kaldigi yerden devam eder.'
        exit 2
    }
}

# -----------------------------------------------------------------------------
# ADIM 6 -- PROJE KURULUMU + BASLATMA (launch_synapses1.ps1)
# -----------------------------------------------------------------------------
Write-Banner 'Sistem on gereksinimleri tamam' 'ADIM 6'
Write-OK 'Python, Node.js ve Docker hazir.'

if ($NoLaunch -or $DryRunInstalls) {
    Write-Info 'Proje kurulumu icin: LAUNCH.bat (venv, npm, Docker imaji otomatik kurulur).'
    Write-Info 'Gunluk kullanim: LAUNCH.bat'
    exit 0
}

Write-Step 'Proje kurulumu ve baslatma launch_synapses1.ps1''e devrediliyor...'
Write-Info 'Bu adim venv + pip, npm install, Docker imaj derlemesi (ilk seferde 10-30 dk)'
Write-Info 've TRELLIS sidecar baslatmayi icerir.'
& (Join-Path $Root 'launch_synapses1.ps1')
exit $LASTEXITCODE
