@echo off
rem Shared body for start_gui_admin.bat and start_cli_admin.bat.
rem Caller sets GAME_AUTO_LAUNCHER (its own path), GAME_AUTO_LAUNCH_MODE
rem (GUI/CLI) and GAME_AUTO_LAUNCH_MODULE (python -m target).

if not defined GAME_AUTO_LAUNCH_MODULE (
    echo [ERROR] _launcher_common.bat is an internal helper; run start_gui_admin.bat or start_cli_admin.bat instead.
    exit /b 2
)

chcp 65001 >nul

rem PACKAGE_DIR is the legacy name for the repo root; keep both equal.
for %%I in ("%~dp0..\..") do set "PACKAGE_DIR=%%~fI"
set "PROJECT_DIR=%PACKAGE_DIR%"
set "PYTHONPATH=%PACKAGE_DIR%\src;%PYTHONPATH%"
set "PYTHON_EXE=%PACKAGE_DIR%\.venv\Scripts\python.exe"

if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

cd /d "%PROJECT_DIR%"

if /I "%GAME_AUTO_DRY_RUN%"=="1" (
    echo MODE=%GAME_AUTO_LAUNCH_MODE%
    echo PACKAGE_DIR=%PACKAGE_DIR%
    echo PROJECT_DIR=%PROJECT_DIR%
    echo CWD=%CD%
    echo PYTHON_EXE=%PYTHON_EXE%
    echo COMMAND=%PYTHON_EXE% -m %GAME_AUTO_LAUNCH_MODULE%
    exit /b 0
)

rem Non-admin: relaunch this launcher elevated through UAC and return.
rem The path travels via env so spaces or single quotes cannot break PowerShell quoting.
net session >nul 2>&1
if not "%errorlevel%"=="0" (
    powershell -NoProfile -Command "Start-Process -FilePath $env:GAME_AUTO_LAUNCHER -Verb RunAs"
    exit /b 0
)

"%PYTHON_EXE%" -m %GAME_AUTO_LAUNCH_MODULE%
set "EXIT_CODE=%ERRORLEVEL%"

rem Pause only on failure so errors stay visible.
if not "%EXIT_CODE%"=="0" if not defined GAME_AUTO_NO_PAUSE pause
exit /b %EXIT_CODE%