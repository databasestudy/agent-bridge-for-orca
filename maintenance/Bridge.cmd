@echo off
setlocal DisableDelayedExpansion
set "BRIDGE_WIZARD=%~dp0wizard.py"
set "BRIDGE_PY=%SystemRoot%\py.exe"
if not exist "%BRIDGE_PY%" set "BRIDGE_PY=%LocalAppData%\Programs\Python\Launcher\py.exe"
if not exist "%BRIDGE_PY%" (
    echo Python 3.12 and the Windows Python launcher are required.
    if "%~1"=="" pause
    if defined BRIDGE_CLICK pause
    exit /b 2
)
if not "%~1"=="" goto cli
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NoLogo -Command "$m = @(); if ($env:OBM_DEMO -eq '1') { $m = @('--rehearse') }; & $env:BRIDGE_PY -3.12 -I -S -B -X utf8 $env:BRIDGE_WIZARD @m; exit $LASTEXITCODE"
set "BRIDGE_RC=%ERRORLEVEL%"
:result
echo.
echo Exit code %BRIDGE_RC%
pause
exit /b %BRIDGE_RC%

:cli
set "BRIDGE_ACTION="
if not "%2"=="" goto usage
for %%A in (install status update repair rollback uninstall online-update online-rollback rehearse --help) do if "%~1"=="%%A" set "BRIDGE_ACTION=%%A"
if not defined BRIDGE_ACTION goto usage
"%BRIDGE_PY%" -3.12 -I -S -B -X utf8 "%~dp0cli.py" "%BRIDGE_ACTION%"
set "BRIDGE_RC=%ERRORLEVEL%"
if defined BRIDGE_CLICK goto result
exit /b %BRIDGE_RC%

:usage
echo Invalid arguments. Run Bridge.cmd --help.
exit /b 2
