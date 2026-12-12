"""Web 套壳窗口：用系统 Edge/Chrome 的 --app 模式加载原 Web 界面。

无地址栏、无标签页，外观是独立应用窗口；使用独立用户目录，不干扰日常浏览器。
仅依赖 Python 标准库。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
]


def find_browser() -> str | None:
    for path in _CANDIDATES:
        if path and Path(path).is_file():
            return path
    return None


def profile_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SoundRoute" / "webview-profile"


def launch(url: str, width: int = 1120, height: int = 860) -> subprocess.Popen:
    exe = find_browser()
    if not exe:
        raise RuntimeError("未找到 Edge 或 Chrome，无法打开套壳窗口；请用 --browser 改用浏览器")
    profile = profile_dir()
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--app={url}",
        f"--window-size={width},{height}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
    ]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=flags)


def _app_windows() -> list[int]:
    """找出所有套壳窗口句柄（标题精确匹配且为 Chromium 窗口类）。"""
    if sys.platform != "win32":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[int] = []

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value == "SoundRoute · 音频路由":
                    cls = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, cls, 256)
                    if cls.value == "Chrome_WidgetWin_1":
                        found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return found


def _app_window_open() -> bool:
    return bool(_app_windows())


def wait(proc: subprocess.Popen, url: str) -> None:
    """阻塞直到套壳窗口关闭。Chromium 启动器会立即退出，因此按窗口判断。"""
    deadline = time.time() + 15
    while time.time() < deadline:
        if _app_window_open():
            break
        if proc.poll() is not None and time.time() > deadline - 10:
            return
        time.sleep(0.2)
    while _app_window_open():
        time.sleep(0.5)


def show() -> bool:
    """若窗口已存在则置前显示并返回 True，否则返回 False。"""
    windows = _app_windows()
    if not windows:
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    SW_RESTORE = 9
    for hwnd in windows:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    return True


def close_window() -> None:
    """关闭套壳窗口（服务继续在托盘运行）。"""
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    WM_CLOSE = 0x0010
    for hwnd in _app_windows():
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
