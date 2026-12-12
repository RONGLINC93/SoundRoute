@echo off
title SoundRoute Pull
cd /d "%~dp0"

where py >nul 2>&1
if %errorlevel%==0 (
  py -3 "%~dp0pull.py" %*
  goto done
)

where python >nul 2>&1
if %errorlevel%==0 (
  python "%~dp0pull.py" %*
  goto done
)

echo.
echo [ERROR] Python 3 not found. Install Python 3 and add it to PATH.
echo.
pause

:done
