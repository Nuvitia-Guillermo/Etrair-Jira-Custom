@echo off
echo Starting the full Jira to Codebeamer TEST sync...
set "sync_shell=powershell.exe"
where.exe pwsh.exe >nul 2>nul
if not errorlevel 1 set "sync_shell=pwsh.exe"
%sync_shell% -NoProfile -File "%~dp0Test-Pilot.ps1" -FullSync
set "sync_exit=%ERRORLEVEL%"
if "%sync_exit%"=="0" echo Sync completed.
if "%sync_exit%"=="2" echo Sync completed with warnings. See the run report.
if not "%sync_exit%"=="0" if not "%sync_exit%"=="2" echo Sync encountered an error. See the output above.
pause
exit /b %sync_exit%
