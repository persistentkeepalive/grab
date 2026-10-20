@echo off
rem Double-click to remove Grab (asks before removing anything)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
pause
