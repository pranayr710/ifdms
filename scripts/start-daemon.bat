@echo off
title DayForge daemon
color 0A

echo.
echo  =====================================================
echo   DayForge daemon
echo  =====================================================
echo   Stop it with Ctrl+C, by closing this window, or with
echo   the Stop DayForge button on http://127.0.0.1:5000
echo   Every way unblocks sites and apps before exiting.
echo   Optional floating HUD: scripts\start-hud.bat
echo  =====================================================
echo.

cd /d "%~dp0..\daemon"

if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
) else if exist "venv\Scripts\activate.bat" (
    call venv\Scripts\activate.bat
) else (
    echo  [WARN] venv not found. Using system Python.
    echo.
)

python main.py

echo.
echo  DayForge daemon stopped.
pause
