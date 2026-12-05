@echo off
setlocal
if "%~2"=="" (
  echo Usage: build.cmd QT_ROOT OPENRGB_SOURCE
  exit /b 2
)
set "QT=%~f1"
set "ORG=%~f2"
pushd "%~dp0"
"%QT%\bin\moc.exe" -I"%QT%\include" -I"%QT%\include\QtCore" -I"%QT%\include\QtGui" -I"%QT%\include\QtWidgets" -I"%ORG%" -I"%ORG%\RGBController" -I"%ORG%\dependencies\json" m99_plugin.cpp -o m99_plugin.moc || exit /b 1
cl /nologo /std:c++17 /Zc:__cplusplus /permissive- /O2 /EHsc /MD /LD /DQT_NO_DEBUG /I"%QT%\include" /I"%QT%\include\QtCore" /I"%QT%\include\QtGui" /I"%QT%\include\QtWidgets" /I"%ORG%" /I"%ORG%\RGBController" /I"%ORG%\dependencies\json" m99_plugin.cpp /link /LIBPATH:"%QT%\lib" Qt6Core.lib Qt6Gui.lib Qt6Widgets.lib hid.lib setupapi.lib /OUT:M99DirectPWM.dll
set result=%errorlevel%
popd
exit /b %result%
