@echo off
rem Investor'u baslatir ve tarayicida acar. Kapatmak icin bu pencereyi kapat.
chcp 65001 >nul
title Investor
cd /d "%~dp0"
set PORT=8501
set URL=http://localhost:%PORT%

rem Zaten calisiyorsa yalnizca tarayiciyi ac
netstat -ano | findstr /r /c:":%PORT% .*LISTENING" >nul
if %errorlevel%==0 (
    echo Investor zaten calisiyor, tarayici aciliyor: %URL%
    start "" "%URL%"
    timeout /t 3 >nul
    exit /b 0
)

if not exist ".venv\Scripts\streamlit.exe" (
    echo Sanal ortam bulunamadi: .venv
    echo Kurulum icin README.md dosyasindaki "Kurulum" bolumune bak.
    pause
    exit /b 1
)

rem Sunucu hazir olunca tarayiciyi ac (en fazla 60 sn bekler)
start "" /b powershell -NoProfile -WindowStyle Hidden -Command ^
  "for ($i = 0; $i -lt 60; $i++) { try { Invoke-WebRequest '%URL%/_stcore/health' -UseBasicParsing -TimeoutSec 2 | Out-Null; Start-Process '%URL%'; break } catch { Start-Sleep -Seconds 1 } }"

echo Investor baslatiliyor: %URL%
echo Uygulamayi kapatmak icin bu pencereyi kapat.
echo.
".venv\Scripts\streamlit.exe" run src\investor\app.py --server.headless true --server.port %PORT% --browser.gatherUsageStats false
if errorlevel 1 pause
