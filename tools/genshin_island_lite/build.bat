@echo off
setlocal
cd /d "%~dp0"

set "OUT_DLL=GameAutoIslandLite.dll"
set "MH_C=minhook\src\buffer.c minhook\src\hook.c minhook\src\trampoline.c minhook\src\hde\hde64.c"

if exist "..\..\.temp\w64\w64devkit\bin\gcc.exe" (
    set "PATH=%CD%\..\..\.temp\w64\w64devkit\bin;%PATH%"
)

where x86_64-w64-mingw32-g++ >nul 2>nul
if %ERRORLEVEL%==0 goto :build_cross

where g++ >nul 2>nul
if %ERRORLEVEL%==0 goto :build_gnu

where cl >nul 2>nul
if %ERRORLEVEL%==0 goto :build_msvc

echo [ERROR] No C++ compiler found (install mingw-w64 / w64devkit or VS Build Tools).
exit /b 2

:build_cross
x86_64-w64-mingw32-gcc -c -O2 -Iminhook\include minhook\src\buffer.c -o buffer.o || exit /b 1
x86_64-w64-mingw32-gcc -c -O2 -Iminhook\include minhook\src\hook.c -o hook.o || exit /b 1
x86_64-w64-mingw32-gcc -c -O2 -Iminhook\include minhook\src\trampoline.c -o trampoline.o || exit /b 1
x86_64-w64-mingw32-gcc -c -O2 -Iminhook\include minhook\src\hde\hde64.c -o hde64.o || exit /b 1
x86_64-w64-mingw32-g++ -shared -O2 -std=c++17 -static-libgcc -static-libstdc++ -Wall -Wextra -Iminhook\include -o "%OUT_DLL%" island_lite.cpp buffer.o hook.o trampoline.o hde64.o -luser32 -lkernel32 -lpsapi
set "RC=%ERRORLEVEL%"
del /q buffer.o hook.o trampoline.o hde64.o 2>nul
if not "%RC%"=="0" exit /b %RC%
echo [OK] Built %OUT_DLL% with x86_64-w64-mingw32-g++
exit /b 0

:build_gnu
gcc -c -O2 -Iminhook\include minhook\src\buffer.c -o buffer.o || exit /b 1
gcc -c -O2 -Iminhook\include minhook\src\hook.c -o hook.o || exit /b 1
gcc -c -O2 -Iminhook\include minhook\src\trampoline.c -o trampoline.o || exit /b 1
gcc -c -O2 -Iminhook\include minhook\src\hde\hde64.c -o hde64.o || exit /b 1
g++ -shared -O2 -std=c++17 -static-libgcc -static-libstdc++ -Wall -Wextra -Iminhook\include -o "%OUT_DLL%" island_lite.cpp buffer.o hook.o trampoline.o hde64.o -luser32 -lkernel32 -lpsapi
set "RC=%ERRORLEVEL%"
del /q buffer.o hook.o trampoline.o hde64.o 2>nul
if not "%RC%"=="0" exit /b %RC%
echo [OK] Built %OUT_DLL% with g++
exit /b 0

:build_msvc
cl /nologo /O2 /LD /std:c++17 /MT /Iminhook\include island_lite.cpp %MH_C% user32.lib kernel32.lib psapi.lib /Fe:"%OUT_DLL%" || exit /b 1
del /q *.obj *.exp *.lib 2>nul
echo [OK] Built %OUT_DLL% with MSVC cl
exit /b 0
