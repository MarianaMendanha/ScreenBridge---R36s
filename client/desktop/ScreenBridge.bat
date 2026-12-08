@echo off
REM ScreenBridge for Windows - double-click to start.
REM Needs Python 3.9+ (https://www.python.org/downloads/ - tick "Add python.exe to PATH")
REM or the Windows "py" launcher. No pip packages are required.
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 screenbridge_desktop.py %*
  goto :end
)
where python >nul 2>nul
if %errorlevel%==0 (
  python screenbridge_desktop.py %*
  goto :end
)
echo.
echo  Python 3 nao foi encontrado.
echo  Instale em https://www.python.org/downloads/ (marque "Add python.exe to PATH")
echo  ou pela Microsoft Store, e execute este arquivo novamente.
echo.
pause
:end
endlocal
