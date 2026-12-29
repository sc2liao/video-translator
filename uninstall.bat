@echo off
rem Uninstall video-translator. Double-click this file.
rem Lists everything setup installed (shortcut, models, Ollama, ffmpeg, .venv ...) and asks
rem before removing each one. Your videos and translations are not touched.
rem Options:  uninstall.bat --dry-run   (only show)   --yes   (suggested answers)   --all
setlocal
cd /d "%~dp0"

call :findpy
if not defined PY (
    echo Python 3.10+ not found, so the uninstaller cannot run.
    echo Remove Ollama and FFmpeg in Settings ^> Apps, then delete this folder.
    goto :end
)

"%PY%" uninstall.py %*
if errorlevel 3 if not errorlevel 4 (
    echo === Uninstalling Python 3.12
    winget uninstall --id Python.Python.3.12 -e --silent --accept-source-agreements
)

:end
echo.
pause
exit /b

:findpy
rem Use the system Python, not .venv (the uninstaller removes .venv).
for %%C in ("py -3" "python") do (
    if not defined PY (
        %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && (
            for /f "delims=" %%P in ('%%~C -c "import sys; print(sys.executable)"') do set "PY=%%P"
        )
    )
)
exit /b
