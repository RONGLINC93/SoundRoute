"""Windows 系统托盘图标与菜单（仅依赖 Python 标准库 ctypes）。

菜单：显示窗口、右下角小窗开关、显示浏览器的地址子菜单、开机自启开关、重置管理密码、退出；双击托盘图标重新打开窗口。必须在主线程调用 show()，
因为它运行 Windows 消息循环；回调 on_exit 在另一个线程停止 HTTP 服务。
"""

from __future__ import annotations

import ctypes as C
import os
import struct
import sys
import webbrowser
import winreg
from ctypes import wintypes as W

user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32", use_last_error=True)
shell32 = C.WinDLL("shell32", use_last_error=True)

WM_NULL = 0x0000
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
WM_APP = 0x8000
WM_TRAYMSG = WM_APP + 1

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
MF_STRING, MF_CHECKED, MF_SEPARATOR, MF_POPUP = 0x0, 0x8, 0x800, 0x10
MF_DISABLED, MF_GRAYED = 0x2, 0x1
TPM_LEFTALIGN, TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0, 0x2, 0x100
PS_SOLID = 0
SM_CXSMICON, SM_CYSMICON = 49, 50
MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2, IDYES = 0x4, 0x30, 0x100, 6

ID_OPEN, ID_MINI, ID_AUTOSTART, ID_RESET_AUTH, ID_EXIT, ID_MUTE = 1001, 1002, 1003, 1004, 1005, 1006
BROWSER_CMD_BASE = 2000
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "SoundRoute"
CLASS_NAME = "SoundRouteTrayWindow"

LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class POINT(C.Structure):
    _fields_ = [("x", C.c_long), ("y", C.c_long)]


class RECT(C.Structure):
    _fields_ = [("left", C.c_long), ("top", C.c_long), ("right", C.c_long), ("bottom", C.c_long)]


