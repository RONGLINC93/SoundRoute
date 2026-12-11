"""Windows 音频输出路由核心模块（仅依赖 Python 标准库）。

提供：
  * 枚举所有活动输出设备
  * 枚举当前正在发声的应用程序会话
  * 按进程设置/读取/清除持久化输出设备（与 EarTrumpet / SoundSwitch 相同的系统策略接口）
  * 切换系统默认输出设备
  * 获取进程名与程序图标
"""

from __future__ import annotations

import ctypes as C
import hashlib
import queue
import struct
import threading
import time
import uuid
import zlib
from ctypes import wintypes as W

# ---------------------------------------------------------------------------
# COM 基础
# ---------------------------------------------------------------------------

ole32 = C.WinDLL("ole32", use_last_error=True)
combase = C.WinDLL("combase", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)
user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32", use_last_error=True)
shell32 = C.WinDLL("shell32", use_last_error=True)


class GUID(C.Structure):
    _fields_ = [
        ("Data1", C.c_ulong),
        ("Data2", C.c_ushort),
        ("Data3", C.c_ushort),
        ("Data4", C.c_ubyte * 8),
    ]

    def __init__(self, value: str | None = None):
        super().__init__()
        if value:
            raw = uuid.UUID(value).bytes_le
            C.memmove(C.byref(self), raw, 16)


def guid(value: str) -> GUID:
    return GUID(value)


CLSID_MMDEVICE_ENUMERATOR = guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDEVICE_ENUMERATOR = guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAUDIOSESSIONMANAGER2 = guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
IID_IAUDIOSESSIONCONTROL2 = guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
IID_IPOLICYCONFIG = guid("F8679F50-850A-41CF-9C72-430F290290C8")
CLSID_CPOLICYCONFIGCLIENT = guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9")
IID_POLICY_21H2 = guid("AB3D4648-E242-459F-B02F-541C70306324")
IID_POLICY_DOWNLEVEL = guid("2A59116D-6C4F-45E0-A74F-707E3FEF9258")
IID_ISIMPLEAUDIOVOLUME = guid("87CE5498-68D6-44E5-9215-6DA47EF883D8")
IID_IAUDIOENDPOINTVOLUME = guid("5CDF2C82-841E-4546-9722-0CF74078229A")

COINIT_APARTMENTTHREADED = 0x2
CLSCTX_ALL = 0x17

E_RENDER = 0
E_CAPTURE = 1
DEVICE_STATE_ACTIVE = 0x1
STGM_READ = 0
DIB_RGB_COLORS = 0

MMDEVAPI_TOKEN = r"\\?\SWD#MMDEVAPI#"
DEVINTERFACE_AUDIO_RENDER = "#{e6327cad-dcec-4949-ae8a-991e976a79d2}"
DEVINTERFACE_AUDIO_CAPTURE = "#{2eef81be-33fa-4800-9670-1cd474972c3f}"


class PROPERTYKEY(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]


class PROPVARIANT(C.Structure):
    _fields_ = [
        ("vt", C.c_ushort),
        ("r1", C.c_ushort),
        ("r2", C.c_ushort),
        ("r3", C.c_ushort),
        ("value", C.c_void_p),
    ]


PKEY_FRIENDLYNAME = PROPERTYKEY(guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)


def _config(*argtypes, restype=C.c_long):
    """给 ctypes 函数声明原型的小工具。"""
    def deco(fn):
        fn.argtypes = list(argtypes)
        fn.restype = restype
        return fn
    return deco


ole32.CoInitializeEx = _config(C.c_void_p, C.c_ulong)(ole32.CoInitializeEx)
ole32.CoUninitialize = _config()(ole32.CoUninitialize)
ole32.CoCreateInstance = _config(
    C.POINTER(GUID), C.c_void_p, C.c_ulong, C.POINTER(GUID), C.POINTER(C.c_void_p)
)(ole32.CoCreateInstance)
ole32.CoTaskMemFree = _config(C.c_void_p, restype=None)(ole32.CoTaskMemFree)
ole32.PropVariantClear = _config(C.POINTER(PROPVARIANT))(ole32.PropVariantClear)

combase.RoGetActivationFactory = _config(
    C.c_void_p, C.POINTER(GUID), C.POINTER(C.c_void_p)
)(combase.RoGetActivationFactory)
combase.WindowsCreateString = _config(
    C.c_wchar_p, C.c_uint32, C.POINTER(C.c_void_p)
)(combase.WindowsCreateString)
combase.WindowsDeleteString = _config(C.c_void_p, restype=None)(combase.WindowsDeleteString)
combase.WindowsGetStringRawBuffer = _config(
    C.c_void_p, C.POINTER(C.c_uint32), restype=C.c_wchar_p
)(combase.WindowsGetStringRawBuffer)

