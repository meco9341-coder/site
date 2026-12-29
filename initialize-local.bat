@echo off
setlocal
call "%~dp0start.bat" --initialize
exit /b %errorlevel%
