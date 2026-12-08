@echo off
setlocal
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul 2>nul || exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
if not exist build\tolk mkdir build\tolk

rem Tolk (third_party\tolk, github.com/dkager/tolk), 64-bit, without the Java bridge.
if not exist build\Tolk.dll (
  pushd third_party\tolk\src
  rc /nologo /fo ..\..\..\build\tolk\Tolk.res Tolk.rc >..\..\..\build\tolk-compile.log 2>&1
  cl /nologo /O2 /EHsc /LD /Gw /W3 /MT /D_EXPORTING /DUNICODE /D_UNICODE Tolk.cpp ScreenReaderDriverJAWS.cpp ScreenReaderDriverNVDA.cpp ScreenReaderDriverSA.cpp ScreenReaderDriverSNova.cpp ScreenReaderDriverWE.cpp ScreenReaderDriverZT.cpp ScreenReaderDriverSAPI.cpp fsapi.c wineyes.c zt.c ..\..\..\build\tolk\Tolk.res /Fo..\..\..\build\tolk\ /Fe..\..\..\build\Tolk.dll /link /IMPLIB:..\..\..\build\Tolk.lib User32.Lib Ole32.Lib OleAut32.Lib >>..\..\..\build\tolk-compile.log 2>&1
  popd
  if not exist build\Tolk.dll (type build\tolk-compile.log & exit /b 1)
  echo Built build\Tolk.dll
)

cl /nologo /std:c++17 /EHa /O2 /MT /W3 /DUNICODE /D_UNICODE /LD /Ithird_party\tolk\src src\wc3access.cpp src\ingame.cpp /Fobuild\ /Febuild\winmm.dll /link user32.lib winhttp.lib ole32.lib /IMPLIB:build\winmm.lib >build\compile.log 2>&1
if errorlevel 1 (type build\compile.log & exit /b 1)
echo Built build\winmm.dll
