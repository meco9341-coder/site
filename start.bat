@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
if exist "%PYTHON_EXE%" goto venv_ready

set "BOOTSTRAP_PYTHON="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "BOOTSTRAP_PYTHON=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined BOOTSTRAP_PYTHON if exist "C:\Python312\python.exe" set "BOOTSTRAP_PYTHON=C:\Python312\python.exe"
if defined BOOTSTRAP_PYTHON goto create_venv

where py >nul 2>nul
if not errorlevel 1 goto create_venv_with_launcher

where python >nul 2>nul
if not errorlevel 1 (
    python -m venv "%~dp0.venv"
    if errorlevel 1 goto failed
    goto venv_ready
)
echo Python 3.12 was not found. Install Python and run start.bat again.
exit /b 1

:create_venv
"%BOOTSTRAP_PYTHON%" -m venv "%~dp0.venv"
if errorlevel 1 goto failed
goto venv_ready

:create_venv_with_launcher
py -3.12 -m venv "%~dp0.venv"
if errorlevel 1 goto failed
goto venv_ready

:venv_ready
"%PYTHON_EXE%" -m pip install --disable-pip-version-check -r "%~dp0requirements.txt"
if errorlevel 1 goto failed
if /I "%~1"=="--initialize" goto initialize_database
if not "%~1"=="" (
    echo Unknown option: %~1
    exit /b 2
)
"%PYTHON_EXE%" "%~dp0local_server.py"
exit /b %errorlevel%

:initialize_database
"%PYTHON_EXE%" "%~dp0local_server.py" --initialize
exit /b %errorlevel%

:failed
echo Startup failed. See the message above and try again.
exit /b 1
