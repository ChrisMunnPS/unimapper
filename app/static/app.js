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
  let currentRevision = null;
  let currentScopeLabel = "";
  let viewingVersion = null;
  let pendingUploadXml = null;
  let passwordUserId = null;
  let confirmResolve = null;

  // -- helpers ---------------------------------------------------------

  function syncPortOption() {
    const onCards = $("portsOnDevices").checked;
    $("labels").options[0].textContent = onCards
      ? "Speed + PoE (ports on cards)"
      : "Port + speed + PoE";
  }

  function filterParams(extra = {}) {
    const params = new URLSearchParams({
      clients: $("clients").value,
      labels: $("labels").value,
      max_clients: $("maxClients").value || "60",
      hide_offline: String($("hideOffline").checked),
      unmanaged: String($("unmanaged").checked),
      ports_on_devices: String($("portsOnDevices").checked),
      focus: $("focus").value.trim(),
    });
    const vlan = $("vlan").value.trim();
    if (vlan) params.set("vlan", vlan);
    for (const [key, value] of Object.entries(extra)) params.set(key, value);
    return params;
  }

  function versionFields() {
    const vlan = $("vlan").value.trim();
    return {
      clients: $("clients").value,
      labels: $("labels").value,
      max_clients: Number($("maxClients").value || 60),
      hide_offline: $("hideOffline").checked,
      unmanaged: $("unmanaged").checked,
      ports_on_devices: $("portsOnDevices").checked,
      focus: $("focus").value.trim(),
      vlan: vlan ? Number(vlan) : null,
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
        : "Your role can open and download versions, but not save them.";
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
    if (s.hidden_clients) bits.push(`${s.hidden_clients} clients hidden`);
    $("stats").textContent = `${data.site || "Site"} · ${bits.join(" · ")}`;
    lastSiteName = data.site || lastSiteName;
    if (data.revision) currentRevision = data.revision;
    const warnings = $("warnings");
    warnings.innerHTML = "";
    for (const warning of data.warnings || []) {
      const chip = document.createElement("span");
      chip.className = "warn-chip";
      chip.textContent = warning;
      warnings.appendChild(chip);
    }
  }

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
    $("accountInitial").textContent = (user.username || "U").slice(0, 1).toUpperCase();
    $("accountLabel").textContent = user.username || "Account";
    $("accountBtn").title = `${user.username} (${user.role})`;
    $("savedHint").textContent = user.can_edit
      ? "Saves keep the edited draw.io XML and the topology it came from."
      : "Viewers can open and download saved versions, but cannot save or delete.";
    updateSaveState();
  }

  async function enterApp() {
    renderAccount();
    const status = await refreshStatus();
    if (!status) return;
    if (status.auth_required) {
      openLogin();
      return;
    }
    await loadDiagram(false);
    await loadVersions();
  }

  function openAppLogin() {
    if (!cfg.appAuth || cfg.appAuth === "off") return;
    $("appLoginError").textContent = "";
    $("appPassword").value = "";
    openDialog("appLoginDialog");
    $("appUsername").focus();
  }

  async function submitAppLogin(event) {
    event.preventDefault();
    const button = $("appLoginSubmit");
    button.disabled = true;
    $("appLoginError").textContent = "";
    try {
      const response = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("appUsername").value.trim(),
          password: $("appPassword").value,
        }),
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
    $("accountMeta").textContent = `${user.username} · ${user.role}`;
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

    const summary = reportEl("div", "report-summary");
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

    for (const section of data.sections || []) {
      const block = reportEl("section", "report-section");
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
      const response = await api(force ? "/api/report?refresh=1" : "/api/report");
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

  async function refreshStatus() {
    try {
      const response = await api("/api/status");
      if (!response.ok) return null;
      const data = await response.json();
      $("modeValue").textContent = data.mode || "—";
      $("siteValue").textContent = data.site || "—";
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
      } else if (data.event === "export" && data.data) {
        if (data.format === "xml" && pendingExport) {
          clearTimeout(pendingExport.timer);
          const resolve = pendingExport.resolve;
          pendingExport = null;
          lastXml = data.data;
          updateSaveState();
          resolve(data.data);
        } else {
          downloadDataUri(data.data, "unimapper.png");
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
      const download = document.createElement("button");
      download.type = "button";
      download.className = "mini-btn";
      download.textContent = "Download";
      download.addEventListener("click", () => downloadVersion(item));
      actions.append(load, download);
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
          ? { code: $("totp").value.trim() }
          : { username: $("username").value, password: $("password").value };
      const response = await api(endpoint, {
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
      await refreshStatus();
      await loadDiagram(true);
      await loadVersions();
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

    $("generateBtn").addEventListener("click", () => loadDiagram(false));
    $("reportBtn").addEventListener("click", () => openReport(false));
    $("reportBack").addEventListener("click", closeReport);
    $("reportPrint").addEventListener("click", () => window.print());
    $("refreshBtn").addEventListener("click", async () => {
      await refreshStatus();
      if (!$("reportView").classList.contains("hidden")) await openReport(true);
      else await loadDiagram(true);
      await loadVersions();
    });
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
    $("portsOnDevices").addEventListener("change", syncPortOption);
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
