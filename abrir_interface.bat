@echo off
set "BASE_DIR=%~dp0"
call "%BASE_DIR%run.bat" --gui
if errorlevel 1 pause
