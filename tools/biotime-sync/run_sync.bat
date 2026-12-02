@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (python biotime_sync.py >> sync.log 2>&1) else (py biotime_sync.py >> sync.log 2>&1)
