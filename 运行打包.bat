@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_onefile.ps1"
if errorlevel 1 goto failed
echo.
echo Build completed.
pause
exit /b 0
:failed
echo.
echo Build failed. Read the PowerShell error above.
pause
exit /b 1
