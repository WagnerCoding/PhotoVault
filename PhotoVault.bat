@echo off
title PhotoVault
cd /d "%~dp0"

:: Override these if you want data stored elsewhere
set DATA_DIR=%~dp0data
set PHOTOS_DIR=%~dp0photos
set THUMBS_DIR=%~dp0thumbnails

.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 9190