kernel32.OpenProcess = _config(W.DWORD, W.BOOL, W.DWORD, restype=W.HANDLE)(kernel32.OpenProcess)
kernel32.CloseHandle = _config(W.HANDLE, restype=W.BOOL)(kernel32.CloseHandle)
kernel32.QueryFullProcessImageNameW = _config(
    W.HANDLE, W.DWORD, C.c_wchar_p, C.POINTER(W.DWORD), restype=W.BOOL
)(kernel32.QueryFullProcessImageNameW)


def check(hr: int, what: str) -> int:
    if hr < 0:
        raise OSError(f"{what} failed: HRESULT 0x{hr & 0xFFFFFFFF:08X}")
    return hr


def com_call(ptr, index: int, restype=C.c_long, argtypes=(), *args):
    """按 vtable 序号调用 COM 方法。"""
    if not ptr:
        raise OSError("COM 指针为空")
    vtable = C.cast(C.c_void_p(C.cast(ptr, C.POINTER(C.c_void_p)).contents.value), C.POINTER(C.c_void_p))
    fn_addr = vtable[index]
    if not fn_addr:
        raise OSError(f"COM vtable[{index}] 为空")
    proto = C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)
    fn = C.cast(C.c_void_p(fn_addr), proto)
    return fn(ptr, *args)


def com_release(ptr) -> None:
    if ptr:
        try:
            com_call(ptr, 2, C.c_ulong, ())
        except Exception:
            pass


def com_query(ptr, iid: GUID):
    out = C.c_void_p()
    check(com_call(ptr, 0, C.c_long, (C.POINTER(GUID), C.POINTER(C.c_void_p)),
                   C.byref(iid), C.byref(out)), "QueryInterface")
    return out


def com_create(clsid: GUID, iid: GUID):
    out = C.c_void_p()
    check(ole32.CoCreateInstance(C.byref(clsid), None, CLSCTX_ALL,
                                 C.byref(iid), C.byref(out)), "CoCreateInstance")
    return out


def read_hstring(h) -> str:
    if not h:
        return ""
    return combase.WindowsGetStringRawBuffer(h, C.byref(C.c_uint32())) or ""


def make_hstring(text: str):
    h = C.c_void_p()
    check(combase.WindowsCreateString(text, len(text), C.byref(h)), "WindowsCreateString")
    return h


# ---------------------------------------------------------------------------
# 专用 COM 线程：所有 COM 对象都在同一个 STA 中创建/释放，避免跨线程单元问题
# ---------------------------------------------------------------------------

class _ComWorker:
    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self._started = threading.Event()

        def loop():
            ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
            self._started.set()
            while True:
                fn, box = self._queue.get()
                try:
                    box.put((True, fn()))
                except Exception as exc:  # noqa: BLE001 - 统一把异常抛回调用方
                    box.put((False, exc))
                finally:
                    self._queue.task_done()

        threading.Thread(target=loop, name="audio-com", daemon=True).start()
        self._started.wait(5)

    def run(self, fn):
        box: queue.Queue = queue.Queue()
        self._queue.put((fn, box))
        ok, value = box.get()
        if not ok:
            raise value
        return value


_com = _ComWorker()


def com(fn):
    """把函数放到专用 COM 线程执行。"""
    def wrapper(*args, **kwargs):
        return _com.run(lambda: fn(*args, **kwargs))
    wrapper.__name__ = getattr(fn, "__name__", "com_callable")
    return wrapper


# ---------------------------------------------------------------------------
# 设备与会话枚举
# ---------------------------------------------------------------------------

def _friendly_name(devptr) -> str:
    store = C.c_void_p()
    if com_call(devptr, 4, C.c_long, (C.c_int, C.POINTER(C.c_void_p)), STGM_READ, C.byref(store)) < 0:
        return ""
    try:
        pv = PROPVARIANT()
        key = PKEY_FRIENDLYNAME
        if com_call(store, 5, C.c_long, (C.POINTER(PROPERTYKEY), C.POINTER(PROPVARIANT)),
                    C.byref(key), C.byref(pv)) < 0:
            return ""
        name = C.wstring_at(pv.value) if pv.vt == 31 and pv.value else ""
        ole32.PropVariantClear(C.byref(pv))
        return name
    finally:
        com_release(store)


def _device_id(devptr) -> str:
    p = C.c_void_p()
    check(com_call(devptr, 5, C.c_long, (C.POINTER(C.c_void_p),), C.byref(p)), "GetId")
    try:
        return C.wstring_at(p.value) or ""
    finally:
        ole32.CoTaskMemFree(p)