class ICONINFO(C.Structure):
    _fields_ = [
        ("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD),
        ("hbmMask", W.HBITMAP), ("hbmColor", W.HBITMAP),
    ]


class NOTIFYICONDATAW(C.Structure):
    _fields_ = [
        ("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT),
        ("uFlags", W.UINT), ("uCallbackMessage", W.UINT), ("hIcon", W.HICON),
        ("szTip", W.WCHAR * 128), ("dwState", W.DWORD), ("dwStateMask", W.DWORD),
        ("szInfo", W.WCHAR * 256), ("uTimeout", W.UINT), ("szInfoTitle", W.WCHAR * 64),
        ("dwInfoFlags", W.DWORD), ("guidItem", C.c_byte * 16), ("hBalloonIcon", W.HICON),
    ]


class WNDCLASSW(C.Structure):
    _fields_ = [
        ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int),
        ("cbWndExtra", C.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
        ("hCursor", W.HCURSOR), ("hbrBackground", W.HBRUSH),
        ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR),
    ]


def _proto(func, argtypes, restype):
    func.argtypes = argtypes
    func.restype = restype


_proto(gdi32.CreateCompatibleDC, [W.HDC], W.HDC)
_proto(gdi32.CreateCompatibleBitmap, [W.HDC, C.c_int, C.c_int], W.HBITMAP)
_proto(gdi32.SelectObject, [W.HDC, W.HGDIOBJ], W.HGDIOBJ)
_proto(gdi32.CreateSolidBrush, [W.COLORREF], W.HBRUSH)
_proto(gdi32.CreatePen, [C.c_int, C.c_int, W.COLORREF], W.HPEN)
_proto(user32.FillRect, [W.HDC, C.POINTER(RECT), W.HBRUSH], C.c_int)
_proto(gdi32.Rectangle, [W.HDC, C.c_int, C.c_int, C.c_int, C.c_int], C.c_int)
_proto(gdi32.Polygon, [W.HDC, C.POINTER(POINT), C.c_int], C.c_int)
_proto(gdi32.Arc, [W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int], W.BOOL)
_proto(gdi32.CreateBitmap, [C.c_int, C.c_int, C.c_uint, C.c_uint, C.c_void_p], W.HBITMAP)
_proto(gdi32.DeleteObject, [W.HGDIOBJ], C.c_int)
_proto(gdi32.DeleteDC, [W.HDC], C.c_int)
kernel32 = C.WinDLL("kernel32", use_last_error=True)
_proto(kernel32.GetModuleHandleW, [W.LPCWSTR], W.HMODULE)
_proto(user32.IsWindow, [W.HWND], W.BOOL)
_proto(user32.GetDC, [W.HWND], W.HDC)
_proto(user32.ReleaseDC, [W.HWND, W.HDC], C.c_int)
_proto(user32.GetSystemMetrics, [C.c_int], C.c_int)
_proto(user32.CreateIconIndirect, [C.POINTER(ICONINFO)], W.HICON)
_proto(user32.CreateIconFromResourceEx,
       [C.POINTER(C.c_byte), W.DWORD, W.BOOL, W.DWORD, C.c_int, C.c_int, W.UINT], W.HICON)
_proto(user32.DestroyIcon, [W.HICON], W.BOOL)
_proto(user32.RegisterClassW, [C.POINTER(WNDCLASSW)], W.ATOM)
_proto(user32.CreateWindowExW, [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int,
                                C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p], W.HWND)
_proto(user32.DestroyWindow, [W.HWND], W.BOOL)
_proto(user32.DefWindowProcW, [W.HWND, W.UINT, W.WPARAM, W.LPARAM], LRESULT)
_proto(user32.GetMessageW, [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], C.c_int)
_proto(user32.TranslateMessage, [C.POINTER(W.MSG)], W.BOOL)
_proto(user32.DispatchMessageW, [C.POINTER(W.MSG)], LRESULT)
_proto(user32.PostQuitMessage, [C.c_int], None)
_proto(user32.PostMessageW, [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL)
_proto(user32.SetForegroundWindow, [W.HWND], W.BOOL)
_proto(user32.GetCursorPos, [C.POINTER(POINT)], W.BOOL)
_proto(user32.CreatePopupMenu, [], W.HMENU)
_proto(user32.AppendMenuW, [W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR], W.BOOL)
_proto(user32.TrackPopupMenuEx, [W.HMENU, W.UINT, C.c_int, C.c_int, W.HWND, C.c_void_p], C.c_int)
_proto(user32.DestroyMenu, [W.HMENU], W.BOOL)
_proto(user32.MessageBoxW, [W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT], C.c_int)
_proto(shell32.Shell_NotifyIconW, [W.DWORD, C.POINTER(NOTIFYICONDATAW)], W.BOOL)

_state: dict = {"url": "", "on_exit": None, "on_open": None, "on_toggle_mini": None, "on_reset_auth": None, "on_toggle_mute": None, "get_mute_state": None, "mini_mode": False, "browser_items": [], "hwnd": None, "nid": None, "icon_deleted": False, "icon_bitmaps": []}


def _filled_pixel(x: float, y: float) -> bool:
    # 左侧扬声器
    if 1 <= x <= 3 and 6 <= y <= 10:
        return True
    if 3 <= x <= 7:
        t = (x - 3) / 4
        if 6 - 2 * t <= y <= 10 + 2 * t:
            return True
    # 右侧麦克风
    if 10 <= x <= 13 and 3 <= y <= 9:
        if not (x in (10, 13) and y in (3, 9)):
            return True
    if 11 <= x <= 12 and 9 <= y <= 12:
        return True
    if 9 <= x <= 14 and 12 <= y <= 13:
        return True
    return False


def _icon_pixel(x: float, y: float) -> bool:
    """只保留实心图形的外边缘，形成空心描边图标。"""
    if not _filled_pixel(x, y):
        return False
    return (
        not _filled_pixel(x - 1, y) or not _filled_pixel(x + 1, y)
        or not _filled_pixel(x, y - 1) or not _filled_pixel(x, y + 1)
    )


def _icon_bits(w: int, h: int) -> bytes:
    """构造 32bpp BGRA 图标资源，背景 alpha=0，扬声器 alpha=255。"""
    xor = bytearray(w * h * 4)
    for py in range(h):
        y = (py + 0.5) * 16 / h
        for px in range(w):
            x = (px + 0.5) * 16 / w
            if _icon_pixel(x, y):
                idx = ((h - 1 - py) * w + px) * 4
                xor[idx:idx + 4] = b"\xff\xff\xff\xff"
    stride = ((w + 31) // 32) * 4
    and_mask = bytearray(stride * h)
    header = struct.pack(
        "<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
        len(xor) + len(and_mask), 0, 0, 0, 0,
    )
    return header + bytes(xor) + bytes(and_mask)


def _make_icon() -> W.HICON:
    """用带 alpha 的 32bpp 资源创建 Win10 风格透明底单色扬声器图标。"""
    w = user32.GetSystemMetrics(SM_CXSMICON) or 16
    h = user32.GetSystemMetrics(SM_CYSMICON) or w
    bits = _icon_bits(w, h)
    buf = (C.c_byte * len(bits)).from_buffer_copy(bits)
    return user32.CreateIconFromResourceEx(buf, len(bits), 1, 0x00030000, w, h, 0)


def _autostart_command() -> str:
    exe = sys.executable
    if getattr(sys, "frozen", False):
        return f'"{exe}" --browser --no-browser'
    pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pythonw):
        exe = pythonw
    script = os.path.abspath(sys.argv[0])
    return f'"{exe}" "{script}" --browser --no-browser'


def _is_autostart() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(value)
    except OSError:
        return False


def _is_mini() -> bool:
    return bool(_state.get("mini_mode", False))


def _is_muted() -> bool:
    callback = _state.get("get_mute_state")
    if callback:
        try:
            return bool(callback())
        except Exception:  # noqa: BLE001
            return False
    return False


def _set_autostart(enabled: bool) -> None:
    try:
        if enabled:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _autostart_command())
        else:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, APP_NAME)
    except OSError:
        pass


