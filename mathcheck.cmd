@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
python "%SCRIPT_DIR%math-bouncer\scripts\mathcheck.py" %*
exit /b %ERRORLEVEL%
