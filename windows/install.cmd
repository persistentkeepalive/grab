@echo off
rem Double-click to install Grab for your user. Extra options: -Edge -Brave
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
pause
