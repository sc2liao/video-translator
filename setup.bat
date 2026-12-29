@echo off
rem One-click setup for video-translator. Double-click this file.
rem Makes sure Python exists (installs it with winget if not), then runs setup.py,
rem which installs Ollama, ffmpeg, the Python packages and the AI model.
rem Options are passed through, e.g.:  setup.bat --check   or   setup.bat --models qwen2.5:7b,qwen3:8b
setlocal
cd /d "%~dp0"

call :findpy
if not defined PY (
    echo Python 3.10+ not found. Installing Python 3.12 with winget ...
    winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
    rem Tell setup.py, so uninstall.bat knows this Python came from setup.
    set "VT_PYTHON_INSTALLED=1"
    rem winget does not refresh PATH in this window; try the default install location.
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    if not defined PY call :findpy
)
if not defined PY (
    echo.
    echo Could not find Python after installing. Close this window and run setup.bat again.
    goto :end
)

"%PY%" setup.py %*

:end
echo.
pause
exit /b

:findpy
rem Prefer the py launcher; skip the Microsoft Store "python" stub (it fails the version check).
for %%C in ("py -3" "python") do (
    if not defined PY (
        %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && (
            for /f "delims=" %%P in ('%%~C -c "import sys; print(sys.executable)"') do set "PY=%%P"
        )
    )
)
exit /b
