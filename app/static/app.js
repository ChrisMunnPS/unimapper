/* UniMapper UI: accounts, filters, diagram versions and the draw.io embed. */
(() => {
  "use strict";

  const cfg = JSON.parse(document.getElementById("config").textContent);
  const drawioOrigin = new URL(cfg.drawioUrl, window.location.href).origin;
  const $ = (id) => document.getElementById(id);
  const currentTheme = () => (window.UniMapperTheme ? window.UniMapperTheme.current() : "light");

  let lastXml = null;
  let drawioReady = false;
  let embedTimer = null;
  let pendingExport = null;
  let loginStage = "password";
  let lastParams = new URLSearchParams();
  let requestSeq = 0;
  let session = null;
  let lastSiteName = "";
  let controllers = [];
  let selectedController = "";
  let sites = [];
  let selectedSite = "";
  let currentRevision = null;
  let currentScopeLabel = "";
  let viewingVersion = null;
  let pendingUploadXml = null;
  let passwordUserId = null;
  let confirmResolve = null;
  let excludedDevices = new Set();
  let portModes = new Map(); // "mac:port" -> "collapse" | "hide"
  let topologyData = null;
  let liveTimer = null;
  let liveInterval = 0;
  let liveBusy = false;
  let lastLiveAt = 0;
  let liveBaseline = new Map(); // mac -> online
  let shareRows = [];

  // -- helpers ---------------------------------------------------------

  function syncPortOption() {
    const onCards = $("portsOnDevices").checked;
    $("labels").options[0].textContent = onCards
      ? "Speed + PoE (ports on cards)"
      : "Port + speed + PoE";
  }

  function scopeParams() {
    const params = new URLSearchParams();
    if (selectedController) params.set("controller", selectedController);
    if (selectedSite) params.set("site", selectedSite);
    if ($("redactExports").checked) params.set("redact", "1");
    return params;
  }

  function withScope(params) {
    for (const [key, value] of scopeParams()) params.set(key, value);
    return params;
  }

  function filterParams(extra = {}) {
    const params = new URLSearchParams({
      clients: $("clients").value,
      labels: $("labels").value,
      max_clients: $("maxClients").value || "60",
      hide_offline: String($("hideOffline").checked),
      unmanaged: String($("unmanaged").checked),
      ports_on_devices: String($("portsOnDevices").checked),
      legend: String($("showLegend").checked),
      redact: String($("redactExports").checked),
      focus: $("focus").value.trim(),
      exclude_devices: [...excludedDevices].join(","),
      hide_ports: [...portModes]
        .filter(([, mode]) => mode === "hide")
        .map(([key]) => key)
        .join(","),
      collapse_ports: [...portModes]
        .filter(([, mode]) => mode === "collapse")
        .map(([key]) => key)
        .join(","),
    });
    const vlan = $("vlan").value.trim();
    if (vlan) params.set("vlan", vlan);
    withScope(params);
    for (const [key, value] of Object.entries(extra)) params.set(key, value);
    return params;
  }

  function versionFields() {
    const vlan = $("vlan").value.trim();
    return {
      controller: selectedController,
      site: selectedSite,
      clients: $("clients").value,
      labels: $("labels").value,
      max_clients: Number($("maxClients").value || 60),
      hide_offline: $("hideOffline").checked,
      unmanaged: $("unmanaged").checked,
      ports_on_devices: $("portsOnDevices").checked,
      focus: $("focus").value.trim(),
      vlan: vlan ? Number(vlan) : null,
      exclude_devices: [...excludedDevices],
      hide_ports: [...portModes]
        .filter(([, mode]) => mode === "hide")
        .map(([key]) => key),
      collapse_ports: [...portModes]
        .filter(([, mode]) => mode === "collapse")
        .map(([key]) => key),
    };
  }

  async function api(path, options = {}) {
    const opts = { ...options };
    opts.headers = { ...(options.headers || {}) };
    const method = (opts.method || "GET").toUpperCase();
    if (!["GET", "HEAD"].includes(method) && session && session.csrf) {
      opts.headers["X-CSRF-Token"] = session.csrf;
    }
    opts.cache = "no-store";
    const response = await fetch(path, opts);
    if (response.status === 401 && cfg.appAuth === "local") {
      const copy = response.clone();
      const data = await copy.json().catch(() => ({}));
      if (data.detail === "authentication_required") openAppLogin();
    }
    return response;
  }

  async function errorDetail(response, fallback) {
    const data = await response.json().catch(() => ({}));
    return data.detail || fallback;
  }

  function openDialog(id) {
    const dialog = $(id);
    if (dialog.open) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }

  function closeDialog(id) {
    const dialog = $(id);
    if (dialog.open) dialog.close();
    else dialog.removeAttribute("open");
  }

  function notify(message, kind = "ok") {
    const toast = $("toast");
    toast.textContent = message;
    toast.className = `toast ${kind}`;
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => toast.classList.add("hidden"), 4200);
  }

  function setBusy(busy) {
    $("generateBtn").disabled = busy;
    $("generateBtn").textContent = busy ? "Generating…" : "Generate diagram";
  }

  function updateSaveState() {
    const canEdit = Boolean(session && session.user && session.user.can_edit);
    const viewingSaved = Boolean(viewingVersion);
    const button = $("saveVersionBtn");
    button.disabled = !canEdit || !lastXml || viewingSaved;
    button.title = viewingSaved
      ? "You are viewing a saved version. Close it to save the current topology."
      : canEdit
        ? ""
        : "The guest demo and viewers can open, download and report, but not save versions.";
    const shareBtn = $("shareBtn");
    if (shareBtn) {
      shareBtn.disabled = !canEdit;
      shareBtn.title = canEdit
        ? ""
        : "The guest demo and viewers can open, download and report, but not create shared links.";
    }
    $("uploadLabel").classList.toggle("hidden", !canEdit);
  }

  function updateStats(data) {
    const s = data.stats || {};
    const bits = [
      `${s.devices ?? 0} devices`,
      `${s.clients ?? 0} clients`,
      `${s.edges ?? 0} links`,
      `${s.nodes ?? 0} shapes`,
    ];
    if (s.collapsed_groups) bits.push(`${s.collapsed_groups} collapsed`);
    if (s.hidden_clients) bits.push(`${s.hidden_clients} clients hidden`);
    $("stats").textContent = `${data.site || "Site"} · ${bits.join(" · ")}`;
    lastSiteName = data.site || lastSiteName;
    if (data.revision) currentRevision = data.revision;
    updateSummary(s);
    updateWan(data.wan);
    const warnings = $("warnings");
    warnings.innerHTML = "";
    for (const warning of data.warnings || []) {
      const chip = document.createElement("span");
      chip.className = "warn-chip";
      chip.textContent = warning;
      warnings.appendChild(chip);
    }
  }

  function formatUptime(seconds) {
    const total = Number(seconds);
    if (!Number.isFinite(total) || total <= 0) return "";
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    if (days) return `${days}d ${hours}h`;
    if (hours) return `${hours}h ${minutes}m`;
    return `${minutes}m`;
  }

  function setWanRow(id, text) {
    const value = $(id);
    const label = value.previousElementSibling;
    const show = Boolean(text);
    value.textContent = show ? text : "";
    value.classList.toggle("hidden", !show);
    if (label) label.classList.toggle("hidden", !show);
  }

  function updateWan(wan) {
    const panel = $("wanPanel");
    if (!wan) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");
    const status = $("wanStatus");
    const tone = wan.tone || "muted";
    status.className = `badge ${tone}`;
    status.textContent = { ok: "Healthy", warn: "Degraded", error: "Unhealthy", muted: "Unknown" }[tone] || "Unknown";
    status.title = wan.status || "";
    setWanRow("wanIsp", wan.isp || "");
    setWanRow("wanIp", wan.ip || "");
    setWanRow(
      "wanLatency",
      wan.latency != null ? `${Math.round(Number(wan.latency))} ms` : ""
    );
    const throughput = [];
    if (wan.down != null) throughput.push(`↓ ${Math.round(Number(wan.down))}`);
    if (wan.up != null) throughput.push(`↑ ${Math.round(Number(wan.up))}`);
    setWanRow("wanThroughput", throughput.length ? `${throughput.join(" / ")} Mbps` : "");
    setWanRow("wanUptime", formatUptime(wan.uptime));
  }

  function updateSummary(stats) {
    const s = stats || {};
    $("summaryDevices").textContent = String(s.devices ?? 0);
    $("summaryClients").textContent = String(s.clients ?? 0);
    $("summaryLinks").textContent = String(s.edges ?? 0);
    $("summaryUnmanaged").textContent = String(s.unmanaged ?? 0);

    const familyNames = {
      gateway: ["gateway", "gateways"],
      switch: ["switch", "switches"],
      ap: ["AP", "APs"],
      pdu: ["PDU", "PDUs"],
      nvr: ["NVR", "NVRs"],
      other: ["other", "others"],
    };
    const detail = [];
    const family = s.by_family || {};
    const familyBits = Object.entries(familyNames)
      .filter(([kind]) => family[kind])
      .map(([kind, names]) => `${family[kind]} ${family[kind] === 1 ? names[0] : names[1]}`);
    if (familyBits.length) detail.push(familyBits.join(" · "));
    detail.push(`${s.wired_clients ?? 0} wired · ${s.wireless_clients ?? 0} Wi-Fi`);
    if (s.collapsed_groups) {
      detail.push(
        `${s.collapsed_groups} port${s.collapsed_groups === 1 ? "" : "s"} collapsed (${s.collapsed_clients} client${s.collapsed_clients === 1 ? "" : "s"})`
      );
    }
    if (s.hidden_devices) detail.push(`${s.hidden_devices} device(s) hidden`);
    if (s.offline_devices) detail.push(`${s.offline_devices} offline device(s)`);
    $("summaryDetail").textContent = detail.join(" · ");

    const switching = [];
    if (s.vlan_count) {
      switching.push(`${s.vlan_count} VLAN${s.vlan_count === 1 ? "" : "s"}`);
    }
    if (s.trunk_ports) {
      switching.push(`${s.trunk_ports} trunk port${s.trunk_ports === 1 ? "" : "s"}`);
    }
    if (s.lag_ports) {
      switching.push(`${s.lag_ports} LAG member${s.lag_ports === 1 ? "" : "s"}`);
    }
    if (s.blocked_ports) {
      switching.push(`${s.blocked_ports} STP blocked`);
    }
    if (s.disabled_ports) {
      switching.push(`${s.disabled_ports} disabled`);
    }
    const switchingLine = $("summarySwitching");
    switchingLine.textContent = switching.length ? `Switching: ${switching.join(" · ")}` : "";
    switchingLine.classList.toggle("hidden", !switching.length);
  }

  function nodeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function topologyParams() {
    const params = new URLSearchParams({ hide_offline: String($("hideOffline").checked) });
    const vlan = $("vlan").value.trim();
    if (vlan) params.set("vlan", vlan);
    return withScope(params);
  }

  async function loadTopology() {
    const box = $("deviceFilters");
    try {
      const response = await api(`/api/topology?${topologyParams().toString()}`);
      if (response.status === 401) {
        box.replaceChildren(nodeEl("p", "hint", "Sign in to load device filters."));
        return;
      }
      if (!response.ok) {
        throw new Error(await errorDetail(response, `Could not load devices (${response.status})`));
      }
      topologyData = await response.json();
      renderDeviceFilters();
    } catch (error) {
      box.replaceChildren(nodeEl("p", "hint", error.message || String(error)));
    }
  }

  function renderDeviceFilters() {
    const box = $("deviceFilters");
    const devices = (topologyData && topologyData.devices) || [];
    if (!topologyData) {
      box.replaceChildren(nodeEl("p", "hint", "Generate a diagram to load devices."));
      return;
    }
    if (!devices.length) {
      box.replaceChildren(nodeEl("p", "hint", "No devices were returned by the controller."));
      return;
    }

    // Drop selections for devices or ports that no longer exist.
    const validMacs = new Set(devices.map((device) => device.mac));
    for (const mac of [...excludedDevices]) {
      if (!validMacs.has(mac)) excludedDevices.delete(mac);
    }
    const validPorts = new Set();
    for (const device of devices) {
      for (const port of device.ports || []) validPorts.add(`${device.mac}:${port.idx}`);
    }
    for (const key of [...portModes.keys()]) {
      if (!validPorts.has(key)) portModes.delete(key);
    }

    const list = nodeEl("div", "device-list");
    const byMac = new Map(devices.map((device) => [device.mac, device]));
    const hiddenByParent = (mac) => {
      const seen = new Set();
      let current = byMac.get(mac);
      while (current && current.parent && !seen.has(current.mac)) {
        seen.add(current.mac);
        if (excludedDevices.has(current.parent)) return true;
        current = byMac.get(current.parent);
      }
      return false;
    };
    for (const device of devices) {
      const row = nodeEl("div", "device-filter");
      const parentHidden = hiddenByParent(device.mac);
      row.classList.toggle("off", excludedDevices.has(device.mac) || parentHidden);

      const head = nodeEl("label", "device-toggle");
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = !excludedDevices.has(device.mac);
      check.disabled = parentHidden;
      check.setAttribute("aria-label", `Include ${device.name}`);
      check.addEventListener("change", () => {
        if (check.checked) excludedDevices.delete(device.mac);
        else excludedDevices.add(device.mac);
        renderDeviceFilters();
        refreshDiagram();
      });
      head.appendChild(check);

      const text = nodeEl("span", "device-text");
      const name = nodeEl("span", "device-name", device.name || device.mac);
      const parts = [
        device.ip,
        device.model_name || device.model,
        device.family,
        device.online ? "" : "offline",
        parentHidden ? "hidden with parent" : "",
      ].filter(Boolean);
      const sub = nodeEl("span", "device-sub", parts.join(" · "));
      text.append(name, sub);
      head.appendChild(text);
      row.appendChild(head);

      const ports = (device.ports || []).filter((port) => port.clients > 0);
      if (ports.length || device.wireless_clients) {
        const controls = nodeEl("div", "port-filters");
        for (const port of ports) {
          const key = `${device.mac}:${port.idx}`;
          const line = nodeEl("div", "port-filter");
          const roleBits = [];
          if (port.profile) roleBits.push(port.profile);
          if (port.lag) roleBits.push("LAG");
          if ((port.tagged_vlans || []).length) roleBits.push("trunk");
          if (["blocking", "discarding"].includes(String(port.stp_state || "").toLowerCase())) {
            roleBits.push("STP blocked");
          }
          if (port.disabled) roleBits.push("disabled");
          if (port.vlan && port.vlan !== 1) roleBits.push(`VLAN ${port.vlan}`);
          const suffix = roleBits.length ? ` · ${roleBits.join(" · ")}` : "";
          const label = nodeEl(
            "span",
            "port-label",
            `${port.name || `Port ${port.idx}`} · ${port.clients} client${port.clients === 1 ? "" : "s"}${suffix}`
          );
          if (port.samples && port.samples.length) label.title = port.samples.join(", ");
          const select = document.createElement("select");
          select.className = "port-mode";
          select.setAttribute("aria-label", `${device.name} ${port.name || `port ${port.idx}`} clients`);
          for (const [value, caption] of [
            ["show", "Show"],
            ["collapse", "Collapse"],
            ["hide", "Hide"],
          ]) {
            const option = document.createElement("option");
            option.value = value;
            option.textContent = caption;
            select.appendChild(option);
          }
          select.value = portModes.get(key) || "show";
          select.addEventListener("change", () => {
            if (select.value === "show") portModes.delete(key);
            else portModes.set(key, select.value);
            refreshDiagram();
          });
          line.append(label, select);
          controls.appendChild(line);
        }
        if (device.wireless_clients) {
          controls.appendChild(
            nodeEl(
              "span",
              "port-summary",
              `${device.wireless_clients} wireless client${device.wireless_clients === 1 ? "" : "s"}`
            )
          );
        }
        row.appendChild(controls);
      }
      list.appendChild(row);
    }
    box.replaceChildren(list);
  }

  function refreshDiagram() {
    loadDiagram(false);
    loadVersions();
  }

  function clearDeviceFilters() {
    excludedDevices.clear();
    portModes.clear();
    renderDeviceFilters();
    refreshDiagram();
  }

  // -- live / NOC mode -------------------------------------------------

  function deviceStateMap(devices) {
    const map = new Map();
    for (const device of devices || []) map.set(device.mac, Boolean(device.online));
    return map;
  }

  async function liveDeviceStates() {
    const params = topologyParams();
    params.set("hide_offline", "false");
    const response = await api(`/api/topology?${params.toString()}`);
    if (!response.ok) return null;
    const data = await response.json();
    return { map: deviceStateMap(data.devices), devices: data.devices || [] };
  }

  function setLiveInterval(value) {
    liveInterval = Number(value) || 0;
    remember("unimapper.live", String(liveInterval));
    if (liveTimer) {
      clearInterval(liveTimer);
      liveTimer = null;
    }
    const status = $("liveStatus");
    if (!liveInterval) {
      status.classList.add("hidden");
      status.textContent = "";
      liveBaseline = null;
      return;
    }
    liveBaseline = null;
    lastLiveAt = Date.now();
    status.classList.remove("hidden");
    liveTimer = setInterval(liveTick, 1000);
    // Prime the baseline so the first tick can already report changes since
    // live mode was switched on.
    liveDeviceStates()
      .then((data) => {
        if (data && liveInterval) liveBaseline = data.map;
      })
      .catch(() => {});
    updateLiveStatus();
  }

  function updateLiveStatus() {
    if (!liveInterval) return;
    const status = $("liveStatus");
    status.classList.remove("hidden");
    if (document.hidden) {
      status.textContent = "Paused (tab hidden)";
      status.classList.remove("active");
      return;
    }
    if (liveBusy) {
      status.textContent = "Refreshing…";
      status.classList.add("active");
      return;
    }
    const seconds = Math.max(0, Math.floor((Date.now() - lastLiveAt) / 1000));
    const next = Math.max(0, Math.ceil((liveInterval * 1000 - (Date.now() - lastLiveAt)) / 1000));
    const ago = seconds < 5 ? "just now" : seconds < 60 ? `${seconds}s ago` : `${Math.floor(seconds / 60)}m ago`;
    status.textContent = `Updated ${ago} · next ${next}s`;
    status.classList.add("active");
  }

  async function liveTick() {
    updateLiveStatus();
    if (!liveInterval || document.hidden || liveBusy) return;
    if (viewingVersion || !$("reportView").classList.contains("hidden")) return;
    if (Date.now() - lastLiveAt < liveInterval * 1000) return;
    await liveRefresh();
  }

  async function liveRefresh() {
    liveBusy = true;
    updateLiveStatus();
    const before = liveBaseline ? new Map(liveBaseline) : null;
    try {
      await loadDiagram(true);
      const current = await liveDeviceStates();
      if (current) {
        if (before) renderLiveChanges(compareDeviceStates(before, current));
        liveBaseline = current.map;
      }
      lastLiveAt = Date.now();
    } catch (error) {
      notify(`Live refresh failed: ${error.message || error}`, "warn");
      lastLiveAt = Date.now();
    } finally {
      liveBusy = false;
      updateLiveStatus();
    }
  }

  function compareDeviceStates(before, current) {
    const changes = { added: [], removed: [], offline: [], online: [] };
    const names = new Map();
    for (const device of current.devices || []) names.set(device.mac, device.name || device.mac);
    for (const [mac, online] of current.map) {
      if (!before.has(mac)) changes.added.push(names.get(mac) || mac);
      else if (before.get(mac) !== online) (online ? changes.online : changes.offline).push(names.get(mac) || mac);
    }
    for (const mac of before.keys()) {
      if (!current.map.has(mac)) changes.removed.push(mac);
    }
    return changes;
  }

  function renderLiveChanges(changes) {
    const bits = [];
    const chips = [];
    const add = (count, one, many, tone, names) => {
      if (!count) return;
      bits.push(`${count} ${count === 1 ? one : many}`);
      const extra = names.length <= 3 ? names.join(", ") : "";
      const label = `Live · ${count} ${count === 1 ? one : many}${extra ? ` (${extra})` : ""}`;
      const chip = nodeEl("span", `live-change ${tone || ""}`, label);
      if (names.length > 3) chip.title = names.join(", ");
      chips.push(chip);
    };
    add(changes.added.length, "new device", "new devices", "", changes.added);
    add(changes.offline.length, "device offline", "devices offline", "warn", changes.offline);
    add(changes.online.length, "device back online", "devices back online", "ok", changes.online);
    add(changes.removed.length, "device removed", "devices removed", "warn", changes.removed);
    if (!bits.length) return;
    const warnings = $("warnings");
    for (const chip of chips) warnings.appendChild(chip);
    notify(`Live update: ${bits.join(", ")}.`, changes.offline.length || changes.removed.length ? "warn" : "ok");
  }

  document.addEventListener("visibilitychange", () => {
    if (!liveInterval) return;
    if (!document.hidden && Date.now() - lastLiveAt >= liveInterval * 1000) {
      liveRefresh();
    } else {
      updateLiveStatus();
    }
  });

  function showError(message) {
    const box = $("errorBox");
    box.textContent = message;
    box.classList.remove("hidden");
  }

  function clearError() {
    $("errorBox").classList.add("hidden");
  }

  function showFrame() {
    $("empty").classList.add("hidden");
    $("fallback").classList.add("hidden");
    $("drawio").classList.remove("hidden");
  }

  function showFallback(params) {
    $("empty").classList.add("hidden");
    $("drawio").classList.add("hidden");
    $("fallback").classList.remove("hidden");
    const imgParams = new URLSearchParams(params);
    imgParams.set("theme", currentTheme());
    imgParams.set("_", String(Date.now()));
    $("previewImg").src = `/api/preview.svg?${imgParams.toString()}`;
  }

  // -- session and accounts -------------------------------------------

  async function loadSession() {
    const response = await fetch("/api/session", { cache: "no-store" });
    if (!response.ok) throw new Error(`Session check failed (${response.status})`);
    session = await response.json();
    return session;
  }

  function renderAccount() {
    const authenticated = Boolean(session && session.authenticated);
    $("savedPanel").classList.toggle("hidden", !authenticated);
    $("accountBtn").classList.toggle("hidden", cfg.appAuth === "off");
    if (!authenticated) {
      $("accountInitial").textContent = "?";
      $("accountLabel").textContent = "Sign in";
      $("accountBtn").title = "Sign in to UniMapper";
      return;
    }
    const user = session.user || {};
    const guest = Boolean(user.is_guest);
    $("accountInitial").textContent = guest ? "G" : (user.username || "U").slice(0, 1).toUpperCase();
    $("accountLabel").textContent = guest ? "Guest demo" : user.username || "Account";
    $("accountBtn").title = guest
      ? "Guest demo (read-only sample data)"
      : `${user.username} (${user.role})`;
    $("savedHint").textContent = guest
      ? "Guest demo is read-only and uses sample data only. Exit the demo from the account menu to sign in with a real account."
      : user.can_edit
        ? "Saves keep the edited draw.io XML and the topology it came from."
        : "Viewers can open and download saved versions, but cannot save or delete.";
    updateSaveState();
  }

  async function enterApp() {
    renderAccount();
    await loadControllers();
    await loadSites();
    const status = await refreshStatus();
    if (!status) return;
    if (status.auth_required) {
      openLogin();
      return;
    }
    await loadDiagram(false);
    await loadVersions();
    await loadTopology();
    await loadShares();
    startRememberedLive();
  }

  function startRememberedLive() {
    const value = Number($("liveSelect").value || remembered("unimapper.live") || 0);
    if (![0, 30, 60, 300].includes(value)) return;
    $("liveSelect").value = String(value);
    setLiveInterval(value);
  }

  function openAppLogin() {
    if (!cfg.appAuth || cfg.appAuth === "off") return;
    $("appLoginError").textContent = "";
    $("appPassword").value = "";
    openDialog("appLoginDialog");
    $("appUsername").focus();
  }

  async function performAppLogin(username, password) {
    const button = $("appLoginSubmit");
    button.disabled = true;
    $("appLoginError").textContent = "";
    try {
      const response = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      if (!response.ok) throw new Error(await errorDetail(response, "Sign-in failed."));
      session = await response.json();
      $("appPassword").value = "";
      closeDialog("appLoginDialog");
      await enterApp();
    } catch (error) {
      $("appLoginError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  }

  function submitAppLogin(event) {
    event.preventDefault();
    return performAppLogin($("appUsername").value.trim(), $("appPassword").value);
  }

  function submitGuestLogin() {
    const username = cfg.guestUsername || "guest";
    const password = cfg.guestPassword || "guest";
    $("appUsername").value = username;
    $("appPassword").value = password;
    return performAppLogin(username, password);
  }

  function openSetup() {
    $("setupError").textContent = "";
    openDialog("setupDialog");
    $("setupUsername").focus();
  }

  async function submitSetup(event) {
    event.preventDefault();
    const button = $("setupSubmit");
    $("setupError").textContent = "";
    const password = $("setupPassword").value;
    if (password !== $("setupConfirm").value) {
      $("setupError").textContent = "The passwords do not match.";
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch("/api/setup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("setupUsername").value.trim(),
          password,
        }),
      });
      if (!response.ok) throw new Error(await errorDetail(response, "Setup failed."));
      session = await response.json();
      $("setupPassword").value = "";
      $("setupConfirm").value = "";
      closeDialog("setupDialog");
      notify("Administrator account created.");
      await enterApp();
    } catch (error) {
      $("setupError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  }

  async function logout() {
    try {
      await api("/api/logout", { method: "POST" });
    } catch (error) {
      /* reload clears the client state either way */
    }
    window.location.reload();
  }

  async function openAccount() {
    if (!session || !session.authenticated) {
      openAppLogin();
      return;
    }
    if (!session.user) return;
    const user = session.user;
    $("accountMeta").textContent = user.is_guest
      ? "guest · guest demo (read-only, sample data only). Exit the demo to sign in with your real account."
      : `${user.username} · ${user.role}`;
    $("logoutBtn").textContent = user.is_guest ? "Exit guest demo" : "Sign out";
    const admin = cfg.appAuth === "local" && user.is_admin;
    $("userAdmin").classList.toggle("hidden", !admin);
    $("userError").textContent = "";
    if (admin) await loadUsers();
    openDialog("accountDialog");
  }

  async function loadUsers() {
    const list = $("userList");
    list.innerHTML = "";
    const response = await api("/api/users");
    if (!response.ok) {
      $("userError").textContent = await errorDetail(response, "Could not load accounts.");
      return;
    }
    const data = await response.json();
    for (const user of data.users || []) {
      const item = document.createElement("li");
      item.className = "user-row";
      const label = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = user.username;
      const role = document.createElement("span");
      role.className = "role-badge";
      role.textContent = user.role;
      label.append(name, role);
      const actions = document.createElement("div");
      actions.className = "row-actions";
      const reset = document.createElement("button");
      reset.type = "button";
      reset.className = "mini-btn";
      reset.textContent = "Reset password";
      reset.addEventListener("click", () => openPasswordReset(user));
      actions.appendChild(reset);
      if (session.user && user.id === session.user.id) {
        const self = document.createElement("span");
        self.className = "mini-note";
        self.textContent = "You";
        actions.appendChild(self);
      } else {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "mini-btn danger";
        remove.textContent = "Delete";
        remove.addEventListener("click", () => deleteUser(user));
        actions.appendChild(remove);
      }
      item.append(label, actions);
      list.appendChild(item);
    }
    if (!list.children.length) {
      const empty = document.createElement("li");
      empty.className = "version-empty";
      empty.textContent = "No local accounts yet.";
      list.appendChild(empty);
    }
  }

  async function createUser(event) {
    event.preventDefault();
    const button = $("createUserBtn");
    button.disabled = true;
    $("userError").textContent = "";
    try {
      const response = await api("/api/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("newUsername").value.trim(),
          password: $("newUserPassword").value,
          role: $("newRole").value,
        }),
      });
      if (!response.ok) throw new Error(await errorDetail(response, "Could not create the account."));
      const data = await response.json();
      $("newUsername").value = "";
      $("newUserPassword").value = "";
      $("newRole").value = "viewer";
      notify(`Created ${data.user.username} (${data.user.role}).`);
      await loadUsers();
    } catch (error) {
      $("userError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  }

  function openPasswordReset(user) {
    passwordUserId = user.id;
    $("passwordFor").textContent = `Set a new password for ${user.username}. Their other sessions will be signed out.`;
    $("newPassword").value = "";
    $("passwordError").textContent = "";
    openDialog("passwordDialog");
    $("newPassword").focus();
  }

  async function submitPasswordReset(event) {
    event.preventDefault();
    if (!passwordUserId) return;
    const button = $("passwordSubmit");
    button.disabled = true;
    $("passwordError").textContent = "";
    try {
      const response = await api(`/api/users/${passwordUserId}/password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: $("newPassword").value }),
      });
      if (!response.ok) throw new Error(await errorDetail(response, "Could not reset the password."));
      closeDialog("passwordDialog");
      notify("Password updated.");
      passwordUserId = null;
      await loadUsers();
    } catch (error) {
      $("passwordError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  }

  async function deleteUser(user) {
    const okay = await confirmAction(
      "Delete account?",
      `${user.username} will be signed out and removed. Their saved diagram versions stay in place.`,
      "Delete account"
    );
    if (!okay) return;
    const response = await api(`/api/users/${user.id}`, { method: "DELETE" });
    if (!response.ok) {
      $("userError").textContent = await errorDetail(response, "Could not delete the account.");
      return;
    }
    notify(`Deleted ${user.username}.`);
    await loadUsers();
  }

  // -- confirmation ----------------------------------------------------

  function confirmAction(title, message, label = "Delete") {
    $("confirmTitle").textContent = title;
    $("confirmMessage").textContent = message;
    $("confirmOk").textContent = label;
    openDialog("confirmDialog");
    return new Promise((resolve) => {
      confirmResolve = resolve;
    });
  }

  function finishConfirm(value) {
    closeDialog("confirmDialog");
    if (confirmResolve) {
      const resolve = confirmResolve;
      confirmResolve = null;
      resolve(value);
    }
  }

  // -- site report -----------------------------------------------------

  function reportEl(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function reportTone(value) {
    const text = String(value || "").toLowerCase();
    if (["online", "enabled", "ok", "allow"].includes(text)) return "ok";
    if (["error", "down", "failed"].includes(text)) return "error";
    if (["offline", "disabled", "warn"].includes(text)) return "warn";
    return "";
  }

  function reportTable(section) {
    const rows = section.rows || [];
    if (!rows.length) {
      return reportEl("p", "hint", "No data was returned by the controller.");
    }
    const limit = section.id === "clients" ? 300 : rows.length;
    const visible = rows.slice(0, limit);
    const wrap = reportEl("div", "report-table-wrap");
    const table = reportEl("table", "report-table");
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const header of section.headers) {
      const th = document.createElement("th");
      th.textContent = header;
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);
    const tbody = document.createElement("tbody");
    const toneColumns = new Set(["State", "Status"]);
    for (const row of visible) {
      const tr = document.createElement("tr");
      row.forEach((value, index) => {
        const td = document.createElement("td");
        const text = value == null ? "—" : String(value);
        const tone = toneColumns.has(section.headers[index]) ? reportTone(text) : "";
        if (tone) {
          const badge = reportEl("span", `badge ${tone}`, text);
          td.appendChild(badge);
        } else {
          td.textContent = text;
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
    if (limit < rows.length) {
      wrap.appendChild(
        reportEl(
          "p",
          "hint",
          `Showing ${limit} of ${rows.length} clients here. Download HTML or Markdown for the complete list.`
        )
      );
    }
    return wrap;
  }

  function reportCover(cover) {
    const block = reportEl("header", "report-cover");
    if (cover.logo) {
      const logo = reportEl("img", "report-cover-logo");
      logo.src = cover.logo;
      logo.alt = cover.company || "";
      block.appendChild(logo);
    }
    block.appendChild(reportEl("span", "report-cover-eyebrow", cover.eyebrow || "UniMapper site report"));
    block.appendChild(reportEl("h2", "report-cover-site", cover.site || "Site"));
    block.appendChild(reportEl("p", "report-cover-title", cover.title || "Site handover report"));
    if (cover.subtitle) block.appendChild(reportEl("p", "report-cover-subtitle", cover.subtitle));
    const meta = reportEl("div", "report-cover-meta");
    const metaRows = [
      ["Generated", cover.generated],
      ["Controller", cover.controller],
      ["Mode", cover.mode],
      ["UniMapper", cover.version],
    ];
    if (cover.prepared_by) metaRows.push(["Prepared by", cover.prepared_by]);
    for (const [label, value] of metaRows) {
      const item = reportEl("div", "report-cover-meta-item");
      item.append(
        reportEl("span", "report-cover-meta-label", label),
        reportEl("span", "report-cover-meta-value", value || "—")
      );
      meta.appendChild(item);
    }
    block.appendChild(meta);
    if (cover.scope) block.appendChild(reportEl("p", "report-cover-scope", cover.scope));
    if (cover.confidential) {
      block.appendChild(reportEl("p", "report-cover-confidential", cover.confidential));
    }
    return block;
  }

  function reportToc(entries) {
    if (!entries.length) return null;
    const nav = reportEl("nav", "report-toc");
    nav.setAttribute("aria-label", "Report contents");
    nav.appendChild(reportEl("span", "report-toc-label", "In this report"));
    for (const entry of entries) {
      const link = reportEl("a", "", entry.title);
      link.href = `#report-section-${entry.id}`;
      if (entry.count != null) {
        link.appendChild(reportEl("span", "report-toc-count", String(entry.count)));
      }
      nav.appendChild(link);
    }
    return nav;
  }

  function reportAssessment(data) {
    const score = data.score || {};
    const grid = reportEl("div", "report-assessment");

    const scoreCard = reportEl("div", "report-score");
    const value = reportEl("div", "report-score-value", String(score.value ?? "—"));
    value.appendChild(reportEl("span", "report-score-scale", "/ 100"));
    scoreCard.append(
      value,
      reportEl("span", `badge ${score.tone || "muted"}`, score.grade || "Unrated"),
      reportEl("h3", "", score.headline || "Assessment"),
      reportEl("p", "report-score-detail", score.detail || "")
    );

    const executive = reportEl("div", "report-executive");
    executive.appendChild(reportEl("h3", "", "Executive summary"));
    for (const paragraph of data.executive_summary || []) {
      executive.appendChild(reportEl("p", "", paragraph));
    }

    grid.append(scoreCard, executive);
    return grid;
  }

  function reportDonut(chart) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 120 120");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", chart.caption || chart.title || "Chart");
    svg.classList.add("report-donut");

    const track = document.createElementNS(NS, "circle");
    track.setAttribute("cx", "60");
    track.setAttribute("cy", "60");
    track.setAttribute("r", "46");
    track.setAttribute("fill", "none");
    track.setAttribute("stroke-width", "13");
    track.setAttribute("class", "track");
    svg.appendChild(track);

    const segments = (chart.segments || []).filter((segment) => Number(segment.value) > 0);
    const total = segments.reduce((sum, segment) => sum + Number(segment.value), 0) || 1;
    const circumference = 2 * Math.PI * 46;
    let offset = 0;
    for (const segment of segments) {
      const length = (circumference * Number(segment.value)) / total;
      const circle = document.createElementNS(NS, "circle");
      circle.setAttribute("cx", "60");
      circle.setAttribute("cy", "60");
      circle.setAttribute("r", "46");
      circle.setAttribute("fill", "none");
      circle.setAttribute("stroke-width", "13");
      circle.setAttribute("stroke-dasharray", `${length} ${circumference - length}`);
      circle.setAttribute("stroke-dashoffset", String(-offset));
      circle.setAttribute("transform", "rotate(-90 60 60)");
      circle.setAttribute("class", `seg ${segment.tone || "accent"}`);
      svg.appendChild(circle);
      offset += length;
    }

    const value = document.createElementNS(NS, "text");
    value.setAttribute("x", "60");
    value.setAttribute("y", "59");
    value.setAttribute("text-anchor", "middle");
    value.setAttribute("class", "donut-value");
    value.textContent = chart.center_value ?? "";
    svg.appendChild(value);

    const label = document.createElementNS(NS, "text");
    label.setAttribute("x", "60");
    label.setAttribute("y", "74");
    label.setAttribute("text-anchor", "middle");
    label.setAttribute("class", "donut-label");
    label.textContent = chart.center_label ?? "";
    svg.appendChild(label);
    return svg;
  }

  function reportChart(chart) {
    const card = reportEl("article", "report-chart");
    card.append(
      reportEl("h4", "", chart.title || "Chart"),
      reportEl("p", "report-chart-caption", chart.caption || "")
    );
    if (chart.type === "donut") {
      const body = reportEl("div", "report-chart-body");
      body.appendChild(reportDonut(chart));
      const legend = reportEl("div", "report-chart-legend");
      for (const segment of chart.segments || []) {
        const item = reportEl("span", "report-legend-item");
        item.append(
          reportEl("i", `report-dot ${segment.tone || "accent"}`),
          reportEl("span", "", segment.label || ""),
          reportEl("b", "", String(segment.value ?? ""))
        );
        legend.appendChild(item);
      }
      body.appendChild(legend);
      card.appendChild(body);
    } else {
      const bars = reportEl("div", "report-bars");
      for (const row of chart.rows || []) {
        const line = reportEl("div", "report-bar-row");
        const track = reportEl("span", "report-bar-track");
        const fill = reportEl("i", row.tone || "accent");
        fill.style.width = `${Math.max(0, Math.min(100, Number(row.percent) || 0))}%`;
        track.appendChild(fill);
        line.append(
          reportEl("span", "report-bar-label", row.label || ""),
          track,
          reportEl("span", "report-bar-value", row.display || "")
        );
        bars.appendChild(line);
      }
      card.appendChild(bars);
    }
    return card;
  }

  function reportCharts(charts) {
    if (!charts.length) return null;
    const grid = reportEl("div", "report-charts");
    for (const chart of charts) grid.appendChild(reportChart(chart));
    return grid;
  }

  function reportRecommendations(items) {
    if (!items.length) return null;
    const block = reportEl("section", "report-section report-recommendations");
    block.id = "report-section-recommendations";
    block.appendChild(reportEl("h3", "", "Recommendations"));
    block.appendChild(
      reportEl("p", "hint", "Grouped findings, ordered by priority and frequency.")
    );
    const list = reportEl("div", "report-recommendation-list");
    for (const item of items) {
      const card = reportEl("article", `report-recommendation ${item.tone || "ok"}`);
      const head = reportEl("div", "report-recommendation-head");
      head.append(
        reportEl("span", `badge ${item.tone === "high" ? "error" : item.tone === "medium" ? "warn" : item.tone === "low" ? "muted" : "ok"}`, item.priority || ""),
        reportEl("h4", "", item.title || ""),
        reportEl("span", "report-recommendation-count", `${item.count ?? 0} item${item.count === 1 ? "" : "s"}`)
      );
      card.append(head, reportEl("p", "", item.detail || ""));
      list.appendChild(card);
    }
    block.appendChild(list);
    return block;
  }

  function renderReport(data) {
    const body = $("reportBody");
    body.textContent = "";
    const meta = data.meta || {};
    $("reportTitle").textContent = `${meta.site || "Site"} report`;
    const generated = meta.generated_at ? new Date(meta.generated_at) : null;
    const stamp = generated && !Number.isNaN(generated.getTime())
      ? generated.toLocaleString()
      : "—";
    $("reportMeta").textContent = `${stamp} · ${meta.controller || "—"} · ${meta.mode || "—"} · UniMapper ${meta.version || ""}`;

    if (data.cover) body.appendChild(reportCover(data.cover));
    const toc = reportToc(data.toc || []);
    if (toc) body.appendChild(toc);
    if (data.score || data.executive_summary) {
      const assessment = reportAssessment(data);
      assessment.id = "report-section-executive";
      body.appendChild(assessment);
    }

    const summary = reportEl("div", "report-summary");
    summary.id = "report-section-metrics";
    for (const item of data.summary || []) {
      const tile = reportEl("div", "report-tile");
      tile.append(
        reportEl("span", "report-tile-label", item.label),
        reportEl("strong", "report-tile-value", item.value),
        reportEl("span", "report-tile-hint", item.hint)
      );
      summary.appendChild(tile);
    }
    body.appendChild(summary);

    const charts = reportCharts(data.charts || []);
    if (charts) {
      charts.id = "report-section-charts";
      body.appendChild(charts);
    }
    const recommendations = reportRecommendations(data.recommendations || []);
    if (recommendations) body.appendChild(recommendations);

    for (const section of data.sections || []) {
      const block = reportEl("section", "report-section");
      block.id = `report-section-${section.id}`;
      block.appendChild(reportEl("h3", "", section.title));
      if (section.note) block.appendChild(reportEl("p", "hint", section.note));
      block.appendChild(reportTable(section));
      body.appendChild(block);
    }

    if ((data.warnings || []).length) {
      const block = reportEl("section", "report-section");
      block.appendChild(reportEl("h3", "", "Report warnings"));
      const list = reportEl("ul", "report-warning-list");
      for (const warning of data.warnings) {
        list.appendChild(reportEl("li", "", warning));
      }
      block.appendChild(list);
      body.appendChild(block);
    }
  }

  async function openReport(force = false) {
    const button = $("reportBtn");
    button.disabled = true;
    $("reportError").textContent = "";
    $("reportBody").textContent = "";
    $("reportBody").appendChild(reportEl("p", "hint", "Building report from the current inventory…"));
    $("diagramArea").classList.add("hidden");
    $("reportView").classList.remove("hidden");
    document.body.classList.add("report-open");
    try {
      const params = scopeParams();
      if (force) params.set("refresh", "1");
      $("reportHtml").href = `/api/report.html?${params.toString()}`;
      $("reportMd").href = `/api/report.md?${params.toString()}`;
      const response = await api(`/api/report?${params.toString()}`);
      if (!response.ok) throw new Error(await errorDetail(response, "Could not build the report."));
      renderReport(await response.json());
    } catch (error) {
      $("reportBody").textContent = "";
      $("reportError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  }

  function closeReport() {
    $("reportView").classList.add("hidden");
    $("diagramArea").classList.remove("hidden");
    document.body.classList.remove("report-open");
  }

  // -- diagram ---------------------------------------------------------

  function remember(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (_error) {
      /* storage can be unavailable in private windows */
    }
  }

  function remembered(key) {
    try {
      return localStorage.getItem(key) || "";
    } catch (_error) {
      return "";
    }
  }

  function renderControllerOptions() {
    const select = $("controllerSelect");
    select.replaceChildren();
    for (const controller of controllers) {
      const option = document.createElement("option");
      option.value = controller.id;
      option.textContent = controller.name;
      select.appendChild(option);
    }
    if (selectedController) select.value = selectedController;
    const many = controllers.length > 1;
    $("controllerField").classList.toggle("hidden", !many);
    select.disabled = !many;
  }

  function renderSiteOptions() {
    const select = $("siteSelect");
    select.replaceChildren();
    if (!sites.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = selectedController ? "No sites" : "—";
      select.appendChild(option);
      select.disabled = true;
      return;
    }
    for (const site of sites) {
      const option = document.createElement("option");
      option.value = site.id;
      option.textContent = site.name;
      select.appendChild(option);
    }
    select.disabled = false;
    if (selectedSite) select.value = selectedSite;
  }

  async function loadControllers() {
    try {
      const response = await api("/api/controllers");
      if (response.status === 401) return false;
      if (!response.ok) throw new Error(await errorDetail(response, "Could not load controllers."));
      const data = await response.json();
      controllers = data.controllers || [];
      const rememberedId = remembered("unimapper.controller");
      selectedController =
        controllers.find((item) => item.id === rememberedId)?.id ||
        data.default ||
        controllers[0]?.id ||
        "";
      renderControllerOptions();
      return true;
    } catch (error) {
      controllers = [];
      $("sourceHint").textContent = error.message || String(error);
      $("sourceHint").classList.remove("hidden");
      return false;
    }
  }

  async function loadSites() {
    if (!selectedController) {
      sites = [];
      selectedSite = "";
      renderSiteOptions();
      return false;
    }
    try {
      const response = await api(`/api/sites?controller=${encodeURIComponent(selectedController)}`);
      if (response.status === 401) {
        const data = await response.clone().json().catch(() => ({}));
        sites = [];
        selectedSite = "";
        renderSiteOptions();
        if (data.detail === "auth_required") openLogin();
        return false;
      }
      if (!response.ok) throw new Error(await errorDetail(response, "Could not load sites."));
      const data = await response.json();
      sites = data.sites || [];
      const rememberedSite = remembered(`unimapper.site.${selectedController}`);
      const known = (value) => sites.some((item) => item.id === value);
      selectedSite = [rememberedSite, data.default, sites[0]?.id || ""].find(known) || "";
      renderSiteOptions();
      $("sourceHint").classList.add("hidden");
      return Boolean(selectedSite);
    } catch (error) {
      sites = [];
      selectedSite = "";
      renderSiteOptions();
      $("sourceHint").textContent = error.message || String(error);
      $("sourceHint").classList.remove("hidden");
      return false;
    }
  }

  function resetScopeState() {
    lastXml = null;
    viewingVersion = null;
    currentRevision = null;
    lastSiteName = "";
    excludedDevices.clear();
    portModes.clear();
    topologyData = null;
    liveBaseline = null;
    lastLiveAt = Date.now();
    renderViewing();
    updateSaveState();
    renderDeviceFilters();
  }

  async function switchController() {
    selectedController = $("controllerSelect").value;
    remember("unimapper.controller", selectedController);
    resetScopeState();
    await loadSites();
    await refreshStatus();
    await loadDiagram(false);
    await loadVersions();
    await loadTopology();
    await loadShares();
  }

  async function switchSite() {
    selectedSite = $("siteSelect").value;
    remember(`unimapper.site.${selectedController}`, selectedSite);
    resetScopeState();
    await refreshStatus();
    if (!$("reportView").classList.contains("hidden")) await openReport(false);
    else await loadDiagram(false);
    await loadVersions();
    await loadTopology();
    await loadShares();
  }

  async function refreshStatus() {
    try {
      const response = await api(`/api/status?${scopeParams().toString()}`);
      if (!response.ok) return null;
      const data = await response.json();
      $("modeValue").textContent = data.mode || "—";
      $("controllerValue").textContent = data.controller || "—";
      const pill = $("statusPill");
      if (data.authenticated) {
        pill.textContent = data.mode === "demo" ? "Demo data" : "Connected";
        pill.className = "pill ok";
      } else {
        pill.textContent = "Signed out";
        pill.className = "pill warn";
      }
      $("authHint").classList.toggle("hidden", !data.auth_required);
      return data;
    } catch (error) {
      const pill = $("statusPill");
      pill.textContent = "Offline";
      pill.className = "pill error";
      return { authenticated: false, auth_required: false };
    }
  }

  async function openPreflight() {
    const button = $("preflightBtn");
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "Testing…";
    $("preflightChecks").replaceChildren();
    $("preflightSummary").textContent = "Testing the controller…";
    openDialog("preflightDialog");
    try {
      const response = await api(`/api/preflight?${scopeParams().toString()}`);
      if (!response.ok) throw new Error(await errorDetail(response, "Could not test the connection."));
      renderPreflight(await response.json());
    } catch (error) {
      $("preflightSummary").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  }

  function renderPreflight(data) {
    const controller = data.controller || {};
    $("preflightSummary").textContent = `${controller.name || "Controller"} · ${controller.url || "demo"} · ${data.ok ? "ready to use" : "needs attention"}`;
    const list = $("preflightChecks");
    list.replaceChildren();
    for (const check of data.checks || []) {
      const row = nodeEl("li", `check-row ${check.status || "info"}`);
      const dot = nodeEl("span", "check-dot");
      dot.setAttribute("aria-hidden", "true");
      const body = nodeEl("div", "check-body");
      body.append(nodeEl("strong", "check-title", check.title), nodeEl("span", "check-detail", check.detail));
      if (check.hint) body.append(nodeEl("span", "check-hint", check.hint));
      row.append(dot, body);
      list.appendChild(row);
    }
  }

  async function loadDiagram(force = false) {
    const seq = ++requestSeq;
    clearError();
    setBusy(true);
    const params = filterParams(force ? { refresh: "1" } : {});
    lastParams = params;
    try {
      const response = await api(`/api/diagram?${params.toString()}`);
      if (seq !== requestSeq) return;
      if (response.status === 401) {
        const data = await response.clone().json().catch(() => ({}));
        if (data.detail === "authentication_required") openAppLogin();
        else openLogin();
        return;
      }
      if (!response.ok) throw new Error(await errorDetail(response, `Request failed (${response.status})`));
      const data = await response.json();
      if (seq !== requestSeq) return;
      lastXml = data.xml;
      viewingVersion = null;
      renderViewing();
      updateStats(data);
      if (cfg.embed) {
        showFrame();
        postLoad();
      } else {
        showFallback(params);
      }
      $("empty").classList.add("hidden");
      updateSaveState();
    } catch (error) {
      if (seq === requestSeq) showError(error.message || String(error));
    } finally {
      if (seq === requestSeq) setBusy(false);
    }
  }

  function postLoad() {
    if (!cfg.embed || !drawioReady || !lastXml) return;
    sendToDrawio({
      action: "load",
      xml: lastXml,
      autosave: 1,
      title: "UniMapper",
      fit: 1,
      maxFitScale: 1,
      border: 24,
    });
  }

  function sendToDrawio(message) {
    const frame = $("drawio");
    if (!frame.contentWindow) return;
    frame.contentWindow.postMessage(JSON.stringify(message), drawioOrigin);
  }

  function drawioSrc() {
    const url = new URL(cfg.drawioUrl, window.location.href);
    url.searchParams.set("embed", "1");
    url.searchParams.set("proto", "json");
    url.searchParams.set("spin", "1");
    url.searchParams.set("noSaveBtn", "1");
    url.searchParams.set("noExitBtn", "1");
    url.searchParams.set("saveAndExit", "0");
    url.searchParams.set("libraries", "1");
    url.searchParams.set("noLang", "1");
    if (currentTheme() === "dark") url.searchParams.set("dark", "1");
    else url.searchParams.delete("dark");
    return url.toString();
  }

  function startEmbedTimer() {
    if (embedTimer) clearTimeout(embedTimer);
    // If the editor never completes its handshake (blocked iframe, mixed
    // content, offline host), fall back to the server-rendered preview.
    embedTimer = setTimeout(() => {
      if (!drawioReady) showFallback(lastParams);
    }, 9000);
  }

  function reloadDrawio() {
    if (!cfg.embed) return;
    drawioReady = false;
    $("drawio").src = drawioSrc();
    startEmbedTimer();
  }

  function initDrawio() {
    if (!cfg.embed) {
      $("exportPngBtn").disabled = true;
      $("fitBtn").disabled = true;
      return;
    }
    // Attach the listener before setting src: a cached iframe can fire "init"
    // immediately, and a missed init leaves draw.io spinning forever.
    window.addEventListener("message", (event) => {
      if (event.origin !== drawioOrigin) return;
      let data = event.data;
      if (typeof data === "string") {
        try {
          data = JSON.parse(data);
        } catch (error) {
          return;
        }
      }
      if (!data || typeof data !== "object") return;
      if (data.event === "init") {
        drawioReady = true;
        if (embedTimer) {
          clearTimeout(embedTimer);
          embedTimer = null;
        }
        if (!$("fallback").classList.contains("hidden")) showFrame();
        postLoad();
      } else if (data.event === "save" && data.xml) {
        lastXml = data.xml;
        updateSaveState();
      } else if (data.event === "export") {
        // draw.io returns XML in `xml` (editor builds) and image payloads in
        // `data`; accept both so save works across editor versions.
        const payload = data.data || data.xml;
        if (!payload) return;
        const isXml = data.format === "xml" || typeof data.xml === "string";
        if (isXml && pendingExport) {
          clearTimeout(pendingExport.timer);
          const resolve = pendingExport.resolve;
          pendingExport = null;
          lastXml = payload;
          updateSaveState();
          resolve(payload);
        } else {
          downloadDataUri(payload, "unimapper.png");
        }
      }
    });

    $("drawio").src = drawioSrc();
    startEmbedTimer();
  }

  function exportXml(timeout = 9000) {
    if (!cfg.embed || !drawioReady) return Promise.resolve(lastXml);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pendingExport = null;
        reject(new Error("draw.io did not return the edited diagram. Try again."));
      }, timeout);
      pendingExport = { resolve, reject, timer };
      sendToDrawio({ action: "export", format: "xml" });
    });
  }

  function downloadDataUri(dataUri, filename) {
    const link = document.createElement("a");
    link.href = dataUri;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  // -- diagram versions ------------------------------------------------

  function renderViewing() {
    const badge = $("viewingBadge");
    if (!viewingVersion) {
      badge.classList.add("hidden");
      badge.textContent = "";
      return;
    }
    const stale = viewingVersion.outdated ? " · topology changed" : "";
    badge.textContent = `Viewing saved: ${viewingVersion.name}${stale} ✕`;
    badge.classList.remove("hidden");
    badge.title = "Back to the current topology";
  }

  function addBadge(parent, text, kind) {
    const badge = document.createElement("span");
    badge.className = `badge ${kind}`;
    badge.textContent = text;
    parent.appendChild(badge);
  }

  function renderVersions(items, canEdit) {
    const list = $("versionList");
    list.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "version-empty";
      empty.textContent = "No saved versions yet. Save the current diagram or upload an edited .drawio file.";
      list.appendChild(empty);
      return;
    }
    for (const item of items) {
      const row = document.createElement("li");
      row.className = "version-row";
      if (viewingVersion && viewingVersion.id === item.id) row.classList.add("active");

      const top = document.createElement("div");
      top.className = "version-top";
      const name = document.createElement("strong");
      name.className = "version-name";
      name.textContent = item.name;
      const badges = document.createElement("span");
      badges.className = "badges";
      if (item.is_latest) addBadge(badges, "Latest", "ok");
      if (item.outdated === true) addBadge(badges, "Topology changed", "warn");
      else if (item.outdated === false && item.is_latest) addBadge(badges, "Up to date", "ok");
      if (!item.is_current_scope) addBadge(badges, "Other filters", "muted");
      top.append(name, badges);

      const meta = document.createElement("div");
      meta.className = "version-meta";
      meta.textContent = `${new Date(item.created_at * 1000).toLocaleString()} · ${item.created_by_name}`;

      const scope = document.createElement("div");
      scope.className = "version-scope";
      scope.textContent = item.scope_label;
      if (item.note) {
        const note = document.createElement("div");
        note.className = "version-note";
        note.textContent = item.note;
        row.append(top, meta, scope, note);
      } else {
        row.append(top, meta, scope);
      }

      const actions = document.createElement("div");
      actions.className = "version-actions";
      const load = document.createElement("button");
      load.type = "button";
      load.className = "mini-btn";
      load.textContent = "Load";
      load.disabled = !cfg.embed;
      load.title = cfg.embed
        ? "Open this version in draw.io"
        : "Set DRAWIO_EMBED=true to open versions in the editor";
      load.addEventListener("click", () => loadVersion(item));
      const compare = document.createElement("button");
      compare.type = "button";
      compare.className = "mini-btn";
      compare.textContent = "Compare";
      compare.title = "What changed since this diagram was saved";
      compare.addEventListener("click", () => openDiff(item));
      const download = document.createElement("button");
      download.type = "button";
      download.className = "mini-btn";
      download.textContent = "Download";
      download.addEventListener("click", () => downloadVersion(item));
      actions.append(load, compare, download);
      if (canEdit) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "mini-btn danger";
        remove.textContent = "Delete";
        remove.addEventListener("click", () => deleteVersion(item));
        actions.appendChild(remove);
      }
      row.appendChild(actions);
      list.appendChild(row);
    }
  }

  async function loadVersions() {
    $("savedError").textContent = "";
    try {
      const response = await api(`/api/versions?${filterParams().toString()}`);
      if (!response.ok) {
        if (response.status === 401) return;
        $("savedError").textContent = await errorDetail(response, "Could not load saved versions.");
        return;
      }
      const data = await response.json();
      currentRevision = data.current_revision;
      currentScopeLabel = data.current_scope_label || "";
      $("savedScope").textContent = currentScopeLabel;
      $("savedScope").title = currentScopeLabel;
      renderVersions(data.versions || [], Boolean(data.can_edit));
    } catch (error) {
      $("savedError").textContent = error.message || String(error);
    }
  }

  async function loadShares() {
    if (!(session && session.authenticated)) return;
    $("shareHint").textContent = "Create a stable, expiring link to this diagram and report.";
    try {
      const response = await api(`/api/shares?${scopeParams().toString()}`);
      if (!response.ok) {
        if (response.status === 401) return;
        $("shareHint").textContent = await errorDetail(response, "Could not load shared links.");
        return;
      }
      const data = await response.json();
      shareRows = data.shares || [];
      renderShares(Boolean(data.can_edit));
    } catch (error) {
      $("shareHint").textContent = error.message || String(error);
    }
  }

  function absoluteUrl(path) {
    try {
      return new URL(path, window.location.href).href;
    } catch (error) {
      return path;
    }
  }

  function renderShares(canEdit) {
    const list = $("shareList");
    list.replaceChildren();
    if (!shareRows.length) {
      list.appendChild(nodeEl("li", "version-empty", "No shared links for this site yet."));
      return;
    }
    $("shareHint").textContent = `${shareRows.length} shared link${shareRows.length === 1 ? "" : "s"} for this site.`;
    for (const item of shareRows) {
      const row = nodeEl("li", "version-row");
      const top = nodeEl("div", "version-top");
      const name = nodeEl("strong", "version-name", item.label || "Shared diagram");
      const badges = nodeEl("span", "badges");
      const stateLabel = { active: "Active", expired: "Expired", revoked: "Revoked" }[item.state] || item.state;
      addBadge(badges, stateLabel, item.state === "active" ? "ok" : "muted");
      if (item.redact) addBadge(badges, "Redacted", "warn");
      top.append(name, badges);
      const meta = nodeEl("div", "version-meta", `${item.created_label || ""} · expires ${item.expires_label || "—"} · ${item.views} view${item.views === 1 ? "" : "s"}`);
      row.append(top, meta);
      const actions = nodeEl("div", "version-actions");
      if (item.state === "active" && item.path) {
        const url = absoluteUrl(item.path);
        const copy = nodeEl("button", "mini-btn", "Copy link");
        copy.type = "button";
        copy.addEventListener("click", async () => {
          if (await copyText(url)) notify("Link copied.");
          else notify("Could not copy the link; select it in the share dialog instead.", "warn");
        });
        const open = nodeEl("a", "mini-btn", "Open");
        open.href = url;
        open.target = "_blank";
        open.rel = "noopener";
        actions.append(copy, open);
      }
      if (canEdit && item.state !== "revoked") {
        const revoke = nodeEl("button", "mini-btn danger", "Revoke");
        revoke.type = "button";
        revoke.addEventListener("click", () => revokeShare(item));
        actions.appendChild(revoke);
      }
      row.appendChild(actions);
      list.appendChild(row);
    }
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (error) {
      const input = $("shareUrl");
      input.value = text;
      input.focus();
      input.select();
      try {
        return document.execCommand("copy");
      } catch (fallback) {
        return false;
      }
    }
  }

  function openShareDialog() {
    $("shareLabel").value = "";
    $("shareExpiry").value = "7";
    $("shareRedact").checked = true;
    $("shareReport").checked = true;
    $("shareError").textContent = "";
    $("shareResult").classList.add("hidden");
    $("shareSubmit").disabled = false;
    $("shareSubmit").textContent = "Create link";
    openDialog("shareDialog");
    $("shareLabel").focus();
  }

  async function submitShare(event) {
    event.preventDefault();
    const button = $("shareSubmit");
    button.disabled = true;
    button.textContent = "Creating…";
    $("shareError").textContent = "";
    $("shareResult").classList.add("hidden");
    try {
      const response = await api("/api/shares", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...versionFields(),
          label: $("shareLabel").value.trim(),
          expiry_days: Number($("shareExpiry").value || 7),
          redact: $("shareRedact").checked,
          include_report: $("shareReport").checked,
        }),
      });
      if (!response.ok) throw new Error(await errorDetail(response, "Could not create the link."));
      const data = await response.json();
      const url = data.share.url || absoluteUrl(data.share.path);
      $("shareUrl").value = url;
      $("shareOpen").href = url;
      $("shareResult").classList.remove("hidden");
      notify("Read-only link created.");
      await loadShares();
      $("shareUrl").focus();
      $("shareUrl").select();
    } catch (error) {
      $("shareError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
      button.textContent = "Create link";
    }
  }

  async function revokeShare(item) {
    const okay = await confirmAction(
      "Revoke shared link?",
      `“${item.label || "Shared diagram"}” will stop working immediately. You can create a new link later.`,
      "Revoke link"
    );
    if (!okay) return;
    const response = await api(`/api/shares/${item.id}`, { method: "DELETE" });
    if (!response.ok) {
      $("shareHint").textContent = await errorDetail(response, "Could not revoke the link.");
      return;
    }
    notify("Shared link revoked.");
    await loadShares();
  }

  async function openDiff(item) {
    $("diffTitle").textContent = `What changed since “${item.name}”`;
    $("diffSummary").textContent = "Comparing with the current topology…";
    $("diffBody").replaceChildren();
    openDialog("diffDialog");
    try {
      const response = await api(`/api/versions/${item.id}/diff`);
      if (!response.ok) throw new Error(await errorDetail(response, "Could not compare this version."));
      renderDiff(await response.json());
    } catch (error) {
      $("diffSummary").textContent = error.message || String(error);
    }
  }

  function renderDiff(data) {
    const body = $("diffBody");
    body.replaceChildren();
    if (!data.available) {
      $("diffSummary").textContent = data.message || "No change data is stored for this version.";
      return;
    }
    $("diffSummary").textContent = data.against
      ? `Comparing “${data.version.name}” with “${data.against.name}”.`
      : `${data.headline || "Comparison complete"} · current topology ${data.generated_at ? new Date(data.generated_at).toLocaleString() : "now"}`;
    const summary = nodeEl("div", "diff-summary");
    for (const item of data.summary || []) {
      summary.appendChild(nodeEl("span", `badge ${item.tone || "muted"}`, `${item.value} ${item.label}`));
    }
    if (summary.children.length) body.appendChild(summary);
    if (!(data.groups || []).length) {
      body.appendChild(nodeEl("p", "hint", "No topology changes were detected."));
      return;
    }
    for (const group of data.groups) {
      const section = nodeEl("section", "diff-group");
      section.appendChild(nodeEl("h3", "", group.title));
      for (const item of group.items || []) {
        const row = nodeEl("div", "diff-item");
        const text = nodeEl("div", "");
        text.appendChild(nodeEl("strong", "", item.title));
        if (item.detail) text.appendChild(nodeEl("span", "diff-detail", item.detail));
        row.append(nodeEl("span", `diff-kind ${item.kind}`, item.kind), text);
        section.appendChild(row);
      }
      body.appendChild(section);
    }
  }

  async function downloadHandover() {
    const button = $("handoverBtn");
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "Building…";
    try {
      const response = await api(`/api/handover.zip?${filterParams().toString()}`);
      if (!response.ok) throw new Error(await errorDetail(response, "Could not build the handover pack."));
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = /filename="([^"]+)"/.exec(disposition);
      const url = URL.createObjectURL(blob);
      downloadDataUri(url, match ? match[1] : "unimapper-handover.zip");
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notify("Handover pack downloaded.");
    } catch (error) {
      showError(error.message || String(error));
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  }

  async function loadVersion(item) {
    if (!cfg.embed) return;
    try {
      const response = await api(`/api/versions/${item.id}`);
      if (!response.ok) throw new Error(await errorDetail(response, "Could not load the version."));
      const version = await response.json();
      version.outdated = currentRevision ? version.revision !== currentRevision : null;
      lastXml = version.xml;
      viewingVersion = version;
      renderViewing();
      updateSaveState();
      showFrame();
      if (drawioReady) postLoad();
      else reloadDrawio();
      renderVersions(
        await currentVersionRows(),
        Boolean(session && session.user && session.user.can_edit)
      );
      notify(`Opened ${version.name}.`);
    } catch (error) {
      $("savedError").textContent = error.message || String(error);
    }
  }

  async function currentVersionRows() {
    const response = await api(`/api/versions?${filterParams().toString()}`);
    if (!response.ok) return [];
    const data = await response.json();
    return data.versions || [];
  }

  function downloadVersion(item) {
    window.location.href = `/api/versions/${item.id}.drawio`;
  }

  async function deleteVersion(item) {
    const okay = await confirmAction(
      "Delete saved version?",
      `“${item.name}” will be removed permanently. Other versions are not affected.`,
      "Delete version"
    );
    if (!okay) return;
    const response = await api(`/api/versions/${item.id}`, { method: "DELETE" });
    if (!response.ok) {
      $("savedError").textContent = await errorDetail(response, "Could not delete the version.");
      return;
    }
    if (viewingVersion && viewingVersion.id === item.id) {
      viewingVersion = null;
      renderViewing();
      await loadDiagram(false);
    }
    notify(`Deleted ${item.name}.`);
    await loadVersions();
  }

  function openSaveDialog(xml = null, suggestedName = "") {
    pendingUploadXml = xml;
    $("saveError").textContent = "";
    $("saveNote").value = "";
    const site = lastSiteName || "UniFi";
    const stamp = new Date().toLocaleString();
    $("saveName").value = suggestedName || `${site} · ${stamp}`;
    const source = xml ? "Uploaded file" : cfg.embed && drawioReady ? "Current draw.io canvas" : "Generated topology";
    $("saveSummary").textContent = `${source} · ${currentScopeLabel || "current filters"}`;
    openDialog("saveDialog");
    $("saveName").focus();
    $("saveName").select();
  }

  async function resolveXmlForSave() {
    if (pendingUploadXml) return pendingUploadXml;
    if (cfg.embed && drawioReady) return exportXml();
    if (lastXml) return lastXml;
    const response = await api(`/api/diagram?${filterParams().toString()}`);
    if (!response.ok) throw new Error(await errorDetail(response, "Could not generate the diagram."));
    const data = await response.json();
    lastXml = data.xml;
    return lastXml;
  }

  async function submitSave(event) {
    event.preventDefault();
    const button = $("saveSubmit");
    button.disabled = true;
    button.textContent = "Saving…";
    $("saveError").textContent = "";
    try {
      const xml = await resolveXmlForSave();
      if (!xml) throw new Error("There is no diagram to save yet.");
      const response = await api("/api/versions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: $("saveName").value.trim(),
          note: $("saveNote").value.trim(),
          xml,
          ...versionFields(),
        }),
      });
      if (!response.ok) throw new Error(await errorDetail(response, "Could not save the version."));
      const data = await response.json();
      closeDialog("saveDialog");
      pendingUploadXml = null;
      notify(`Saved “${data.version.name}”.`);
      await loadVersions();
    } catch (error) {
      $("saveError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
      button.textContent = "Save version";
    }
  }

  function handleUpload(event) {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const limit = (cfg.maxVersionMB || 8) * 1024 * 1024;
    if (file.size > limit) {
      notify(`That file is larger than ${cfg.maxVersionMB || 8} MB.`, "warn");
      return;
    }
    file.text().then((text) => {
      const suggested = file.name.replace(/\.(drawio|xml)$/i, "");
      openSaveDialog(text, suggested);
    });
  }

  // -- UniFi controller login -----------------------------------------

  function openLogin() {
    loginStage = "password";
    $("totpRow").classList.add("hidden");
    $("loginError").textContent = "";
    const dialog = $("loginDialog");
    if (dialog.open) return;
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    $("username").focus();
  }

  function closeLogin() {
    $("loginDialog").close();
    $("loginError").textContent = "";
    $("totp").value = "";
    loginStage = "password";
    $("totpRow").classList.add("hidden");
  }

  async function submitLogin(event) {
    event.preventDefault();
    const button = $("loginSubmit");
    button.disabled = true;
    $("loginError").textContent = "";
    try {
      const endpoint = loginStage === "totp" ? "/api/auth/totp" : "/api/auth/login";
      const body =
        loginStage === "totp"
          ? { code: $("totp").value.replace(/\D/g, "") }
          : { username: $("username").value, password: $("password").value };
      const response = await api(`${endpoint}?${scopeParams().toString()}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `Sign-in failed (${response.status})`);
      if (data.status === "totp_required") {
        loginStage = "totp";
        $("totpRow").classList.remove("hidden");
        $("loginError").textContent = data.message || "Enter your 2FA code.";
        $("totp").focus();
        return;
      }
      if (data.status !== "ok") throw new Error(data.message || "Sign-in failed.");
      closeLogin();
      $("password").value = "";
      await loadSites();
      await refreshStatus();
      await loadDiagram(true);
      await loadVersions();
      await loadTopology();
    } catch (error) {
      $("loginError").textContent = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  }

  function debounce(fn, ms) {
    let timer = null;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), ms);
    };
  }

  function init() {
    $("versionValue").textContent = cfg.version ? `v${cfg.version}` : "";
    initDrawio();
    window.addEventListener("unimapper:theme", () => {
      const fallbackVisible = !$("fallback").classList.contains("hidden");
      if (fallbackVisible) {
        if (lastParams.toString()) showFallback(lastParams);
        return;
      }
      if (cfg.embed) reloadDrawio();
    });

    $("generateBtn").addEventListener("click", () => loadDiagram(true));
    $("reportBtn").addEventListener("click", () => openReport(false));
    $("redactExports").addEventListener("change", async () => {
      $("redactBadge").classList.toggle("hidden", !$("redactExports").checked);
      if (!$("reportView").classList.contains("hidden")) await openReport(false);
    });
    $("reportBack").addEventListener("click", closeReport);
    $("reportPrint").addEventListener("click", () => window.print());
    $("refreshBtn").addEventListener("click", async () => {
      await loadSites();
      await refreshStatus();
      if (!$("reportView").classList.contains("hidden")) await openReport(true);
      else await loadDiagram(true);
      await loadVersions();
      await loadTopology();
      await loadShares();
    });
    $("controllerSelect").addEventListener("change", switchController);
    $("siteSelect").addEventListener("change", switchSite);
    $("downloadBtn").addEventListener("click", () => {
      // Keep any manual edits the embed has reported back to us.
      if (lastXml) {
        const blob = new Blob([lastXml], { type: "application/xml" });
        const url = URL.createObjectURL(blob);
        downloadDataUri(url, "unimapper.drawio");
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        return;
      }
      window.location.href = `/api/diagram.drawio?${filterParams().toString()}`;
    });
    $("exportPngBtn").addEventListener("click", () => {
      if (!cfg.embed) return;
      sendToDrawio({ action: "export", format: "xmlpng" });
    });
    $("fitBtn").addEventListener("click", () => {
      if (!cfg.embed) return;
      sendToDrawio({ action: "fit", border: 24, maxScale: 1 });
    });

    $("signInBtn").addEventListener("click", openLogin);
    $("loginCancel").addEventListener("click", closeLogin);
    $("loginForm").addEventListener("submit", submitLogin);

    $("appLoginForm").addEventListener("submit", submitAppLogin);
    $("appGuestBtn").addEventListener("click", submitGuestLogin);
    $("appLoginCancel").addEventListener("click", () => closeDialog("appLoginDialog"));
    $("setupForm").addEventListener("submit", submitSetup);
    // Setup is mandatory on a fresh install: keep the dialog open if the user
    // presses Escape before creating the first administrator.
    $("setupDialog").addEventListener("cancel", (event) => event.preventDefault());
    $("setupDialog").addEventListener("close", () => {
      if (session && session.setup_required) setTimeout(openSetup, 0);
    });
    $("accountBtn").addEventListener("click", openAccount);
    $("accountClose").addEventListener("click", () => closeDialog("accountDialog"));
    $("logoutBtn").addEventListener("click", logout);
    $("createUserForm").addEventListener("submit", createUser);
    $("passwordForm").addEventListener("submit", submitPasswordReset);
    $("passwordCancel").addEventListener("click", () => closeDialog("passwordDialog"));
    $("confirmCancel").addEventListener("click", () => finishConfirm(false));
    $("confirmOk").addEventListener("click", () => finishConfirm(true));
    $("confirmDialog").addEventListener("cancel", (event) => {
      event.preventDefault();
      finishConfirm(false);
    });

    $("saveVersionBtn").addEventListener("click", () => openSaveDialog());
    $("uploadDrawio").addEventListener("change", handleUpload);
    $("saveForm").addEventListener("submit", submitSave);
    $("saveCancel").addEventListener("click", () => {
      pendingUploadXml = null;
      closeDialog("saveDialog");
    });
    $("viewingBadge").addEventListener("click", () => loadDiagram(false));
    $("preflightBtn").addEventListener("click", openPreflight);
    $("preflightClose").addEventListener("click", () => closeDialog("preflightDialog"));
    $("handoverBtn").addEventListener("click", downloadHandover);
    $("shareBtn").addEventListener("click", openShareDialog);
    $("shareForm").addEventListener("submit", submitShare);
    $("shareCancel").addEventListener("click", () => closeDialog("shareDialog"));
    $("shareCopy").addEventListener("click", async () => {
      const value = $("shareUrl").value;
      if (!value) return;
      if (await copyText(value)) notify("Link copied.");
      else notify("Could not copy the link; select it manually.", "warn");
    });
    $("diffClose").addEventListener("click", () => closeDialog("diffDialog"));
    $("liveSelect").addEventListener("change", () => setLiveInterval($("liveSelect").value));
    $("clearDeviceFilters").addEventListener("click", clearDeviceFilters);
    $("portsOnDevices").addEventListener("change", syncPortOption);
    $("vlan").addEventListener("input", debounce(() => loadTopology(), 700));
    $("hideOffline").addEventListener("change", debounce(() => loadTopology(), 700));
    syncPortOption();

    document.querySelectorAll(".filter").forEach((element) => {
      const eventName = element.type === "text" || element.type === "number" ? "input" : "change";
      element.addEventListener(eventName, debounce(() => loadDiagram(false), 450));
      element.addEventListener(eventName, debounce(() => loadVersions(), 700));
    });

    loadSession()
      .then((data) => {
        if (data.setup_required) openSetup();
        else if (data.app_auth === "local" && !data.authenticated) openAppLogin();
        else enterApp();
      })
      .catch((error) => showError(error.message || String(error)));
  }

  document.addEventListener("DOMContentLoaded", init);
})();
