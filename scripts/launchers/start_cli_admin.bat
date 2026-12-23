@echo off
setlocal EnableExtensions
set "GAME_AUTO_LAUNCHER=%~f0"
set "GAME_AUTO_LAUNCH_MODE=CLI"
set "GAME_AUTO_LAUNCH_MODULE=game_auto.app.cli"
call "%~dp0_launcher_common.bat"
exit /b %ERRORLEVEL%