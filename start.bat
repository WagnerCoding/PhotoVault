@echo off
title PhotoVault
cd /d "%~dp0"

:: Set data directories relative to script location
if "%DATA_DIR%"=="" set DATA_DIR=%~dp0data
if "%PHOTOS_DIR%"=="" set PHOTOS_DIR=%~dp0photos
if "%THUMBS_DIR%"=="" set THUMBS_DIR=%~dp0thumbnails

:: Create venv if it doesn't exist
if not exist ".venv\Scripts\python.exe" (
    echo Setting up PhotoVault for the first time...
    echo Creating virtual environment...
    python -m venv .venv
    echo Installing dependencies...
    .venv\Scripts\pip.exe install -r requirements.txt
    echo.
    echo Setup complete! Starting PhotoVault...
    echo.
)

:: Run the server
.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 9190