@echo off
"%~dp0runtime\python.exe" "%~dp0app\bench.py" %*
exit /b %errorlevel%
