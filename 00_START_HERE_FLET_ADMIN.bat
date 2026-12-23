@echo off
chcp 65001 >nul
echo [NOTE] Flet UI is unmaintained; this compatibility entry starts the QML GUI.
call "%~dp0scripts\launchers\start_gui_admin.bat" %*
exit /b %ERRORLEVEL%
