/* UniMapper UI: filters -> /api/diagram -> draw.io embed. */
(() => {
  "use strict";

  const cfg = JSON.parse(document.getElementById("config").textContent);
  const drawioOrigin = new URL(cfg.drawioUrl, window.location.href).origin;
  const $ = (id) => document.getElementById(id);
  const currentTheme = () => (window.UniMapperTheme ? window.UniMapperTheme.current() : "light");

  let lastXml = null;
  let drawioReady = false;
  let embedTimer = null;
  let loginStage = "password";
  let lastParams = new URLSearchParams();
  let requestSeq = 0;

  function filterParams(extra = {}) {
    const params = new URLSearchParams({
      clients: $("clients").value,
      labels: $("labels").value,
      max_clients: $("maxClients").value || "60",
      hide_offline: String($("hideOffline").checked),
      unmanaged: String($("unmanaged").checked),
      focus: $("focus").value.trim(),
    });
    const vlan = $("vlan").value.trim();
    if (vlan) params.set("vlan", vlan);
    for (const [key, value] of Object.entries(extra)) params.set(key, value);
    return params;
  }

  function setBusy(busy) {
    $("generateBtn").disabled = busy;
    $("generateBtn").textContent = busy ? "Generating…" : "Generate diagram";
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

  async function refreshStatus() {
    try {
      const response = await fetch("/api/status", { cache: "no-store" });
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
      const response = await fetch(`/api/diagram?${params.toString()}`, { cache: "no-store" });
      if (seq !== requestSeq) return;
      if (response.status === 401) {
        openLogin();
        return;
      }
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(detail.detail || `Request failed (${response.status})`);
      }
      const data = await response.json();
      if (seq !== requestSeq) return;
      lastXml = data.xml;
      updateStats(data);
      if (cfg.embed) {
        showFrame();
        postLoad();
      } else {
        showFallback(params);
      }
      $("empty").classList.add("hidden");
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
      } else if (data.event === "export" && data.data) {
        downloadDataUri(data.data, data.format === "xmlpng" ? "unimapper.png" : "unimapper.png");
      }
    });

    $("drawio").src = drawioSrc();
    startEmbedTimer();
  }

  function downloadDataUri(dataUri, filename) {
    const link = document.createElement("a");
    link.href = dataUri;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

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
      const response = await fetch(endpoint, {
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
    $("refreshBtn").addEventListener("click", async () => {
      await refreshStatus();
      await loadDiagram(true);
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

    document.querySelectorAll(".filter").forEach((element) => {
      const eventName = element.type === "text" || element.type === "number" ? "input" : "change";
      element.addEventListener(eventName, debounce(() => loadDiagram(false), 450));
    });

    refreshStatus().then((status) => {
      if (status.auth_required) openLogin();
      else loadDiagram(false);
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
