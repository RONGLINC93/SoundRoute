"""SoundRoute 音频路由本地服务：提供静态界面与音频路由 API。仅使用 Python 标准库。"""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import audio_core as audio

ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
CONFIG_PATH = ROOT / "config.json"

DEFAULT_CONFIG = {"rules": {}, "input_rules": {}, "auto_apply": True}
_applied_cache: dict[tuple[int, str], float] = {}
_applied_input_cache: dict[tuple[int, str], float] = {}
_state_lock = threading.Lock()


def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        rules = data.get("rules")
        input_rules = data.get("input_rules")
        return {
            "rules": rules if isinstance(rules, dict) else {},
            "input_rules": input_rules if isinstance(input_rules, dict) else {},
            "auto_apply": bool(data.get("auto_apply", True)),
        }
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"[config] 保存失败: {exc}")


cfg = load_config()


def _valid_device(device_id: str, devices: list[dict]) -> bool:
    return any(d["id"] == device_id for d in devices)


def build_state(apply_rules: bool = True) -> dict:
    global cfg
    with _state_lock:
        state = audio.snapshot()
        devices = state["devices"]
        input_devices = state.get("input_devices", [])
        sessions = state["sessions"]
        device_map = {d["id"]: d for d in devices}
        input_map = {d["id"]: d["name"] for d in input_devices}

        def annotate(items, dev_map, inp_map):
            input_sessions = {s["pid"]: s for s in state.get("input_sessions", [])}
            for session in items:
                sid = session.get("assigned") or session.get("device_id") or ""
                session["device_id"] = sid if sid in dev_map else ""
                session["device_name"] = dev_map[sid]["name"] if sid in dev_map else "系统默认输出"
                iid = session.get("input_device") or ""
                session["input_device"] = iid if iid in inp_map else ""
                session["input_name"] = inp_map.get(iid, "系统默认输入")
                ins = input_sessions.get(session["pid"])
                session["has_input"] = bool(ins)
                session["input_volume"] = ins["volume"] if ins else 100
                session["input_muted"] = ins["muted"] if ins else False
                session["routable"] = bool(session["pid"]) and not session["system"]

        annotate(sessions, device_map, input_map)

        if apply_rules and cfg["auto_apply"]:
            changed = False
            for session in sessions:
                if not session["routable"]:
                    continue
                key = (session["exe"] or "").lower()
                target = cfg["rules"].get(key) or ""
                if not target or not _valid_device(target, devices):
                    continue
                if session["device_id"] == target:
                    continue
                cache_key = (session["pid"], target)
                if _applied_cache.get(cache_key, 0) > time.time() - 300:
                    continue
                try:
                    result = audio.api_route(session["pid"], target)
                    if result.get("ok"):
                        _applied_cache[cache_key] = time.time()
                        changed = True
                except Exception as exc:  # noqa: BLE001
                    print(f"[rules] {key} -> {target} 失败: {exc}")

            for session in sessions:
                key = (session["exe"] or "").lower()
                target = cfg["input_rules"].get(key) or ""
                if not target or not _valid_device(target, input_devices):
                    continue
                if session["input_device"] == target:
                    continue
                cache_key = (session["pid"], target)
                if _applied_input_cache.get(cache_key, 0) > time.time() - 300:
                    continue
                try:
                    result = audio.api_route_input(session["pid"], target)
                    if result.get("ok"):
                        _applied_input_cache[cache_key] = time.time()
                        changed = True
                except Exception as exc:  # noqa: BLE001
                    print(f"[input rules] {key} -> {target} 失败: {exc}")

            if changed:
                state = audio.snapshot()
                devices = state["devices"]
                input_devices = state.get("input_devices", [])
                device_map = {d["id"]: d for d in devices}
                input_map = {d["id"]: d["name"] for d in input_devices}
                sessions = state["sessions"]
                annotate(sessions, device_map, input_map)

        # 已保存规则但没有活动音频会话的项目，也显示出来（标记为“预置”）
        active_exes = {(s["exe"] or "").lower() for s in sessions}
        if cfg["rules"] or cfg["input_rules"]:
            seen_pids = {s["pid"] for s in sessions}
            for proc in audio.list_processes():
                key = proc["exe"].lower()
                if (key not in cfg["rules"] and key not in cfg["input_rules"]) or key in active_exes:
                    continue
                if proc["pid"] in seen_pids:
                    continue
                sessions.append({
                    "pid": proc["pid"],
                    "name": proc["name"],
                    "exe": proc["exe"],
                    "icon": proc["icon"],
                    "color": proc["color"],
                    "state": 0,
                    "system": False,
                    "devices": [],
                    "assigned": cfg["rules"].get(key, ""),
                    "device_id": cfg["rules"].get(key, ""),
                    "input_device": cfg["input_rules"].get(key, ""),
                    "manual": True,
                    "volume": 100,
                    "muted": False,
                })
                seen_pids.add(proc["pid"])
            annotate(sessions, device_map, input_map)
            for s in sessions:
                s.setdefault("manual", False)

        for s in sessions:
            s.setdefault("manual", False)

        for d in devices:
            d["assigned_count"] = sum(1 for s in sessions if s["device_id"] == d["id"])

        input_devices = state.get("input_devices", [])
        for d in input_devices:
            d["assigned_count"] = sum(1 for s in sessions if s["input_device"] == d["id"])

        return {
            "devices": devices,
            "input_devices": input_devices,
            "sessions": sessions,
            "rules": cfg["rules"],
            "input_rules": cfg["input_rules"],
            "auto_apply": cfg["auto_apply"],
            "server_time": time.strftime("%H:%M:%S"),
        }


