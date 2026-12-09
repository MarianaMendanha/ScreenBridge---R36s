@echo off
rem Builds dist\ScreenBridge\ScreenBridge.exe and dist\ScreenBridge-<ver>-windows.zip (needs Python 3 from python.org)
cd /d "%~dp0\.."
python -m pip install --upgrade pyinstaller || goto :err
python tools\build_exe.py || goto :err
echo.
echo Pronto: dist\ScreenBridge\ScreenBridge.exe
pause
exit /b 0
:err
echo Falhou. Veja as mensagens acima.
pause
exit /b 1
