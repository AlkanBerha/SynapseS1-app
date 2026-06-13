@echo off
setlocal EnableDelayedExpansion
pushd "%~dp0"
echo ========================================================
echo   SynapseS1 OFFLINE MODE
echo ========================================================
echo.
setx TRANSFORMERS_OFFLINE 1 >nul
setx HF_HUB_OFFLINE 1 >nul
echo [OK] Offline mode acildi. Yeni terminal/acilis gerektirir.
pause
popd
