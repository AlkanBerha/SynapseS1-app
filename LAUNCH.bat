@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions

rem -- Ilk kurulum kontrolu: sistem araclari eksikse kurulumu oner --
set "NEEDINSTALL="
where docker >nul 2>&1 || set "NEEDINSTALL=1"
where npm    >nul 2>&1 || set "NEEDINSTALL=1"
where python >nul 2>&1 || set "NEEDINSTALL=1"
if not defined NEEDINSTALL goto MENU

cls
echo.
echo  +==============================================================+
echo  ^|  ILK KURULUM GEREKLI GORUNUYOR                               ^|
echo  ^|  Docker, Node.js veya Python bu bilgisayarda bulunamadi.    ^|
echo  +==============================================================+
echo.
set /p "FIRSTRUN=  Otomatik kurulum baslatilsin mi? [E] Evet / [H] Menuye devam: "
if /i "%FIRSTRUN%"=="E" (
    powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0install_synapses1.ps1"
    echo.
    echo  Devam etmek icin bir tus...
    pause >nul
)

:MENU
cls
echo.
echo  +==============================================================+
echo  ^|                                                              ^|
echo  ^|           SynapseS1  --  Text-to-3D  Yerel AI              ^|
echo  ^|        TRELLIS  +  FastAPI  +  React  (Tamamen Offline)     ^|
echo  ^|                                                              ^|
echo  +==============================================================+
echo.
echo    [1]  Basla           Kur + Calistir  (ilk kez veya normal)
echo    [2]  Hizli Basla     Kurulum atla, servisleri hemen ac
echo    [3]  Tarayici Modu   Electron yerine http://127.0.0.1:5173
echo    [4]  Sistem Tanisi   Servisleri kontrol et, hatalari bul
echo    [5]  Loglari Goster  Son hata ve bilgi loglarini goruntuler
echo    [6]  Durdur          Tum servisleri kapat (backend+sidecar)
echo    [7]  Yeniden Derle   Docker imajini sifirdan olustur
echo    [8]  Cikis
echo    [9]  Ilk Kurulum     Yeni bilgisayar icin tum gereksinimleri kur
echo.
echo  ---------------------------------------------------------------
set /p "CHOICE=  Seciminiz [1-9]: "

if "%CHOICE%"=="1" goto NORMAL
if "%CHOICE%"=="2" goto SKIP
if "%CHOICE%"=="3" goto BROWSER
if "%CHOICE%"=="4" goto DIAG
if "%CHOICE%"=="5" goto LOGS
if "%CHOICE%"=="6" goto STOP
if "%CHOICE%"=="7" goto REBUILD
if "%CHOICE%"=="8" goto END
if "%CHOICE%"=="9" goto INSTALL

echo.
echo  Gecersiz secim. Tekrar dene.
timeout /t 2 >nul
goto MENU

:NORMAL
cls
echo.
echo  [BASLATILIYOR] Normal baslama -- gerekirse kuruyor, sonra aciliyor...
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0launch_synapses1.ps1"
goto DONE

:SKIP
cls
echo.
echo  [HIZLI] Kurulum atlaniyor, direkt servisler aciliyor...
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0launch_synapses1.ps1" -SkipDeps
goto DONE

:BROWSER
cls
echo.
echo  [TARAYICI] Electron yerine tarayici modunda aciliyor...
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0launch_synapses1.ps1" -BrowserMode
goto DONE

:DIAG
cls
echo.
echo  [TANI] Sistem bilesenlerini kontrol ediyor...
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0launch_synapses1.ps1" -Diag
echo.
echo  Tani tamamlandi. Devam etmek icin bir tus...
pause >nul
goto MENU

:LOGS
cls
echo.
echo  [LOGLAR] Son loglar gosteriliyor...
echo.
if exist "%~dp0logs_view.ps1" (
    powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0logs_view.ps1"
) else (
    echo  logs_view.ps1 bulunamadi.
    echo  Log dizini: %~dp0data\logs\
    echo.
    if exist "%~dp0data\logs\" (
        dir "%~dp0data\logs\" /B /O-D
    )
)
echo.
echo  Geri donmek icin bir tus...
pause >nul
goto MENU

:STOP
cls
echo.
echo  [DURDUR] Tum servisler kapatiliyor...
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0stop_synapses1.ps1"
echo.
echo  Devam etmek icin bir tus...
pause >nul
goto MENU

:REBUILD
cls
echo.
echo  [YENIDEN DERLE] Docker imaji sifirdan olusturuluyor...
echo  Bu islem 10-30 dakika surebilir.
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0launch_synapses1.ps1" -ForceRebuild
goto DONE

:INSTALL
cls
echo.
echo  [ILK KURULUM] Tum sistem gereksinimleri kontrol edilip kuruluyor...
echo.
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0install_synapses1.ps1"
echo.
echo  Devam etmek icin bir tus...
pause >nul
goto MENU

:DONE
echo.
if errorlevel 1 (
    echo  +----------------------------------------------------------+
    echo  ^|  HATA olustu. Yukaridaki ciktilari kontrol edin.        ^|
    echo  ^|  Loglar icin LAUNCH.bat menusu [5] secenegini kullanin. ^|
    echo  +----------------------------------------------------------+
    echo.
    echo  30 saniye sonra menu acilacak...
    timeout /t 30 >nul
) else (
    echo  Uygulama kapatildiginda bu pencere kapanir.
    echo  Geri donmek icin bir tus...
    pause >nul
)
goto MENU

:END
endlocal
