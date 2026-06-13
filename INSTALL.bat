@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions

cls
echo.
echo  +==============================================================+
echo  ^|                                                              ^|
echo  ^|        SynapseS1  --  Ilk Kurulum / First-Run Installer      ^|
echo  ^|                                                              ^|
echo  ^|   Yepyeni bir bilgisayarda tum gereksinimleri otomatik kurar ^|
echo  ^|   Python 3.12  +  Node.js  +  Docker Desktop  +  TRELLIS     ^|
echo  ^|                                                              ^|
echo  +==============================================================+
echo.
echo    Bu kurulum icin:
echo      - Internet baglantisi gerekir
echo      - Docker TRELLIS imaji ilk seferde 10-30 dakika derlenir
echo      - Eksik araclar icin yonetici (UAC) onayi istenebilir
echo      - NVIDIA GPU surucusu elle kurulmalidir (yonlendirme yapilir)
echo.
set /p "CONFIRM=  Kuruluma baslansin mi? [E/H]: "
if /i not "%CONFIRM%"=="E" goto CANCELLED

cls
echo.
echo  [KURULUM] Basliyor... Detayli log: data\logs\install.log
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0install_synapses1.ps1"
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" goto SUCCESS
if "%RC%"=="2" goto REBOOT
goto FAILED

:SUCCESS
echo  +----------------------------------------------------------+
echo  ^|  KURULUM TAMAMLANDI!                                     ^|
echo  ^|  Gunluk kullanim icin LAUNCH.bat dosyasini calistirin.   ^|
echo  +----------------------------------------------------------+
goto DONE

:REBOOT
echo  +----------------------------------------------------------+
echo  ^|  YENIDEN BASLATMA / OTURUM YENILEME GEREKLI              ^|
echo  ^|                                                          ^|
echo  ^|  Yukaridaki COZUM satirlarini uygulayin, sonra           ^|
echo  ^|  INSTALL.bat'i TEKRAR calistirin.                        ^|
echo  ^|  Kurulum kaldigi yerden devam eder.                      ^|
echo  +----------------------------------------------------------+
echo.
set /p "RBNOW=  Bilgisayar simdi yeniden baslatilsin mi? [E/H]: "
if /i "%RBNOW%"=="E" (
    echo  10 saniye icinde yeniden baslatiliyor... Iptal: shutdown /a
    shutdown /r /t 10
)
goto DONE

:FAILED
echo  +----------------------------------------------------------+
echo  ^|  KURULUM TAMAMLANAMADI.                                  ^|
echo  ^|  Yukaridaki COZUM satirlarindaki adimlari izleyin,       ^|
echo  ^|  sonra INSTALL.bat'i tekrar calistirin.                  ^|
echo  ^|  Detayli log: data\logs\install.log                      ^|
echo  +----------------------------------------------------------+
goto DONE

:CANCELLED
echo.
echo  Kurulum iptal edildi.

:DONE
echo.
echo  Kapatmak icin bir tus...
pause >nul
endlocal
