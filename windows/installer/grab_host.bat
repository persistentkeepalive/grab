@echo off
rem Chrome/Firefox start this; it runs the helper with the Python that Grab-Setup.exe ships
"%~dp0python\python.exe" "%~dp0grab_host.py" %*
