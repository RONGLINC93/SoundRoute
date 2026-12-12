"""SoundRoute 桌面界面（tkinter，仅标准库）。

通过本机 HTTP API 操作音频路由，不打开浏览器。支持设备卡片滚轮调音量、
会话管理、只读模式与登录弹窗。
"""

from __future__ import annotations

import json
import threading
import tkinter as tk
from http.cookiejar import CookieJar
from tkinter import ttk, messagebox
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPCookieProcessor

BG = "#0b0f17"
PANEL = "#161e2d"
PANEL2 = "#1b2536"
LINE = "#2b3850"
TEXT = "#e9eef8"
MUTED = "#8b9ab3"
ACCENT = "#5b8cff"
GREEN = "#35d39a"
RED = "#ff6b6b"
ORANGE = "#ffb44f"

FONT = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
FONT_TITLE = ("Microsoft YaHei UI", 14, "bold")


class SoundRouteApp:
    def __init__(self, root: tk.Tk, base_url: str, on_close=None):
        self.root = root
        self.base = base_url.rstrip("/")
        self.on_close = on_close
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.state: dict = {}
        self.auth = {"configured": False, "authenticated": False, "local": True}
        self.busy = False
        self.alive = True
        self.device_fp = ""
        self.input_fp = ""
        self.session_fp = ""
        self.pending_volume: dict[tuple[str, object], object] = {}
        self._auth_done = threading.Event()
        self.timer: str | None = None
        self._build()

    # ---------- 基础设施 ----------

    def api(self, path: str, body=None, retried: bool = False):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=6) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = {}
            if exc.code == 401 and payload.get("auth_required") and not retried:
                if self.prompt_auth(bool(payload.get("configured"))):
                    return self.api(path, body, True)
            raise RuntimeError(payload.get("error") or f"请求失败 ({exc.code})")
        except URLError as exc:
            raise RuntimeError(str(exc.reason))
        except TimeoutError:
            raise RuntimeError("请求超时")

    def toast(self, message: str, kind: str = "info"):
        color = {"info": ACCENT, "success": GREEN, "error": RED}.get(kind, ACCENT)
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg=PANEL2)
        tk.Label(win, text=message, bg=PANEL2, fg=TEXT, font=FONT_SMALL,
                 wraplength=360, padx=12, pady=8).pack()
        win.update_idletasks()
        x = self.root.winfo_x() + self.root.winfo_width() - win.winfo_width() - 16
        y = self.root.winfo_y() + self.root.winfo_height() - win.winfo_height() - 40
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        tk.Label(win, text="", bg=color, width=1).pack(side="left", fill="y")
        self.root.after(3500, win.destroy)

    def run_in_thread(self, fn):
        def worker():
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, lambda: self.toast(str(exc), "error"))
            finally:
                self.root.after(0, self._set_busy, False)
                self.root.after(0, self.schedule_refresh)
        self._set_busy(True)
        threading.Thread(target=worker, daemon=True).start()

    def _set_busy(self, value: bool):
        self.busy = value
        try:
            self.refresh_btn.configure(state="disabled" if value else "normal")
        except tk.TclError:
            pass

    # ---------- 界面骨架 ----------

    def _build(self):
        self.root.title("SoundRoute · 音频路由")
        self.root.geometry("1000x780")
        self.root.minsize(820, 600)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=20, pady=(18, 12))

        left = tk.Frame(header, bg=BG)
        left.pack(side="left")
        tk.Label(left, text="SoundRoute", bg=BG, fg=TEXT, font=FONT_TITLE).pack(side="left")
        tk.Label(left, text="  按音频会话独立路由", bg=BG, fg=MUTED, font=FONT_SMALL).pack(side="left")

        right = tk.Frame(header, bg=BG)
        right.pack(side="right")
        self.auth_label = tk.Label(right, text="只读模式", bg=PANEL2, fg=ORANGE,
                                   font=FONT_SMALL, padx=10, pady=4, relief="flat")
        self.auth_label.pack(side="left", padx=(0, 8))
        self.auth_btn = tk.Button(right, text="登录", command=self.on_auth_click,
                                  bg=PANEL2, fg=TEXT, font=FONT_SMALL, relief="flat",
                                  activebackground=LINE, activeforeground=TEXT,
                                  padx=10, pady=3, cursor="hand2")
        self.auth_btn.pack(side="left", padx=(0, 8))
        self.status_label = tk.Label(right, text="正在连接…", bg=PANEL2, fg=MUTED,
                                     font=FONT_SMALL, padx=10, pady=4)
        self.status_label.pack(side="left", padx=(0, 8))
        self.refresh_btn = tk.Button(right, text="刷新", command=lambda: self.run_in_thread(self.load),
                                     bg=PANEL2, fg=TEXT, font=FONT_SMALL, relief="flat",
                                     activebackground=LINE, activeforeground=TEXT,
                                     padx=10, pady=3, cursor="hand2")
        self.refresh_btn.pack(side="left")

        canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.root, orient="vertical", command=canvas.yview)
        self.content = tk.Frame(canvas, bg=BG)
        self.content.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.content, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(20, 0), pady=(0, 8))
        scrollbar.pack(side="right", fill="y", pady=(0, 8))
        self.canvas = canvas
        canvas.bind_all("<MouseWheel>", self._on_global_wheel)

        self._build_device_panel("输出设备", "点击设备切换到全部音频会话 · 滚轮调整音量", "device")
        self._build_device_panel("输入设备", "点击设备切换到全部麦克风会话 · 滚轮调整音量", "input")
        self._build_session_panel()

    def _panel(self, title: str, subtitle: str, tools=None) -> tk.Frame:
        frame = tk.Frame(self.content, bg=PANEL, highlightthickness=1,
                         highlightbackground=LINE)
        frame.pack(fill="x", pady=(0, 16))
        head = tk.Frame(frame, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(14, 10))
        left = tk.Frame(head, bg=PANEL)
        left.pack(side="left")
        tk.Label(left, text=title, bg=PANEL, fg=TEXT, font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
        tk.Label(left, text=subtitle, bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(anchor="w")
        if tools:
            box = tk.Frame(head, bg=PANEL)
            box.pack(side="right")
            tools(box)
        return frame

    def _build_device_panel(self, title: str, subtitle: str, kind: str):
        if kind == "session":
            frame = self._panel(title, subtitle, self._session_tools)
            self.session_body = tk.Frame(frame, bg=PANEL)
            self.session_body.pack(fill="x", padx=18, pady=(0, 18))
            return

        frame = self._panel(title, subtitle)
        body = tk.Frame(frame, bg=PANEL)
        body.pack(fill="x", padx=18, pady=(0, 16))
        setattr(self, f"{kind}_body", body)

    def _session_tools(self, box):
        self.auto_var = tk.BooleanVar(value=True)
        tk.Checkbutton(box, text="记住并自动套用", variable=self.auto_var,
                       command=self.on_auto_apply, bg=PANEL, fg=MUTED,
                       activebackground=PANEL, selectcolor=PANEL2,
                       font=FONT_SMALL).pack(side="left", padx=(0, 10))
        tk.Button(box, text="+ 手动添加", command=self.show_add_dialog,
                  bg=PANEL2, fg=TEXT, font=FONT_SMALL, relief="flat",
                  padx=8, pady=3, cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(box, text="全部恢复默认", command=self.on_reset_all,
                  bg=PANEL2, fg="#ff9d9d", font=FONT_SMALL, relief="flat",
                  padx=8, pady=3, cursor="hand2").pack(side="left")

    def _build_session_panel(self):
        self._build_device_panel("音频会话", "为每个会话指定设备；修改后若未变化请暂停重播", "session")

    # ---------- 卡片渲染 ----------

    def _clear(self, frame):
        for child in list(frame.winfo_children()):
            child.destroy()

    def render(self):
        self.render_devices("device")
        self.render_devices("input")
        self.render_sessions()

    def render_devices(self, kind: str):
        body = getattr(self, f"{kind}_body")
        devices = self.state.get("devices" if kind == "device" else "input_devices", [])
        fp = json.dumps([(d.get("id"), d.get("name"), d.get("default"), d.get("volume"),
                          d.get("muted"), d.get("assigned_count")) for d in devices])
        prev = getattr(self, f"{kind}_fp")
        if fp == prev:
            return
        setattr(self, f"{kind}_fp", fp)
        self._clear(body)
        if not devices:
            tk.Label(body, text=f"没有检测到{'输出' if kind == 'device' else '输入'}设备",
                     bg=PANEL, fg=MUTED, font=FONT_SMALL, pady=16).pack()
            return

        for d in devices:
            card = self._device_card(body, d, kind)
            card.pack(fill="x", pady=(0, 8))

    def _device_card(self, parent, d: dict, kind: str) -> tk.Frame:
        is_default = bool(d.get("default"))
        muted = bool(d.get("muted"))
        vol = int(d.get("volume", 100))
        dev_id = str(d.get("id", ""))
        name = d.get("name", "")

        card = tk.Frame(parent, bg=PANEL2, highlightthickness=1,
                        highlightbackground=ACCENT if is_default else LINE, padx=12, pady=10)
        top = tk.Frame(card, bg=PANEL2)
        top.pack(fill="x")
        icon = "🔊" if kind == "device" else "🎤"
        tk.Label(top, text=icon, bg=PANEL2, fg=TEXT, font=("Segoe UI Emoji", 14)).pack(side="left", padx=(0, 8))
        label = tk.Label(top, text=name, bg=PANEL2,
                         fg=GREEN if is_default else TEXT,
                         font=("Microsoft YaHei UI", 10, "bold"), anchor="w")
        label.pack(side="left", fill="x", expand=True)
        meta = []
        if is_default:
            meta.append("系统默认")
        if muted:
            meta.append("已静音")
        if d.get("assigned_count"):
            meta.append(f"{d['assigned_count']} 个会话")
        if meta:
            tk.Label(top, text=" · ".join(meta), bg=PANEL2, fg=MUTED, font=FONT_SMALL).pack(side="left", padx=(8, 0))
        if not is_default:
            tk.Button(top, text="设为默认", relief="flat", bg=PANEL, fg=MUTED,
                      font=FONT_SMALL, padx=7, pady=2, cursor="hand2",
                      command=lambda: self.run_in_thread(
                          lambda: self._do_set_default(kind, dev_id))).pack(side="right")

        row = tk.Frame(card, bg=PANEL2)
        row.pack(fill="x", pady=(8, 0))
        mute_btn = tk.Button(row, text="静音" if not muted else "取消静音",
                             relief="flat", bg=PANEL, fg=RED if muted else MUTED,
                             font=FONT_SMALL, padx=7, pady=1, cursor="hand2",
                             command=lambda: self.run_in_thread(
                                 lambda: self._do_mute_device(kind, dev_id, not muted)))
        mute_btn.pack(side="left", padx=(0, 8))

        scale = ttk.Scale(row, from_=0, to=100, orient="horizontal", value=vol)
        scale.pack(side="left", fill="x", expand=True)
        value_lbl = tk.Label(row, text=f"{vol}%", bg=PANEL2, fg=MUTED, font=FONT_SMALL, width=5, anchor="e")
        value_lbl.pack(side="left", padx=(8, 0))

        key = (kind, dev_id)

        def preview(v):
            val = int(float(v))
            value_lbl.configure(text=f"{val}%")

        def commit_volume():
            val = int(float(scale.get()))
            self._commit_device_volume(kind, dev_id, val)

        def on_scale_release(_event):
            commit_volume()

        def on_wheel(event):
            delta = 1 if (event.delta > 0 or getattr(event, "num", 0) == 4) else -1
            val = max(0, min(100, int(float(scale.get())) + delta * 5))
            scale.set(val)
            preview(val)
            self.pending_volume[key] = (kind, dev_id, val, commit_volume)
            self.root.after(150, lambda: self._flush_volume(key))
            return "break"

        scale.configure(command=preview)
        scale.bind("<ButtonRelease-1>", on_scale_release)
        for widget in (card, top, label, row, mute_btn, value_lbl, scale):
            widget.bind("<MouseWheel>", on_wheel)
            widget.bind("<Button-4>", on_wheel)
            widget.bind("<Button-5>", on_wheel)

        def on_click(_event):
            self.run_in_thread(lambda: self._do_route_all(kind, dev_id))
        for widget in (card, top, label):
            widget.bind("<Button-1>", on_click, add="+")
        return card

    def _flush_volume(self, key):
        item = self.pending_volume.pop(key, None)
        if item:
            item[3]()

    def _commit_device_volume(self, kind, dev_id, volume):
        self.run_in_thread(lambda: self._do_device_volume(kind, dev_id, volume))

    # ---------- 会话渲染 ----------

    def render_sessions(self):
        sessions = self.state.get("sessions", [])
        devices = self.state.get("devices", [])
        inputs = self.state.get("input_devices", [])
        fp = json.dumps([(s.get("pid"), s.get("name"), s.get("display"), s.get("device_id"),
                          s.get("volume"), s.get("muted"), s.get("input_device"),
                          s.get("input_volume"), s.get("input_muted"), s.get("has_input"),
                          s.get("manual"), s.get("routable")) for s in sessions])
        if fp == self.session_fp:
            return
        self.session_fp = fp
        self._clear(self.session_body)
        if not sessions:
            tk.Label(self.session_body, text="暂时没有音频会话，播放任意音频后会自动出现",
                     bg=PANEL, fg=MUTED, font=FONT_SMALL, pady=18).pack()
            return

        dev_names = {d["id"]: d["name"] for d in devices}
        inp_names = {d["id"]: d["name"] for d in inputs}
        dev_values = ["系统默认输出"] + [d["name"] for d in devices]
        inp_values = ["系统默认输入"] + [d["name"] for d in inputs]
        dev_ids = [""] + [d["id"] for d in devices]
        inp_ids = [""] + [d["id"] for d in inputs]

        for s in sessions:
            self._session_row(s, dev_names, inp_names, dev_values, inp_values, dev_ids, inp_ids)

    def _session_row(self, s, dev_names, inp_names, dev_values, inp_values, dev_ids, inp_ids):
        row = tk.Frame(self.session_body, bg=PANEL2, highlightthickness=1,
                       highlightbackground=LINE, padx=12, pady=9)
        row.pack(fill="x", pady=(0, 8))
        top = tk.Frame(row, bg=PANEL2)
        top.pack(fill="x")
        name = s.get("name") or s.get("display") or f"PID {s.get('pid')}"
        tk.Label(top, text=name, bg=PANEL2, fg=TEXT,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        tk.Label(top, text=f"  PID {s.get('pid')}", bg=PANEL2, fg=MUTED,
                 font=FONT_SMALL).pack(side="left")

        pid = int(s.get("pid", 0))
        vol = int(s.get("volume", 100))
        iv = int(s.get("input_volume", 100))
        has_input = bool(s.get("has_input"))

        def add_vol_row(parent, value, muted, kind):
            line = tk.Frame(parent, bg=PANEL2)
            line.pack(fill="x", pady=(6, 0))
            prefix = "输出" if kind == "volume" else "输入"
            tk.Label(line, text=prefix, bg=PANEL2, fg=MUTED, font=FONT_SMALL,
                     width=4).pack(side="left")
            mute = tk.Button(line, text="静音" if not muted else "取消",
                             relief="flat", bg=PANEL, fg=RED if muted else MUTED,
                             font=FONT_SMALL, padx=5, pady=1, cursor="hand2")
            mute.pack(side="left", padx=(0, 8))
            scale = ttk.Scale(line, from_=0, to=100, orient="horizontal", value=value)
            scale.pack(side="left", fill="x", expand=True)
            lbl = tk.Label(line, text=f"{value}%", bg=PANEL2, fg=MUTED, font=FONT_SMALL, width=5, anchor="e")
            lbl.pack(side="left", padx=(8, 0))

            path = "/api/volume" if kind == "volume" else "/api/input-volume"
            key = ("session", kind, pid)

            def preview(v):
                lbl.configure(text=f"{int(float(v))}%")

            def do_commit():
                self.run_in_thread(lambda: self._do_session_volume(path, pid, int(float(scale.get()))))
            mute.configure(command=lambda: self.run_in_thread(
                lambda: self._do_session_volume(path, pid, None, not muted)))
            scale.configure(command=preview)
            scale.bind("<ButtonRelease-1>", lambda _e: do_commit())

            def on_wheel(event):
                step = 5 if (event.delta > 0 or getattr(event, "num", 0) == 4) else -5
                val = max(0, min(100, int(float(scale.get())) + step))
                scale.set(val)
                preview(val)
                self.pending_volume[key] = ("session", path, pid, do_commit)
                self.root.after(150, lambda: self._flush_volume(key))
                return "break"
            for w in (line, scale, lbl, mute):
                w.bind("<MouseWheel>", on_wheel)
                w.bind("<Button-4>", on_wheel)
                w.bind("<Button-5>", on_wheel)
            return line

        add_vol_row(row, vol, bool(s.get("muted")), "volume")
        add_vol_row(row, iv, bool(s.get("input_muted")), "input")

        bottom = tk.Frame(row, bg=PANEL2)
        bottom.pack(fill="x", pady=(8, 0))
        dev_combo = ttk.Combobox(bottom, values=dev_values, state="readonly", width=22, font=FONT_SMALL)
        dev_combo.set(dev_names.get(s.get("device_id"), "系统默认输出") if s.get("device_id") else "系统默认输出")
        dev_combo.pack(side="left")
        dev_combo.bind("<<ComboboxSelected>>", lambda _e: self.run_in_thread(
            lambda: self._do_route(pid, "device", dev_ids[dev_combo.current()])))

        inp_combo = ttk.Combobox(bottom, values=inp_values, state="readonly", width=22, font=FONT_SMALL)
        inp_combo.set(inp_names.get(s.get("input_device"), "系统默认输入") if s.get("input_device") else "系统默认输入")
        inp_combo.pack(side="left", padx=(8, 0))
        inp_combo.configure(state="disabled" if s.get("manual") else "readonly")
        inp_combo.bind("<<ComboboxSelected>>", lambda _e: self.run_in_thread(
            lambda: self._do_route(pid, "input", inp_ids[inp_combo.current()])))

        if s.get("routable") and s.get("device_id"):
            tk.Button(bottom, text="↺", relief="flat", bg=PANEL, fg=MUTED,
                      font=FONT_SMALL, padx=6, cursor="hand2",
                      command=lambda: self.run_in_thread(lambda: self._do_route(pid, "device", None))).pack(side="left", padx=(8, 0))

    # ---------- 数据操作 ----------

    def load(self):
        status = self.api("/api/auth-status")
        self.root.after(0, self._apply_auth, status)
        self.state = self.api("/api/state")
        self.root.after(0, self._apply_state)

    def _apply_auth(self, status):
        self.auth = status
        local = bool(status.get("local"))
        authed = bool(status.get("authenticated"))
        self.auth_label.configure(text="本机已解锁" if local else ("管理已解锁" if authed else "只读模式"),
                                  fg=GREEN if (local or authed) else ORANGE)
        self.auth_btn.pack_forget() if local else self.auth_btn.pack(side="left", padx=(0, 8))
        self.auth_btn.configure(text="退出登录" if authed else ("登录" if status.get("configured") else "设置密码"))

    def _apply_state(self):
        self.render()
        devices = len(self.state.get("devices", []))
        inputs = len(self.state.get("input_devices", []))
        sessions = len(self.state.get("sessions", []))
        self.status_label.configure(
            text=f"● {devices} 输出 · {inputs} 输入 · {sessions} 会话", fg=GREEN)
        self.auto_var.set(bool(self.state.get("auto_apply")))

    def _do_device_volume(self, kind, dev_id, volume):
        self.api("/api/device-volume", {"device_id": dev_id, "volume": volume})
        self.load()

    def _do_mute_device(self, kind, dev_id, muted):
        self.api("/api/device-volume", {"device_id": dev_id, "muted": muted})
        self.load()

    def _do_set_default(self, kind, dev_id):
        path = "/api/default" if kind == "device" else "/api/default-input"
        self.api(path, {"device_id": dev_id})
        self.load()

    def _do_route_all(self, kind, dev_id):
        path = "/api/route-all" if kind == "device" else "/api/route-all-input"
        result = self.api(path, {"device_id": dev_id})
        self.load()
        self.root.after(0, self.toast, f"已切换 {result.get('succeeded', 0)}/{result.get('total', 0)} 个会话", "success")

    def _do_session_volume(self, path, pid, volume=None, muted=None):
        body = {"pid": pid}
        if volume is not None:
            body["volume"] = volume
        if muted is not None:
            body["muted"] = muted
        self.api(path, body)
        self.load()

    def _do_route(self, pid, kind, dev_id):
        path = "/api/route" if kind == "device" else "/api/route-input"
        self.api(path, {"pid": pid, "device_id": dev_id})
        self.load()

    def on_auto_apply(self):
        self.run_in_thread(lambda: (self.api("/api/rules", {"auto_apply": self.auto_var.get()}), self.load()))

    def on_reset_all(self):
        if not messagebox.askyesno("恢复默认", "清除所有已保存的路由规则？", parent=self.root):
            return
        self.run_in_thread(lambda: (self.api("/api/reset-all", {}), self.load()))

    def on_auth_click(self):
        if self.auth.get("authenticated"):
            self.run_in_thread(lambda: (self.api("/api/auth-logout", {}), self.load()))
        else:
            self.prompt_auth(bool(self.auth.get("configured")))

    # ---------- 弹窗 ----------

    def prompt_auth(self, configured: bool) -> bool:
        # 可能在后台线程被调用，切回主线程创建窗口
        if threading.current_thread() is not threading.main_thread():
            box: dict = {}

            def show():
                box["result"] = self.prompt_auth(configured)
                self._auth_done.set()

            self.root.after(0, show)
            self._auth_done.wait()
            return bool(box.get("result"))
        return self._prompt_auth_main(configured)

    def _prompt_auth_main(self, configured: bool) -> bool:
        result = []
        win = tk.Toplevel(self.root)
        win.title("管理密码")
        win.configure(bg=PANEL)
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text="设置管理密码" if not configured else "输入管理密码",
                 bg=PANEL, fg=TEXT, font=("Microsoft YaHei UI", 11, "bold")).pack(padx=22, pady=(18, 6))
        tk.Label(win, text="首次使用请设置至少 6 位密码" if not configured else "输入管理密码以解锁操作",
                 bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(padx=22)
        p1 = tk.Entry(win, show="*", font=FONT, width=28)
        p1.pack(padx=22, pady=(16, 6))
        p1.focus_set()
        p2 = None
        if not configured:
            p2 = tk.Entry(win, show="*", font=FONT, width=28)
            p2.pack(padx=22, pady=(0, 6))
        err = tk.Label(win, text="", bg=PANEL, fg=RED, font=FONT_SMALL)
        err.pack(padx=22)

        def submit():
            password = p1.get()
            if not password:
                err.configure(text="请输入密码")
                return
            if p2 is not None:
                if len(password) < 6:
                    err.configure(text="密码至少 6 位")
                    return
                if password != p2.get():
                    err.configure(text="两次输入不一致")
                    return
            try:
                self.api("/api/auth-setup" if not configured else "/api/auth-login", {"password": password})
                result.append(True)
                win.destroy()
            except Exception as exc:  # noqa: BLE001
                err.configure(text=str(exc))

        def cancel():
            result.append(False)
            win.destroy()

        tk.Button(win, text="取消", command=cancel, bg=PANEL2, fg=MUTED,
                  font=FONT_SMALL, relief="flat", padx=12, pady=4).pack(side="right", padx=(6, 18), pady=(6, 18))
        tk.Button(win, text="确定", command=submit, bg=ACCENT, fg="#ffffff",
                  font=FONT_SMALL, relief="flat", padx=14, pady=4).pack(side="right", pady=(6, 18))
        win.bind("<Escape>", lambda _e: cancel())
        p1.bind("<Return>", lambda _e: submit())
        if p2:
            p2.bind("<Return>", lambda _e: submit())
        self.root.wait_window(win)
        self.run_in_thread(self.load)
        return bool(result and result[0])

    def show_add_dialog(self):
        processes = []
        try:
            processes = self.api("/api/processes").get("processes", [])
        except Exception as exc:  # noqa: BLE001
            self.toast(str(exc), "error")
            return
        win = tk.Toplevel(self.root)
        win.title("手动添加音频会话")
        win.configure(bg=PANEL)
        win.geometry("520x440")
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text="选择进程与输出设备（目标需先播放过一次声音）",
                 bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(padx=18, pady=(14, 8))
        search = tk.Entry(win, font=FONT)
        search.pack(fill="x", padx=18)
        search.focus_set()
        devices = self.state.get("devices", [])
        dev_combo = ttk.Combobox(win, values=["系统默认输出"] + [d["name"] for d in devices], state="readonly")
        dev_combo.current(0)
        dev_combo.pack(fill="x", padx=18, pady=(8, 4))

        listbox = tk.Listbox(win, bg=PANEL2, fg=TEXT, font=FONT_SMALL,
                             selectbackground=ACCENT, highlightthickness=0)
        listbox.pack(fill="both", expand=True, padx=18, pady=(6, 10))

        def refresh_list():
            q = search.get().lower()
            listbox._items = [p for p in processes if not q or q in p["name"].lower() or q in str(p["pid"])][:150]
            listbox.delete(0, "end")
            for p in listbox._items:
                listbox.insert("end", f"{p['name']}  (PID {p['pid']})")
        search.bind("<KeyRelease>", lambda _e: refresh_list())
        refresh_list()

        def confirm():
            sel = listbox.curselection()
            if not sel:
                return
            proc = listbox._items[sel[0]]
            idx = dev_combo.current()
            dev_id = devices[idx - 1]["id"] if idx > 0 else None
            try:
                self.api("/api/route", {"pid": proc["pid"], "device_id": dev_id})
                self.load()
                self.toast(f"已为 {proc['name']} 预置设备", "success")
                win.destroy()
            except Exception as exc:  # noqa: BLE001
                self.toast(str(exc), "error")

        tk.Button(win, text="添加", command=confirm, bg=ACCENT, fg="#ffffff",
                  font=FONT_SMALL, relief="flat", padx=14, pady=4).pack(side="right", padx=18, pady=(0, 16))
        tk.Button(win, text="关闭", command=win.destroy, bg=PANEL2, fg=MUTED,
                  font=FONT_SMALL, relief="flat", padx=12, pady=4).pack(side="right", pady=(0, 16))

    # ---------- 事件循环 ----------

    def _on_global_wheel(self, event):
        # 未在卡片上滚动时，滚动内容区
        widget = event.widget
        if isinstance(widget, tk.Canvas) and widget is self.canvas:
            widget.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def schedule_refresh(self):
        if self.timer:
            try:
                self.root.after_cancel(self.timer)
            except tk.TclError:
                pass
        if self.alive:
            self.timer = self.root.after(2500, self._tick)

    def _tick(self):
        if not self.alive:
            return
        if not self.busy:
            self.run_in_thread(self.load)
        else:
            self.schedule_refresh()

    def close(self):
        self.alive = False
        if self.timer:
            try:
                self.root.after_cancel(self.timer)
            except tk.TclError:
                pass
        if self.on_close:
            self.on_close()
        self.root.destroy()


def run(base_url: str, shutdown_event: threading.Event | None = None, on_close=None):
    """阻塞运行桌面窗口。shutdown_event 被置位时自动关闭。"""
    root = tk.Tk()
    app = SoundRouteApp(root, base_url, on_close=on_close)
    app.schedule_refresh()
    app.run_in_thread(app.load)

    def poll():
        if shutdown_event is not None and shutdown_event.is_set():
            app.alive = False
            root.quit()
            return
        root.after(200, poll)

    if shutdown_event is not None:
        root.after(200, poll)
    root.mainloop()
    try:
        root.destroy()
    except tk.TclError:
        pass