def _endpoint_volume(devptr):
    """读取设备主音量（0~100）与静音状态。"""
    ep = C.c_void_p()
    hr = com_call(devptr, 3, C.c_long,
                  (C.POINTER(GUID), C.c_int, C.c_void_p, C.POINTER(C.c_void_p)),
                  C.byref(IID_IAUDIOENDPOINTVOLUME), CLSCTX_ALL, None, C.byref(ep))
    if hr < 0 or not ep:
        return 100, False
    try:
        level = C.c_float(1.0)
        com_call(ep, 9, C.c_long, (C.POINTER(C.c_float),), C.byref(level))
        mute = C.c_int(0)
        com_call(ep, 15, C.c_long, (C.POINTER(C.c_int),), C.byref(mute))
        return round(level.value * 100), bool(mute.value)
    except Exception:  # noqa: BLE001 - 接口不可用时退回默认值
        return 100, False
    finally:
        com_release(ep)


def _raw_devices(data_flow: int = E_RENDER):
    """返回活动音频端点；调用方负责释放 devptr。"""
    en = com_create(CLSID_MMDEVICE_ENUMERATOR, IID_IMMDEVICE_ENUMERATOR)
    devices = []
    try:
        # 系统默认（多媒体角色，通常最贴近"声音设置"里显示的那一个）
        default_id = ""
        defp = C.c_void_p()
        if com_call(en, 4, C.c_long, (C.c_int, C.c_int, C.POINTER(C.c_void_p)),
                    data_flow, 1, C.byref(defp)) >= 0 and defp:
            try:
                default_id = _device_id(defp)
            finally:
                com_release(defp)

        col = C.c_void_p()
        check(com_call(en, 3, C.c_long, (C.c_int, C.c_int, C.POINTER(C.c_void_p)),
                       data_flow, DEVICE_STATE_ACTIVE, C.byref(col)), "EnumAudioEndpoints")
        try:
            count = C.c_uint()
            com_call(col, 3, C.c_long, (C.POINTER(C.c_uint),), C.byref(count))
            for i in range(count.value):
                dev = C.c_void_p()
                if com_call(col, 4, C.c_long, (C.c_uint, C.POINTER(C.c_void_p)), i, C.byref(dev)) < 0:
                    continue
                vol, muted = _endpoint_volume(dev)
                devices.append({
                    "id": _device_id(dev),
                    "name": _friendly_name(dev) or "未知设备",
                    "default": _device_id(dev) == default_id,
                    "volume": vol,
                    "muted": muted,
                    "_ptr": dev,
                })
        finally:
            com_release(col)
    finally:
        com_release(en)
    devices.sort(key=lambda d: (not d["default"], d["name"].lower()))
    return devices


def _session_volume(ctl):
    """读取一个音频会话的音量（0~1）与静音状态。"""
    try:
        vol = com_query(ctl, IID_ISIMPLEAUDIOVOLUME)
    except OSError:
        return 1.0, False
    try:
        level = C.c_float(1.0)
        com_call(vol, 4, C.c_long, (C.POINTER(C.c_float),), C.byref(level))
        mute = C.c_int(0)
        com_call(vol, 6, C.c_long, (C.POINTER(C.c_int),), C.byref(mute))
        return round(level.value, 4), bool(mute.value)
    except Exception:  # noqa: BLE001 - 音量接口不可用时退回默认值
        return 1.0, False
    finally:
        com_release(vol)


def _raw_sessions(devices):
    """枚举给定端点上的音频会话，按 PID 聚合（输出/输入均适用）。"""
    sessions: dict[int, dict] = {}
    for dev in devices:
        mgr = C.c_void_p()
        hr = com_call(dev["_ptr"], 3, C.c_long,
                      (C.POINTER(GUID), C.c_int, C.c_void_p, C.POINTER(C.c_void_p)),
                      C.byref(IID_IAUDIOSESSIONMANAGER2), CLSCTX_ALL, None, C.byref(mgr))
        if hr < 0 or not mgr:
            continue
        try:
            enum = C.c_void_p()
            if com_call(mgr, 5, C.c_long, (C.POINTER(C.c_void_p),), C.byref(enum)) < 0:
                continue
            try:
                count = C.c_uint()
                com_call(enum, 3, C.c_long, (C.POINTER(C.c_uint),), C.byref(count))
                for i in range(count.value):
                    ctl = C.c_void_p()
                    if com_call(enum, 4, C.c_long, (C.c_uint, C.POINTER(C.c_void_p)),
                                i, C.byref(ctl)) < 0:
                        continue
                    try:
                        ctl2 = com_query(ctl, IID_IAUDIOSESSIONCONTROL2)
                        try:
                            pid = C.c_uint()
                            if com_call(ctl2, 14, C.c_long, (C.POINTER(C.c_uint),), C.byref(pid)) < 0:
                                continue
                            state = C.c_int()
                            com_call(ctl2, 3, C.c_long, (C.POINTER(C.c_int),), C.byref(state))
                            namep = C.c_void_p()
                            display = ""
                            if com_call(ctl2, 4, C.c_long, (C.POINTER(C.c_void_p),),
                                        C.byref(namep)) >= 0 and namep.value:
                                display = C.wstring_at(namep.value)
                                ole32.CoTaskMemFree(namep)
                            # IsSystemSoundsSession 返回 HRESULT：S_OK=系统声音, S_FALSE=普通应用
                            is_system = False
                            try:
                                is_system = com_call(ctl2, 15, C.c_long, ()) == 0
                            except Exception:
                                pass

                            key = int(pid.value)
                            volume, muted = _session_volume(ctl)
                            item = sessions.get(key)
                            if item is None:
                                item = {
                                    "pid": key,
                                    "display": display,
                                    "state": int(state.value),
                                    "devices": [],
                                    "system": is_system,
                                    "volume": volume,
                                    "muted": muted,
                                }
                                sessions[key] = item
                            else:
                                item["state"] = max(item["state"], int(state.value))
                                item["system"] = item["system"] or is_system
                            if dev["id"] not in item["devices"]:
                                item["devices"].append(dev["id"])
                        finally:
                            com_release(ctl2)
                    finally:
                        com_release(ctl)
            finally:
                com_release(enum)
        finally:
            com_release(mgr)
    return sessions


