@echo off
chcp 65001 >nul
title SoundRoute - 拉取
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
echo [错误] 未找到 Python 3，请先安装并加入 PATH。
echo.
pause

:done
