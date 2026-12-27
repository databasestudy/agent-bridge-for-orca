@echo off
setlocal DisableDelayedExpansion
set "OBM_DEMO=1"
call "%~dp0Bridge.cmd"
exit /b %ERRORLEVEL%