def _policy_factory():
    hclass = make_hstring("Windows.Media.Internal.AudioPolicyConfig")
    factory = C.c_void_p()
    try:
        for iid in (IID_POLICY_21H2, IID_POLICY_DOWNLEVEL):
            hr = combase.RoGetActivationFactory(hclass, C.byref(iid), C.byref(factory))
            if hr >= 0 and factory.value:
                return factory
        raise OSError("无法初始化 Windows.Media.Internal.AudioPolicyConfig")
    finally:
        combase.WindowsDeleteString(hclass)


_factory_cache = {}


def _factory():
    if "ptr" not in _factory_cache:
        _factory_cache["ptr"] = _policy_factory()
    return _factory_cache["ptr"]


def _strip_device_path(value: str) -> str:
    if not value:
        return ""
    if value.startswith(MMDEVAPI_TOKEN):
        value = value[len(MMDEVAPI_TOKEN):]
    if "#{" in value:
        value = value[:value.rfind("#{")]
    return value


def set_app_device(pid: int, endpoint_id: str | None, use_full_path: bool = True) -> dict:
    """给指定进程设置持久化的输出设备；endpoint_id=None 表示恢复系统默认。"""
    factory = _factory()
    target = ""
    if endpoint_id:
        target = (MMDEVAPI_TOKEN + endpoint_id + DEVINTERFACE_AUDIO_RENDER) if use_full_path else endpoint_id
    hdev = make_hstring(target) if target else C.c_void_p()
    try:
        results = {}
        for role in (0, 1, 2):  # eConsole / eMultimedia / eCommunications
            results[role] = com_call(factory, 25, C.c_long,
                                     (C.c_uint32, C.c_int, C.c_int, C.c_void_p),
                                     int(pid), E_RENDER, role, hdev)
        return results
    finally:
        if hdev:
            combase.WindowsDeleteString(hdev)


def set_app_device_with_fallback(pid: int, endpoint_id: str | None) -> dict:
    """先用 EarTrumpet 的完整设备路径；失败时回退到裸 endpoint id。"""
    result = set_app_device(pid, endpoint_id, use_full_path=True)
    if endpoint_id and all(hr < 0 for hr in result.values()):
        fallback = set_app_device(pid, endpoint_id, use_full_path=False)
        if all(hr >= 0 for hr in fallback.values()):
            return fallback
    return result


def get_app_device(pid: int) -> str:
    """读取进程持久化的输出设备 endpoint id；空字符串表示跟随系统默认。"""
    factory = _factory()
    h = C.c_void_p()
    hr = com_call(factory, 26, C.c_long,
                  (C.c_uint32, C.c_int, C.c_int, C.POINTER(C.c_void_p)),
                  int(pid), E_RENDER, 1, C.byref(h))
    if hr < 0 or not h:
        return ""
    try:
        return _strip_device_path(read_hstring(h))
    finally:
        combase.WindowsDeleteString(h)


def clear_all_app_devices() -> int:
    return com_call(_factory(), 27, C.c_long, ())


def set_system_default(endpoint_id: str) -> dict:
    pc = com_create(CLSID_CPOLICYCONFIGCLIENT, IID_IPOLICYCONFIG)
    try:
        results = {}
        for role in (0, 1, 2):
            results[role] = com_call(pc, 13, C.c_long,
                                     (C.c_wchar_p, C.c_int), endpoint_id, role)
        return results
    finally:
        com_release(pc)


# ---------------------------------------------------------------------------
# 进程名 / 图标
# ---------------------------------------------------------------------------

class ICONINFO(C.Structure):
    _fields_ = [
        ("fIcon", W.BOOL),
        ("xHotspot", W.DWORD),
        ("yHotspot", W.DWORD),
        ("hbmMask", C.c_void_p),
        ("hbmColor", C.c_void_p),
    ]


