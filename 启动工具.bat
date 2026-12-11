@echo off
chcp 65001 >nul
title SoundRoute - 音频路由
cd /d "%~dp0"

where python >nul 2>&1
if %errorlevel%==0 (
  python server.py %*
  goto done
)

where py >nul 2>&1
if %errorlevel%==0 (
  py -3 server.py %*
  goto done
)

echo.
echo [错误] 未找到 Python 3。请安装 Python 3.10 以上版本并勾选 "Add Python to PATH"。
echo.
pause

:done
