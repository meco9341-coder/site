@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo The project virtual environment was not found. Run start.bat first.
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0change_admin_password.py"
exit /b %errorlevel%
