@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 无控制台窗口启动：用 VBScript 调用 pythonw.exe
where python >nul 2>&1
if %errorlevel%==0 (
  start "" wscript.exe "%~dp0启动工具.vbs" %*
  goto done
)

echo.
echo [错误] 未找到 Python 3。请安装 Python 3.10 以上版本并勾选 "Add Python to PATH"。
echo.
pause

:done