class BITMAP(C.Structure):
    _fields_ = [
        ("bmType", C.c_long),
        ("bmWidth", C.c_long),
        ("bmHeight", C.c_long),
        ("bmWidthBytes", C.c_long),
        ("bmPlanes", W.WORD),
        ("bmBitsPixel", W.WORD),
        ("bmBits", C.c_void_p),
    ]


class BITMAPINFOHEADER(C.Structure):
    _fields_ = [
        ("biSize", W.DWORD),
        ("biWidth", C.c_long),
        ("biHeight", C.c_long),
        ("biPlanes", W.WORD),
        ("biBitCount", W.WORD),
        ("biCompression", W.DWORD),
        ("biSizeImage", W.DWORD),
        ("biXPelsPerMeter", C.c_long),
        ("biYPelsPerMeter", C.c_long),
        ("biClrUsed", W.DWORD),
        ("biClrImportant", W.DWORD),
    ]


class BITMAPINFO(C.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", W.DWORD * 3)]


class SHFILEINFOW(C.Structure):
    _fields_ = [
        ("hIcon", C.c_void_p),
        ("iIcon", C.c_int),
        ("dwAttributes", W.DWORD),
        ("szDisplayName", C.c_wchar * 260),
        ("szTypeName", C.c_wchar * 80),
    ]


user32.GetIconInfo = _config(C.c_void_p, C.POINTER(ICONINFO), restype=W.BOOL)(user32.GetIconInfo)
user32.DestroyIcon = _config(C.c_void_p, restype=W.BOOL)(user32.DestroyIcon)
gdi32.GetObjectW = _config(C.c_void_p, C.c_int, C.c_void_p, restype=C.c_int)(gdi32.GetObjectW)
gdi32.CreateCompatibleDC = _config(C.c_void_p, restype=C.c_void_p)(gdi32.CreateCompatibleDC)
gdi32.DeleteDC = _config(C.c_void_p, restype=W.BOOL)(gdi32.DeleteDC)
gdi32.DeleteObject = _config(C.c_void_p, restype=W.BOOL)(gdi32.DeleteObject)
gdi32.GetDIBits = _config(
    C.c_void_p, C.c_void_p, C.c_uint, C.c_uint, C.c_void_p, C.c_void_p, C.c_uint, restype=C.c_int
)(gdi32.GetDIBits)
shell32.SHGetFileInfoW = _config(
    C.c_wchar_p, W.DWORD, C.POINTER(SHFILEINFOW), W.UINT, W.UINT, restype=C.c_void_p
)(shell32.SHGetFileInfoW)


class PROCESSENTRY32W(C.Structure):
    _fields_ = [
        ("dwSize", W.DWORD),
        ("cntUsage", W.DWORD),
        ("th32ProcessID", W.DWORD),
        ("th32DefaultHeapID", C.c_size_t),
        ("th32ModuleID", W.DWORD),
        ("cntThreads", W.DWORD),
        ("th32ParentProcessID", W.DWORD),
        ("pcPriClassBase", C.c_long),
        ("dwFlags", W.DWORD),
        ("szExeFile", C.c_wchar * 260),
    ]


kernel32.CreateToolhelp32Snapshot = _config(W.DWORD, W.DWORD, restype=W.HANDLE)(kernel32.CreateToolhelp32Snapshot)
kernel32.Process32FirstW = _config(W.HANDLE, C.POINTER(PROCESSENTRY32W), restype=W.BOOL)(kernel32.Process32FirstW)
kernel32.Process32NextW = _config(W.HANDLE, C.POINTER(PROCESSENTRY32W), restype=W.BOOL)(kernel32.Process32NextW)

_proc_cache: dict = {"ts": 0.0, "data": []}
_proc_lock = threading.Lock()


def list_processes(include_icon: bool = True) -> list[dict]:
    """列出当前运行中的进程（用于没有音频会话时手动指定输出设备）。"""
    with _proc_lock:
        if _proc_cache["data"] and time.time() - _proc_cache["ts"] < 3:
            return _proc_cache["data"]

        result = []
        snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if snap and snap != W.HANDLE(-1).value:
            try:
                entry = PROCESSENTRY32W()
                entry.dwSize = C.sizeof(entry)
                ok = kernel32.Process32FirstW(snap, C.byref(entry))
                while ok:
                    pid = int(entry.th32ProcessID)
                    name = entry.szExeFile
                    if pid and name:
                        path = process_path(pid)
                        result.append({
                            "pid": pid,
                            "name": name,
                            "exe": name.lower(),
                            "path": path,
                            "icon": icon_b64(path) if (include_icon and path) else "",
                            "color": avatar_color(name),
                        })
                    ok = kernel32.Process32NextW(snap, C.byref(entry))
            finally:
                kernel32.CloseHandle(snap)

        result.sort(key=lambda p: (p["name"].lower(), p["pid"]))
        _proc_cache["data"] = result if include_icon else _proc_cache["data"]
        _proc_cache["ts"] = time.time()
        return result


def process_path(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = C.create_unicode_buffer(32768)
        size = W.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, C.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def _png(width: int, height: int, rgba: bytes) -> str:
    raw = b"".join(b"\x00" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    out = b"\x89PNG\r\n\x1a\n"
    out += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    out += chunk(b"IDAT", zlib.compress(raw, 9))
    out += chunk(b"IEND", b"")
    import base64
    return "data:image/png;base64," + base64.b64encode(out).decode("ascii")


def _icon_from_path(path: str) -> str:
    info = SHFILEINFOW()
    shell32.SHGetFileInfoW(path, 0, C.byref(info), C.sizeof(info), 0x100 | 0x1)  # ICON | SMALLICON
    if not info.hIcon:
        return ""
    try:
        ii = ICONINFO()
        if not user32.GetIconInfo(info.hIcon, C.byref(ii)):
            return ""
        hbm = ii.hbmColor or ii.hbmMask
        if not hbm:
            return ""
        try:
            bm = BITMAP()
            if gdi32.GetObjectW(hbm, C.sizeof(bm), C.byref(bm)) <= 0:
                return ""
            w, h = int(bm.bmWidth), int(bm.bmHeight)
            if w <= 0 or h > 256 or w > 256:
                return ""
            bi = BITMAPINFO()
            bi.bmiHeader.biSize = C.sizeof(BITMAPINFOHEADER)
            bi.bmiHeader.biWidth = w
            bi.bmiHeader.biHeight = -h  # top-down
            bi.bmiHeader.biPlanes = 1
            bi.bmiHeader.biBitCount = 32
            bi.bmiHeader.biCompression = 0
            buf = C.create_string_buffer(w * h * 4)
            hdc = gdi32.CreateCompatibleDC(None)
            if not hdc:
                return ""
            try:
                if gdi32.GetDIBits(hdc, hbm, 0, h, buf, C.byref(bi), DIB_RGB_COLORS) <= 0:
                    return ""
            finally:
                gdi32.DeleteDC(hdc)
            data = bytearray(buf.raw[:w * h * 4])
            has_alpha = any(data[i + 3] for i in range(3, len(data), 4))
            for i in range(0, len(data), 4):
                data[i], data[i + 2] = data[i + 2], data[i]  # BGRA -> RGBA
                if not has_alpha:
                    data[i + 3] = 255
            return _png(w, h, bytes(data))
        finally:
            if ii.hbmColor:
                gdi32.DeleteObject(ii.hbmColor)
            if ii.hbmMask:
                gdi32.DeleteObject(ii.hbmMask)
    finally:
        user32.DestroyIcon(info.hIcon)


_icon_cache: dict[str, str] = {}


def icon_b64(path: str) -> str:
    if not path:
        return ""
    if path not in _icon_cache:
        try:
            _icon_cache[path] = _icon_from_path(path)
        except Exception:
            _icon_cache[path] = ""
    return _icon_cache[path]


def avatar_color(name: str) -> str:
    digest = hashlib.md5(name.encode("utf-8", "replace")).digest()
    hue = digest[0] * 360 // 256
    return f"hsl({hue} 62% 52%)"


# ---------------------------------------------------------------------------
# 高层 API
# ---------------------------------------------------------------------------

def snapshot() -> dict:
    """返回设备与当前发声应用的完整状态。"""
    def work():
        devices = _raw_devices()
        inputs = _raw_devices(E_CAPTURE)
        try:
            sessions = _raw_sessions(devices)
            input_sessions = _raw_sessions(inputs)
            device_map = {d["id"]: d["name"] for d in devices}
            out_sessions = []
            for pid, s in sessions.items():
                path = process_path(pid) if pid else ""
                name = s["display"] or (path.rsplit("\\", 1)[-1] if path else f"进程 {pid}")
                if pid == 0:
                    name = "系统声音"
                assigned = get_app_device(pid) if pid else ""
                out_sessions.append({
                    "pid": pid,
                    "name": name,
                    "exe": path.rsplit("\\", 1)[-1] if path else "",
                    "icon": icon_b64(path),
                    "color": avatar_color(name),
                    "state": s["state"],
                    "system": s["system"] or pid == 0,
                    "devices": [device_map.get(x, x) for x in s["devices"]],
                    "assigned": assigned,
                    "assigned_name": device_map.get(assigned, "") if assigned else "",
                    "volume": round(s.get("volume", 1.0) * 100),
                    "muted": bool(s.get("muted", False)),
                    "input_device": get_app_input(pid) if pid else "",
                })
            out_sessions.sort(key=lambda x: (x["name"].lower(), x["pid"]))
            out_devices = [{k: v for k, v in d.items() if k != "_ptr"} for d in devices]
            out_inputs = [{k: v for k, v in d.items() if k != "_ptr"} for d in inputs]
            out_input_sessions = [{
                "pid": pid,
                "volume": round(s.get("volume", 1.0) * 100),
                "muted": bool(s.get("muted", False)),
                "state": s.get("state", 0),
            } for pid, s in input_sessions.items()]
            return {
                "devices": out_devices, "input_devices": out_inputs,
                "sessions": out_sessions, "input_sessions": out_input_sessions,
            }
        finally:
            for d in devices + inputs:
                com_release(d["_ptr"])
    return com(work)()


@com
def api_route(pid: int, endpoint_id: str | None) -> dict:
    hrs = set_app_device_with_fallback(pid, endpoint_id)
    return {
        "ok": all(hr >= 0 for hr in hrs.values()),
        "hresults": {str(k): f"0x{v & 0xFFFFFFFF:08X}" for k, v in hrs.items()},
        "readback": get_app_device(pid),
    }


@com
def api_route_many(pids: list[int], endpoint_id: str | None) -> dict:
    ok = 0
    failed = []
    for pid in pids:
        try:
            hrs = set_app_device_with_fallback(pid, endpoint_id)
            if all(hr >= 0 for hr in hrs.values()):
                ok += 1
            else:
                failed.append({"pid": pid, "error": "策略接口调用失败"})
        except Exception as exc:  # noqa: BLE001
            failed.append({"pid": pid, "error": str(exc)})
    return {"ok": ok, "failed": failed}


@com
def api_route_many_input(pids: list[int], endpoint_id: str | None) -> dict:
    ok = 0
    failed = []
    for pid in pids:
        try:
            hrs = set_app_input(pid, endpoint_id)
            if endpoint_id and all(hr < 0 for hr in hrs.values()):
                fallback = set_app_input(pid, endpoint_id, use_full_path=False)
                if all(hr >= 0 for hr in fallback.values()):
                    hrs = fallback
            if all(hr >= 0 for hr in hrs.values()):
                ok += 1
            else:
                failed.append({"pid": pid, "error": "策略接口调用失败"})
        except Exception as exc:  # noqa: BLE001
            failed.append({"pid": pid, "error": str(exc)})
    return {"ok": ok, "failed": failed}


@com
def api_default(endpoint_id: str) -> dict:
    hrs = set_system_default(endpoint_id)
    return {
        "ok": all(hr >= 0 for hr in hrs.values()),
        "hresults": {str(k): f"0x{v & 0xFFFFFFFF:08X}" for k, v in hrs.items()},
    }


@com
def api_default_input(endpoint_id: str) -> dict:
    hrs = set_system_default(endpoint_id)
    return {
        "ok": all(hr >= 0 for hr in hrs.values()),
        "hresults": {str(k): f"0x{v & 0xFFFFFFFF:08X}" for k, v in hrs.items()},
    }


@com
def api_clear_all() -> dict:
    hr = clear_all_app_devices()
    return {"ok": hr >= 0, "hresult": f"0x{hr & 0xFFFFFFFF:08X}"}


def _set_volume_for_pid(pid: int, volume: float | None, muted: bool | None,
                        data_flow: int = E_RENDER) -> int:
    """设置指定进程在给定数据流上所有活动会话的音量/静音，返回受影响的会话数。"""
    devices = _raw_devices(data_flow)
    changed = 0
    try:
        for dev in devices:
            mgr = C.c_void_p()
            hr = com_call(dev["_ptr"], 3, C.c_long,
                          (C.POINTER(GUID), C.c_int, C.c_void_p, C.POINTER(C.c_void_p)),
                          C.byref(IID_IAUDIOSESSIONMANAGER2), CLSCTX_ALL, None, C.byref(mgr))
            if hr < 0 or not mgr:
                continue
            try:
                enum = C.c_void_p()
                if com_call(mgr, 5, C.c_long, (C.POINTER(C.c_void_p),), C.byref(enum)) < 0:
                    continue
                try:
                    count = C.c_uint()
                    com_call(enum, 3, C.c_long, (C.POINTER(C.c_uint),), C.byref(count))
                    for i in range(count.value):
                        ctl = C.c_void_p()
                        if com_call(enum, 4, C.c_long, (C.c_uint, C.POINTER(C.c_void_p)),
                                    i, C.byref(ctl)) < 0:
                            continue
                        try:
                            ctl2 = C.c_void_p()
                            if com_call(ctl, 0, C.c_long,
                                        (C.POINTER(GUID), C.POINTER(C.c_void_p)),
                                        C.byref(IID_IAUDIOSESSIONCONTROL2), C.byref(ctl2)) < 0 or not ctl2:
                                continue
                            try:
                                session_pid = C.c_uint()
                                if com_call(ctl2, 14, C.c_long,
                                            (C.POINTER(C.c_uint),), C.byref(session_pid)) < 0:
                                    continue
                                if int(session_pid.value) != pid:
                                    continue
                                try:
                                    vol = com_query(ctl, IID_ISIMPLEAUDIOVOLUME)
                                except OSError:
                                    continue
                                try:
                                    if volume is not None:
                                        com_call(vol, 3, C.c_long,
                                                 (C.c_float, C.c_void_p), C.c_float(volume), None)
                                    if muted is not None:
                                        com_call(vol, 5, C.c_long,
                                                 (C.c_int, C.c_void_p), C.c_int(int(bool(muted))), None)
                                finally:
                                    com_release(vol)
                                changed += 1
                            finally:
                                com_release(ctl2)
                        finally:
                            com_release(ctl)
                finally:
                    com_release(enum)
            finally:
                com_release(mgr)
    finally:
        for d in devices:
            com_release(d["_ptr"])
    return changed


@com
def api_volume(pid: int, volume: int | None = None, muted: bool | None = None) -> dict:
    """按进程设置播放音量（0~100）与静音；未指定的参数保持不变。"""
    level = None if volume is None else max(0.0, min(1.0, volume / 100.0))
    count = _set_volume_for_pid(pid, level, muted)
    return {"ok": count > 0, "sessions": count}


@com
def api_input_volume(pid: int, volume: int | None = None, muted: bool | None = None) -> dict:
    """按进程设置录音音量（0~100）与静音；未指定的参数保持不变。"""
    level = None if volume is None else max(0.0, min(1.0, volume / 100.0))
    count = _set_volume_for_pid(pid, level, muted, E_CAPTURE)
    return {"ok": count > 0, "sessions": count}


@com
def api_device_volume(device_id: str, volume: int | None = None,
                      muted: bool | None = None) -> dict:
    """按设备 ID 设置主音量（0~100）与静音；未指定的参数保持不变。"""
    if not device_id:
        return {"ok": False, "error": "缺少设备 ID"}
    devices = _raw_devices() + _raw_devices(E_CAPTURE)
    ok = False
    try:
        for dev in devices:
            if dev["id"] != device_id:
                continue
            ep = C.c_void_p()
            hr = com_call(dev["_ptr"], 3, C.c_long,
                          (C.POINTER(GUID), C.c_int, C.c_void_p, C.POINTER(C.c_void_p)),
                          C.byref(IID_IAUDIOENDPOINTVOLUME), CLSCTX_ALL, None, C.byref(ep))
            if hr < 0 or not ep:
                break
            try:
                if volume is not None:
                    level = max(0.0, min(1.0, volume / 100.0))
                    com_call(ep, 7, C.c_long, (C.c_float, C.c_void_p), C.c_float(level), None)
                if muted is not None:
                    com_call(ep, 14, C.c_long,
                             (C.c_int, C.c_void_p), C.c_int(int(bool(muted))), None)
                ok = True
            finally:
                com_release(ep)
            break
    finally:
        for d in devices:
            com_release(d["_ptr"])
    return {"ok": ok}


def set_app_input(pid: int, endpoint_id: str | None, use_full_path: bool = True) -> dict:
    """给进程设置持久化的输入设备；endpoint_id=None 表示恢复系统默认。"""
    factory = _factory()
    target = ""
    if endpoint_id:
        target = (MMDEVAPI_TOKEN + endpoint_id + DEVINTERFACE_AUDIO_CAPTURE) if use_full_path else endpoint_id
    hdev = make_hstring(target) if target else C.c_void_p()
    try:
        results = {}
        for role in (0, 1, 2):  # eConsole / eMultimedia / eCommunications
            results[role] = com_call(factory, 25, C.c_long,
                                     (C.c_uint32, C.c_int, C.c_int, C.c_void_p),
                                     int(pid), E_CAPTURE, role, hdev)
        return results
    finally:
        if hdev:
            combase.WindowsDeleteString(hdev)


def get_app_input(pid: int) -> str:
    """读取进程持久化的输入设备 endpoint id；空字符串表示跟随系统默认。"""
    factory = _factory()
    h = C.c_void_p()
    hr = com_call(factory, 26, C.c_long,
                  (C.c_uint32, C.c_int, C.c_int, C.POINTER(C.c_void_p)),
                  int(pid), E_CAPTURE, 1, C.byref(h))
    if hr < 0 or not h:
        return ""
    try:
        return _strip_device_path(read_hstring(h))
    finally:
        combase.WindowsDeleteString(h)


@com
def api_route_input(pid: int, endpoint_id: str | None) -> dict:
    hrs = set_app_input(pid, endpoint_id)
    if endpoint_id and all(hr < 0 for hr in hrs.values()):
        fallback = set_app_input(pid, endpoint_id, use_full_path=False)
        if all(hr >= 0 for hr in fallback.values()):
            hrs = fallback
    return {
        "ok": all(hr >= 0 for hr in hrs.values()),
        "hresults": {str(k): f"0x{v & 0xFFFFFFFF:08X}" for k, v in hrs.items()},
        "readback": get_app_input(pid),
    }
