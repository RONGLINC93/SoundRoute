"""SoundRoute 音频路由服务：提供静态界面与音频路由 API。仅使用 Python 标准库。"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import audio_core as audio

FROZEN = getattr(sys, "frozen", False)
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
EXE_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
WEB_ROOT = BUNDLE_DIR / "web"
CONFIG_PATH = EXE_DIR / "config.json"

DEFAULT_CONFIG = {"rules": {}, "input_rules": {}, "auto_apply": True, "auth": None, "mini_window": False}
SESSION_TTL = 7 * 24 * 3600
SESSION_COOKIE = "sr_session"
_applied_cache: dict[tuple[int, str], float] = {}
_applied_input_cache: dict[tuple[int, str], float] = {}
_state_lock = threading.Lock()
_shell_open_lock = threading.Lock()
_sessions: dict[str, float] = {}
_login_attempts: dict[str, tuple[int, float]] = {}


def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        rules = data.get("rules")
        input_rules = data.get("input_rules")
        auth = data.get("auth")
        if not isinstance(auth, dict) or not isinstance(auth.get("salt"), str) or not isinstance(auth.get("hash"), str):
            auth = None
        return {
            "rules": rules if isinstance(rules, dict) else {},
            "input_rules": input_rules if isinstance(input_rules, dict) else {},
            "auto_apply": bool(data.get("auto_apply", True)),
            "auth": auth,
            "mini_window": bool(data.get("mini_window", False)),
        }
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)


def _password_hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"[config] 保存失败: {exc}")


cfg = load_config()


def reset_auth() -> None:
    """清除管理密码与登录会话；路由规则与窗口模式保持不变。"""
    global cfg
    with _state_lock:
        cfg["auth"] = None
        _sessions.clear()
        _login_attempts.clear()
    save_config(cfg)
    print("[auth] 管理密码已重置；下次远程修改时需重新设置。")


def set_mini_mode(enabled: bool) -> None:
    """保存右下角小窗模式。"""
    global cfg
    with _state_lock:
        cfg["mini_window"] = bool(enabled)
    save_config(cfg)


def _output_devices() -> list[dict]:
    with _state_lock:
        state = audio.snapshot()
    return state.get("devices") or []


def get_mute_state() -> bool:
    devices = _output_devices()
    return bool(devices) and all(bool(d.get("muted")) for d in devices)


def toggle_mute() -> bool | None:
    """切换所有输出设备静音，返回切换后的状态。"""
    devices = _output_devices()
    if not devices:
        return None
    target = not all(bool(d.get("muted")) for d in devices)
    failed = 0
    for dev in devices:
        try:
            result = audio.api_device_volume(dev["id"], None, target)
        except Exception:  # noqa: BLE001
            failed += 1
        else:
            if not result.get("ok"):
                failed += 1
    if failed:
        print(f"[audio] 批量静音有 {failed} 个设备失败")
        return None
    return target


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

    def _send(self, status: int, payload: bytes, content_type: str, extra_headers: list[tuple[str, str]] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in extra_headers or ():
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data, status: int = 200, extra_headers: list[tuple[str, str]] | None = None) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8", extra_headers)

    def _cookie_token(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE:
                return value
        return ""

    def _session_valid(self) -> bool:
        token = self._cookie_token()
        if not token:
            return False
        expiry = _sessions.get(token)
        if not expiry:
            return False
        if expiry < time.time():
            _sessions.pop(token, None)
            return False
        return True

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else ""

    def _is_loopback(self) -> bool:
        ip = self._client_ip()
        return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _login_throttled(self) -> bool:
        ip = self._client_ip()
        count, start = _login_attempts.get(ip, (0, 0.0))
        now = time.time()
        if now - start > 60:
            count, start = 0, now
        if count >= 10:
            _login_attempts[ip] = (count + 1, start)
            return True
        _login_attempts[ip] = (count + 1, start)
        return False

    @staticmethod
    def _session_header(token: str) -> list[tuple[str, str]]:
        return [("Set-Cookie", f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}")]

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
        if path == "/api/auth-status":
            self._json({
                "ok": True,
                "configured": bool(cfg.get("auth")),
                "authenticated": self._is_loopback() or self._session_valid(),
                "local": self._is_loopback(),
            })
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

        if path == "/api/auth-setup":
            body = self._body()
            if cfg.get("auth"):
                return self._json({"ok": False, "error": "管理密码已设置"}, 400)
            password = str(body.get("password") or "")
            if len(password) < 6:
                return self._json({"ok": False, "error": "密码至少 6 位"}, 400)
            salt = secrets.token_hex(16)
            cfg["auth"] = {"salt": salt, "hash": _password_hash(password, salt)}
            save_config(cfg)
            _login_attempts.pop(self._client_ip(), None)
            token = secrets.token_urlsafe(32)
            _sessions[token] = time.time() + SESSION_TTL
            return self._json({"ok": True, "authenticated": True}, extra_headers=self._session_header(token))

        if path == "/api/auth-login":
            if self._login_throttled():
                return self._json({"ok": False, "error": "尝试次数过多，请稍后再试"}, 429)
            body = self._body()
            password = str(body.get("password") or "")
            auth = cfg.get("auth")
            if not auth:
                return self._json({"ok": False, "error": "尚未设置管理密码"}, 400)
            if not hmac.compare_digest(_password_hash(password, auth["salt"]), auth["hash"]):
                return self._json({"ok": False, "error": "管理密码错误"}, 401)
            _login_attempts.pop(self._client_ip(), None)
            token = secrets.token_urlsafe(32)
            _sessions[token] = time.time() + SESSION_TTL
            return self._json({"ok": True, "authenticated": True}, extra_headers=self._session_header(token))

        if path == "/api/auth-logout":
            token = self._cookie_token()
            if token:
                _sessions.pop(token, None)
            return self._json(
                {"ok": True},
                extra_headers=[("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")],
            )

        if not self._is_loopback() and not self._session_valid():
            return self._json({
                "ok": False,
                "error": "需要管理密码才能操作",
                "auth_required": True,
                "configured": bool(cfg.get("auth")),
            }, 401)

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


class DualStackServer(ThreadingHTTPServer):
    """IPv6 套接字同时接受 IPv4 映射连接，用一个端口监听 IPv4 + IPv6。"""

    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def find_port(preferred: int = 8787) -> int:
    for port in range(preferred, preferred + 30):
        for family, addr in ((socket.AF_INET6, ("::", port)), (socket.AF_INET, ("0.0.0.0", port))):
            try:
                with socket.socket(family, socket.SOCK_STREAM) as s:
                    if family == socket.AF_INET6:
                        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                    s.bind(addr)
                    return port
            except OSError:
                continue
    raise OSError("找不到可用端口")


def _local_ips() -> list[str]:
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return ips


def _external_ipv6() -> str | None:
    """返回本机用于外网访问的全局 IPv6 地址；无可用地址时返回 None。"""
    def usable(ip: str) -> bool:
        ip = ip.split("%", 1)[0]
        if not ip or ip.lower().startswith("::ffff:"):
            return False
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return isinstance(addr, ipaddress.IPv6Address) and addr.is_global

    for host in ("2001:4860:4860::8888", "2606:4700:4700::1111"):
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
                sock.connect((host, 53))
                candidate = sock.getsockname()[0]
            if usable(candidate):
                return candidate.split("%", 1)[0]
        except OSError:
            continue

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            candidate = info[4][0]
            if usable(candidate):
                return candidate.split("%", 1)[0]
    except OSError:
        pass
    return None


def _local_ipv6s() -> list[str]:
    """返回本机所有 IPv6 地址，含 ::1、全局、内网与链路本地地址。"""
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            ip = info[4][0]
            if ip and ip not in ips and not ip.lower().startswith("::ffff:"):
                ips.append(ip)
    except OSError:
        pass
    if "::1" not in ips:
        ips.append("::1")
    external = _external_ipv6()
    if external and external not in ips:
        ips.append(external)

    def sort_key(ip: str) -> tuple[int, str]:
        bare = ip.split("%", 1)[0]
        try:
            addr = ipaddress.ip_address(bare)
        except ValueError:
            return 4, ip
        if addr.is_loopback:
            return 0, ip
        if addr.is_global:
            return 1, ip
        if addr.is_private:
            return 2, ip
        if addr.is_link_local:
            return 3, ip
        return 4, ip

    return sorted(ips, key=sort_key)


def _make_server(port: int) -> ThreadingHTTPServer:
    try:
        return DualStackServer(("::", port), Handler)
    except OSError:
        return ThreadingHTTPServer(("0.0.0.0", port), Handler)


def _request_tray_exit():
    try:
        import tray
        tray.request_exit()
    except Exception as exc:  # noqa: BLE001
        print(f"[tray] 退出托盘失败: {exc}")


def _close_shell_window():
    try:
        import shell
        shell.close_window()
    except Exception as exc:  # noqa: BLE001
        print(f"[shell] 关闭窗口失败: {exc}")


def main() -> None:
    port = find_port()
    server = _make_server(port)
    url = f"http://127.0.0.1:{port}/"
    ipv4_ips = _local_ips()
    ipv6_addresses = _local_ipv6s()
    print("=" * 60)
    print("  SoundRoute · 音频路由")
    print(f"  本机地址: {url}")
    for ip in ipv6_addresses:
        print(f"  IPv6 地址: http://[{ip}]:{port}/")
    for ip in ipv4_ips:
        print(f"  局域网地址: http://{ip}:{port}/")
    print("  本机访问无需登录；局域网/外网访问需管理密码，未登录只能查看。")
    print("  托盘菜单可显示窗口、右下角小窗、静音、按地址显示浏览器、设置开机自启、重置管理密码、退出。")
    print("=" * 60)

    shutdown_event = threading.Event()
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    def stop_server():
        server.shutdown()
        shutdown_event.set()

    def open_shell_window():
        """打开（或重新打开）套壳窗口；关闭窗口只停留在托盘，不退出服务。"""
        if shutdown_event.is_set():
            return
        if not _shell_open_lock.acquire(blocking=False):
            return
        shell = None
        wait_for_close = False
        try:
            import shell as shell_module
            shell = shell_module
            with _state_lock:
                mini = bool(cfg.get("mini_window"))
            if shell.show():
                if mini != shell.is_mini():
                    shell.set_mini(mini)
                return
            proc = shell.launch(
                url,
                width=shell.MINI_WIDTH if mini else shell.NORMAL_WIDTH,
                height=shell.MINI_HEIGHT if mini else shell.NORMAL_HEIGHT,
                position=shell.mini_position() if mini else shell.normal_position(),
            )
            print(f"  已打开套壳窗口（{shell.find_browser()}）")
            if shell.wait_for_window(15, proc):
                if mini:
                    shell.set_mini(True, restore_rect=shell.normal_rect())
                wait_for_close = True
        except Exception as exc:  # noqa: BLE001
            print(f"[shell] 套壳窗口启动失败: {exc}，改用浏览器。")
            webbrowser.open(url)
        finally:
            _shell_open_lock.release()
        if wait_for_close and shell is not None:
            shell.wait_until_closed()
        if "--no-tray" in sys.argv:
            stop_server()

    def open_browser():
        if shutdown_event.is_set():
            return
        webbrowser.open(url)

    def open_window():
        if "--browser" in sys.argv:
            open_browser()
        else:
            open_shell_window()

    def toggle_mini_window() -> bool | None:
        """切换并记忆小窗模式；返回切换后的状态供托盘更新勾选。"""
        if shutdown_event.is_set():
            return None
        try:
            import shell
            with _state_lock:
                current = bool(cfg.get("mini_window"))
            target = not current
            if not shell.window_open():
                set_mini_mode(target)
                if target:
                    threading.Thread(target=open_shell_window, daemon=True).start()
                    if shell.wait_for_window(10):
                        shell.set_mini(True)
                        print("[shell] 已打开右下角小窗")
                        return True
                return target
            enabled = shell.toggle_mini()
            set_mini_mode(enabled)
            print(f"[shell] 已{'切换到右下角小窗' if enabled else '恢复窗口'}")
            return enabled
        except Exception as exc:  # noqa: BLE001
            print(f"[shell] 切换小窗失败: {exc}")
            return None

    if "--no-tray" not in sys.argv:
        try:
            import tray
            ipv4_label = f"{ipv4_ips[0]}:{port}" if ipv4_ips else "IPv4（不可用）"
            ipv4_url = f"http://{ipv4_ips[0]}:{port}/" if ipv4_ips else ""

            def ipv6_label(ip: str) -> str:
                return f"[{ip}]:{port}"

            browser_items = [(f"127.0.0.1:{port}", url), (ipv4_label, ipv4_url)]
            browser_items.extend(
                (ipv6_label(ip), f"http://[{ip}]:{port}/") for ip in ipv6_addresses
            )
            threading.Thread(target=lambda: tray.show(
                url,
                on_exit=stop_server,
                on_open=lambda: threading.Thread(target=open_shell_window, daemon=True).start(),
                on_toggle_mini=toggle_mini_window,
                on_reset_auth=reset_auth,
                on_toggle_mute=toggle_mute,
                get_mute_state=get_mute_state,
                mini_mode=bool(cfg.get("mini_window")),
                browser_items=browser_items,
            ), daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            print(f"[tray] 托盘启动失败: {exc}")

    if "--browser" in sys.argv:
        if "--no-browser" not in sys.argv and not os.environ.get("SOUNDSOURCE_NO_BROWSER"):
            open_window()
        try:
            server_thread.join()
        except KeyboardInterrupt:
            pass
        shutdown_event.set()
    else:
        # 默认：套壳窗口；关闭窗口后服务驻留托盘，可通过托盘菜单或双击图标重新打开
        threading.Thread(target=open_window, daemon=True).start()
        try:
            shutdown_event.wait()
        except KeyboardInterrupt:
            pass
        stop_server()
        _request_tray_exit()
        _close_shell_window()
    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    main()
