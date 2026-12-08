@echo off
REM Install/update ScreenBridge on the R36S from Windows.
REM Usage: deploy.bat 192.168.1.50
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  set /p HOST=IP do R36S:
) else (
  set HOST=%~1
)
where py >nul 2>nul && (py -3 deploy_from_pc.py %HOST% %2 %3) || (python deploy_from_pc.py %HOST% %2 %3)
pause
endlocal
