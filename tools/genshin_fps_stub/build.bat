@echo off
setlocal
cd /d "%~dp0"

set "OUT_DLL=GameAutoFpsStub.dll"
where x86_64-w64-mingw32-g++ >nul 2>nul
if %ERRORLEVEL%==0 (
    x86_64-w64-mingw32-g++ -shared -O2 -std=c++17 -static-libgcc -static-libstdc++ -Wall -Wextra -o "%OUT_DLL%" fps_stub.cpp -luser32 -lkernel32 -Wl,--kill-at
    if errorlevel 1 exit /b 1
    echo [OK] Built %OUT_DLL% with x86_64-w64-mingw32-g++
    exit /b 0
)

where g++ >nul 2>nul
if %ERRORLEVEL%==0 (
    g++ -shared -O2 -std=c++17 -static-libgcc -static-libstdc++ -Wall -Wextra -o "%OUT_DLL%" fps_stub.cpp -luser32 -lkernel32 -Wl,--kill-at
    if errorlevel 1 exit /b 1
    echo [OK] Built %OUT_DLL% with g++
    exit /b 0
)

where cl >nul 2>nul
if %ERRORLEVEL%==0 (
    cl /nologo /O2 /LD /std:c++17 /MT fps_stub.cpp user32.lib kernel32.lib /Fe:"%OUT_DLL%"
    if errorlevel 1 exit /b 1
    del /q fps_stub.obj fps_stub.exp fps_stub.lib 2>nul
    echo [OK] Built %OUT_DLL% with MSVC cl
    exit /b 0
)

echo [ERROR] No C++ compiler found (install mingw-w64 / w64devkit or VS Build Tools).
exit /b 2
