@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist config.json (echo config.json is missing. Copy it from the app: HR - Settings - Auto sync. & pause & exit /b 1)
schtasks /Create /SC MINUTE /MO 15 /TN "MAHAM-BioTime-Sync" /TR "\"%~dp0run_sync.bat\"" /F
echo.
echo Running first sync now...
call run_sync.bat
type sync.log
echo.
echo Done. Sync runs every 15 minutes while you are signed in to Windows.
pause