def _show_menu(hwnd: W.HWND, x: int, y: int) -> int:
    menu = user32.CreatePopupMenu()
    user32.AppendMenuW(menu, MF_STRING, ID_OPEN, "显示窗口")
    mini_flags = MF_STRING | (MF_CHECKED if _is_mini() else 0)
    user32.AppendMenuW(menu, mini_flags, ID_MINI, "右下角小窗")
    mute_flags = MF_STRING | (MF_CHECKED if _is_muted() else 0)
    user32.AppendMenuW(menu, mute_flags, ID_MUTE, "静音")

    browser_menu = user32.CreatePopupMenu()
    browser_items = _state.get("browser_items", [])
    if browser_items:
        for offset, (label, target) in enumerate(browser_items):
            flags = MF_STRING if target else MF_DISABLED | MF_GRAYED
            user32.AppendMenuW(browser_menu, flags, BROWSER_CMD_BASE + offset, label or "（未命名地址）")
    else:
        user32.AppendMenuW(browser_menu, MF_DISABLED | MF_GRAYED, 0, "浏览器地址（不可用）")
    user32.AppendMenuW(menu, MF_STRING | MF_POPUP, browser_menu, "显示浏览器")

    user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
    flags = MF_STRING | (MF_CHECKED if _is_autostart() else 0)
    user32.AppendMenuW(menu, flags, ID_AUTOSTART, "开机自启")
    user32.AppendMenuW(menu, MF_STRING, ID_RESET_AUTH, "重置管理密码")
    user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
    user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "退出")
    cmd = user32.TrackPopupMenuEx(menu, TPM_LEFTALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD, x, y, hwnd, None)
    user32.DestroyMenu(menu)
    return cmd


