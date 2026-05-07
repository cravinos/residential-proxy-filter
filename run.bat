@echo off
REM Residential Proxy Filter - Windows launcher
REM Usage: run.bat proxies.txt [extra args...]

setlocal

where python >nul 2>nul
if errorlevel 1 (
    echo Python is not installed or not in PATH.
    echo Install Python 3.9+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".installed" (
    echo Installing dependencies...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Failed to install dependencies.
        pause
        exit /b 1
    )
    type nul > .installed
)

if "%~1"=="" (
    echo Usage: run.bat ^<proxies.txt^> [options]
    echo.
    python proxy_filter.py --help
    exit /b 1
)

python proxy_filter.py %*
endlocal