class Handler(BaseHTTPRequestHandler):
    server_version = "SoundRoute/1.0"

    def log_message(self, fmt, *args):
        if "/api/state" in (self.path or ""):
            return
        print(f"[{self.address_string()}] {fmt % args}")

    def _send(self, status: int, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data, status: int = 200) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8")

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                return {}
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (ValueError, OSError, UnicodeDecodeError):
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/state":
            try:
                self._json({"ok": True, **build_state()})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/ping":
            self._json({"ok": True, "time": time.time()})
            return
        if path == "/api/processes":
            try:
                self._json({"ok": True, "processes": audio.list_processes()})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if path.startswith("/api/"):
            self._json({"ok": False, "error": "未知接口"}, 404)
            return
        self._serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._body()
        try:
            if path == "/api/route":
                pid = int(body.get("pid", 0))
                dev = body.get("device_id") or None
                state = build_state(apply_rules=False)
                session = next((s for s in state["sessions"] if s["pid"] == pid), None)
                path_of_pid = audio.process_path(pid) if pid else ""
                proc_info = next((p for p in audio.list_processes() if p["pid"] == pid), None)
                if not session and not path_of_pid and not proc_info:
                    return self._json({"ok": False, "error": "音频会话不存在或已退出"}, 400)
                if dev and not _valid_device(dev, state["devices"]):
                    return self._json({"ok": False, "error": "目标设备不存在"}, 400)
                result = audio.api_route(pid, dev)
                if result.get("ok"):
                    key = ((session["exe"] if session and session.get("exe") else
                            (path_of_pid.rsplit("\\", 1)[-1] if path_of_pid else
                             (proc_info["exe"] if proc_info else ""))) or "").lower()
                    if key:
                        if dev:
                            cfg["rules"][key] = dev
                        else:
                            cfg["rules"].pop(key, None)
                        save_config(cfg)
                        for k in list(_applied_cache):
                            if k[1] == dev or k[1] == "":
                                _applied_cache.pop(k, None)
                if not result.get("ok"):
                    hint = ("该音频会话尚未创建，请先播放一次声音再重试；"
                            "受保护的系统会话也无法设置。") if not session else "系统拒绝了该音频会话的设置请求。"
                    return self._json({"ok": False, "error": hint, "detail": result}, 400)
                return self._json({"ok": True, **result})

            if path == "/api/route-input":
                pid = int(body.get("pid", 0))
                dev = body.get("device_id") or None
                state = build_state(apply_rules=False)
                session = next((s for s in state["sessions"] if s["pid"] == pid), None)
                if not session:
                    return self._json({"ok": False, "error": "音频会话不存在"}, 400)
                if dev and not _valid_device(dev, state.get("input_devices", [])):
                    return self._json({"ok": False, "error": "输入设备不存在"}, 400)
                result = audio.api_route_input(pid, dev)
                if result.get("ok"):
                    key = (session.get("exe") or "").lower()
                    if key:
                        if dev:
                            cfg["input_rules"][key] = dev
                        else:
                            cfg["input_rules"].pop(key, None)
                        save_config(cfg)
                        for k in list(_applied_input_cache):
                            if k[1] == dev or k[1] == "":
                                _applied_input_cache.pop(k, None)
                if not result.get("ok"):
                    hint = ("该音频会话尚未使用输入设备，请先使用一次麦克风再重试；"
                            "受保护的系统会话也无法设置。") if session else "系统拒绝了该音频会话的设置请求。"
                    return self._json({"ok": False, "error": hint, "detail": result}, 400)
                return self._json({"ok": True, **result})

            if path == "/api/route-all":
                dev = body.get("device_id") or ""
                state = build_state(apply_rules=False)
                if not _valid_device(dev, state["devices"]):
                    return self._json({"ok": False, "error": "目标设备不存在"}, 400)
                pids = [s["pid"] for s in state["sessions"] if s["routable"]]
                result = audio.api_route_many(pids, dev)
                failed = result.get("failed", [])
                if body.get("set_default"):
                    result["default"] = audio.api_default(dev)
                if pids:
                    cfg["rules"] = {}
                    for s in state["sessions"]:
                        if s["routable"]:
                            key = (s["exe"] or "").lower()
                            if key:
                                cfg["rules"][key] = dev
                    save_config(cfg)
                    _applied_cache.clear()
                return self._json({
                    "ok": True,
                    "total": len(pids),
                    "succeeded": len(pids) - len(failed),
                    "failed": failed,
                    "default": result.get("default"),
                })

            if path == "/api/route-all-input":
                dev = body.get("device_id") or ""
                state = build_state(apply_rules=False)
                if not _valid_device(dev, state["input_devices"]):
                    return self._json({"ok": False, "error": "目标设备不存在"}, 400)
                pids = [s["pid"] for s in state["sessions"]
                        if s["routable"] and s.get("has_input")]
                result = audio.api_route_many_input(pids, dev)
                failed = result.get("failed", [])
                if pids:
                    cfg["input_rules"] = {}
                    for s in state["sessions"]:
                        if s["routable"] and s.get("has_input"):
                            key = (s["exe"] or "").lower()
                            if key:
                                cfg["input_rules"][key] = dev
                    save_config(cfg)
                    _applied_input_cache.clear()
                return self._json({
                    "ok": True,
                    "total": len(pids),
                    "succeeded": len(pids) - len(failed),
                    "failed": failed,
                })

            if path == "/api/volume":
                pid = int(body.get("pid", 0))
                if not pid:
                    return self._json({"ok": False, "error": "缺少音频会话 PID"}, 400)
                raw_volume = body.get("volume")
                volume = None if raw_volume is None else int(raw_volume)
                raw_muted = body.get("muted")
                muted = None if raw_muted is None else bool(raw_muted)
                if volume is not None and not 0 <= volume <= 100:
                    return self._json({"ok": False, "error": "音量须在 0~100 之间"}, 400)
                state = build_state(apply_rules=False)
                if not any(s["pid"] == pid for s in state["sessions"]):
                    return self._json({"ok": False, "error": "音频会话不存在"}, 400)
                result = audio.api_volume(pid, volume, muted)
                if not result.get("ok"):
                    return self._json({
                        "ok": False,
                        "error": "设置失败：该音频会话可能已停止播放，请重新播放后再试",
                    }, 400)
                return self._json({"ok": True, **result})

            if path == "/api/input-volume":
                pid = int(body.get("pid", 0))
                raw_volume = body.get("volume")
                volume = None if raw_volume is None else int(raw_volume)
                if volume is not None and not 0 <= volume <= 100:
                    return self._json({"ok": False, "error": "音量须在 0~100 之间"}, 400)
                raw_muted = body.get("muted")
                muted = None if raw_muted is None else bool(raw_muted)
                state = build_state(apply_rules=False)
                session = next((s for s in state["sessions"] if s["pid"] == pid), None)
                if not session or not session.get("has_input"):
                    return self._json({
                        "ok": False, "error": "该音频会话当前没有输入会话，请先使用一次麦克风",
                    }, 400)
                result = audio.api_input_volume(pid, volume, muted)
                if not result.get("ok"):
                    return self._json({
                        "ok": False, "error": "设置输入设备音量失败，请重新打开该音频会话的输入设备后再试",
                    }, 400)
                return self._json({"ok": True, **result})

            if path == "/api/device-volume":
                dev_id = body.get("device_id") or ""
                state = build_state(apply_rules=False)
                all_devices = state["devices"] + state.get("input_devices", [])
                if not _valid_device(dev_id, all_devices):
                    return self._json({"ok": False, "error": "目标设备不存在"}, 400)
                raw_volume = body.get("volume")
                volume = None if raw_volume is None else int(raw_volume)
                if volume is not None and not 0 <= volume <= 100:
                    return self._json({"ok": False, "error": "音量须在 0~100 之间"}, 400)
                raw_muted = body.get("muted")
                muted = None if raw_muted is None else bool(raw_muted)
                result = audio.api_device_volume(dev_id, volume, muted)
                if not result.get("ok"):
                    return self._json({"ok": False, "error": "设置设备音量失败"}, 400)
                return self._json({"ok": True, **result})

            if path == "/api/default":
                dev = body.get("device_id") or ""
                state = build_state(apply_rules=False)
                if not _valid_device(dev, state["devices"]):
                    return self._json({"ok": False, "error": "目标设备不存在"}, 400)
                return self._json({"ok": True, "result": audio.api_default(dev)})

            if path == "/api/default-input":
                dev = body.get("device_id") or ""
                state = build_state(apply_rules=False)
                if not _valid_device(dev, state["input_devices"]):
                    return self._json({"ok": False, "error": "目标设备不存在"}, 400)
                return self._json({"ok": True, "result": audio.api_default_input(dev)})

            if path == "/api/reset-all":
                state = build_state(apply_rules=False)
                pids = [s["pid"] for s in state["sessions"] if s["routable"] and s["device_id"]]
                failures = []
                for pid in pids:
                    result = audio.api_route(pid, None)
                    if not result.get("ok"):
                        failures.append(pid)
                for pid in [s["pid"] for s in state["sessions"] if s.get("input_device")]:
                    audio.api_route_input(pid, None)
                cfg["rules"] = {}
                cfg["input_rules"] = {}
                save_config(cfg)
                _applied_cache.clear()
                _applied_input_cache.clear()
                return self._json({"ok": not failures, "cleared": len(pids), "failed": failures})

            if path == "/api/rules":
                if "auto_apply" in body:
                    cfg["auto_apply"] = bool(body["auto_apply"])
                if body.get("clear"):
                    cfg["rules"] = {}
                    cfg["input_rules"] = {}
                if body.get("remove"):
                    key = str(body["remove"]).lower()
                    cfg["rules"].pop(key, None)
                    cfg["input_rules"].pop(key, None)
                save_config(cfg)
                _applied_cache.clear()
                _applied_input_cache.clear()
                return self._json({
                    "ok": True, "rules": cfg["rules"],
                    "input_rules": cfg["input_rules"], "auto_apply": cfg["auto_apply"],
                })

            return self._json({"ok": False, "error": "未知接口"}, 404)
        except Exception as exc:  # noqa: BLE001
            return self._json({"ok": False, "error": str(exc)}, 500)

    def _serve_static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        rel = unquote(path).lstrip("/")
        if not rel or ".." in rel.replace("\\", "/").split("/"):
            return self._send(404, b"Not found", "text/plain; charset=utf-8")
        target = (WEB_ROOT / rel).resolve()
        try:
            target.relative_to(WEB_ROOT.resolve())
        except ValueError:
            return self._send(404, b"Not found", "text/plain; charset=utf-8")
        if not target.is_file():
            return self._send(404, b"Not found", "text/plain; charset=utf-8")
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime += "; charset=utf-8"
        self._send(200, target.read_bytes(), mime)


def find_port(preferred: int = 8787) -> int:
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise OSError("找不到可用端口")


def main() -> None:
    port = find_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print("=" * 60)
    print("  SoundRoute · 音频路由")
    print(f"  界面地址: {url}")
    print("  关闭窗口即可退出。")
    print("=" * 60)
    if "--no-browser" not in sys.argv and not os.environ.get("SOUNDSOURCE_NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