def _handle_command(cmd: int, hwnd: W.HWND) -> None:
    if cmd == ID_OPEN:
        callback = _state.get("on_open")
        if callback:
            callback()
        else:
            webbrowser.open(_state["url"])
    elif cmd == ID_MINI:
        callback = _state.get("on_toggle_mini")
        result = callback() if callback else None
        if result is not None:
            _state["mini_mode"] = bool(result)
    elif cmd == ID_MUTE:
        callback = _state.get("on_toggle_mute")
        if callback:
            callback()
    elif BROWSER_CMD_BASE <= cmd < BROWSER_CMD_BASE + len(_state.get("browser_items", [])):
        target = _state["browser_items"][cmd - BROWSER_CMD_BASE][1]
        if target:
            webbrowser.open(target)
    elif cmd == ID_AUTOSTART:
        _set_autostart(not _is_autostart())
    elif cmd == ID_RESET_AUTH:
        callback = _state.get("on_reset_auth")
        answer = user32.MessageBoxW(
            None,
            "确定要重置管理密码吗？\n\n当前登录会立即失效，远程访问需重新设置密码。",
            "重置管理密码",
            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
        )
        if answer == IDYES and callback:
            callback()
    elif cmd == ID_EXIT:
        callback = _state["on_exit"]
        if callback:
            callback()
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def _delete_tray_icon() -> None:
    """先删除托盘图标，再销毁隐藏窗口，避免留下幽灵图标。"""
    nid = _state.get("nid")
    if nid is None or _state.get("icon_deleted"):
        return
    _state["icon_deleted"] = True
    shell32.Shell_NotifyIconW(NIM_DELETE, C.byref(nid))


def request_exit() -> None:
    """从其他线程请求托盘退出（模拟点击「退出」菜单）。"""
    hwnd = _state.get("hwnd")
    if hwnd and user32.IsWindow(hwnd):
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


@WNDPROC
def _wnd_proc(hwnd: W.HWND, msg: W.UINT, wparam: W.WPARAM, lparam: W.LPARAM) -> LRESULT:
    if msg == WM_TRAYMSG:
        event = lparam & 0xFFFF
        if event == WM_RBUTTONUP:
            pt = POINT()
            user32.GetCursorPos(C.byref(pt))
            user32.SetForegroundWindow(hwnd)
            _handle_command(_show_menu(hwnd, pt.x, pt.y), hwnd)
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        elif event == WM_LBUTTONDBLCLK:
            _handle_command(ID_OPEN, hwnd)
        return 0
    if msg == WM_COMMAND:
        _handle_command(wparam & 0xFFFF, hwnd)
        return 0
    if msg == WM_CLOSE:
        _delete_tray_icon()
        user32.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def show(url: str, on_exit=None, on_open=None, on_toggle_mini=None, on_reset_auth=None,
         on_toggle_mute=None, get_mute_state=None, mini_mode: bool = False,
         browser_items: list[tuple[str, str]] | None = None) -> None:
    """创建托盘图标并运行消息循环，直到用户选择「退出」。"""
    if browser_items is None:
        host_port = url.split("//", 1)[-1].rstrip("/")
        browser_items = [(host_port, url)]
    _state.update(url=url, on_exit=on_exit, on_open=on_open, on_toggle_mini=on_toggle_mini,
                  on_reset_auth=on_reset_auth, on_toggle_mute=on_toggle_mute,
                  get_mute_state=get_mute_state, mini_mode=bool(mini_mode), browser_items=browser_items)

    wc = WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = _wnd_proc
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = CLASS_NAME
    if not user32.RegisterClassW(C.byref(wc)):
        if C.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            raise OSError(f"注册窗口类失败: {C.get_last_error()}")

    hwnd = user32.CreateWindowExW(0, CLASS_NAME, "SoundRoute", 0, 0, 0, 0, 0,
                                  W.HWND(-3), None, wc.hInstance, None)
    if not hwnd:
        raise OSError("创建托盘隐藏窗口失败")
    _state["hwnd"] = hwnd

    icon = _make_icon()
    nid = NOTIFYICONDATAW()
    nid.cbSize = C.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYMSG
    nid.hIcon = icon
    nid.szTip = "SoundRoute · 音频路由"
    if not shell32.Shell_NotifyIconW(NIM_ADD, C.byref(nid)):
        user32.DestroyWindow(hwnd)
        raise OSError("添加托盘图标失败")
    _state["nid"] = nid
    _state["icon_deleted"] = False

    try:
        msg = W.MSG()
        while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(C.byref(msg))
            user32.DispatchMessageW(C.byref(msg))
    finally:
        _delete_tray_icon()
        user32.DestroyIcon(icon)
        for bmp in _state["icon_bitmaps"]:
            gdi32.DeleteObject(bmp)
        _state["icon_bitmaps"].clear()
        if user32.IsWindow(hwnd):
            user32.DestroyWindow(hwnd)
