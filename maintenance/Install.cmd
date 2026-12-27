@echo off
setlocal DisableDelayedExpansion
if not "%~1"=="" exit /b 2
set "BRIDGE_CLICK=1"
"%~dp0Bridge.cmd" install
