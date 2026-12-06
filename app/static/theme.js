/* Theme bootstrap: applies the saved (or system) theme before first paint. */
(() => {
  "use strict";

  const STORAGE_KEY = "unimapper-theme";
  const root = document.documentElement;
  const media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function readStored() {
    try {
      const value = localStorage.getItem(STORAGE_KEY);
      return value === "light" || value === "dark" ? value : null;
    } catch (error) {
      return null;
    }
  }

  function systemTheme() {
    return media && media.matches ? "dark" : "light";
  }

  function apply(theme) {
    const next = theme === "dark" ? "dark" : "light";
    root.setAttribute("data-theme", next);
    root.style.colorScheme = next;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", next === "dark" ? "#0b1220" : "#eef2f7");
    window.dispatchEvent(new CustomEvent("unimapper:theme", { detail: { theme: next } }));
  }

  function current() {
    return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function set(theme, persist = true) {
    const next = theme === "dark" ? "dark" : "light";
    if (persist) {
      try {
        localStorage.setItem(STORAGE_KEY, next);
      } catch (error) {
        /* Storage can be unavailable in private browsing; the theme still applies. */
      }
    }
    apply(next);
  }

  function toggle() {
    set(current() === "dark" ? "light" : "dark");
  }

  apply(readStored() || systemTheme());

  if (media) {
    const onChange = (event) => {
      if (readStored()) return;
      apply(event.matches ? "dark" : "light");
    };
    if (typeof media.addEventListener === "function") media.addEventListener("change", onChange);
    else if (typeof media.addListener === "function") media.addListener(onChange);
  }

  window.UniMapperTheme = { current, set, toggle };

  function syncButton() {
    const button = document.getElementById("themeToggle");
    if (!button) return;
    const dark = current() === "dark";
    const label = dark ? "Switch to light theme" : "Switch to dark theme";
    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);
    button.setAttribute("aria-pressed", String(dark));
  }

  document.addEventListener("DOMContentLoaded", () => {
    const button = document.getElementById("themeToggle");
    if (button) button.addEventListener("click", toggle);
    syncButton();
    window.addEventListener("unimapper:theme", syncButton);
  });
})();
