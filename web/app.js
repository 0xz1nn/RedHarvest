/* ==========================================================================
   RedHarvest — frontend (vanilla JS, no build step)

   All visible UI text resolves through t(key) from config/vocab.yaml.
   Source badges (GIT / BLOG / CVE / WEB) and topic chips are "fixed"
   vocabulary: identical in both registers.
   ========================================================================== */
(() => {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const state = {
    boot: null,
    vocab: "arson",
    theme: "rudra",
    mode: "light",
    range: "30d",
    q: "",
    searchMode: "feed",       // feed | all | live
    sources: new Set(),
    topics: new Set(),
    items: [],
    meta: null,
    liveItems: [],
    liveMeta: null,
    liveLoading: false,
    liveError: "",
    tab: "feed",
    saved: [],
    savedMeta: null,
    autostart: null,
    stats: null,
    health: [],
    watchlist: [],
    selected: null,
    drawerOpen: false,
    ai: null,
    topicKeywords: null,
    models: [],
    aiAlertSig: "",
    settingsOpen: false,
    loading: true,
    refreshing: false,
    cancelling: false,
    pollTimer: null,
    toastTimer: null,
    searchTimer: null,
    error: null,
  };

  /* ---------------------------------------------------------------------- */
  /* Vocabulary / theme                                                     */
  /* ---------------------------------------------------------------------- */
  function t(key) {
    const b = state.boot;
    if (!b) return key;
    const reg = (b.vocab && b.vocab[state.vocab]) || {};
    if (reg[key] != null) return reg[key];
    const other = (b.vocab && b.vocab[state.vocab === "ardent" ? "arson" : "ardent"]) || {};
    if (other[key] != null) return other[key];
    if (b.fixed && b.fixed[key] != null) return b.fixed[key];
    return key;
  }

  function tf(key) {
    const b = state.boot;
    if (b && b.fixed && b.fixed[key] != null) return b.fixed[key];
    return key;
  }

  function applyStaticVocab(root) {
    const scope = root || document;
    // body/html carry data-vocab as the current-register marker, not a label
    $$("[data-vocab]:not(body):not(html)", scope).forEach((el) => {
      el.textContent = t(el.getAttribute("data-vocab"));
    });
    $$("[data-vocab-placeholder]", scope).forEach((el) => {
      el.setAttribute("placeholder", t(el.getAttribute("data-vocab-placeholder")));
    });
    $$("[data-vocab-title]", scope).forEach((el) => {
      el.setAttribute("title", t(el.getAttribute("data-vocab-title")));
    });
    $$("[data-vocab-aria]", scope).forEach((el) => {
      el.setAttribute("aria-label", t(el.getAttribute("data-vocab-aria")));
    });
  }

  function applyModeArt() {
    // Single RedHarvest brand mark; the register toggle no longer swaps art.
    const brand = $(".brand-sigil");
    if (brand) brand.src = "/static/icon-64.png";
  }

  const SUN_ICON =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">' +
    '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M18.7 5.3l-1.8 1.8M7.1 16.9l-1.8 1.8" stroke-linecap="round"/></svg>';
  const MOON_ICON =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">' +
    '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z" stroke-linejoin="round"/></svg>';

  function applyColorMode() {
    if (!state.boot) return;
    document.body.dataset.colorMode = state.mode;
    const dark = state.mode === "dark";
    const meta = $('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", dark ? "#101011" : "#f7f6f3");
    const label = $("#theme-label");
    if (label) label.textContent = t(dark ? "mode_dark" : "mode_light");
    const icon = $("#theme-icon");
    if (icon) icon.innerHTML = dark ? SUN_ICON : MOON_ICON;
    const btn = $("#theme-toggle");
    if (btn) btn.setAttribute("aria-pressed", dark ? "true" : "false");
  }

  function applyTheme() {
    if (!state.boot) return;
    document.body.dataset.theme = state.theme;
    document.body.dataset.vocab = state.vocab;
    document.body.dataset.motif = "none";
    applyModeArt();
    applyColorMode();
  }

  function savePrefsPref(payload) {
    // Server-side persistence (data/prefs.json) so chosen look survives
    // app restarts even if browser storage is cleared/private.
    try {
      fetch("/api/prefs", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
      }).catch(() => {});
    } catch (e) { /* ignore */ }
  }

  function setVocab(vocab, persist) {
    if (!state.boot || !state.boot.vocab || !state.boot.vocab[vocab]) return;
    state.vocab = vocab;
    if (state.boot.theme_follows_vocab) {
      const mapped = (state.boot.theme_by_vocab || {})[vocab];
      if (mapped && state.boot.themes && state.boot.themes[mapped]) state.theme = mapped;
    }
    if (persist !== false) {
      try { localStorage.setItem("redharvest_vocab", vocab); } catch (e) { /* ignore */ }
      savePrefsPref({ vocab: vocab });
    }
    applyTheme();
    renderAll();
  }

  function toggleVocab() {
    setVocab(state.vocab === "ardent" ? "arson" : "ardent");
  }

  function setColorMode(mode, persist) {
    if (mode !== "light" && mode !== "dark") return;
    state.mode = mode;
    if (persist !== false) {
      try { localStorage.setItem("redharvest_mode", mode); } catch (e) { /* ignore */ }
      savePrefsPref({ mode: mode });
    }
    applyColorMode();
  }

  function toggleColorMode() {
    setColorMode(state.mode === "dark" ? "light" : "dark");
  }

  /* ---------------------------------------------------------------------- */
  /* First-visit banner                                                     */
  /* ---------------------------------------------------------------------- */
  // The <html> class is set by the inline head script before first paint.
  // Text resolves through t("banner") and is typed out letter by letter with
  // a blinking caret (not dropped in as a preset block). The veil leaves on
  // any key/click/touch OR after 3 seconds of inactivity once typing ends
  // (pointer/touch/wheel movement resets the idle timer). Then the veil fades
  // out (230ms) and the app is revealed. Dismissal is stored in localStorage
  // ("redharvest_seen") = the server's per-launch id, so the banner shows on
  // every app start (login auto-run included) but not on reloads within the
  // same running launch.
  const BANNER_IDLE_MS = 3000;
  const BANNER_TYPE_MS = 58;
  const BANNER_ACTIVITY_EVENTS = ["pointermove", "mousemove", "touchmove", "wheel"];

  function firstVisitActive() {
    return document.documentElement.classList.contains("first-visit-active");
  }

  function initFirstVisitBanner() {
    if (!firstVisitActive()) return;
    const overlay = $("#first-visit");
    const text = $("#first-visit-text");
    if (!overlay || !text) {
      document.documentElement.classList.remove("first-visit-active");
      return;
    }
    const full = t("banner") || "";
    const chars = Array.from(full);
    const reduced = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    let dismissed = false;
    let armed = false;
    let idleTimer = null;
    let typeTimer = null;
    let typed = 0;

    const clearIdle = () => {
      if (idleTimer !== null) {
        clearTimeout(idleTimer);
        idleTimer = null;
      }
    };

    const resetIdle = () => {
      if (dismissed) return;
      clearIdle();
      idleTimer = setTimeout(dismiss, BANNER_IDLE_MS);
    };

    const onActivity = () => {
      if (dismissed || !armed) return;
      resetIdle();
    };

    const dismiss = () => {
      if (dismissed) return;
      dismissed = true;
      clearIdle();
      if (typeTimer !== null) {
        clearTimeout(typeTimer);
        typeTimer = null;
      }
      document.removeEventListener("keydown", dismiss, true);
      document.removeEventListener("keydown", skipToEnd, true);
      overlay.removeEventListener("click", dismiss);
      overlay.removeEventListener("click", skipToEnd);
      overlay.removeEventListener("touchstart", dismiss);
      BANNER_ACTIVITY_EVENTS.forEach((evt) => {
        window.removeEventListener(evt, onActivity);
      });
      const launchId = (state.boot && state.boot.launch_id) || "1";
      try { localStorage.setItem("redharvest_seen", launchId); } catch (e) { /* ignore */ }

      const finish = () => {
        document.documentElement.classList.remove("first-visit-active");
        overlay.classList.remove("show", "leaving");
      };
      if (reduced) {
        finish();
        return;
      }
      overlay.classList.add("leaving");
      let done = false;
      const once = () => {
        if (done) return;
        done = true;
        overlay.removeEventListener("transitionend", once);
        finish();
      };
      overlay.addEventListener("transitionend", once);
      setTimeout(once, 300); // fallback if transitionend never fires
    };

    const armListeners = () => {
      if (dismissed || armed) return;
      armed = true;
      document.removeEventListener("keydown", skipToEnd, true);
      overlay.removeEventListener("click", skipToEnd);
      document.addEventListener("keydown", dismiss, { capture: true, once: true });
      overlay.addEventListener("click", dismiss, { once: true });
      overlay.addEventListener("touchstart", dismiss, { once: true, passive: true });
      BANNER_ACTIVITY_EVENTS.forEach((evt) => {
        window.addEventListener(evt, onActivity, { passive: true });
      });
      resetIdle();
    };

    const finishTyping = () => {
      if (typeTimer !== null) {
        clearTimeout(typeTimer);
        typeTimer = null;
      }
      typed = chars.length;
      text.textContent = full;
    };

    const skipToEnd = () => {
      if (dismissed || armed) return;
      finishTyping();
      armListeners();
    };

    const typeNext = () => {
      if (dismissed) return;
      if (typed >= chars.length) {
        typeTimer = null;
        armListeners();
        return;
      }
      const ch = chars[typed];
      typed += 1;
      text.textContent = chars.slice(0, typed).join("");
      const pause = /[.,;:—…]/.test(ch) ? 150 : 0;
      typeTimer = setTimeout(typeNext, BANNER_TYPE_MS + pause);
    };

    if (reduced) {
      text.textContent = full;
      overlay.classList.add("show");
      armListeners();
      return;
    }

    // Fade the veil in, then type the greeting with a blinking caret.
    // Any input skips ahead to the full line; the idle timer starts after.
    text.textContent = "";
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        overlay.classList.add("show");
        overlay.addEventListener("click", skipToEnd, { once: true });
        document.addEventListener("keydown", skipToEnd, { capture: true, once: true });
        typeTimer = setTimeout(typeNext, 300);
      });
    });
  }

  /* ---------------------------------------------------------------------- */
  /* Small helpers                                                          */
  /* ---------------------------------------------------------------------- */
  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    const u = String(url || "").trim();
    return /^https?:\/\//i.test(u) ? u : "#";
  }

  function fmtScore(n) {
    const num = Number(n);
    if (!Number.isFinite(num)) return "0";
    return Number.isInteger(num) ? String(num) : num.toFixed(1);
  }

  function fmtSigned(n) {
    const num = Number(n);
    if (!Number.isFinite(num)) return "0";
    return (num > 0 ? "+" : "") + fmtScore(num);
  }

  function fmtDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).slice(0, 16).replace("T", " ");
    try {
      return d.toLocaleString(undefined, { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });
    } catch (e) {
      return d.toISOString().slice(0, 16).replace("T", " ");
    }
  }

  async function api(path, opts) {
    const base = { headers: { Accept: "application/json" } };
    const merged = Object.assign(base, opts || {});
    if (opts && opts.headers) merged.headers = Object.assign({ Accept: "application/json" }, opts.headers);
    const res = await fetch(path, merged);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) {
      const msg = (data && (data.detail || data.message)) || ("HTTP " + res.status);
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function toast(message, isError) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = message;
    el.classList.toggle("err", !!isError);
    el.classList.add("show");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.remove("show"), isError ? 5200 : 2800);
  }

  /* ---------------------------------------------------------------------- */
  /* Topbar / static controls                                               */
  /* ---------------------------------------------------------------------- */
  function updateRefreshUI() {
    const btn = $("#refresh-btn");
    const label = $("#refresh-label");
    if (btn && label) {
      const running = !!state.refreshing;
      label.textContent = running ? t("refresh_running") : t("refresh");
      label.setAttribute("data-vocab", running ? "refresh_running" : "refresh");
      btn.classList.toggle("running", running);
      btn.disabled = running;
    }
    const stop = $("#stop-btn");
    const stopLabel = $("#stop-label");
    if (stop && stopLabel) {
      const running = !!state.refreshing;
      stop.classList.toggle("hidden", !running);
      stop.disabled = !running || !!state.cancelling;
      const k = state.cancelling ? "stop_requested" : "stop";
      stopLabel.textContent = t(k);
      stopLabel.setAttribute("data-vocab", k);
    }
  }

  function renderModeButtons() {
    $$(".mode-btn").forEach((btn) => {
      const active = btn.dataset.mode === state.vocab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function searchPlaceholderKey() {
    if (state.searchMode === "all") return "search_placeholder_all";
    if (state.searchMode === "live") return "search_placeholder_live";
    return "search_placeholder_feed";
  }

  function searchNoteKey() {
    if (state.searchMode === "all") return "search_all_note";
    if (state.searchMode === "live") return "search_live_note";
    return "";
  }

  function renderSearchModes() {
    $$(".seg-btn[data-search-mode]").forEach((btn) => {
      const active = btn.dataset.searchMode === state.searchMode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    const input = $("#search-input");
    if (input) input.placeholder = t(searchPlaceholderKey());
    const note = $("#search-mode-note");
    if (note) {
      const key = searchNoteKey();
      note.textContent = key ? t(key) : "";
      note.classList.toggle("hidden", !key);
    }
    document.body.dataset.searchMode = state.searchMode;
  }

  function setSearchMode(mode) {
    if (mode !== "feed" && mode !== "all" && mode !== "live") return;
    if (state.searchMode === mode) {
      if (mode === "live" && state.q) liveSearch();
      else if (mode !== "live") loadItems();
      return;
    }
    state.searchMode = mode;
    state.tab = "feed";
    if (mode === "live") {
      state.liveItems = [];
      state.liveMeta = null;
      state.liveError = "";
    }
    renderSearchModes();
    renderTabs();
    if (mode === "live") {
      if (state.q) liveSearch();
      else renderFeed();
    } else {
      loadItems();
    }
  }

  function runSearchNow() {
    if (state.searchMode === "live") liveSearch();
    else loadItems();
  }

  function renderSourceToggles() {
    const host = $("#source-toggles");
    if (!host || !state.boot) return;
    const counts = (state.stats && state.stats.totals && state.stats.totals.by_source) || {};
    const healthBy = {};
    state.health.forEach((h) => { healthBy[h.source] = h; });
    const parts = [];
    parts.push(
      '<button type="button" class="chip all-chip' + (state.sources.size === 0 ? " active" : "") + '" data-source="__all">' +
      esc(t("all_sources")) + "</button>"
    );
    state.boot.sources.forEach((src) => {
      const active = state.sources.has(src);
      const h = healthBy[src];
      const off = h && !h.enabled;
      const badge = esc(tf("source_" + src));
      const n = counts[src] != null ? counts[src] : 0;
      parts.push(
        '<button type="button" class="chip src-chip' + (active ? " active" : "") + (off ? " muted" : "") +
        '" data-source="' + esc(src) + '" aria-pressed="' + (active ? "true" : "false") + '"' +
        ' title="' + esc(t("source")) + " " + esc(src) + '">' +
        "<span>" + badge + "</span>" +
        '<span class="chip-n">' + esc(String(n)) + "</span>" +
        "</button>"
      );
    });
    host.innerHTML = parts.join("");
  }

  function renderCollectorSettings() {
    const host = $("#collector-toggles");
    if (!host || !state.boot) return;
    const list = state.boot.collectors || [];
    if (!list.length) {
      host.innerHTML = '<p class="settings-hint">' + esc(t("settings_not_configured")) + "</p>";
      return;
    }
    host.innerHTML = list.map((c) => {
      const badge = tf("source_" + c.source) || c.source || "";
      const title = c.label || c.name || "";
      const desc = c.description || "";
      return (
        '<label class="collector-row' + (c.enabled ? " on" : "") + '">' +
          '<span class="collector-badge">' + esc(badge) + "</span>" +
          '<span class="collector-text">' +
            '<span class="collector-name">' + esc(title) + "</span>" +
            '<span class="collector-desc">' + esc(desc) + "</span>" +
          "</span>" +
          '<input type="checkbox" class="collector-switch" data-collector="' + esc(c.name) + '"' +
            (c.enabled ? " checked" : "") + ' aria-label="' + esc(title) + '">' +
        "</label>"
      );
    }).join("");
  }

  function renderTopicChips() {
    const host = $("#topic-chips");
    if (!host || !state.boot) return;
    const counts = (state.stats && state.stats.totals && state.stats.totals.by_topic) || {};
    host.innerHTML = (state.boot.topic_vocab || []).map((tag) => {
      const active = state.topics.has(tag);
      const n = counts[tag] != null ? counts[tag] : 0;
      return (
        '<button type="button" class="chip' + (active ? " active" : "") + '" data-topic="' + esc(tag) + '"' +
        ' aria-pressed="' + (active ? "true" : "false") + '">' +
        "<span>" + esc(tag) + "</span>" +
        '<span class="chip-n">' + esc(String(n)) + "</span>" +
        "</button>"
      );
    }).join("");
  }

  function renderRangeToggles() {
    const host = $("#range-toggles");
    if (!host) return;
    const ranges = ["24h", "7d", "30d", "all"];
    const keys = { "24h": "range_24h", "7d": "range_7d", "30d": "range_30d", "all": "range_all" };
    host.innerHTML = ranges.map((r) => {
      const active = state.range === r;
      return (
        '<button type="button" class="chip' + (active ? " active" : "") + '" data-range="' + r + '"' +
        ' aria-pressed="' + (active ? "true" : "false") + '">' + esc(t(keys[r])) + "</button>"
      );
    }).join("");
  }

  function filterChanged() {
    if (state.searchMode !== "feed") {
      state.searchMode = "feed";
      renderSearchModes();
    }
    renderSourceToggles();
    renderTopicChips();
    renderRangeToggles();
    setTab("feed");
    loadItems();
  }

  function resetFilters() {
    state.sources.clear();
    state.topics.clear();
    state.range = (state.boot && state.boot.default_range) || "30d";
    filterChanged();
  }

  /* ---------------------------------------------------------------------- */
  /* Stats strip / health                                                   */
  /* ---------------------------------------------------------------------- */
  function renderStats() {
    const stats = state.stats;
    const totals = (stats && stats.totals) || { total: 0, fresh_today: 0, by_source: {}, by_topic: {} };
    const report = (stats && stats.latest_report) || {};
    const setText = (id, val) => { const el = $(id); if (el) el.textContent = val; };

    setText("#stat-total", String(totals.total || 0));
    setText("#stat-fresh", String(totals.fresh_today || 0));
    setText("#stat-noise", report.noise_ratio != null ? Math.round(Number(report.noise_ratio) * 100) + "%" : "—");

    const srcCount = state.boot ? (state.boot.sources || []).length : 0;
    setText("#stat-total-sub", srcCount + " " + t("source"));
    setText("#stat-fresh-sub", (stats ? stats.runs_count : 0) + " " + tf("sep") + " " + t("refresh"));
    setText("#stat-noise-sub", report.kept != null
      ? report.kept + " " + t("feed") + " " + tf("sep") + " " + report.excluded_total + " " + t("filter")
      : "");

    const latest = stats && stats.latest_run;
    setText("#last-refresh-time", latest && latest.finished_at ? fmtDateTime(latest.finished_at) : "—");
  }

  function renderHealth() {
    const host = $("#source-health");
    if (!host) return;
    const counts = (state.stats && state.stats.totals && state.stats.totals.by_source) || {};
    host.innerHTML = state.health.map((h) => {
      const stateLabel = t("health_" + h.state);
      const tip = [h.label, stateLabel, h.last_error || ""].filter(Boolean).join(" — ");
      return (
        '<span class="h-chip" data-state="' + esc(h.state) + '" title="' + esc(tip) + '">' +
        '<span class="h-badge">' + esc(tf("source_" + h.source)) + "</span>" +
        '<span class="h-dot"></span>' +
        '<span class="h-count">' + esc(String(counts[h.source] != null ? counts[h.source] : 0)) + "</span>" +
        '<span class="h-state">' + esc(stateLabel) + "</span>" +
        "</span>"
      );
    }).join("");

    const banners = $("#source-banners");
    if (banners) {
      const items = [];
      state.health.forEach((h) => {
        if (!h.enabled) {
          items.push(
            '<div class="banner"><span class="badge src-' + esc(h.source) + '">' + esc(tf("source_" + h.source)) +
            "</span><span>" + esc(t("source_disabled")) + "</span></div>"
          );
        } else if (h.state === "down") {
          items.push(
            '<div class="banner"><span class="badge src-' + esc(h.source) + '">' + esc(tf("source_" + h.source)) +
            "</span><span>" + esc(t("source_unavailable")) + "</span></div>"
          );
        }
      });
      banners.innerHTML = items.join("");
    }
  }

  /* ---------------------------------------------------------------------- */
  /* Watchlist panel                                                        */
  /* ---------------------------------------------------------------------- */
  function renderWatchlist() {
    const list = $("#watch-list");
    const empty = $("#watch-empty");
    const count = $("#watch-count");
    if (!list) return;
    if (count) count.textContent = state.watchlist.length ? String(state.watchlist.length) : "";
    if (empty) empty.style.display = state.watchlist.length ? "none" : "";
    list.innerHTML = state.watchlist.map((w) => {
      const kindLabel = t("watchlist_" + w.kind);
      return (
        '<li class="watch-item ' + esc(w.kind) + '">' +
        '<span class="w-kind">' + esc(kindLabel) + "</span>" +
        '<span class="w-value" title="' + esc(w.value) + '">' + esc(w.value) + "</span>" +
        '<button type="button" class="w-remove" data-watch-id="' + esc(String(w.id)) + '" title="' + esc(t("watchlist_remove")) + '">' +
        esc(t("watchlist_remove")) + "</button>" +
        "</li>"
      );
    }).join("");
  }

  async function loadWatchlist() {
    try {
      const res = await api("/api/watchlist");
      state.watchlist = res.watchlist || [];
    } catch (e) {
      state.watchlist = [];
    }
    renderWatchlist();
  }

  function hasTopicWatch(tag) {
    const needle = String(tag).toLowerCase();
    return state.watchlist.some((w) => w.kind === "topic" && String(w.value).toLowerCase() === needle);
  }

  async function afterWatchlistChange(res, okKey) {
    if (res && res.watchlist) state.watchlist = res.watchlist;
    renderWatchlist();
    toast(t(okKey));
    await Promise.all([reloadFeed(), loadStats()]);
    if (state.drawerOpen && state.selected) renderDrawer();
  }

  async function addWatch(kind, value) {
    const v = String(value || "").trim();
    if (!v) return;
    try {
      const res = await api("/api/watchlist", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ kind, value: v }),
      });
      await afterWatchlistChange(res, "watchlist_added");
    } catch (e) {
      toast(t("error") + " " + e.message, true);
    }
  }

  async function removeWatch(id) {
    try {
      const res = await api("/api/watchlist/" + encodeURIComponent(id), { method: "DELETE" });
      await afterWatchlistChange(res, "watchlist_removed");
    } catch (e) {
      toast(t("error") + " " + e.message, true);
    }
  }

  async function toggleTopicWatch(tag) {
    const existing = state.watchlist.find(
      (w) => w.kind === "topic" && String(w.value).toLowerCase() === String(tag).toLowerCase()
    );
    if (existing) {
      await removeWatch(existing.id);
    } else {
      await addWatch("topic", tag);
    }
  }

  /* ---------------------------------------------------------------------- */
  /* Feed                                                                   */
  /* ---------------------------------------------------------------------- */
  function whyHTML(it) {
    const sep = '<span class="why-sep">' + esc(tf("sep")) + "</span>";
    const src = '<span class="why-src">' + esc(tf("source_full_" + it.source) || it.source) + "</span>";
    const out = [src];
    const kw = it.matched_keywords || [];
    if (kw.length) {
      const shown = kw.slice(0, 6).map(esc).join(" + ");
      const more = kw.length > 6 ? " +" + (kw.length - 6) + " " + esc(t("matched_more")) : "";
      out.push(esc(t("why_matched")) + ': <span class="why-kw">' + shown + "</span>" + more);
    }
    const tags = it.topic_tags || [];
    if (tags.length) {
      out.push(esc(t("why_topic")) + ': <span class="why-topic">' + tags.map(esc).join(", ") + "</span>");
    }
    return out.join(sep);
  }

  function metaHTML(it) {
    const bits = [];
    if (it.domain) bits.push('<span class="meta-item">' + esc(it.domain) + "</span>");
    if (it.stars != null) bits.push('<span class="meta-item"><span class="star-mark">★</span> ' + esc(String(it.stars)) + "</span>");
    if (it.read_time) bits.push('<span class="meta-item">' + esc(String(it.read_time)) + " " + esc(t("minutes_short")) + "</span>");
    if (it.language) bits.push('<span class="meta-item">' + esc(it.language) + "</span>");
    if (it.author) bits.push('<span class="meta-item">' + esc(it.author) + "</span>");
    return bits.join('<span class="meta-sep">' + esc(tf("sep")) + "</span>");
  }

  const ARCHIVE_ICON =
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">' +
    '<path d="M2.5 4.5h11v9h-11z"/><path d="M1.5 1.8h13v2.7h-13z"/><path d="M6.2 7.6h3.6"/></svg>';
  const BOOKMARK_ICON =
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">' +
    '<path d="M3.5 2h9v12L8 10.6 3.5 14z"/></svg>';
  const SHARE_ICON =
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">' +
    '<circle cx="12" cy="3.5" r="1.8"/><circle cx="4" cy="8" r="1.8"/><circle cx="12" cy="12.5" r="1.8"/>' +
    '<path d="M5.6 7.1l4.8-2.7M5.6 8.9l4.8 2.7"/></svg>';

  function aiOf(it) {
    const x = it && it.extra && it.extra.ai;
    return x && typeof x === "object" ? x : null;
  }

  function aiTagHTML(it) {
    const ai = aiOf(it);
    if (ai && ai.keep) {
      const rel = ai.relevance != null ? " " + esc(String(ai.relevance)) + "/10" : "";
      const title = [t("ai"), ai.reason || ""].filter(Boolean).join(" - ");
      return '<span class="ai-tag" title="' + esc(title) + '">' + esc(t("ai")) + rel + "</span>";
    }
    const ex = it && it.extra;
    if (ex && (ex.discovered_by === "ai_search" || ex.ai_candidate)) {
      const title = [t("ai_search"), ex.search_provider || "", ex.search_query || ""].filter(Boolean).join(" - ");
      return '<span class="ai-tag ai-tag-found" title="' + esc(title) + '">' + esc(t("ai_search")) + "</span>";
    }
    return "";
  }

  function rowHTML(it) {
    const cls = ["row"];
    cls.push(it.above_threshold ? "above-threshold" : "below-threshold");
    if (it.hit) cls.push("hit");
    const ai = aiOf(it);
    const threshold = (state.meta && state.meta.threshold) != null ? state.meta.threshold : "";
    const url = safeUrl(it.url);
    const archive = safeUrl(it.archive_url || ("https://archive.is/newest/" + it.url));
    let hitPill = "";
    if (it.hit) {
      const vals = (it.hits || []).map((h) => h.value).filter(Boolean);
      const title = vals.length ? " " + esc(vals.join(", ")) : "";
      hitPill = '<span class="hit-pill">' + esc(t("watchlist_hit")) + title + "</span>";
    }
    const tchips = (it.topic_tags || []).map((tag) => '<span class="tchip">' + esc(tag) + "</span>").join("");
    const isSaved = !!it.saved;
    const summary = (it.summary || "").trim();
    const desc = (it.description || "").trim();
    const blurb = summary || (desc.length > 260 ? desc.slice(0, 260) + "…" : desc);
    return (
      '<article class="' + cls.join(" ") + '" data-id="' + esc(it.id) + '" tabindex="0">' +
        '<div class="row-score">' +
          '<span class="score-val">' + esc(fmtScore(it.priority_score)) + "</span>" +
          '<span class="score-cap">/ ' + esc(String(threshold)) + "</span>" +
        "</div>" +
        '<div class="row-main">' +
          '<div class="row-top">' +
            '<span class="badge src-' + esc(it.source) + '">' + esc(tf("source_" + it.source)) + "</span>" +
            aiTagHTML(it) +
            hitPill +
            '<a class="row-title" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(it.title) + "</a>" +
          "</div>" +
          (blurb ? '<p class="row-blurb">' + esc(blurb) + "</p>" : "") +
          '<div class="row-why">' + whyHTML(it) + "</div>" +
          (ai && ai.keep && ai.reason
            ? '<div class="row-ai"><span class="ai-tag">' + esc(t("ai_rationale")) + "</span>" + esc(ai.reason) + "</div>"
            : "") +
          '<div class="row-meta">' + tchips + metaHTML(it) + "</div>" +
        "</div>" +
        '<div class="row-side">' +
          '<span class="row-date">' + esc(it.published || "") + "</span>" +
          '<a class="archive-link" href="' + esc(archive) + '" target="_blank" rel="noopener noreferrer" title="' + esc(t("archive")) + '">' +
            ARCHIVE_ICON + "<span>" + esc(t("archive")) + "</span>" +
          "</a>" +
          '<div class="row-actions">' +
            '<button type="button" class="action-btn save-btn' + (isSaved ? " saved" : "") + '" data-save="' + esc(it.id) + '" title="' + esc(isSaved ? t("unsave") : t("save")) + '" aria-pressed="' + (isSaved ? "true" : "false") + '">' +
              BOOKMARK_ICON + "<span>" + esc(isSaved ? t("unsave") : t("save")) + "</span>" +
            "</button>" +
            '<button type="button" class="action-btn share-btn" data-share="' + esc(it.id) + '" title="' + esc(t("share")) + '">' +
              SHARE_ICON + "<span>" + esc(t("share")) + "</span>" +
            "</button>" +
          "</div>" +
        "</div>" +
      "</article>"
    );
  }

  function liveRowHTML(it, idx) {
    const url = safeUrl(it.url);
    const bits = [];
    if (it.domain) bits.push('<span class="meta-item">' + esc(it.domain) + "</span>");
    if (it.provider) bits.push('<span class="meta-item">' + esc(it.provider) + "</span>");
    const meta = bits.join('<span class="meta-sep">' + esc(tf("sep")) + "</span>");
    return (
      '<article class="row live-row" data-live-idx="' + esc(String(idx)) + '">' +
        '<div class="row-score live-score"><span class="live-pill">' + esc(t("live_badge")) + "</span></div>" +
        '<div class="row-main">' +
          '<div class="row-top">' +
            '<span class="badge src-WEB">' + esc(tf("source_WEB")) + "</span>" +
            '<a class="row-title" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(it.title) + "</a>" +
          "</div>" +
          (it.snippet ? '<p class="row-blurb">' + esc(it.snippet) + "</p>" : "") +
          '<div class="row-meta">' + meta + "</div>" +
        "</div>" +
        '<div class="row-side">' +
          '<span class="row-date">' + esc(it.published || "") + "</span>" +
          '<a class="btn btn-small" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(t("open")) + " ↗</a>" +
        "</div>" +
      "</article>"
    );
  }

  function renderFeed() {
    const host = $("#feed");
    if (!host) return;
    host.classList.toggle("watchlist-active", state.watchlist.length > 0 && state.tab !== "saved" && state.searchMode === "feed");
    const savedTab = state.tab === "saved";
    const live = !savedTab && state.searchMode === "live";
    host.classList.toggle("live-mode", live);
    host.classList.toggle("all-mode", !savedTab && state.searchMode === "all");
    if (savedTab) {
      const list = state.saved;
      if (state.loading && !list.length) {
        host.innerHTML = '<div class="feed-loading">' + esc(t("loading")) + "</div>";
      } else if (!list.length) {
        host.innerHTML = '<div class="feed-empty">' + esc(t("saved_empty")) + "</div>";
      } else {
        host.innerHTML = list.map(rowHTML).join("");
      }
    } else if (live) {
      if (state.liveLoading) {
        host.innerHTML = '<div class="feed-loading">' + esc(t("live_running")) + "</div>";
      } else if (state.liveError) {
        const needsKey = /configured|API key|missing/i.test(state.liveError);
        host.innerHTML =
          '<div class="feed-empty feed-error"><strong>' + esc(t("live_error")) + "</strong><br>" +
          esc(state.liveError) +
          (needsKey ? "<br>" + esc(t("live_needs_key")) : "") +
          "</div>";
      } else if (!state.liveItems.length) {
        host.innerHTML = '<div class="feed-empty">' +
          esc(state.q ? t("live_empty") : t("search_live_note")) + "</div>";
      } else {
        host.innerHTML = state.liveItems.map(liveRowHTML).join("");
      }
    } else {
      const list = state.items;
      if (state.loading && !list.length) {
        host.innerHTML = '<div class="feed-loading">' + esc(t("loading")) + "</div>";
      } else if (!list.length) {
        host.innerHTML = '<div class="feed-empty">' + esc(t("empty")) + "</div>";
      } else {
        host.innerHTML = list.map(rowHTML).join("");
      }
    }
    renderFeedSummary();
  }

  function renderFeedSummary() {
    const el = $("#feed-summary");
    if (!el) return;
    const savedTab = state.tab === "saved";
    const sep = " " + tf("sep") + " ";
    if (savedTab) {
      const meta = state.savedMeta;
      if (!meta) { el.textContent = ""; return; }
      const parts = [(meta.total != null ? meta.total : state.saved.length) + " " + t("saved")];
      if (state.watchlist.length) parts.push((meta.hits_in_view || 0) + " " + t("watchlist_hit"));
      el.textContent = parts.join(sep);
      return;
    }
    if (state.searchMode === "live") {
      if (state.liveLoading) { el.textContent = t("live_running"); return; }
      if (state.liveError) { el.textContent = t("live_error"); return; }
      if (state.liveMeta) {
        const parts = [(state.liveMeta.count || 0) + " " + t("results_live")];
        if (state.liveMeta.provider) parts.push(state.liveMeta.provider);
        el.textContent = parts.join(sep);
      } else {
        el.textContent = "";
      }
      return;
    }
    const meta = state.meta;
    if (!meta) { el.textContent = ""; return; }
    const parts = [];
    const total = meta.total != null ? meta.total : state.items.length;
    parts.push(total + " " + t(state.searchMode === "all" ? "results_all" : "results"));
    if (state.watchlist.length && state.searchMode === "feed") parts.push((meta.hits_in_view || 0) + " " + t("watchlist_hit"));
    if (state.searchMode === "feed") parts.push(t("score") + " ≥ " + meta.threshold);
    el.textContent = parts.join(sep);
  }

  function renderTabs() {
    $$(".feed-tab").forEach((btn) => {
      const active = btn.dataset.tab === state.tab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    const fc = $("#tab-feed-count");
    const sc = $("#tab-saved-count");
    if (fc) {
      let n = "";
      if (state.tab === "feed" || !state.tab || state.searchMode === "live") {
        if (state.searchMode === "live") n = state.liveMeta ? String(state.liveMeta.count || 0) : "";
        else if (!state.searchMode || state.searchMode !== "live") n = state.meta && state.meta.total != null ? String(state.meta.total) : "";
      }
      fc.textContent = n;
    }
    if (sc) {
      sc.textContent = state.savedMeta
        ? String(state.saved.length)
        : (state.boot && state.boot.saved_count ? String(state.boot.saved_count) : "");
    }
    const heading = $("#feed-heading");
    if (heading) {
      const key = state.tab === "saved" ? "saved"
        : state.searchMode === "live" ? "search_mode_live"
        : state.searchMode === "all" ? "search_mode_unfiltered" : "feed";
      heading.setAttribute("data-vocab", key);
      heading.textContent = t(key);
    }
  }

  async function loadSaved() {
    try {
      const res = await api("/api/saved");
      state.saved = res.items || [];
      state.savedMeta = res;
    } catch (e) {
      state.saved = [];
      state.savedMeta = null;
    }
    renderTabs();
    if (state.tab === "saved") renderFeed();
  }

  async function loadAutostart() {
    try {
      state.autostart = await api("/api/autostart");
    } catch (e) {
      state.autostart = null;
    }
    renderAutostart();
  }

  function renderAutostart() {
    const box = $("#autostart-box");
    const btn = $("#autostart-btn");
    const st = state.autostart;
    if (!box || !btn) return;
    if (!st || !st.supported) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const on = !!st.enabled;
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
    btn.title = st.command || "";
    const stateEl = $("#autostart-state");
    if (stateEl) stateEl.textContent = on ? "ON" : "OFF";
  }

  /* ---------------------------------------------------------------------- */
  /* AI settings (LLM + search providers; keys are write-only)               */
  /* ---------------------------------------------------------------------- */
  function aiState() {
    return state.ai || (state.boot && state.boot.ai) || null;
  }

  const AI_ALERT_KEYS = {
    auth: "ai_alert_auth",
    quota: "ai_alert_quota",
    rate_limit: "ai_alert_rate_limit",
    network: "ai_alert_network",
    server: "ai_alert_server",
    error: "ai_alert_error",
  };

  function aiAlerts() {
    const ai = aiState() || {};
    const h = ai.health || {};
    return Array.isArray(h.alerts) ? h.alerts : [];
  }

  function aiAlertText(a) {
    const sec = a.section === "search" ? t("ai_section_search") : t("ai_section_llm");
    const base = t(AI_ALERT_KEYS[a.kind] || "ai_alert_error");
    const detail = a.message ? " — " + String(a.message).slice(0, 140) : "";
    return sec + " " + tf("sep") + " " + base + detail;
  }

  function renderAiAlerts() {
    const alerts = aiAlerts();
    const host = $("#ai-alerts");
    if (host) {
      host.innerHTML = alerts.map((a) => (
        '<div class="banner ai-banner" data-kind="' + esc(a.kind || "error") + '">' +
          '<span class="ai-alert-msg">' + esc(aiAlertText(a)) + "</span>" +
          '<button type="button" class="btn btn-small ai-alert-open" data-open-settings="1">' + esc(t("ai_alert_open")) + "</button>" +
        "</div>"
      )).join("");
    }
    const dot = $("#settings-alert-dot");
    if (dot) {
      dot.hidden = alerts.length === 0;
      dot.title = alerts.length ? alerts.map(aiAlertText).join(" | ") : "";
    }
    const modalAlerts = $("#settings-alerts");
    if (modalAlerts) {
      modalAlerts.innerHTML = alerts.map((a) => (
        '<div class="settings-alert" data-kind="' + esc(a.kind || "error") + '">' + esc(aiAlertText(a)) + "</div>"
      )).join("");
    }
  }

  async function loadAiStatus(announce) {
    try {
      const res = await api("/api/ai/status");
      const ai = aiState();
      if (ai && res && res.health) ai.health = res.health;
      else if (res && res.health) state.ai = { health: res.health };
    } catch (e) { /* keep previous */ }
    renderAiAlerts();
    const alerts = aiAlerts();
    const sig = alerts.map((a) => a.section + ":" + a.kind).join(",");
    if (announce && sig && sig !== state.aiAlertSig) toast(aiAlertText(alerts[0]), true);
    state.aiAlertSig = sig;
  }

  async function toggleCollector(name, enabled) {
    try {
      const res = await api("/api/collectors", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ name: name, enabled: !!enabled }),
      });
      if (state.boot) state.boot.collectors = res.collectors || [];
      renderCollectorSettings();
      renderHealth();
      await Promise.all([loadHealth(), loadStats()]);
    } catch (e) {
      renderCollectorSettings();
      toast(t("error") + " " + e.message, true);
    }
  }

  function normalizeTopicKeywords() {
    if (!state.topicKeywords) {
      state.topicKeywords = (state.boot && state.boot.topic_keywords) || {};
    }
    return state.topicKeywords;
  }

  function fillTopicKeywordSelect() {
    const sel = $("#tk-topic");
    if (!sel || !state.boot) return;
    const topics = state.boot.topic_vocab || [];
    const cur = sel.value;
    sel.innerHTML = topics.map((tag) =>
      '<option value="' + esc(tag) + '">' + esc(tag) + "</option>"
    ).join("");
    if (cur && topics.indexOf(cur) !== -1) sel.value = cur;
  }

  function renderTopicKeywords() {
    const host = $("#tk-list");
    if (!host || !state.boot) return;
    fillTopicKeywordSelect();
    const data = normalizeTopicKeywords();
    const topics = (state.boot.topic_vocab || []).filter((tag) => (data[tag] || []).length);
    if (!topics.length) {
      host.innerHTML = '<p class="tk-empty">' + esc(t("keywords_empty")) + "</p>";
      return;
    }
    host.innerHTML = topics.map((tag) =>
      '<div class="tk-group"><span class="tk-topic">' + esc(tag) + "</span>" +
      (data[tag] || []).map((kw) =>
        '<button type="button" class="tk-chip" data-tk-topic="' + esc(tag) +
        '" data-tk-keyword="' + esc(kw) + '" title="' + esc(t("watchlist_remove")) + '">' +
        esc(kw) + ' <span aria-hidden="true">×</span></button>'
      ).join("") + "</div>"
    ).join("");
  }

  async function addTopicKeyword() {
    const sel = $("#tk-topic");
    const input = $("#tk-keyword");
    const status = $("#tk-status");
    const topic = sel ? sel.value : "";
    const keyword = input ? input.value.trim() : "";
    if (!topic || !keyword) return;
    try {
      const res = await api("/api/topics/keywords", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ topic: topic, keyword: keyword }),
      });
      state.topicKeywords = res.topics || {};
      if (state.boot) state.boot.topic_keywords = state.topicKeywords;
      if (input) { input.value = ""; input.focus(); }
      renderTopicKeywords();
      if (status) {
        status.textContent = t("keyword_added");
        status.className = "settings-save-status ok";
      }
    } catch (e) {
      if (status) {
        status.textContent = t("settings_save_failed");
        status.className = "settings-save-status fail";
      }
      toast(t("error") + " " + e.message, true);
    }
  }

  async function removeTopicKeyword(topic, keyword) {
    const status = $("#tk-status");
    try {
      const qs = "topic=" + encodeURIComponent(topic) + "&keyword=" + encodeURIComponent(keyword);
      const res = await api("/api/topics/keywords?" + qs, { method: "DELETE" });
      state.topicKeywords = res.topics || {};
      if (state.boot) state.boot.topic_keywords = state.topicKeywords;
      renderTopicKeywords();
      if (status) {
        status.textContent = t("keyword_removed");
        status.className = "settings-save-status ok";
      }
    } catch (e) {
      toast(t("error") + " " + e.message, true);
    }
  }

  function fillSelect(sel, names, value) {
    if (!sel) return;
    const opts = (names || []).slice();
    if (value && opts.indexOf(value) === -1) opts.push(value);
    sel.innerHTML = opts.map((n) => '<option value="' + esc(n) + '">' + esc(n) + "</option>").join("");
    if (value) sel.value = value;
  }

  function keyHint(sec) {
    if (!sec) return "";
    if (sec.api_key_set) {
      return (sec.api_key_source ? sec.api_key_source + " · " : "") + "••••" + (sec.api_key_hint || "");
    }
    return t("settings_not_configured");
  }

  const SEARCH_BASE_DEFAULTS = {
    langsearch: "https://api.langsearch.com/v1/web-search",
    tavily: "https://api.tavily.com/search",
    brave: "https://api.search.brave.com/res/v1/web/search",
    serper: "https://google.serper.dev/search",
    exa: "https://api.exa.ai/search",
    generic: "https://your-search-api.example/search",
  };
  const LLM_BASE_DEFAULTS = {
    openai_compatible: "",
    tokenrouter: "https://api.tokenrouter.com/v1",
    openrouter: "https://openrouter.ai/api/v1",
    deepseek: "https://api.deepseek.com/v1",
    openai: "https://api.openai.com/v1",
    groq: "https://api.groq.com/openai/v1",
    together: "https://api.together.xyz/v1",
    fireworks: "https://api.fireworks.ai/inference/v1",
    mistral: "https://api.mistral.ai/v1",
    xai: "https://api.x.ai/v1",
    gemini: "https://generativelanguage.googleapis.com/v1beta/openai",
    ollama: "http://localhost:11434/v1",
  };

  function refreshBasePlaceholders(syncLlmDefault) {
    const llmSel = $("#llm-provider");
    const llmUrl = $("#llm-base-url");
    if (llmSel && llmUrl) {
      const def = LLM_BASE_DEFAULTS[llmSel.value] || "";
      llmUrl.placeholder = def || "https://.../v1";
      if (syncLlmDefault) {
        const cur = llmUrl.value.trim();
        const known = Object.values(LLM_BASE_DEFAULTS);
        if (!cur || known.indexOf(cur) !== -1) llmUrl.value = def;
      }
    }
    const srSel = $("#search-provider");
    const srUrl = $("#search-base-url");
    if (srSel && srUrl) srUrl.placeholder = SEARCH_BASE_DEFAULTS[srSel.value] || "";
  }

  function refreshKeyHint(section) {
    const ai = aiState() || {};
    const stored = (section === "llm" ? ai.llm : ai.search) || {};
    const isLlm = section === "llm";
    const input = $(isLlm ? "#llm-api-key" : "#search-api-key");
    const hint = $(isLlm ? "#llm-key-hint" : "#search-key-hint");
    if (!hint) return;
    const typed = input && input.value.trim();
    hint.textContent = typed ? t("settings_key_unsaved") : keyHint(stored);
  }

  function renderClearKeyButtons() {
    const ai = aiState() || {};
    const llm = ai.llm || {};
    const search = ai.search || {};
    const llmBtn = $("#llm-clear-key");
    const srBtn = $("#search-clear-key");
    if (llmBtn) llmBtn.disabled = !(llm.api_key_set && llm.api_key_source === "file");
    if (srBtn) srBtn.disabled = !(search.api_key_set && search.api_key_source === "file");
  }

  function populateSettings() {
    const ai = aiState();
    if (!ai) return;
    const llm = ai.llm || {};
    const search = ai.search || {};
    const prov = ai.providers || {};
    fillSelect($("#llm-provider"), prov.llm || ["openai_compatible"], llm.provider || "openai_compatible");
    fillSelect($("#search-provider"), prov.search || [], search.provider || "langsearch");
    const set = (sel, val) => { const el = $(sel); if (el) el.value = val == null ? "" : val; };
    set("#llm-base-url", llm.base_url);
    set("#llm-model", llm.model);
    set("#llm-api-key", "");
    set("#search-base-url", search.base_url);
    set("#search-api-key", "");
    const disc = ai.discovery || {};
    const chk = $("#disc-auto-queries");
    if (chk) chk.checked = !!disc.auto_queries;
    const dl = $("#llm-model-list");
    if (dl) dl.innerHTML = (state.models || []).map((m) => '<option value="' + esc(m) + '"></option>').join("");
    set("#disc-plan-size", disc.plan_size);
    set("#disc-max-queries", disc.max_queries_per_run);
    set("#disc-results-per-query", disc.results_per_query);
    set("#disc-max-candidates", disc.max_candidates);
    set("#disc-freshness-days", disc.freshness_days);
    set("#disc-queries", (disc.queries || []).join("\n"));
    refreshBasePlaceholders();
    refreshKeyHint("llm");
    refreshKeyHint("search");
    renderClearKeyButtons();
    renderCollectorSettings();
    renderTopicKeywords();
    ["#llm-test-result", "#search-test-result", "#llm-models-result"].forEach((sel) => {
      const el = $(sel);
      if (el) { el.textContent = ""; el.className = "settings-test mono"; }
    });
    const tkStatus = $("#tk-status");
    if (tkStatus) { tkStatus.textContent = ""; tkStatus.className = "settings-save-status"; }
    const saveStatus = $("#settings-save-status");
    if (saveStatus) { saveStatus.textContent = ""; saveStatus.className = "settings-save-status"; }
    renderAiAlerts();
    const st = $("#settings-status");
    if (st) {
      const lr = llm.ready ? t("settings_ready") : t("settings_not_configured");
      const sr = search.ready ? t("settings_ready") : t("settings_not_configured");
      st.textContent = t("settings_llm") + ": " + lr + "  ·  " + t("settings_search") + ": " + sr;
    }
  }

  function readLlmForm() {
    const cfg = {
      provider: ($("#llm-provider") || {}).value || "",
      base_url: ($("#llm-base-url") || {}).value || "",
      model: ($("#llm-model") || {}).value || "",
    };
    const key = ($("#llm-api-key") || {}).value || "";
    if (key.trim()) cfg.api_key = key.trim();
    return cfg;
  }

  function readSearchForm() {
    const cfg = {
      provider: ($("#search-provider") || {}).value || "",
      base_url: ($("#search-base-url") || {}).value || "",
    };
    const key = ($("#search-api-key") || {}).value || "";
    if (key.trim()) cfg.api_key = key.trim();
    return cfg;
  }

  function readDiscoveryForm() {
    const num = (sel) => {
      const el = $(sel);
      if (!el || el.value === "") return undefined;
      const v = Number(el.value);
      return Number.isFinite(v) ? v : undefined;
    };
    const out = { auto_queries: !!($("#disc-auto-queries") || {}).checked };
    const nums = {
      plan_size: "#disc-plan-size",
      max_queries_per_run: "#disc-max-queries",
      results_per_query: "#disc-results-per-query",
      max_candidates: "#disc-max-candidates",
      freshness_days: "#disc-freshness-days",
    };
    Object.entries(nums).forEach(([k, sel]) => {
      const v = num(sel);
      if (v !== undefined) out[k] = v;
    });
    const qEl = $("#disc-queries");
    if (qEl) {
      out.queries = qEl.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    }
    return out;
  }

  function setSettingsOpen(open) {
    state.settingsOpen = !!open;
    const ov = $("#settings-overlay");
    if (!ov) return;
    ov.classList.toggle("open", state.settingsOpen);
    ov.setAttribute("aria-hidden", state.settingsOpen ? "false" : "true");
    document.body.classList.toggle("settings-open", state.settingsOpen);
    if (state.settingsOpen) populateSettings();
  }

  async function persistAi(payload) {
    const res = await api("/api/ai/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    state.ai = res;
    if (state.boot) state.boot.ai = res;
    return res;
  }

  async function saveAiSettings(ev) {
    if (ev) ev.preventDefault();
    const statusEl = $("#settings-save-status");
    if (statusEl) { statusEl.className = "settings-save-status"; statusEl.textContent = ""; }
    try {
      await persistAi({
        llm: readLlmForm(),
        search: readSearchForm(),
        discovery: readDiscoveryForm(),
      });
      populateSettings();
      const s = $("#settings-save-status");
      if (s) { s.className = "settings-save-status ok"; s.textContent = t("settings_saved"); }
      renderAiAlerts();
      toast(t("settings_saved"));
    } catch (e) {
      const s = $("#settings-save-status");
      if (s) { s.className = "settings-save-status fail"; s.textContent = t("settings_save_failed") + ": " + e.message; }
      toast(t("error") + " " + e.message, true);
    }
  }

  async function clearAiKey(section) {
    try {
      await persistAi({ [section]: { clear_key: true } });
      populateSettings();
      renderAiAlerts();
      toast(t("settings_key_cleared"));
    } catch (e) {
      toast(t("error") + " " + e.message, true);
    }
  }

  async function testAi(section) {
    const isLlm = section === "llm";
    const btn = $(isLlm ? "#llm-test-btn" : "#search-test-btn");
    let out = $(isLlm ? "#llm-test-result" : "#search-test-result");
    if (!btn || !out) return;
    const cfg = isLlm ? readLlmForm() : readSearchForm();
    btn.disabled = true;
    out.className = "settings-test mono";
    out.textContent = t("settings_testing");
    try {
      const res = await api("/api/ai/test", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ section, config: cfg }),
      });
      const ai = aiState();
      if (ai && res && res.health) ai.health = res.health;
      renderAiAlerts();
      if (res && res.ok) {
        const lat = res.latency_ms != null ? " · " + res.latency_ms + "ms" : "";
        let persisted = false;
        let saveErr = "";
        try {
          await persistAi({ [section]: cfg });
          persisted = true;
        } catch (e) {
          saveErr = e.message;
        }
        if (persisted) {
          // Refresh fields/hints so the newly saved key shows as stored and
          // the password field is cleared; keep the test verdict visible.
          populateSettings();
          out = $(isLlm ? "#llm-test-result" : "#search-test-result");
          if (out) {
            out.className = "settings-test mono ok";
            out.textContent = t("settings_test_saved") + lat;
          }
        } else {
          out = $(isLlm ? "#llm-test-result" : "#search-test-result");
          if (out) {
            out.className = "settings-test mono ok";
            out.textContent = t("settings_test_ok") + lat + " · " + t("settings_save_failed") + ": " + saveErr;
          }
        }
      } else {
        const kindLabel = res && res.kind ? " · " + t(AI_ALERT_KEYS[res.kind] || "ai_alert_error") : "";
        out.className = "settings-test mono fail";
        out.textContent = t("settings_test_fail") + kindLabel + " · " + ((res && res.error) || "");
      }
    } catch (e) {
      out.className = "settings-test mono fail";
      out.textContent = t("settings_test_fail") + " · " + e.message;
    }
    btn.disabled = false;
  }

  async function fetchModels() {
    const btn = $("#llm-models-btn");
    let out = $("#llm-models-result");
    if (!btn || !out) return;
    btn.disabled = true;
    out.className = "settings-test mono";
    out.textContent = t("settings_testing");
    try {
      const res = await api("/api/ai/models", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ config: readLlmForm() }),
      });
      if (res && res.ok) {
        state.models = res.models || [];
        const modelInput = $("#llm-model");
        if (modelInput && !modelInput.value) {
          if (res.current) modelInput.value = res.current;
          else if (state.models.length === 1) modelInput.value = state.models[0];
        }
        let persisted = false;
        let saveErr = "";
        try {
          await persistAi({ llm: readLlmForm() });
          persisted = true;
        } catch (e) {
          saveErr = e.message;
        }
        if (persisted) {
          populateSettings();
          out = $("#llm-models-result");
          if (out) {
            out.className = "settings-test mono ok";
            out.textContent = t("settings_models_ok") + " · " + state.models.length + " · " + t("settings_saved");
          }
        } else {
          out = $("#llm-models-result");
          if (out) {
            out.className = "settings-test mono ok";
            out.textContent = t("settings_models_ok") + " · " + state.models.length + " · " + t("settings_save_failed") + ": " + saveErr;
          }
        }
      } else {
        out.className = "settings-test mono fail";
        out.textContent = t("settings_models_fail") + " · " + ((res && res.error) || "");
      }
    } catch (e) {
      out.className = "settings-test mono fail";
      out.textContent = t("settings_models_fail") + " · " + e.message;
    }
    btn.disabled = false;
  }

  function setTab(tab) {
    if (tab !== "feed" && tab !== "saved") return;
    state.tab = tab;
    renderTabs();
    if (tab === "saved") loadSaved();
    renderFeed();
    updateRefreshUI();
  }

  /* ---------------------------------------------------------------------- */
  /* Saved links / share / autostart                                        */
  /* ---------------------------------------------------------------------- */
  function shareText(it) {
    const bits = [it.title || ""];
    if (it.url) bits.push(it.url);
    const tags = (it.topic_tags || []).map((x) => "#" + String(x).replace(/\s+/g, "-")).join(" ");
    if (tags) bits.push(tags);
    return bits.join("\n");
  }

  async function copyToClipboard(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* fall through to legacy path */ }
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (e) {
      return false;
    }
  }

  async function shareItem(it) {
    if (!it) return;
    const text = shareText(it);
    const title = it.title || "RedHarvest";
    // Native share sheet where available (mobile); desktop mostly falls to copy.
    if (navigator.share) {
      try {
        await navigator.share({ title, text, url: safeUrl(it.url) });
        return;
      } catch (e) {
        if (e && e.name === "AbortError") return;
      }
    }
    const ok = await copyToClipboard(text);
    toast(ok ? t("share_copied") : t("share_failed"), !ok);
  }

  function itemById(id) {
    return (
      state.items.find((x) => x.id === id) ||
      state.saved.find((x) => x.id === id || String(x.saved_id) === String(id)) ||
      (state.selected && state.selected.id === id ? state.selected : null)
    );
  }

  async function toggleSave(id) {
    const it = itemById(id);
    if (!it) return;
    try {
      if (it.saved && it.saved_id != null) {
        await api("/api/saved/" + encodeURIComponent(it.saved_id), { method: "DELETE" });
        toast(t("saved_removed"));
      } else {
        await api("/api/saved", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ item_id: it.id }),
        });
        toast(t("saved_added"));
      }
    } catch (e) {
      toast(t("error") + " " + e.message, true);
      return;
    }
    await refreshSavedState();
  }

  async function refreshSavedState() {
    await Promise.all([reloadFeed({ keepTab: true }), loadSaved(), loadStats(), syncSelected()]);
    renderTabs();
    renderFeed();
    if (state.drawerOpen && state.selected) renderDrawer();
  }

  async function syncSelected() {
    if (!state.selected) return;
    const fresh = state.items.find((x) => x.id === state.selected.id) ||
      state.saved.find((x) => x.id === state.selected.id);
    if (fresh) state.selected = Object.assign({}, fresh);
    else if (state.saved.some((x) => x.id === state.selected.id)) {
      // saved item fell out of the live feed: pull the snapshot from /api/saved
      state.selected = state.saved.find((x) => x.id === state.selected.id) || state.selected;
    }
  }

  async function toggleAutostart() {
    const st = state.autostart;
    if (!st || !st.supported) return;
    const want = !st.enabled;
    try {
      state.autostart = await api("/api/autostart", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ enabled: want }),
      });
      renderAutostart();
      toast(t("autostart") + " " + (state.autostart.enabled ? "ON" : "OFF"));
    } catch (e) {
      toast(t("error") + " " + e.message, true);
    }
  }

  async function liveSearch() {
    const q = state.q.trim();
    const token = q + "|" + Date.now();
    if (!q) {
      state.liveItems = [];
      state.liveMeta = null;
      state.liveError = "";
      state.liveLoading = false;
      renderTabs();
      renderFeed();
      return;
    }
    state.liveLoading = true;
    state.liveError = "";
    state.liveItems = [];
    state.liveMeta = null;
    state._liveToken = token;
    renderTabs();
    renderFeed();
    try {
      const res = await api("/api/search/live", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ query: q, count: 12 }),
      });
      if (state._liveToken !== token) return;
      state.liveItems = (res && res.results) || [];
      state.liveMeta = res || null;
      state.liveError = "";
    } catch (e) {
      if (state._liveToken !== token) return;
      state.liveError = e.message || t("live_error");
      state.liveItems = [];
      state.liveMeta = null;
    }
    state.liveLoading = false;
    renderTabs();
    renderFeed();
  }

  async function reloadFeed() {
    if (state.searchMode === "live") {
      if (state.q) await liveSearch();
      else renderFeed();
      return;
    }
    await loadItems();
  }

  async function loadItems() {
    if (state.searchMode === "live") return;
    state.loading = true;
    const params = new URLSearchParams();
    if (state.searchMode === "all") {
      params.set("scope", "all");
      if (state.q) params.set("q", state.q);
    } else {
      params.set("scope", "feed");
      if (state.sources.size) params.set("source", Array.from(state.sources).join(","));
      if (state.topics.size) params.set("topic", Array.from(state.topics).join(","));
      if (state.range) params.set("range", state.range);
      if (state.q) params.set("q", state.q);
    }
    params.set("limit", "600");
    if (state.searchMode === "feed") renderFeed();
    try {
      const res = await api("/api/items?" + params.toString());
      state.items = res.items || [];
      state.meta = res;
      state.error = null;
    } catch (e) {
      state.error = e.message;
      toast(t("error") + " " + e.message, true);
    }
    state.loading = false;
    renderTabs();
    renderFeed();
    if (state.drawerOpen && state.selected) {
      const fresh = state.items.find((x) => x.id === state.selected.id);
      if (fresh) state.selected = fresh;
      renderDrawer();
    }
  }

  /* ---------------------------------------------------------------------- */
  /* Stats / health loaders                                                 */
  /* ---------------------------------------------------------------------- */
  async function loadStats() {
    try {
      state.stats = await api("/api/stats");
    } catch (e) { /* keep previous */ }
    renderStats();
    renderSourceToggles();
    renderTopicChips();
    renderHealth(); // health chips embed per-source counts from stats
  }

  async function loadHealth() {
    try {
      const res = await api("/api/sources/health");
      state.health = res.sources || [];
    } catch (e) { /* keep previous */ }
    renderHealth();
    renderSourceToggles();
  }

  /* ---------------------------------------------------------------------- */
  /* Detail drawer                                                          */
  /* ---------------------------------------------------------------------- */
  function breakdownHTML(it) {
    const b = it.score_breakdown || {};
    const chips = [];
    if (b.keywords != null) chips.push(["keywords", fmtSigned(b.keywords)]);
    if (b.stars != null) chips.push(["stars", fmtSigned(b.stars)]);
    if (b.fresh_48h != null) chips.push(["fresh_48h", fmtSigned(b.fresh_48h)]);
    if (b.code_link != null) chips.push(["code_link", fmtSigned(b.code_link)]);
    if (b.ai_relevance != null) chips.push(["ai_relevance", fmtSigned(b.ai_relevance)]);
    const html = chips.map(([k, v]) =>
      '<span class="bd-chip"><span class="k">' + esc(k) + "</span><b>" + esc(v) + "</b></span>"
    );
    const total = b.total != null ? b.total : it.priority_score;
    html.push('<span class="bd-chip total"><span class="k">' + esc(t("score")) + "</span><b>" + esc(fmtScore(total)) + "</b></span>");
    return html.join("");
  }

  function metaRow(labelKey, value, isHtml) {
    if (value == null || value === "") return "";
    return "<dt data-vocab=\"" + esc(labelKey) + "\"></dt><dd>" + (isHtml ? value : esc(String(value))) + "</dd>";
  }

  function drawerHTML(it) {
    const url = safeUrl(it.url);
    const archive = safeUrl(it.archive_url || ("https://archive.is/newest/" + it.url));
    const summary = (it.summary || "").trim();
    const desc = (it.description || "").trim();
    const lead = summary || (desc.length > 420 ? desc.slice(0, 420) + "…" : desc);
    const showDesc = desc && desc !== lead && desc !== summary;

    const topKeyword = (it.matched_keywords && it.matched_keywords[0]) || "";

    const meta = [];
    meta.push(metaRow("published", it.published));
    meta.push(metaRow("last_updated", it.last_updated && it.last_updated !== it.published ? it.last_updated : ""));
    meta.push(metaRow("author", it.author));
    meta.push(metaRow("domain", it.domain));
    meta.push(metaRow("read_time", it.read_time ? it.read_time + " " + t("minutes_short") : ""));
    meta.push(metaRow("stars", it.stars != null ? "★ " + it.stars : ""));
    meta.push(metaRow("language", it.language));
    meta.push(metaRow("source", (it.sources || [it.source]).map((s) => tf("source_" + s)).join(" · ")));
    if ((it.origins || []).length) {
      const origins = (it.origins || []).slice(0, 6).map(esc).join(" · ");
      meta.push(metaRow("origins", origins, true));
    }

    const kw = (it.matched_keywords || []).map((k) => '<span class="kw-chip">' + esc(k) + "</span>").join("");
    const locks = (it.topic_tags || []).map((tag) => {
      const locked = hasTopicWatch(tag);
      const title = t("watchlist_add") + " / " + t("watchlist_remove");
      return (
        '<button type="button" class="lock-chip' + (locked ? " locked" : "") + '" data-tag="' + esc(tag) + '"' +
        ' title="' + esc(title) + '" aria-pressed="' + (locked ? "true" : "false") + '">' +
        "<span>" + esc(tag) + "</span>" +
        (locked ? '<span class="lock-hint">' + esc(t("detail_locked")) + "</span>" : "") +
        "</button>"
      );
    }).join("");

    const hitPill = it.hit
      ? '<span class="hit-pill">' + esc(t("watchlist_hit")) +
        ((it.hits || []).length ? " " + esc((it.hits || []).map((h) => h.value).join(", ")) : "") + "</span>"
      : "";

    const sectionSummary = lead
      ? '<section class="d-section">' +
          '<h3 data-vocab="summary"></h3>' +
          '<p class="d-lead">' + esc(lead) + "</p>" +
          (showDesc ? '<div class="d-desc">' + esc(desc) + "</div>" : "") +
        "</section>"
      : "";

    const ai = aiOf(it);
    const sectionAI = ai
      ? '<section class="d-section d-ai">' +
          "<h3>" + esc(t("ai")) + " " + esc(t("ai_rationale")) + "</h3>" +
          '<dl class="meta-grid">' +
            metaRow("ai_relevance", (ai.relevance != null ? ai.relevance + " / 10" : "") + " · " + (ai.keep ? t("success") : tf("sep"))) +
            metaRow("ai_rationale", ai.reason || "") +
            metaRow("settings_model", ai.model || "") +
          "</dl>" +
        "</section>"
      : "";

    return (
      '<div class="drawer-inner">' +
        '<div class="drawer-top">' +
          '<span class="badge src-' + esc(it.source) + '">' + esc(tf("source_" + it.source)) + "</span>" +
          hitPill +
          '<button type="button" class="drawer-close" data-vocab="close"></button>' +
        "</div>" +
        '<h2 class="drawer-title">' + esc(it.title) + "</h2>" +
        '<div class="row-why">' + whyHTML(it) + "</div>" +
        '<div class="drawer-actions">' +
          '<a class="btn btn-primary" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(t("open")) + " ↗</a>" +
          '<a class="btn" href="' + esc(archive) + '" target="_blank" rel="noopener noreferrer">' + esc(t("archive")) + " ↗</a>" +
          '<button type="button" class="btn' + (it.saved ? " saved-btn" : "") + '" id="drawer-save-btn" aria-pressed="' + (it.saved ? "true" : "false") + '">' +
            esc(it.saved ? t("unsave") : t("save")) + "</button>" +
          '<button type="button" class="btn" id="drawer-share-btn">' + esc(t("share")) + "</button>" +
          '<span class="score-pill">' + esc(t("score")) + " <b>" + esc(fmtScore(it.priority_score)) + "</b></span>" +
        "</div>" +
        sectionSummary +
        sectionAI +
        '<section class="d-section">' +
          '<h3 data-vocab="metadata"></h3>' +
          '<dl class="meta-grid">' + meta.join("") + "</dl>" +
        "</section>" +
        (kw
          ? '<section class="d-section"><h3 data-vocab="why_matched"></h3><div class="kw-row">' + kw + "</div></section>"
          : "") +
        '<section class="d-section">' +
          "<h3>" + esc(t("watchlist_add")) + " " + esc(tf("sep")) + " " + esc(t("watchlist_global")) + "</h3>" +
          '<form class="d-watch-form" id="drawer-watch-form" autocomplete="off">' +
            '<input id="drawer-watch-input" type="text" value="' + esc(topKeyword) + '" placeholder="' + esc(t("watchlist_placeholder")) + '">' +
            '<button type="submit" class="btn btn-primary">' + esc(t("watchlist_add")) + "</button>" +
          "</form>" +
          (locks
            ? "<h4>" + esc(t("topics")) + ' <span class="lock-hint">' + esc(tf("sep")) + " " + esc(t("watchlist_remove")) + "</span></h4>" +
              '<div class="kw-row">' + locks + "</div>"
            : "") +
        "</section>" +
        '<section class="d-section">' +
          '<h3 data-vocab="score_breakdown"></h3>' +
          '<div class="bd-row">' + breakdownHTML(it) + "</div>" +
        "</section>" +
      "</div>"
    );
  }

  function renderDrawer() {
    const drawer = $("#drawer");
    if (!drawer) return;
    if (!state.drawerOpen || !state.selected) {
      drawer.innerHTML = "";
      return;
    }
    const it = state.selected;
    drawer.classList.toggle("hit", !!it.hit);
    drawer.innerHTML = drawerHTML(it);
    applyStaticVocab(drawer);
    const closeBtn = $(".drawer-close", drawer);
    if (closeBtn) closeBtn.addEventListener("click", closeDrawer);
    const saveBtn = $("#drawer-save-btn", drawer);
    if (saveBtn) saveBtn.addEventListener("click", () => toggleSave(it.id));
    const shareBtn = $("#drawer-share-btn", drawer);
    if (shareBtn) shareBtn.addEventListener("click", () => shareItem(it));
    const form = $("#drawer-watch-form", drawer);
    if (form) {
      form.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const input = $("#drawer-watch-input", drawer);
        const val = input ? input.value.trim() : "";
        if (val) addWatch("global", val);
      });
    }
    $$(".lock-chip", drawer).forEach((btn) => {
      btn.addEventListener("click", () => toggleTopicWatch(btn.dataset.tag || ""));
    });
  }

  function openDrawer(item) {
    state.selected = item;
    state.drawerOpen = true;
    document.body.classList.add("drawer-open");
    const drawer = $("#drawer");
    if (drawer) drawer.setAttribute("aria-hidden", "false");
    renderDrawer();
    if (drawer) drawer.scrollTop = 0;
  }

  function closeDrawer() {
    state.drawerOpen = false;
    document.body.classList.remove("drawer-open");
    const drawer = $("#drawer");
    if (drawer) drawer.setAttribute("aria-hidden", "true");
  }

  /* ---------------------------------------------------------------------- */
  /* Refresh flow                                                           */
  /* ---------------------------------------------------------------------- */
  async function reloadAll() {
    await Promise.all([loadStats(), loadHealth(), loadWatchlist(), loadAiStatus(true)]);
    await reloadFeed();
  }

  async function pollOnce() {
    let st;
    try {
      st = await api("/api/refresh/status");
    } catch (e) {
      return;
    }
    const running = !!st.running;
    const was = state.refreshing;
    state.refreshing = running;
    if (running && st.state) state.cancelling = !!st.state.cancel_requested;
    if (!running) state.cancelling = false;
    updateRefreshUI();
    if (!running && was) {
      stopPolling();
      const lastStatus = (st.state && st.state.last_status) || (st.latest && st.latest.status) || "";
      if (lastStatus === "cancelled") {
        toast(t("refresh_cancelled"));
      } else if (lastStatus === "completed") {
        toast(t("refresh_done"));
      } else {
        toast(t("refresh_failed"), true);
      }
      await reloadAll();
    }
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(pollOnce, 2200);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function triggerRefresh() {
    if (state.refreshing) {
      toast(t("refresh_busy"));
      return;
    }
    try {
      const res = await api("/api/refresh", { method: "POST" });
      const running = !!res.running;
      if (running) {
        if (!res.started) toast(t("refresh_busy"));
        state.refreshing = true;
        state.cancelling = !!(res.state && res.state.cancel_requested);
        updateRefreshUI();
        startPolling();
      }
    } catch (e) {
      toast(t("error") + " " + e.message, true);
    }
  }

  async function triggerStop() {
    if (!state.refreshing || state.cancelling) return;
    state.cancelling = true;
    updateRefreshUI();
    try {
      const res = await api("/api/refresh/cancel", { method: "POST" });
      state.cancelling = !!res.cancelling;
      if (!res.running) {
        state.refreshing = false;
        state.cancelling = false;
      }
      updateRefreshUI();
      toast(t("stop_requested"));
      pollOnce();
    } catch (e) {
      state.cancelling = false;
      updateRefreshUI();
      toast(t("error") + " " + e.message, true);
    }
  }

  /* ---------------------------------------------------------------------- */
  /* Render-all                                                             */
  /* ---------------------------------------------------------------------- */
  function renderAll() {
    document.body.dataset.vocab = state.vocab;
    document.body.dataset.theme = state.theme;
    applyStaticVocab();
    renderModeButtons();
    renderSearchModes();
    updateRefreshUI();
    renderSourceToggles();
    renderCollectorSettings();
    renderTopicChips();
    renderRangeToggles();
    renderTopicKeywords();
    renderStats();
    renderHealth();
    renderAiAlerts();
    renderWatchlist();
    renderTabs();
    renderAutostart();
    renderFeed();
    applyColorMode();
    if (state.drawerOpen) renderDrawer();
  }

  /* ---------------------------------------------------------------------- */
  /* Events                                                                 */
  /* ---------------------------------------------------------------------- */
  function bindEvents() {
    $$(".mode-btn").forEach((btn) => {
      btn.addEventListener("click", () => setVocab(btn.dataset.mode));
    });

    const themeBtn = $("#theme-toggle");
    if (themeBtn) themeBtn.addEventListener("click", toggleColorMode);

    const refreshBtn = $("#refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", triggerRefresh);
    const stopBtn = $("#stop-btn");
    if (stopBtn) stopBtn.addEventListener("click", triggerStop);

    $$(".seg-btn[data-search-mode]").forEach((btn) => {
      btn.addEventListener("click", () => setSearchMode(btn.dataset.searchMode));
    });
    const searchClear = $("#search-clear");
    if (searchClear) {
      searchClear.addEventListener("click", () => {
        const input = $("#search-input");
        if (input) input.value = "";
        state.q = "";
        if (state.searchMode === "live") {
          state.liveItems = [];
          state.liveMeta = null;
          state.liveError = "";
          state.liveLoading = false;
          renderTabs();
          renderFeed();
        } else {
          loadItems();
        }
        if (input) input.focus();
      });
    }

    const filtersReset = $("#filters-reset");
    if (filtersReset) filtersReset.addEventListener("click", resetFilters);

    const settingsBtn = $("#settings-btn");
    if (settingsBtn) settingsBtn.addEventListener("click", () => setSettingsOpen(true));
    const settingsOverlay = $("#settings-overlay");
    if (settingsOverlay) {
      settingsOverlay.addEventListener("click", (ev) => {
        if (ev.target === settingsOverlay) setSettingsOpen(false);
      });
    }
    const settingsClose = $("#settings-close");
    if (settingsClose) settingsClose.addEventListener("click", () => setSettingsOpen(false));
    const settingsCancel = $("#settings-cancel");
    if (settingsCancel) settingsCancel.addEventListener("click", () => setSettingsOpen(false));
    const settingsForm = $("#settings-form");
    if (settingsForm) settingsForm.addEventListener("submit", saveAiSettings);
    const llmTest = $("#llm-test-btn");
    if (llmTest) llmTest.addEventListener("click", () => testAi("llm"));
    const searchTest = $("#search-test-btn");
    if (searchTest) searchTest.addEventListener("click", () => testAi("search"));
    const llmKey = $("#llm-api-key");
    if (llmKey) llmKey.addEventListener("input", () => refreshKeyHint("llm"));
    const srKey = $("#search-api-key");
    if (srKey) srKey.addEventListener("input", () => refreshKeyHint("search"));
    const llmClear = $("#llm-clear-key");
    if (llmClear) llmClear.addEventListener("click", () => clearAiKey("llm"));
    const srClear = $("#search-clear-key");
    if (srClear) srClear.addEventListener("click", () => clearAiKey("search"));
    const llmProv = $("#llm-provider");
    if (llmProv) llmProv.addEventListener("change", () => refreshBasePlaceholders(true));
    const srProv = $("#search-provider");
    if (srProv) srProv.addEventListener("change", refreshBasePlaceholders);
    const llmModels = $("#llm-models-btn");
    if (llmModels) llmModels.addEventListener("click", fetchModels);
    const colHost = $("#collector-toggles");
    if (colHost) {
      colHost.addEventListener("change", (ev) => {
        const cb = ev.target.closest("input[data-collector]");
        if (!cb) return;
        toggleCollector(cb.dataset.collector, !!cb.checked);
      });
    }
    const tkAdd = $("#tk-add");
    if (tkAdd) tkAdd.addEventListener("click", addTopicKeyword);
    const tkKeyword = $("#tk-keyword");
    if (tkKeyword) {
      tkKeyword.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          addTopicKeyword();
        }
      });
    }
    const tkList = $("#tk-list");
    if (tkList) {
      tkList.addEventListener("click", (ev) => {
        const chip = ev.target.closest("button[data-tk-topic]");
        if (!chip) return;
        removeTopicKeyword(chip.dataset.tkTopic, chip.dataset.tkKeyword);
      });
    }
    const sourcesManage = $("#sources-manage");
    if (sourcesManage) {
      sourcesManage.addEventListener("click", () => {
        setSettingsOpen(true);
        const sec = $("#settings-collectors-section");
        if (sec && sec.scrollIntoView) sec.scrollIntoView({ block: "start", behavior: "smooth" });
      });
    }
    const aiAlertsHost = $("#ai-alerts");
    if (aiAlertsHost) {
      aiAlertsHost.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-open-settings]")) setSettingsOpen(true);
      });
    }

    $("#source-toggles").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-source]");
      if (!btn) return;
      const src = btn.dataset.source;
      if (src === "__all") {
        state.sources.clear();
      } else if (state.sources.has(src)) {
        state.sources.delete(src);
      } else {
        state.sources.add(src);
      }
      filterChanged();
    });

    $("#topic-chips").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-topic]");
      if (!btn) return;
      const tag = btn.dataset.topic;
      if (state.topics.has(tag)) state.topics.delete(tag);
      else state.topics.add(tag);
      filterChanged();
    });

    $("#range-toggles").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-range]");
      if (!btn) return;
      state.range = btn.dataset.range;
      filterChanged();
    });

    const search = $("#search-input");
    search.addEventListener("input", () => {
      if (state.searchMode === "live") {
        state.q = search.value.trim();
        if (!state.q) {
          state.liveItems = [];
          state.liveMeta = null;
          state.liveError = "";
          renderTabs();
          renderFeed();
        }
        return;
      }
      if (state.searchTimer) clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(() => {
        state.q = search.value.trim();
        loadItems();
      }, 240);
    });
    search.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        if (state.searchTimer) clearTimeout(state.searchTimer);
        state.q = search.value.trim();
        if (state.searchMode === "live") liveSearch();
        else loadItems();
      }
    });

    $("#watch-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const input = $("#watch-input");
      const val = input.value.trim();
      if (!val) return;
      addWatch("global", val).then(() => { input.value = ""; });
    });

    $("#watch-list").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-watch-id]");
      if (!btn) return;
      removeWatch(btn.dataset.watchId);
    });

    $$(".feed-tab").forEach((btn) => {
      btn.addEventListener("click", () => setTab(btn.dataset.tab));
    });

    const autoBtn = $("#autostart-btn");
    if (autoBtn) autoBtn.addEventListener("click", toggleAutostart);

    $("#feed").addEventListener("click", (ev) => {
      const saveBtn = ev.target.closest("button[data-save]");
      if (saveBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        toggleSave(saveBtn.dataset.save);
        return;
      }
      const shareBtn = ev.target.closest("button[data-share]");
      if (shareBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        shareItem(itemById(shareBtn.dataset.share));
        return;
      }
      if (ev.target.closest("a, button")) return;
      const row = ev.target.closest(".row");
      if (!row || row.classList.contains("live-row")) return;
      const pool = state.tab === "saved" ? state.saved : state.items;
      const item = pool.find((x) => x.id === row.dataset.id);
      if (item) openDrawer(item);
    });

    $("#feed").addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" && ev.key !== " ") return;
      if (ev.target.closest("a, button")) return;
      const row = ev.target.closest(".row");
      if (!row || row.classList.contains("live-row")) return;
      ev.preventDefault();
      const pool = state.tab === "saved" ? state.saved : state.items;
      const item = pool.find((x) => x.id === row.dataset.id);
      if (item) openDrawer(item);
    });

    $("#drawer-overlay").addEventListener("click", closeDrawer);

    document.addEventListener("keydown", (ev) => {
      if (firstVisitActive()) return; // veil swallows every key while active
      const tag = (ev.target && ev.target.tagName) || "";
      const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (ev.target && ev.target.isContentEditable);
      if (ev.key === "Escape") {
        if (state.settingsOpen) {
          setSettingsOpen(false);
        } else if (state.drawerOpen) {
          closeDrawer();
        } else if (typing && ev.target && ev.target.blur) {
          ev.target.blur();
        }
        return;
      }
      if (typing || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const key = ev.key.toLowerCase();
      if (key === "r") {
        ev.preventDefault();
        triggerRefresh();
      } else if (key === "/") {
        ev.preventDefault();
        if (search) { search.focus(); search.select(); }
      } else if (key === "w") {
        ev.preventDefault();
        const wi = $("#watch-input");
        if (wi) wi.focus();
      } else if (key === "a") {
        if (state.selected && state.selected.url) {
          ev.preventDefault();
          window.open(safeUrl(state.selected.archive_url || ("https://archive.is/newest/" + state.selected.url)), "_blank", "noopener");
        }
      } else if (key === "v") {
        ev.preventDefault();
        toggleVocab();
      } else if (key === "s") {
        if (state.selected) {
          ev.preventDefault();
          toggleSave(state.selected.id);
        }
      }
    });
  }

  /* ---------------------------------------------------------------------- */
  /* Boot                                                                   */
  /* ---------------------------------------------------------------------- */
  async function init() {
    try {
      state.boot = await api("/api/bootstrap");
    } catch (e) {
      document.documentElement.classList.remove("first-visit-active");
      document.body.innerHTML =
        '<div style="padding:40px;font-family:system-ui,sans-serif;color:#d92d20">' +
        esc("RedHarvest backend unreachable: " + e.message) + "</div>";
      return;
    }

    const readLocal = (key) => {
      try { return localStorage.getItem("redharvest_" + key) || localStorage.getItem("neti_" + key); } catch (e) { return null; }
    };
    let saved = null;
    try { saved = readLocal("vocab"); } catch (e) { saved = null; }
    const LEGACY_VOCAB = { hacker: "arson", vedanta: "ardent" };
    const canonicalVocab = (v) => (v && LEGACY_VOCAB[v]) || v;
    const validVocab = (v) => !!(v && state.boot.vocab && state.boot.vocab[canonicalVocab(v)]);
    // Priority: server-side saved preference (survives app restarts) >
    // browser localStorage > default_vocab (arson/rudra on a fresh install).
    const serverSaved = canonicalVocab((state.boot.prefs && state.boot.prefs.vocab) || null);
    let initialVocab;
    if (validVocab(serverSaved)) {
      initialVocab = canonicalVocab(serverSaved);
    } else if (validVocab(saved)) {
      initialVocab = canonicalVocab(saved);
    } else {
      initialVocab = state.boot.default_vocab || "arson";
    }
    state.vocab = initialVocab;
    state.theme = (state.boot.theme_follows_vocab && (state.boot.theme_by_vocab || {})[initialVocab]) || "rudra";
    state.range = state.boot.default_range || "30d";

    const validMode = (m) => m === "light" || m === "dark";
    const serverMode = (state.boot.prefs && state.boot.prefs.mode) || null;
    const localMode = readLocal("mode");
    const initialMode = validMode(serverMode) ? serverMode
      : validMode(localMode) ? localMode
      : (validMode(state.boot.default_mode) ? state.boot.default_mode : "light");
    state.mode = initialMode;

    // Keep both stores in sync (e.g. an existing localStorage choice gets
    // promoted to the server file; a server choice refreshes localStorage).
    try { localStorage.setItem("redharvest_vocab", initialVocab); } catch (e) { /* ignore */ }
    try { localStorage.setItem("redharvest_mode", initialMode); } catch (e) { /* ignore */ }
    if (initialVocab !== serverSaved) savePrefsPref({ vocab: initialVocab });
    if (validMode(localMode) && localMode !== serverMode) savePrefsPref({ mode: initialMode });

    applyTheme();
    bindEvents();
    applyStaticVocab();
    renderModeButtons();
    renderSearchModes();
    renderTopicChips();
    renderRangeToggles();
    renderTopicKeywords();
    renderTabs();
    renderFeed();
    updateRefreshUI();
    initFirstVisitBanner();

    state.autostart = state.boot.autostart || null;
    state.ai = state.boot.ai || null;
    renderAutostart();
    await Promise.all([loadStats(), loadHealth(), loadWatchlist(), loadSaved()]);
    await loadAiStatus(false);
    await loadItems();

    // if a scan is already running (started elsewhere), attach to it
    try {
      const st = await api("/api/refresh/status");
      if (st.running) {
        state.refreshing = true;
        state.cancelling = !!(st.state && st.state.cancel_requested);
        updateRefreshUI();
        startPolling();
      }
    } catch (e) { /* ignore */ }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
