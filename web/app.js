(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const deviceGrid = $("#deviceGrid");
  const inputGrid = $("#inputGrid");
  const appList = $("#appList");
  const emptyState = $("#emptyState");
  const statusEl = $("#status");
  const refreshBtn = $("#refreshBtn");
  const autoApply = $("#autoApply");
  const appCount = $("#appCount");
  const authBadge = $("#authBadge");
  const authBtn = $("#authBtn");
  const authOverlay = $("#authOverlay");
  const authPassword = $("#authPassword");
  const authPassword2 = $("#authPassword2");
  const authError = $("#authError");

  let authConfigured = false;
  let authAuthenticated = false;
  let authLocal = false;
  let authMode = "login";
  let authResolver = null;
  let authPromise = null;

  let state = null;
  let deviceFingerprint = "";
  let inputFingerprint = "";
  let appFingerprint = "";
  let busy = false;
  let volumeDragging = false;

  const escapeHtml = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

  function toast(message, kind = "info") {
    const box = document.createElement("div");
    box.className = `toast ${kind}`;
    box.innerHTML = message;
    $("#toasts").appendChild(box);
    setTimeout(() => box.remove(), 4200);
  }

  function setStatus(online, text) {
    statusEl.className = `status ${online ? "online" : "offline"}`;
    statusEl.querySelector("span").textContent = text;
  }

  async function api(path, body, retried = false) {
    const options = body === undefined
      ? { method: "GET" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({ ok: false, error: "响应解析失败" }));
    if (response.status === 401 && data.auth_required && !retried) {
      const ok = await openAuth(data.configured ? "login" : "setup");
      if (ok) return api(path, body, true);
      throw new Error("需要管理密码才能操作");
    }
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || `请求失败 (${response.status})`);
    }
    return data;
  }

  function renderAuth() {
    document.body.classList.toggle("read-only", !authAuthenticated);
    authBadge.classList.toggle("unlocked", authAuthenticated);
    authBadge.textContent = authLocal ? "本机已解锁" : (authAuthenticated ? "管理已解锁" : "只读模式");
    authBtn.classList.toggle("hidden", authLocal);
    authBtn.textContent = authAuthenticated ? "退出登录" : (authConfigured ? "登录" : "设置密码");
  }

  async function loadAuthStatus() {
    try {
      const data = await api("/api/auth-status");
      authConfigured = !!data.configured;
      authLocal = !!data.local;
      authAuthenticated = !!data.authenticated;
      renderAuth();
    } catch (err) {
      // 连接失败时保持只读，不影响查看
    }
  }

  function openAuth(mode) {
    if (authPromise) return authPromise;
    authMode = mode;
    $("#authTitle").textContent = mode === "setup" ? "设置管理密码" : "输入管理密码";
    $("#authDesc").textContent = mode === "setup"
      ? "首次使用请设置管理密码，之后修改设置需输入该密码；仅查看无需登录。"
      : "输入管理密码后即可修改设备与路由设置；仅查看无需登录。";
    authPassword2.classList.toggle("hidden", mode !== "setup");
    authPassword.value = "";
    authPassword2.value = "";
    authError.textContent = "";
    authOverlay.classList.remove("hidden");
    authPassword.focus();
    authPromise = new Promise((resolve) => { authResolver = resolve; });
    return authPromise;
  }

  function closeAuth(result) {
    authOverlay.classList.add("hidden");
    authPromise = null;
    const resolve = authResolver;
    authResolver = null;
    if (resolve) resolve(result);
  }

  async function submitAuth() {
    const password = authPassword.value;
    if (!password) { authError.textContent = "请输入管理密码"; return; }
    if (authMode === "setup") {
      if (password.length < 6) { authError.textContent = "密码至少 6 位"; return; }
      if (password !== authPassword2.value) { authError.textContent = "两次输入的密码不一致"; return; }
    }
    const path = authMode === "setup" ? "/api/auth-setup" : "/api/auth-login";
    $("#authOk").disabled = true;
    try {
      await api(path, { password });
      authConfigured = true;
      authAuthenticated = true;
      renderAuth();
      closeAuth(true);
      toast(authMode === "setup" ? "管理密码已设置，已解锁操作" : "已登录，可以修改设置", "success");
    } catch (err) {
      authError.textContent = err.message;
    } finally {
      $("#authOk").disabled = false;
    }
  }

  $("#authOk").addEventListener("click", submitAuth);
  $("#authCancel").addEventListener("click", () => closeAuth(false));
  authOverlay.addEventListener("click", (e) => { if (e.target === authOverlay) closeAuth(false); });
  authPassword.addEventListener("keydown", (e) => { if (e.key === "Enter") submitAuth(); });
  authPassword2.addEventListener("keydown", (e) => { if (e.key === "Enter") submitAuth(); });

  authBtn.addEventListener("click", async () => {
    if (authAuthenticated) {
      try {
        await api("/api/auth-logout", {});
        authAuthenticated = false;
        renderAuth();
        toast("已退出登录，当前为只读模式", "info");
      } catch (err) {
        toast(`退出失败：${escapeHtml(err.message)}`, "error");
      }
      return;
    }
    openAuth(authConfigured ? "login" : "setup");
  });

  async function load(showSpinner = false) {
    if (showSpinner) refreshBtn.classList.add("spin");
    try {
      const data = await api("/api/state");
      state = data;
      setStatus(true, `${data.devices.length} 个输出设备 · ${(data.input_devices || []).length} 个输入设备 · ${data.sessions.length} 个音频会话`);
      autoApply.checked = !!data.auto_apply;
      renderDevices();
      renderInputDevices();
      renderApps();
    } catch (err) {
      setStatus(false, "连接失败，请重新运行启动脚本");
      toast(`读取状态失败：${escapeHtml(err.message)}`, "error");
    } finally {
      refreshBtn.classList.remove("spin");
    }
  }

  function speakerSvg() {
    return '<svg viewBox="0 0 24 24" fill="none"><path d="M4 9v6h4l5 4V5L8 9H4Z" fill="currentColor"/><path d="M16.5 9a4 4 0 0 1 0 6M19 6.5a7.5 7.5 0 0 1 0 11" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
  }

  function volumeSvg(muted) {
    return muted
      ? '<svg viewBox="0 0 24 24" fill="none"><path d="M4 9v6h4l5 4V5L8 9H4Z" fill="currentColor"/><path d="m17 9 5 6m0-6-5 6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>'
      : '<svg viewBox="0 0 24 24" fill="none"><path d="M4 9v6h4l5 4V5L8 9H4Z" fill="currentColor"/><path d="M16 9a4 4 0 0 1 0 6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  }

  function micSvg(muted) {
    const base = '<rect x="9" y="3" width="6" height="11" rx="3" stroke="currentColor" stroke-width="1.7"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>';
    return muted
      ? `<svg viewBox="0 0 24 24" fill="none">${base}<path d="m4 4 16 16" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`
      : `<svg viewBox="0 0 24 24" fill="none">${base}</svg>`;
  }

  function renderDevices() {
    const devices = state.devices;
    const fp = JSON.stringify(devices.map((d) => [d.id, d.name, d.default, d.assigned_count, d.volume, d.muted]));
    if (fp === deviceFingerprint) return;
    deviceFingerprint = fp;

    if (!devices.length) {
      deviceGrid.innerHTML = '<div class="empty-state"><p>没有检测到输出设备</p></div>';
      return;
    }

    deviceGrid.innerHTML = devices.map((d, i) => {
      const vol = Math.max(0, Math.min(100, Number(d.volume ?? 100)));
      const meta = [d.muted ? "已静音" : "", d.assigned_count ? `${d.assigned_count} 个音频会话已指定` : ""].filter(Boolean).join(" · ");
      return `
      <div class="device-card ${d.default ? "active" : ""}" data-device="${escapeHtml(d.id)}" title="点击：把全部音频会话切到 ${escapeHtml(d.name)}">
        <div class="dev-icon ${d.default ? "speaker" : ""}">${speakerSvg()}</div>
        <div class="dev-info">
          <div class="dev-name"><span class="dev-title">${escapeHtml(d.name)}</span></div>
          ${(d.default || meta) ? `<div class="dev-sub">${d.default ? '<span class="dev-badge">系统默认输出</span>' : ""}${meta ? `<span class="dev-meta">${meta}</span>` : ""}</div>` : ""}
        </div>
        ${d.default ? "" : `<button class="dev-action" data-default="${escapeHtml(d.id)}" title="设为系统默认输出设备">设为默认</button>`}
        <div class="vol-row">
          <button class="mute-btn device-mute ${d.muted ? "muted" : ""}" data-device="${escapeHtml(d.id)}" title="${d.muted ? "取消静音" : "静音"}">${volumeSvg(d.muted)}</button>
          <input class="vol-slider device-vol" type="range" min="0" max="100" value="${vol}" data-device="${escapeHtml(d.id)}" style="--fill:${vol}%" title="音量 ${vol}%">
          <span class="vol-value">${vol}%</span>
        </div>
      </div>`;
    }).join("");
  }

  function renderInputDevices() {
    const devices = state.input_devices || [];
    const fp = JSON.stringify(devices.map((d) => [d.id, d.name, d.default, d.assigned_count, d.volume, d.muted]));
    if (fp === inputFingerprint) return;
    inputFingerprint = fp;

    if (!devices.length) {
      inputGrid.innerHTML = '<div class="empty-state"><p>没有检测到输入设备</p></div>';
      return;
    }

    inputGrid.innerHTML = devices.map((d) => {
      const vol = Math.max(0, Math.min(100, Number(d.volume ?? 100)));
      const meta = [d.muted ? "已静音" : "", d.assigned_count ? `${d.assigned_count} 个音频会话已指定` : ""].filter(Boolean).join(" · ");
      return `
      <div class="device-card ${d.default ? "active" : ""}" data-device="${escapeHtml(d.id)}" title="点击：把全部使用麦克风的音频会话切到 ${escapeHtml(d.name)}">
        <div class="dev-icon ${d.default ? "speaker" : ""}">${micSvg(d.muted)}</div>
        <div class="dev-info">
          <div class="dev-name"><span class="dev-title">${escapeHtml(d.name)}</span></div>
          ${(d.default || meta) ? `<div class="dev-sub">${d.default ? '<span class="dev-badge">系统默认输入</span>' : ""}${meta ? `<span class="dev-meta">${meta}</span>` : ""}</div>` : ""}
        </div>
        ${d.default ? "" : `<button class="dev-action" data-default-input="${escapeHtml(d.id)}" title="设为系统默认输入设备">设为默认</button>`}
        <div class="vol-row">
          <button class="mute-btn input-mute ${d.muted ? "muted" : ""}" data-device="${escapeHtml(d.id)}" title="${d.muted ? "取消静音" : "静音"}">${micSvg(d.muted)}</button>
          <input class="vol-slider input-vol" type="range" min="0" max="100" value="${vol}" data-device="${escapeHtml(d.id)}" style="--fill:${vol}%" title="音量 ${vol}%">
          <span class="vol-value">${vol}%</span>
        </div>
      </div>`;
    }).join("");
  }

  function appFingerprintOf(sessions, devices) {
    return JSON.stringify({
      d: devices.map((x) => [x.id, x.name]),
      s: sessions.map((x) => [x.pid, x.name, x.display, x.device_id, x.device_name, x.routable, x.system, x.manual, x.volume, x.muted, x.input_device, x.input_name, x.has_input, x.input_volume, x.input_muted]),
    });
  }

  function avatar(session) {
    const name = session.name || session.display || "?";
    if (session.icon) return `<img src="${session.icon}" alt="">`;
    const letter = name.replace(/\.[^.]+$/, "").slice(0, 1).toUpperCase();
    let hash = 0;
    for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
    const hue = hash % 360;
    return `<span style="background:linear-gradient(145deg,hsl(${hue} 55% 48%),hsl(${(hue + 35) % 360} 55% 38%))">${escapeHtml(letter)}</span>`;
  }

  function renderApps() {
    const fp = appFingerprintOf(state.sessions, state.devices);
    appCount.textContent = String(state.sessions.length);
    emptyState.classList.toggle("hidden", state.sessions.length > 0);
    appList.classList.toggle("hidden", state.sessions.length === 0);
    if (fp === appFingerprint) return;
    appFingerprint = fp;

    const options = [
      '<option value="">系统默认输出</option>',
      ...state.devices.map((d) => `<option value="${escapeHtml(d.id)}">${escapeHtml(d.name)}</option>`),
    ].join("");
    const inputOptions = [
      '<option value="">系统默认输入</option>',
      ...(state.input_devices || []).map((d) => `<option value="${escapeHtml(d.id)}">${escapeHtml(d.name)}</option>`),
    ].join("");

    appList.innerHTML = state.sessions.map((s) => {
      const vol = Math.max(0, Math.min(100, Number(s.volume ?? 100)));
      const iv = Math.max(0, Math.min(100, Number(s.input_volume ?? 100)));
      const volDisabled = s.manual ? "disabled" : "";
      return `
        <div class="app-row" data-pid="${s.pid}">
          <div class="app-icon">${avatar(s)}</div>
          <div class="app-main">
            <div class="app-head">
              <div class="app-name">${escapeHtml(s.name || s.display || `PID ${s.pid}`)}<span class="pid">PID ${s.pid}</span></div>
            </div>
            <div class="vol-row">
              <button class="mute-btn ${s.muted ? "muted" : ""}" data-pid="${s.pid}" title="${s.muted ? "取消静音" : "静音"}" ${volDisabled}>${volumeSvg(s.muted)}</button>
              <input class="vol-slider" type="range" min="0" max="100" value="${vol}" data-pid="${s.pid}" style="--fill:${vol}%" title="音量 ${vol}%" ${volDisabled}>
              <span class="vol-value">${vol}%</span>
            </div>
            <div class="vol-row input-vol-row">
              <button class="mute-btn input-mute-btn ${s.input_muted ? "muted" : ""}" data-pid="${s.pid}" title="${s.has_input ? (s.input_muted ? "取消输入静音" : "输入静音") : "暂无输入会话"}" ${s.has_input ? "" : "disabled"}>${micSvg(s.input_muted)}</button>
              <input class="vol-slider input-vol-slider" type="range" min="0" max="100" value="${iv}" data-pid="${s.pid}" style="--fill:${iv}%" title="${s.has_input ? `输入音量 ${iv}%` : "暂无输入会话，音频会话使用麦克风后可调"}" ${s.has_input ? "" : "disabled"}>
              <span class="vol-value">${iv}%</span>
            </div>
          </div>
          <div class="select-stack">
            <select class="device-select" data-pid="${s.pid}" ${s.routable ? "" : "disabled"} title="输出设备">${options}</select>
            <select class="input-select" data-pid="${s.pid}" ${s.manual ? "disabled" : ""} title="输入设备">${inputOptions}</select>
          </div>
          <button class="reset-btn" data-pid="${s.pid}" title="恢复系统默认输出" ${s.routable && s.device_id ? "" : "disabled"}>↺</button>
        </div>`;
    }).join("");

    appList.querySelectorAll(".device-select").forEach((sel) => {
      const s = state.sessions.find((x) => x.pid === Number(sel.dataset.pid));
      if (s) sel.value = s.device_id || "";
    });
    appList.querySelectorAll(".input-select").forEach((sel) => {
      const s = state.sessions.find((x) => x.pid === Number(sel.dataset.pid));
      if (s) sel.value = s.input_device || "";
    });
  }

  deviceGrid.addEventListener("input", (e) => {
    if (!e.target.matches(".device-vol")) return;
    e.target.closest(".device-card").querySelector(".vol-value").textContent = `${e.target.value}%`;
    e.target.style.setProperty("--fill", `${e.target.value}%`);
    volumeDragging = true;
  });

  deviceGrid.addEventListener("change", async (e) => {
    if (!e.target.matches(".device-vol")) return;
    const devId = e.target.dataset.device;
    const volume = Number(e.target.value);
    try {
      await api("/api/device-volume", { device_id: devId, volume });
      const dev = state.devices.find((d) => d.id === devId);
      if (dev) dev.volume = volume;
      e.target.title = `音量 ${volume}%`;
    } catch (err) {
      toast(`输出设备音量设置失败：${escapeHtml(err.message)}`, "error");
      const dev = state.devices.find((d) => d.id === devId);
      const fallback = dev ? dev.volume : 100;
      e.target.value = fallback;
      e.target.style.setProperty("--fill", `${fallback}%`);
      e.target.closest(".device-card").querySelector(".vol-value").textContent = `${fallback}%`;
    } finally {
      volumeDragging = false;
    }
  });

  deviceGrid.addEventListener("click", async (e) => {
    if (e.target.closest(".device-vol")) { e.stopPropagation(); return; }
    const muteBtn = e.target.closest(".device-mute");
    if (muteBtn) {
      e.stopPropagation();
      if (busy || !state) return;
      const devId = muteBtn.dataset.device;
      const dev = state.devices.find((d) => d.id === devId);
      busy = true;
      try {
        await api("/api/device-volume", { device_id: devId, muted: !dev?.muted });
        await load();
      } catch (err) {
        toast(`输出设备静音设置失败：${escapeHtml(err.message)}`, "error");
      } finally { busy = false; }
      return;
    }
    if (busy || !state) return;
    const defaultBtn = e.target.closest("[data-default]");
    if (defaultBtn) {
      e.stopPropagation();
      const id = defaultBtn.dataset.default;
      const dev = state.devices.find((d) => d.id === id);
      busy = true;
      try {
        await api("/api/default", { device_id: id });
        toast(`已将系统默认输出设备设为 <b>${escapeHtml(dev?.name || "")}</b>`, "success");
        await load();
      } catch (err) {
        toast(`设置系统默认输出设备失败：${escapeHtml(err.message)}`, "error");
      } finally { busy = false; }
      return;
    }
    const card = e.target.closest(".device-card");
    if (!card) return;
    const id = card.dataset.device;
    const dev = state.devices.find((d) => d.id === id);
    const count = state.sessions.filter((s) => s.routable).length;
    if (!count) {
      toast("当前没有可切换的音频会话", "info");
      return;
    }
    busy = true;
    try {
      const result = await api("/api/route-all", { device_id: id });
      toast(`已把 <b>${result.succeeded}/${result.total}</b> 个音频会话切到 <b>${escapeHtml(dev?.name || "")}</b>${result.failed?.length ? "，部分音频会话失败" : ""}`, "success");
      await load();
    } catch (err) {
      toast(`切换失败：${escapeHtml(err.message)}`, "error");
    } finally { busy = false; }
  });

  inputGrid.addEventListener("input", (e) => {
    if (!e.target.matches(".input-vol")) return;
    e.target.closest(".device-card").querySelector(".vol-value").textContent = `${e.target.value}%`;
    e.target.style.setProperty("--fill", `${e.target.value}%`);
    volumeDragging = true;
  });

  inputGrid.addEventListener("change", async (e) => {
    if (!e.target.matches(".input-vol")) return;
    const devId = e.target.dataset.device;
    const volume = Number(e.target.value);
    try {
      await api("/api/device-volume", { device_id: devId, volume });
      const dev = (state.input_devices || []).find((d) => d.id === devId);
      if (dev) dev.volume = volume;
      e.target.title = `音量 ${volume}%`;
    } catch (err) {
      toast(`输入设备音量设置失败：${escapeHtml(err.message)}`, "error");
      const dev = (state.input_devices || []).find((d) => d.id === devId);
      const fallback = dev ? dev.volume : 100;
      e.target.value = fallback;
      e.target.style.setProperty("--fill", `${fallback}%`);
      e.target.closest(".device-card").querySelector(".vol-value").textContent = `${fallback}%`;
    } finally {
      volumeDragging = false;
    }
  });

  inputGrid.addEventListener("click", async (e) => {
    if (busy || !state) return;
    const defaultBtn = e.target.closest("[data-default-input]");
    if (defaultBtn) {
      e.stopPropagation();
      const id = defaultBtn.dataset.defaultInput;
      const dev = (state.input_devices || []).find((d) => d.id === id);
      busy = true;
      try {
        await api("/api/default-input", { device_id: id });
        toast(`已将系统默认输入设备设为 <b>${escapeHtml(dev?.name || "")}</b>`, "success");
        await load();
      } catch (err) {
        toast(`设置系统默认输入设备失败：${escapeHtml(err.message)}`, "error");
      } finally { busy = false; }
      return;
    }
    const muteBtn = e.target.closest(".input-mute");
    if (muteBtn) {
      const devId = muteBtn.dataset.device;
      const dev = (state.input_devices || []).find((d) => d.id === devId);
      busy = true;
      try {
        await api("/api/device-volume", { device_id: devId, muted: !dev?.muted });
        await load();
      } catch (err) {
        toast(`输入设备静音设置失败：${escapeHtml(err.message)}`, "error");
      } finally { busy = false; }
      return;
    }
    const card = e.target.closest(".device-card");
    if (!card) return;
    const id = card.dataset.device;
    const dev = (state.input_devices || []).find((d) => d.id === id);
    const count = state.sessions.filter((s) => s.routable && s.has_input).length;
    if (!count) {
      toast("当前没有使用输入设备的音频会话", "info");
      return;
    }
    busy = true;
    try {
      const result = await api("/api/route-all-input", { device_id: id });
      toast(`已把 <b>${result.succeeded}/${result.total}</b> 个音频会话切到 <b>${escapeHtml(dev?.name || "")}</b>${result.failed?.length ? "，部分音频会话失败" : ""}`, "success");
      await load();
    } catch (err) {
      toast(`输入设备切换失败：${escapeHtml(err.message)}`, "error");
    } finally { busy = false; }
  });

  // 设备卡片上滚动滚轮调整音量（输出/输入通用）
  function paintDeviceVolume(grid, devId, volume) {
    const slider = [...grid.querySelectorAll(".vol-slider")].find((el) => el.dataset.device === devId);
    if (!slider) return;
    slider.value = volume;
    slider.style.setProperty("--fill", `${volume}%`);
    slider.title = `音量 ${volume}%`;
    const valueEl = slider.closest(".device-card")?.querySelector(".vol-value");
    if (valueEl) valueEl.textContent = `${volume}%`;
  }

  function bindCardWheel(grid, getDevices) {
    let timer = null;
    const pending = new Map();
    grid.addEventListener("wheel", (e) => {
      const card = e.target.closest(".device-card");
      if (!card) return;
      const slider = card.querySelector(".vol-slider");
      if (!slider || slider.disabled) return;
      e.preventDefault();
      const cur = Number(slider.value);
      const next = Math.max(0, Math.min(100, cur + (e.deltaY < 0 ? 5 : -5)));
      if (next === cur) return;
      paintDeviceVolume(grid, slider.dataset.device, next);
      pending.set(slider.dataset.device, next);
      volumeDragging = true;
      clearTimeout(timer);
      timer = setTimeout(commit, 150);
    }, { passive: false });

    async function commit() {
      if (!pending.size) return;
      const batch = [...pending.entries()];
      pending.clear();
      try {
        await Promise.all(batch.map(async ([devId, volume]) => {
          try {
            await api("/api/device-volume", { device_id: devId, volume });
            const dev = getDevices().find((d) => d.id === devId);
            if (dev) dev.volume = volume;
            paintDeviceVolume(grid, devId, volume);
          } catch (err) {
            toast(`设备音量设置失败：${escapeHtml(err.message)}`, "error");
            const dev = getDevices().find((d) => d.id === devId);
            paintDeviceVolume(grid, devId, dev ? dev.volume : 100);
          }
        }));
      } finally {
        volumeDragging = false;
      }
    }
  }

  bindCardWheel(deviceGrid, () => state?.devices || []);
  bindCardWheel(inputGrid, () => state?.input_devices || []);

  appList.addEventListener("change", async (e) => {
    if (e.target.matches(".input-select")) {
      if (busy) return;
      const pid = Number(e.target.dataset.pid);
      const devId = e.target.value || null;
      const session = state.sessions.find((x) => x.pid === pid);
      busy = true;
      try {
        await api("/api/route-input", { pid, device_id: devId });
        const dev = (state.input_devices || []).find((d) => d.id === devId);
        if (session) {
          session.input_device = devId || "";
          session.input_name = dev ? dev.name : "系统默认输入";
        }
        toast(`${escapeHtml(session?.name || `PID ${pid}`)} 输入设备 → <b>${escapeHtml(dev?.name || "系统默认输入")}</b>`, "success");
        await load();
      } catch (err) {
        toast(`输入设备设置失败：${escapeHtml(err.message)}`, "error");
        e.target.value = session?.input_device || "";
      } finally { busy = false; }
      return;
    }
    if (!e.target.matches(".device-select") || busy) return;
    const pid = Number(e.target.dataset.pid);
    const deviceId = e.target.value || null;
    const session = state.sessions.find((s) => s.pid === pid);
    busy = true;
    try {
      await api("/api/route", { pid, device_id: deviceId });
      const dev = state.devices.find((d) => d.id === deviceId);
      toast(`${escapeHtml(session?.name || `PID ${pid}`)} 输出设备 → <b>${escapeHtml(dev?.name || "系统默认输出")}</b>`, "success");
      await load();
    } catch (err) {
      toast(`输出设备设置失败：${escapeHtml(err.message)}`, "error");
      e.target.value = session?.device_id || "";
    } finally { busy = false; }
  });

  appList.addEventListener("input", (e) => {
    if (e.target.matches(".input-vol-slider")) {
      e.target.closest(".input-vol-row").querySelector(".vol-value").textContent = `${e.target.value}%`;
      e.target.style.setProperty("--fill", `${e.target.value}%`);
      volumeDragging = true;
      return;
    }
    if (!e.target.matches(".vol-slider")) return;
    e.target.closest(".app-row").querySelector(".vol-value").textContent = `${e.target.value}%`;
    e.target.style.setProperty("--fill", `${e.target.value}%`);
    volumeDragging = true;
  });

  appList.addEventListener("change", async (e) => {
    if (e.target.matches(".input-vol-slider")) {
      const pid = Number(e.target.dataset.pid);
      const volume = Number(e.target.value);
      try {
        await api("/api/input-volume", { pid, volume });
        const s = state.sessions.find((x) => x.pid === pid);
        if (s) s.input_volume = volume;
        e.target.title = `输入音量 ${volume}%`;
      } catch (err) {
        toast(`输入设备音量设置失败：${escapeHtml(err.message)}`, "error");
        const s = state.sessions.find((x) => x.pid === pid);
        const fallback = s ? s.input_volume : 100;
        e.target.value = fallback;
        e.target.style.setProperty("--fill", `${fallback}%`);
        e.target.closest(".input-vol-row").querySelector(".vol-value").textContent = `${fallback}%`;
      } finally { volumeDragging = false; }
      return;
    }
    if (!e.target.matches(".vol-slider")) return;
    const pid = Number(e.target.dataset.pid);
    const volume = Number(e.target.value);
    try {
      await api("/api/volume", { pid, volume });
      const s = state.sessions.find((x) => x.pid === pid);
      if (s) s.volume = volume;
      e.target.title = `音量 ${volume}%`;
    } catch (err) {
      toast(`输出设备音量设置失败：${escapeHtml(err.message)}`, "error");
      const s = state.sessions.find((x) => x.pid === pid);
      const fallback = s ? s.volume : 100;
      e.target.value = fallback;
      e.target.style.setProperty("--fill", `${fallback}%`);
      e.target.closest(".app-row").querySelector(".vol-value").textContent = `${fallback}%`;
    } finally {
      volumeDragging = false;
    }
  });

  appList.addEventListener("click", async (e) => {
    const inputMuteBtn = e.target.closest(".input-mute-btn");
    if (inputMuteBtn && !busy) {
      const pid = Number(inputMuteBtn.dataset.pid);
      const session = state.sessions.find((x) => x.pid === pid);
      const muted = !session?.input_muted;
      busy = true;
      try {
        await api("/api/input-volume", { pid, muted });
        await load();
      } catch (err) {
        toast(`输入设备静音设置失败：${escapeHtml(err.message)}`, "error");
      } finally { busy = false; }
      return;
    }
    const muteBtn = e.target.closest(".mute-btn");
    if (muteBtn && !busy) {
      const pid = Number(muteBtn.dataset.pid);
      const session = state.sessions.find((x) => x.pid === pid);
      const muted = !session?.muted;
      busy = true;
      try {
        await api("/api/volume", { pid, muted });
        await load();
      } catch (err) {
        toast(`输出设备静音设置失败：${escapeHtml(err.message)}`, "error");
      } finally { busy = false; }
      return;
    }
    const btn = e.target.closest(".reset-btn");
    if (!btn || busy) return;
    const pid = Number(btn.dataset.pid);
    busy = true;
    try {
      await api("/api/route", { pid, device_id: null });
      await load();
      toast("已恢复为系统默认输出设备", "success");
    } catch (err) {
      toast(`恢复失败：${escapeHtml(err.message)}`, "error");
    } finally { busy = false; }
  });

  autoApply.addEventListener("change", async () => {
    try {
      await api("/api/rules", { auto_apply: autoApply.checked });
      toast(autoApply.checked ? "已开启自动套用" : "已关闭自动套用", "info");
      await load();
    } catch (err) {
      toast(`自动套用设置失败：${escapeHtml(err.message)}`, "error");
    }
  });

  $("#refreshBtn").addEventListener("click", () => load(true));

  const overlay = $("#confirmOverlay");
  $("#resetAllBtn").addEventListener("click", () => overlay.classList.remove("hidden"));
  $("#confirmCancel").addEventListener("click", () => overlay.classList.add("hidden"));
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.classList.add("hidden"); });
  $("#confirmOk").addEventListener("click", async () => {
    overlay.classList.add("hidden");
    busy = true;
    try {
      const result = await api("/api/reset-all", {});
      await load();
      toast(`已清除 <b>${result.cleared}</b> 个音频会话的设备分配`, "success");
    } catch (err) {
      toast(`恢复默认设置失败：${escapeHtml(err.message)}`, "error");
    } finally { busy = false; }
  });

  // 手动添加：即使音频会话尚未活动，也可以按 PID 预置输出设备
  const addOverlay = $("#addOverlay");
  const procSearch = $("#procSearch");
  const addDeviceSelect = $("#addDeviceSelect");
  const procList = $("#procList");
  let processesCache = [];

  function renderProcessList() {
    if (!state) return;
    const q = procSearch.value.trim().toLowerCase();
    const items = processesCache
      .filter((p) => !q || p.name.toLowerCase().includes(q) || String(p.pid).includes(q))
      .slice(0, 150);
    procList.innerHTML = items.length
      ? items.map((p) => `
          <div class="proc-item" data-pid="${p.pid}" data-name="${escapeHtml(p.name)}">
            <div class="proc-icon">${avatar(p)}</div>
            <div class="proc-name">${escapeHtml(p.name)}<small>PID ${p.pid}</small></div>
            ${state.rules[p.exe.toLowerCase()] ? '<span class="proc-rule">已预置</span>' : ""}
          </div>`).join("")
      : '<div class="proc-empty">没有匹配的音频会话</div>';
  }

  async function openAdd() {
    if (!state) return;
    addOverlay.classList.remove("hidden");
    addDeviceSelect.innerHTML = state.devices
      .map((d) => `<option value="${escapeHtml(d.id)}">${escapeHtml(d.name)}</option>`).join("");
    if (!processesCache.length) {
      procList.innerHTML = '<div class="proc-empty">正在读取音频会话…</div>';
      try {
        const data = await api("/api/processes");
        processesCache = data.processes || [];
      } catch (err) {
        toast(`读取音频会话失败：${escapeHtml(err.message)}`, "error");
      }
    }
    renderProcessList();
    procSearch.focus();
  }

  $("#addProcessBtn").addEventListener("click", openAdd);
  $("#addCancel").addEventListener("click", () => addOverlay.classList.add("hidden"));
  addOverlay.addEventListener("click", (e) => { if (e.target === addOverlay) addOverlay.classList.add("hidden"); });
  procSearch.addEventListener("input", renderProcessList);
  addDeviceSelect.addEventListener("change", renderProcessList);

  procList.addEventListener("click", async (e) => {
    const item = e.target.closest(".proc-item");
    if (!item || busy) return;
    const pid = Number(item.dataset.pid);
    const name = item.dataset.name;
    const devId = addDeviceSelect.value;
    const devName = state.devices.find((d) => d.id === devId)?.name || "系统默认输出";
    busy = true;
    try {
      await api("/api/route", { pid, device_id: devId || null });
      addOverlay.classList.add("hidden");
      toast(`已为 <b>${escapeHtml(name)}</b> 预置输出设备 <b>${escapeHtml(devName)}</b>`, "success");
      await load();
    } catch (err) {
      toast(`预置输出设备失败：${escapeHtml(err.message)}`, "error");
    } finally { busy = false; }
  });

  renderAuth();
  loadAuthStatus();
  load(true);
  setInterval(() => { if (!busy && !volumeDragging && !document.hidden) load(); }, 2500);
})();
