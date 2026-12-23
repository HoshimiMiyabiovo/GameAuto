@echo off
setlocal EnableExtensions

for %%I in ("%~dp0..\..") do set "PROJECT_DIR=%%~fI"
set "PACKAGE_DIR=%PROJECT_DIR%"

if /I "%GAME_AUTO_DRY_RUN%"=="1" (
    echo MODE=OPEN_PROJECT_HOME
    echo PACKAGE_DIR=%PACKAGE_DIR%
    echo PROJECT_DIR=%PROJECT_DIR%
    echo OPEN_DIR=%PROJECT_DIR%
    exit /b 0
)

start "" explorer.exe "%PROJECT_DIR%"
