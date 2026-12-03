@echo off
:: Optional floating HUD (score, label, nudges). Start the daemon first.
:: It closes by itself when the daemon stops.
cd /d "%~dp0..\daemon"
if exist ".venv\Scripts\activate.bat" (call .venv\Scripts\activate.bat) else if exist "venv\Scripts\activate.bat" (call venv\Scripts\activate.bat)
start "DayForge HUD" pythonw ui_app.py
