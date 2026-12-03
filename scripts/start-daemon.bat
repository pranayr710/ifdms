@echo off
title DayForge daemon
color 0A

echo.
echo  =====================================================
echo   DayForge daemon
echo  =====================================================
echo.

cd /d "%~dp0..\daemon"

if exist "venv\Scripts\activate.bat" (
    call venv\Scripts\activate.bat
) else (
    echo  [WARN] venv not found. Using system Python.
    echo.
)

echo  [1] Starting backend daemon + dashboard on http://127.0.0.1:5000
start "DayForge daemon" cmd /k "python main.py"

:: Delay for 3 seconds using ping as a fallback for timeout
ping 127.0.0.1 -n 4 >nul

echo  [2] Starting PyQt6 HUD overlay...
python ui_app.py

echo.
echo  DayForge daemon stopped.
pause
