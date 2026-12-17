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

MINI_WIDTH = 380
MINI_HEIGHT = 800
NORMAL_WIDTH = 1120
NORMAL_HEIGHT = 860
_MINI_MARGIN = 8
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SW_RESTORE = 9
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SPI_GETWORKAREA = 0x0030


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG), ("top", wintypes.LONG),
        ("right", wintypes.LONG), ("bottom", wintypes.LONG),
    ]


_mini_state: dict[int, tuple[int, int, int, int]] = {}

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


def launch(url: str, width: int = NORMAL_WIDTH, height: int = NORMAL_HEIGHT,
           position: tuple[int, int] | None = None) -> subprocess.Popen:
    exe = find_browser()
    if not exe:
        raise RuntimeError("未找到 Edge 或 Chrome，无法打开套壳窗口；请用 --browser 改用浏览器")
    profile = profile_dir()
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--app={url}",
        f"--window-size={width},{height}",
    ]
    if position is not None:
        args.append(f"--window-position={position[0]},{position[1]}")
    args.extend([
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
    ])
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


def window_open() -> bool:
    return _app_window_open()


def _user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    user32.SystemParametersInfoW.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    return user32


def _work_area(user32) -> tuple[int, int, int, int]:
    rect = RECT()
    if user32.SystemParametersInfoW(
        SPI_GETWORKAREA, 0, ctypes.cast(ctypes.byref(rect), ctypes.c_void_p), 0
    ):
        return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def mini_position() -> tuple[int, int]:
    """返回小窗在右下角的初始位置。"""
    if sys.platform != "win32":
        return 0, 0
    left, top, right, bottom = _work_area(_user32())
    return (
        max(left, right - MINI_WIDTH - _MINI_MARGIN),
        max(top, bottom - MINI_HEIGHT - _MINI_MARGIN),
    )


def normal_rect() -> tuple[int, int, int, int]:
    """返回普通窗口矩形，按整个屏幕居中。"""
    if sys.platform != "win32":
        return 0, 0, NORMAL_WIDTH, NORMAL_HEIGHT
    user32 = _user32()
    screen_w = user32.GetSystemMetrics(0)
    screen_h = user32.GetSystemMetrics(1)
    width = min(NORMAL_WIDTH, screen_w - 20)
    height = min(NORMAL_HEIGHT, screen_h - 20)
    width = max(width, 320)
    height = max(height, 240)
    return (
        max(0, (screen_w - width) // 2),
        max(0, (screen_h - height) // 2),
        width, height,
    )


def normal_position() -> tuple[int, int]:
    """返回普通窗口在屏幕正中间的初始位置。"""
    x, y, _, _ = normal_rect()
    return x, y


def _cleanup_mini_state(user32) -> None:
    for hwnd in list(_mini_state):
        if not user32.IsWindow(hwnd):
            _mini_state.pop(hwnd, None)


def is_mini() -> bool:
    windows = _app_windows()
    if not windows:
        return False
    user32 = _user32()
    _cleanup_mini_state(user32)
    return all(hwnd in _mini_state for hwnd in windows)


def set_mini(enabled: bool, restore_rect: tuple[int, int, int, int] | None = None) -> bool:
    """把套壳窗口切到右下角小窗，或恢复原位置与大小。"""
    windows = _app_windows()
    if not windows:
        return False
    user32 = _user32()
    _cleanup_mini_state(user32)
    if enabled:
        left, top, right, bottom = _work_area(user32)
        x = max(left, right - MINI_WIDTH - _MINI_MARGIN)
        y = max(top, bottom - MINI_HEIGHT - _MINI_MARGIN)
        for hwnd in windows:
            if hwnd not in _mini_state:
                if restore_rect is not None:
                    _mini_state[hwnd] = restore_rect
                else:
                    rect = RECT()
                    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        _mini_state[hwnd] = (
                            rect.left, rect.top,
                            rect.right - rect.left, rect.bottom - rect.top,
                        )
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, MINI_WIDTH, MINI_HEIGHT,
                                SWP_NOACTIVATE | SWP_SHOWWINDOW)
    else:
        for hwnd in windows:
            rect = _mini_state.pop(hwnd, None)
            if rect:
                user32.SetWindowPos(hwnd, HWND_NOTOPMOST, *rect,
                                    SWP_NOACTIVATE | SWP_SHOWWINDOW)
    return True


def toggle_mini() -> bool:
    """切换小窗，返回切换后是否处于小窗状态。"""
    enabled = not is_mini()
    return set_mini(enabled) and enabled


def wait_for_window(timeout: float = 10, proc: subprocess.Popen | None = None) -> bool:
    """等待套壳窗口出现；Chromium 启动进程会立即退出，不能用它判断成功与否。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _app_window_open():
            return True
        time.sleep(0.2)
    return False


def wait_until_closed() -> None:
    while _app_window_open():
        time.sleep(0.5)


def wait(proc: subprocess.Popen, url: str) -> None:
    """阻塞直到套壳窗口关闭。Chromium 启动器会立即退出，因此按窗口判断。"""
    if wait_for_window(15, proc):
        wait_until_closed()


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
