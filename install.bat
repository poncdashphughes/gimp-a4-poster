@echo off
rem A4 Poster Print for GIMP 3 - Windows installer. Double-click to install.
rem To remove it: install.bat -Uninstall
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
