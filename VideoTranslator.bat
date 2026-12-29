@echo off
rem Start the Video Translator app (no console window). Run setup.bat first on a new PC.
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Not set up yet. Double-click setup.bat first.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0gui.py"
