/* ==========================================================================
   OpenCode Mobile for Home Assistant — WebSocket Client & UI
   Ingress-safe relative paths (./ws, ./terminal/, ./desktop/)
   ========================================================================== */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const els = {
    appShell: $("app"),
    drawer: $("drawer"),
    drawerBackdrop: $("drawer-backdrop"),
    btnOpenDrawer: $("btn-open-drawer"),
    btnCloseDrawer: $("btn-close-drawer"),
    btnNewChat: $("btn-new-chat"),
    btnTopNew: $("btn-top-new"),
    btnRefreshSessions: $("btn-refresh-sessions"),
    sessionSearch: $("session-search"),
    sessionsList: $("sessions-list"),
    agentVersion: $("agent-version"),
    btnOpenDesktop: $("btn-open-desktop"),
    btnOpenTerminal: $("btn-open-terminal"),
    btnOpenSettings: $("btn-open-settings"),
    settingsRowMeta: $("settings-row-meta"),
    settingsView: $("settings-view"),
    settingsScroll: $("settings-scroll"),
    settingsBody: $("settings-body"),
    settingsTitle: $("settings-title"),
    btnSettingsBack: $("btn-settings-back"),
    settingsBackLabel: $("settings-back-label"),
    btnSettingsDone: $("btn-settings-done"),
    loginModal: $("login-modal"),
    btnCloseLogin: $("btn-close-login"),
    loginProviders: $("login-providers"),
    loginProviderSearch: $("login-provider-search"),
    loginProviderList: $("login-provider-list"),
    loginLoading: $("login-loading"),
    loginBody: $("login-body"),
    loginStepOpen: $("login-step-open"),
    loginStepOpenLabel: $("login-step-open-label"),
    loginStepPaste: $("login-step-paste"),
    loginStepPasteLabel: $("login-step-paste-label"),
    loginStepPasteDesc: $("login-step-paste-desc"),
    loginMessage: $("login-message"),
    loginOpenLink: $("login-open-link"),
    btnCopyLoginUrl: $("btn-copy-login-url"),
    btnNewLoginUrl: $("btn-new-login-url"),
    loginUrlRaw: $("login-url-raw"),
    loginCodeInput: $("login-code-input"),
    btnSubmitLoginCode: $("btn-submit-login-code"),
    loginError: $("login-error"),
    infoModal: $("info-modal"),
    infoModalTitle: $("info-modal-title"),
    infoModalBody: $("info-modal-body"),
    btnCloseInfo: $("btn-close-info"),
    btnRefreshInfo: $("btn-refresh-info"),
    chatView: $("chat-view"),
    terminalView: $("terminal-view"),
    terminalFrame: $("terminal-frame"),
    btnBackChat: $("btn-back-chat"),
    btnReloadTerminal: $("btn-reload-terminal"),
    desktopView: $("desktop-view"),
    desktopFrame: $("desktop-frame"),
    btnDesktopBack: $("btn-desktop-back"),
    connDot: $("conn-dot"),
    chatTitle: $("chat-title"),
    pillModel: $("pill-model"),
    pillMode: $("pill-mode"),
    pillContext: $("pill-context"),
    statusBanner: $("status-banner"),
    statusBannerText: $("status-banner-text"),
    statusBannerActions: $("status-banner-actions"),
    messagesScroll: $("messages-scroll"),
    emptyState: $("empty-state"),
    sessionLoading: $("session-loading"),
    sessionLoadingText: $("session-loading-text"),
    timeline: $("timeline"),
    permissionsSlot: $("permissions-slot"),
    bgActivitySlot: $("bg-activity-slot"),
    typingIndicator: $("typing-indicator"),
    typingLabel: $("typing-label"),
    btnScrollBottom: $("btn-scroll-bottom"),
    slashPopover: $("slash-popover"),
    btwCard: $("btw-card"),
    queuePreview: $("queue-preview"),
    attachmentsPreview: $("attachments-preview"),
    fileInput: $("file-input"),
    btnAttach: $("btn-attach"),
    btnSlash: $("btn-slash"),
    btnMic: $("btn-mic"),
    micLangBadge: $("mic-lang-badge"),
    voiceLangPopover: $("voice-lang-popover"),
    voiceStatusBar: $("voice-status-bar"),
    voiceStatusLang: $("voice-status-lang"),
    btnVoicePause: $("btn-voice-pause"),
    promptInput: $("prompt-input"),
    btnSend: $("btn-send"),
    btnStop: $("btn-stop"),
    toast: $("toast"),
  };

  if (els.pillMode && els.pillMode.parentNode) {
    const pillRules = document.createElement("button");
    pillRules.id = "pill-rules";
    pillRules.type = "button";
    pillRules.className = "meta-pill hidden";
    pillRules.title = "Per-chat rules";
    pillRules.textContent = "Rules";
    els.pillMode.parentNode.insertBefore(pillRules, els.pillMode.nextSibling);
    els.pillRules = pillRules;
  }

  const state = {
    ws: null,
    wsConnected: false,
    reconnectTimer: null,
    reconnectAttempt: 0,
    acpConnected: false,
    sessionId: null,
    title: "New Chat",
    isRunning: false,
    modes: [],
    currentModeId: "default",
    chatRules: { edits: null, shell: null },
    models: [],
    allowedModels: null,
    isAdmin: true,
    allowTurbo: false,
    turboMode: false,
    configOptions: [],
    availableCommands: [],
    usage: {},
    accountTier: null,
    timeline: [],
    timelineOffset: 0,
    timelineTotal: 0,
    loadingOlderHistory: false,
    loadingSessionId: null,
    loadingSessionTitle: "",
    queuedPrompts: [],
    backgroundActivities: [],
    bgTickTimer: null,
    pendingPermissions: [],
    sessions: [],
    runningSessionIds: [],
    waitingSessionIds: [],
    unreadSessionIds: [],
    slashItems: [],
    slashIndex: 0,
    activeInfoCommand: null,
    openSessionMenuId: null,
    renamingSessionId: null,
    confirmDeleteSessionId: null,
    confirmDeleteTimer: null,
    deletingSessionId: null,
    attachments: [],
    autoScroll: true,
    terminalLoaded: false,
    login: {
      active: false,
      status: "idle",
      url: "",
      error: "",
      attemptId: null,
      providerId: null,
      methodId: null,
      methodType: "oauth",
      providers: [],
      providersLoading: false,
      providersError: "",
      providerQuery: "",
    },
    authRequired: false,
    agentVersion: "",
    turnDiffs: {},
    diffLoading: {},
    openTurnFiles: new Set(),
    confirmUndoMessageId: null,
    confirmUndoTimer: null,
    settings: {
      page: null,
      data: null,
      usage: null,
      usageLoading: false,
      busy: {},
      confirmKey: null,
      confirmTimer: null,
      notice: null,
      addonChanged: false,
      automations: [],
      automationEditId: null,
    },
  };

  // Modular UI subsystems (loaded via ./static/js/*.js before app.js)
  const themes = window.AgThemes;
  const {
    BG_ACTIVITY_ICONS,
    initSafeArea,
    getThemePreference,
    activeUiTheme,
    uiLabel,
    initTheme,
  } = themes;
  const markdown = window.AgMarkdown;
  const { escapeHtml, renderMarkdown } = markdown;
  const images = window.AgImages;
  const voiceApi = window.AgVoice;

  let voice = null;
  let artifacts = null;
  let btwCtrl = null;
  let settingsCtrl = null;

  function setUiTheme(id) {
    themes.setUiTheme(id, () => {
      renderControls();
      renderSessions();
      renderTimeline();
      renderPermissions();
      renderBackgroundActivities();
      renderQueue();
    });
  }

  function wireCopyButtons(root) {
    markdown.wireCopyButtons(root, { showToast, onOpenArtifact: openArtifactDetail });
  }

  function openArtifactsModal(sessionId) {
    if (artifacts) artifacts.openList(sessionId);
  }

  function openArtifactDetail(name, sessionId) {
    if (artifacts) artifacts.openDetail(name, sessionId);
  }

  function renderArtifactsList(msg) {
    if (artifacts) artifacts.renderList(msg);
  }

  function renderArtifactContent(art) {
    if (artifacts) artifacts.renderContent(art);
  }

  function openSettings(page = "index") {
    if (settingsCtrl) settingsCtrl.openSettings(page);
  }

  function closeSettingsView(opts) {
    if (settingsCtrl) settingsCtrl.closeSettingsView(opts);
  }

  function settingsGoBack() {
    if (settingsCtrl) settingsCtrl.settingsGoBack();
  }

  function requestSettingsUsage() {
    if (settingsCtrl) settingsCtrl.requestSettingsUsage();
  }

  function renderSettings() {
    if (settingsCtrl) settingsCtrl.renderSettings();
  }

  // ========================================================================
  // Toast & Banners
  // ========================================================================

  let toastTimer = null;
  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.add("hidden"), 2400);
  }

  function showBanner(text, { isError = false, actions = [] } = {}) {
    els.statusBannerText.textContent = text;
    els.statusBanner.classList.toggle("error", isError);
    els.statusBannerActions.innerHTML = "";
    actions.forEach((act) => {
      const btn = document.createElement("button");
      btn.className = "secondary-btn compact";
      btn.textContent = act.label;
      btn.addEventListener("click", act.onClick);
      els.statusBannerActions.appendChild(btn);
    });
    els.statusBanner.classList.remove("hidden");
  }

  function hideBanner() {
    els.statusBanner.classList.add("hidden");
  }

  // ========================================================================
  // Drawer & Terminal View Switching
  // ========================================================================

  const DESKTOP_SIDEBAR_KEY = "ag_desktop_sidebar_collapsed";
  const desktopMQ = window.matchMedia("(min-width: 960px)");

  function setDesktopSidebarCollapsed(collapsed) {
    if (!els.appShell) return;
    els.appShell.classList.toggle("sidebar-collapsed", collapsed);
    try {
      localStorage.setItem(DESKTOP_SIDEBAR_KEY, collapsed ? "1" : "0");
    } catch (_) {}
  }

  try {
    if (localStorage.getItem(DESKTOP_SIDEBAR_KEY) === "1" && els.appShell) {
      els.appShell.classList.add("sidebar-collapsed");
    }
  } catch (_) {}

  function openDrawer() {
    if (desktopMQ.matches) {
      setDesktopSidebarCollapsed(false);
    } else {
      els.drawer.classList.add("open");
      els.drawerBackdrop.classList.add("open");
    }
    if (state.wsConnected) sendWS({ type: "list_sessions" });
  }

  function toggleDrawer() {
    if (desktopMQ.matches) {
      const nextCollapsed = !(els.appShell && els.appShell.classList.contains("sidebar-collapsed"));
      setDesktopSidebarCollapsed(nextCollapsed);
      if (!nextCollapsed && state.wsConnected) sendWS({ type: "list_sessions" });
      return;
    }
    openDrawer();
  }

  function clearDeleteConfirm() {
    if (state.confirmDeleteTimer) {
      clearTimeout(state.confirmDeleteTimer);
      state.confirmDeleteTimer = null;
    }
    state.confirmDeleteSessionId = null;
  }

  function clearSessionRowStates() {
    clearDeleteConfirm();
    state.openSessionMenuId = null;
    state.renamingSessionId = null;
  }

  function closeDrawer() {
    clearSessionRowStates();
    els.drawer.classList.remove("open");
    els.drawerBackdrop.classList.remove("open");
  }

  els.btnOpenDrawer.addEventListener("click", toggleDrawer);
  els.btnCloseDrawer.addEventListener("click", closeDrawer);
  els.drawerBackdrop.addEventListener("click", closeDrawer);
  els.pillModel.addEventListener("click", () => openModelPicker());
  els.pillMode.addEventListener("click", () => openSettings("session"));
  if (els.pillRules) {
    els.pillRules.addEventListener("click", () => {
      if (state.isAdmin === false) {
        showToast("Administrator access is required for chat rules.");
        return;
      }
      openChatRules();
    });
  }
  if (els.pillContext) {
    els.pillContext.addEventListener("click", () => runLocalSlashCommand("usage"));
  }

  function openTerminalView() {
    closeDrawer();
    closeSettingsView({ silent: true });
    els.chatView.classList.add("hidden");
    els.terminalView.classList.remove("hidden");
    if (!state.terminalLoaded) {
      els.terminalFrame.src = "./terminal/";
      state.terminalLoaded = true;
    }
  }

  function closeTerminalView() {
    els.terminalView.classList.add("hidden");
    els.chatView.classList.remove("hidden");
  }

  function showChatView() {
    closeSettingsView({ silent: true });
    els.terminalView.classList.add("hidden");
    els.chatView.classList.remove("hidden");
  }

  els.btnOpenTerminal.addEventListener("click", openTerminalView);
  els.btnBackChat.addEventListener("click", closeTerminalView);
  els.btnReloadTerminal.addEventListener("click", () => {
    els.terminalFrame.src = "./terminal/?t=" + Date.now();
    state.terminalLoaded = true;
  });

  // ========================================================================
  // Connect Provider Modal (providers_list / start_login / login_update)
  // ========================================================================

  function resetProviderFlow(extra = {}) {
    Object.assign(
      state.login,
      {
        active: false,
        status: "idle",
        url: "",
        error: "",
        attemptId: null,
        providerId: null,
        methodId: null,
        methodType: "oauth",
        providers: [],
        providersLoading: false,
        providersError: "",
        providerQuery: "",
      },
      extra
    );
  }

  function showProviderStep() {
    els.loginProviders.classList.remove("hidden");
    els.loginBody.classList.add("hidden");
    els.loginLoading.classList.add("hidden");
    els.loginError.classList.add("hidden");
  }

  function openProvidersModal() {
    closeDrawer();
    resetProviderFlow({ providersLoading: true });
    els.loginModal.classList.remove("hidden");
    els.loginProviderSearch.value = "";
    els.loginProviderList.innerHTML = '<p class="modal-muted">Loading providers…</p>';
    els.loginError.classList.add("hidden");
    showProviderStep();
    sendWS({ type: "providers_list" });
  }

  function methodLabel(method) {
    if (!method) return "Connect";
    if (method.label) return method.label;
    if (method.type === "key") return "API key";
    if (method.type === "oauth") return "Sign in";
    return "Run command";
  }

  function providerMethodId(method) {
    return method.id || method.type || "";
  }

  function renderProvidersList() {
    if (!els.loginProviders || els.loginProviders.classList.contains("hidden")) return;
    const q = (state.login.providerQuery || "").trim().toLowerCase();
    const providers = (state.login.providers || []).filter((p) => {
      if (!q) return true;
      const methods = (p.methods || []).map((m) => methodLabel(m)).join(" ");
      return `${p.name || ""} ${p.id || ""} ${methods}`.toLowerCase().includes(q);
    });
    els.loginProviderList.innerHTML = "";

    if (state.login.providersLoading) {
      els.loginProviderList.innerHTML = '<p class="modal-muted">Loading providers…</p>';
      return;
    }
    if (state.login.providersError) {
      els.loginProviderList.innerHTML = `<p class="modal-muted">${escapeHtml(state.login.providersError)}</p>`;
    }
    if (!providers.length) {
      const empty = document.createElement("div");
      empty.className = "login-step";
      const hint = document.createElement("p");
      hint.className = "modal-muted";
      if ((state.login.providers || []).length) {
        hint.textContent = "No matching providers.";
        empty.appendChild(hint);
        els.loginProviderList.appendChild(empty);
        return;
      }
      hint.textContent = "No providers available. Open the Terminal tab and run opencode auth login.";
      empty.appendChild(hint);
      if (state.isAdmin !== false) {
        const term = document.createElement("button");
        term.type = "button";
        term.className = "secondary-btn compact";
        term.textContent = "Open Terminal";
        term.addEventListener("click", () => {
          closeLoginModal();
          openTerminalView();
        });
        empty.appendChild(term);
      }
      els.loginProviderList.appendChild(empty);
      return;
    }

    providers.forEach((provider) => {
      const row = document.createElement("div");
      row.className = "provider-row";
      const top = document.createElement("div");
      top.className = "provider-row-top";
      const name = document.createElement("span");
      name.className = "provider-name";
      name.textContent = provider.name || provider.id || "Provider";
      top.appendChild(name);
      if (provider.connected) {
        const badge = document.createElement("span");
        badge.className = "provider-badge";
        badge.textContent = "Connected";
        top.appendChild(badge);
      }
      row.appendChild(top);

      const methods = document.createElement("div");
      methods.className = "provider-methods";
      const list = Array.isArray(provider.methods) ? provider.methods : [];
      list.forEach((method) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "secondary-btn compact";
        btn.textContent = methodLabel(method);
        btn.addEventListener("click", () => beginProviderLogin(provider, method));
        methods.appendChild(btn);
      });
      if (!list.length) {
        const none = document.createElement("span");
        none.className = "modal-muted";
        none.textContent = "No sign-in methods";
        methods.appendChild(none);
      }
      row.appendChild(methods);
      els.loginProviderList.appendChild(row);
    });
  }

  function beginProviderLogin(provider, method) {
    state.login.providerId = provider.id || "";
    state.login.methodId = providerMethodId(method);
    state.login.methodType = method.type || "oauth";
    state.login.status = "starting";
    state.login.active = false;
    state.login.attemptId = null;
    state.login.url = "";
    state.login.error = "";
    els.loginError.classList.add("hidden");
    els.loginProviders.classList.add("hidden");
    els.loginBody.classList.add("hidden");
    els.loginLoading.classList.remove("hidden");
    sendWS({ type: "start_login", providerId: provider.id || "", methodId: providerMethodId(method) });
  }

  function closeLoginModal() {
    els.loginModal.classList.add("hidden");
    if (state.login && state.login.active && state.login.attemptId) {
      sendWS({ type: "cancel_login", attemptId: state.login.attemptId });
    }
    state.login.active = false;
    state.login.attemptId = null;
  }

  function applyLoginUpdate(upd) {
    if (!upd || typeof upd !== "object") return;
    const st = String(upd.state || upd.status || "");
    if (upd.providerId) state.login.providerId = upd.providerId;
    if (upd.methodId) state.login.methodId = upd.methodId;
    if (upd.methodType) state.login.methodType = upd.methodType;
    if (upd.attemptId) state.login.attemptId = upd.attemptId;

    if (st === "success") {
      state.login.active = false;
      state.login.status = "success";
      state.login.attemptId = null;
      state.login.url = "";
      els.loginModal.classList.add("hidden");
      hideBanner();
      showToast("Connected");
      sendWS({ type: "sync" });
      if (state.settings.page) sendWS({ type: "settings_get" });
      return;
    }

    els.loginModal.classList.remove("hidden");
    els.loginProviders.classList.add("hidden");
    els.loginLoading.classList.add("hidden");
    els.loginBody.classList.remove("hidden");
    const message = upd.message ? String(upd.message) : "";

    if (st === "error") {
      state.login.active = false;
      state.login.status = "error";
      state.login.error = message || "Connection failed";
      els.loginError.textContent = state.login.error;
      els.loginError.classList.remove("hidden");
      els.loginMessage.classList.add("hidden");
      return;
    }

    state.login.active = st === "link" || st === "wait_code" || st === "submitting";
    state.login.status = st;
    state.login.error = "";
    els.loginError.classList.add("hidden");

    if (upd.url) {
      state.login.url = String(upd.url);
      els.loginOpenLink.href = state.login.url;
      els.loginUrlRaw.value = state.login.url;
    }

    const isKey = state.login.methodType === "key";
    const hasUrl = /^https?:\/\//i.test(String(state.login.url || ""));
    if (isKey) {
      els.loginStepOpen.classList.add("hidden");
      els.loginStepOpenLabel.classList.add("hidden");
      els.loginStepPasteLabel.textContent = "Enter API key";
      els.loginStepPasteDesc.textContent = "Paste the API key for this provider:";
      els.loginCodeInput.type = "password";
      els.loginCodeInput.placeholder = "Paste API key";
      els.btnSubmitLoginCode.textContent = "Connect";
    } else {
      els.loginStepOpen.classList.toggle("hidden", !hasUrl);
      els.loginStepOpenLabel.classList.toggle("hidden", !hasUrl);
      els.loginStepPasteLabel.textContent = "2. Paste redirect URL or code";
      els.loginStepPasteDesc.textContent =
        "After you sign in, the browser shows either a code or a page that cannot load (its address starts with http://127.0.0.1 or http://localhost). That is expected. Copy the code, or the whole address of that page (on a phone: tap the address bar, then long-press and Copy), and paste it here:";
      els.loginCodeInput.type = "text";
      els.loginCodeInput.placeholder = "Paste redirect URL or code";
      els.btnSubmitLoginCode.textContent = "Complete sign-in";
    }
    els.loginStepPaste.classList.remove("hidden");
    els.btnSubmitLoginCode.disabled = false;
    if (message) {
      els.loginMessage.textContent = message;
      els.loginMessage.classList.remove("hidden");
    } else {
      els.loginMessage.classList.add("hidden");
    }
  }

  function submitLoginCode() {
    const code = els.loginCodeInput.value.trim();
    if (!code) {
      showToast(
        state.login.methodType === "key"
          ? "Paste the API key first"
          : "Paste the redirect URL or code first"
      );
      return;
    }
    if (!state.login.attemptId) {
      showToast("Start a provider sign-in first");
      return;
    }
    sendWS({ type: "submit_login_code", attemptId: state.login.attemptId, code });
  }

  async function copyTextFallback(text) {
    return markdown.copyText(text);
  }

  function openDesktopUI() {
    closeDrawer();
    closeSettingsView({ silent: true });
    els.chatView.classList.add("hidden");
    els.desktopView.classList.remove("hidden");
    els.desktopFrame.src = "./desktop/";
  }

  function closeDesktopView() {
    els.desktopFrame.src = "about:blank";
    els.desktopView.classList.add("hidden");
    els.chatView.classList.remove("hidden");
  }

  els.btnDesktopBack.addEventListener("click", closeDesktopView);

  els.btnCloseLogin.addEventListener("click", closeLoginModal);
  els.btnNewLoginUrl.addEventListener("click", () => {
    if (state.login.active && state.login.attemptId) {
      sendWS({ type: "cancel_login", attemptId: state.login.attemptId });
    }
    resetProviderFlow({ providersLoading: true });
    els.loginError.classList.add("hidden");
    els.loginProviderList.innerHTML = '<p class="modal-muted">Loading providers…</p>';
    showProviderStep();
    sendWS({ type: "providers_list" });
  });
  els.loginProviderSearch.addEventListener("input", () => {
    state.login.providerQuery = els.loginProviderSearch.value || "";
    renderProvidersList();
  });
  els.btnCopyLoginUrl.addEventListener("click", async () => {
    const ok = await copyTextFallback(state.login?.url || els.loginUrlRaw.value);
    showToast(ok ? "Sign-in link copied!" : "Select the URL box below to copy");
  });
  els.loginUrlRaw.addEventListener("focus", () => els.loginUrlRaw.select());
  els.btnSubmitLoginCode.addEventListener("click", submitLoginCode);
  els.loginCodeInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submitLoginCode();
    }
  });
  if (els.btnOpenDesktop) els.btnOpenDesktop.addEventListener("click", openDesktopUI);

  // ========================================================================
  // WebSocket Connection (Ingress-Relative ./ws)
  // ========================================================================

  function getWebSocketURL() {
    const url = new URL("./ws", window.location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    return url.toString();
  }

  function connectWS() {
    if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    setConnStatus("connecting");
    const ws = new WebSocket(getWebSocketURL());
    state.ws = ws;

    ws.addEventListener("open", () => {
      state.wsConnected = true;
      state.reconnectAttempt = 0;
      setConnStatus(state.acpConnected ? "online" : "connecting");
      sendVisibility(document.visibilityState !== "hidden");
      sendWS({ type: "list_sessions" });
      if (state.settings.page) sendWS({ type: "settings_get" });
    });

    ws.addEventListener("message", (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        handleServerEvent(msg);
      } catch (err) {
        console.error("Bad WS message", err);
      }
    });

    ws.addEventListener("close", () => {
      state.wsConnected = false;
      if (state.loadingSessionId) {
        clearSessionLoadingAndRestore();
      }
      setConnStatus("offline");
      scheduleReconnect();
    });

    ws.addEventListener("error", () => {
      ws.close();
    });
  }

  function scheduleReconnect() {
    clearTimeout(state.reconnectTimer);
    const delay = Math.min(1000 * Math.pow(1.6, state.reconnectAttempt), 10000);
    state.reconnectAttempt += 1;
    state.reconnectTimer = setTimeout(connectWS, delay);
  }

  function sendWS(payload) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      showToast("Reconnecting…");
      connectWS();
      return false;
    }
    state.ws.send(JSON.stringify(payload));
    return true;
  }

  function sendVisibility(visible) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      state.ws.send(JSON.stringify({ type: "set_visible", visible: Boolean(visible) }));
    }
  }

  function setConnStatus(mode) {
    els.connDot.className = "conn-dot " + mode;
    els.connDot.title =
      mode === "online" ? "Connected" : mode === "connecting" ? "Connecting…" : "Disconnected";
  }

  // Re-sync cleanly when mobile app returns from background. Also tell the server when
  // the screen is hidden so completion notifications still fire on a locked phone.
  document.addEventListener("visibilitychange", () => {
    const visible = document.visibilityState === "visible";
    sendVisibility(visible);
    if (visible) {
      if (!state.wsConnected) {
        connectWS();
      } else {
        sendWS({ type: "sync" });
      }
    }
  });
  window.addEventListener("pagehide", () => sendVisibility(false));

  // ========================================================================
  // Server Event Handling
  // ========================================================================

  function handleServerEvent(msg) {
    switch (msg.type) {
      case "state_sync":
        applyStateSync(msg.state || {});
        break;
      case "status":
        state.acpConnected = Boolean(msg.connected);
        setConnStatus(state.acpConnected ? "online" : "offline");
        if (msg.agentInfo && msg.agentInfo.version) {
          setAgentVersion(msg.agentInfo.version);
        }
        if (state.settings.page) renderSettings();
        if (msg.error) {
          const actions = [];
          if (state.isAdmin !== false) {
            actions.push({ label: "Reconnect", onClick: () => sendWS({ type: "restart_acp" }) });
            actions.push({ label: "Terminal", onClick: openTerminalView });
          }
          showBanner(msg.error, { isError: true, actions });
        } else if (state.acpConnected) {
          hideBanner();
        }
        break;
      case "auth_required":
        state.authRequired = true;
        if (state.settings.page) renderSettings();
        showBanner("Connect a provider to start chatting.", {
          isError: false,
          actions:
            state.isAdmin === false
              ? []
              : [
                  { label: "Connect provider", onClick: openProvidersModal },
                  { label: "Terminal", onClick: openTerminalView },
                ],
        });
        break;
      case "login_update":
        applyLoginUpdate(msg.login && typeof msg.login === "object" ? msg.login : msg);
        break;
      case "providers_list":
        state.login.providers = Array.isArray(msg.providers) ? msg.providers : [];
        state.login.providersLoading = false;
        state.login.providersError = msg.error ? String(msg.error) : "";
        renderProvidersList();
        break;
      case "provider_disconnect_result":
        if (Array.isArray(msg.providers)) state.login.providers = msg.providers;
        state.login.providersLoading = false;
        if (msg.ok) {
          showToast("Disconnected");
          sendWS({ type: "sync" });
          if (state.settings.page) sendWS({ type: "settings_get" });
        } else {
          showToast(msg.error || "Could not disconnect provider");
        }
        renderProvidersList();
        break;
      case "automations_state":
        state.settings.automations = Array.isArray(msg.automations) ? msg.automations : [];
        if (state.settings.page) renderSettings();
        break;
      case "sessions_list":
        state.sessions = msg.sessions || [];
        if (
          state.deletingSessionId &&
          !state.sessions.some((s) => s.sessionId === state.deletingSessionId)
        ) {
          state.deletingSessionId = null;
        }
        renderSessions();
        break;
      case "session_deleted":
        state.deletingSessionId = null;
        clearSessionRowStates();
        if (Array.isArray(msg.sessions)) {
          state.sessions = msg.sessions;
        } else if (msg.sessionId) {
          state.sessions = state.sessions.filter((s) => s.sessionId !== msg.sessionId);
        }
        renderSessions();
        showToast("Conversation deleted");
        break;
      case "session_pinned":
        if (Array.isArray(msg.sessions)) {
          state.sessions = msg.sessions;
        }
        clearSessionRowStates();
        renderSessions();
        showToast(msg.pinned ? "Conversation pinned" : "Conversation unpinned");
        break;
      case "session_renamed":
        if (Array.isArray(msg.sessions)) {
          state.sessions = msg.sessions;
        }
        clearSessionRowStates();
        renderSessions();
        showToast(msg.title ? "Conversation renamed" : "Title reset");
        break;
      case "session_info":
        if (msg.title) {
          state.title = msg.title;
          els.chatTitle.textContent = msg.title;
        }
        break;
      case "mode_update":
        if (msg.modes) state.modes = normalizeModeEntries(msg.modes);
        if (msg.modes && !Array.isArray(msg.modes) && msg.modes.currentModeId && !msg.currentModeId) {
          state.currentModeId = msg.modes.currentModeId;
        }
        if (msg.currentModeId) {
          state.currentModeId = msg.currentModeId;
          const modeOpt = state.configOptions.find((c) => c.id === "mode");
          if (modeOpt) modeOpt.currentValue = msg.currentModeId;
        }
        if (Array.isArray(msg.models)) state.models = msg.models;
        if ("allowedModels" in msg) state.allowedModels = Array.isArray(msg.allowedModels) ? msg.allowedModels : null;
        if (typeof msg.turboMode === "boolean") state.turboMode = msg.turboMode;
        renderControls();
        break;
      case "config_update":
        if (Array.isArray(msg.configOptions)) state.configOptions = msg.configOptions;
        if (Array.isArray(msg.models)) state.models = msg.models;
        if ("allowedModels" in msg) state.allowedModels = Array.isArray(msg.allowedModels) ? msg.allowedModels : null;
        if (Array.isArray(msg.modes)) state.modes = normalizeModeEntries(msg.modes);
        renderControls();
        break;
      case "commands_update":
        state.availableCommands = msg.commands || [];
        break;
      case "usage_update":
        state.usage = msg.usage || {};
        renderUsage();
        break;
      case "turn_start":
        state.isRunning = true;
        if (msg.userItem) {
          state.timeline.push(msg.userItem);
        }
        renderTimeline();
        updateRunningUI();
        scrollToBottom(true);
        break;
      case "thought_chunk":
        appendTimelineText("thought", msg.text || "");
        updateStreamingText("thought");
        scrollToBottom();
        break;
      case "assistant_chunk":
        appendTimelineText("assistant", msg.text || "", msg.timestamp, msg.messageId);
        updateStreamingText("assistant");
        scrollToBottom();
        break;
      case "user_chunk":
        appendTimelineText("user", msg.text || "", msg.timestamp);
        renderTimeline();
        break;
      case "tool_call":
        upsertToolCall(msg.toolCall);
        renderTimeline();
        scrollToBottom();
        break;
      case "plan_update":
        upsertPlan(msg.entries || []);
        renderTimeline();
        scrollToBottom();
        break;
      case "permission_request":
        if (msg.permission) {
          state.pendingPermissions = state.pendingPermissions.filter(
            (p) => p.requestId !== msg.permission.requestId
          );
          state.pendingPermissions.push(msg.permission);
          renderPermissions();
          scrollToBottom(true);
        }
        break;
      case "permission_resolved":
        state.pendingPermissions = state.pendingPermissions.filter(
          (p) => p.requestId !== msg.requestId
        );
        renderPermissions();
        break;
      case "turn_end":
        state.isRunning = false;
        updateRunningUI();
        renderTimeline();
        sendWS({ type: "list_sessions" });
        break;
      case "turn_error":
        state.isRunning = false;
        state.confirmUndoMessageId = null;
        updateRunningUI();
        showBanner(msg.error || "Agent turn failed", { isError: true });
        break;
      case "error":
        if (state.loadingSessionId) {
          clearSessionLoadingAndRestore();
        }
        if (state.deletingSessionId) {
          state.deletingSessionId = null;
          clearDeleteConfirm();
          renderSessions();
        }
        if (state.loadingOlderHistory) {
          state.loadingOlderHistory = false;
          renderTimeline();
        }
        if (Object.keys(state.diffLoading).length) {
          state.diffLoading = {};
          renderTimeline();
        }
        if (els.loginModal && !els.loginModal.classList.contains("hidden")) {
          if (state.login.providersLoading) {
            state.login.providersLoading = false;
            state.login.providersError = msg.error || "Could not load providers.";
            renderProvidersList();
          } else if (state.login.active || state.login.status === "starting") {
            state.login.active = false;
            state.login.status = "error";
            state.login.error = msg.error || "Connection failed";
            els.loginLoading.classList.add("hidden");
            els.loginProviders.classList.add("hidden");
            els.loginBody.classList.remove("hidden");
            els.loginError.textContent = state.login.error;
            els.loginError.classList.remove("hidden");
          }
        }
        if (btwCtrl) btwCtrl.handleError();
        showToast(msg.error || "Error");
        break;
      case "older_history": {
        const items = Array.isArray(msg.items) ? msg.items : [];
        const prevHeight = els.messagesScroll.scrollHeight;
        const prevTop = els.messagesScroll.scrollTop;
        state.loadingOlderHistory = false;
        state.timelineOffset = Number(msg.timelineOffset || 0);
        if (msg.timelineTotal !== undefined) {
          state.timelineTotal = Number(msg.timelineTotal || 0);
        }
        if (items.length) {
          state.timeline = items.concat(state.timeline);
        }
        renderTimeline();
        requestAnimationFrame(() => {
          const addedHeight = els.messagesScroll.scrollHeight - prevHeight;
          els.messagesScroll.scrollTop = prevTop + Math.max(0, addedHeight);
        });
        break;
      }
      case "local_command_result":
        if (msg.command === "usage") {
          const wasSettingsLoad = state.settings.usageLoading;
          state.settings.usageLoading = false;
          state.settings.usage =
            msg.data && typeof msg.data === "object"
              ? { ...msg.data, text: msg.text || msg.data.text || "" }
              : { text: msg.text || "" };
          if (state.settings.page) renderSettings();
          if (wasSettingsLoad && state.activeInfoCommand !== "usage") break;
        }
        renderLocalCommandResult(msg);
        break;
      case "artifacts_list":
        renderArtifactsList(msg);
        break;
      case "artifact_content":
        if (msg.artifact) renderArtifactContent(msg.artifact);
        break;
      case "settings_state":
        state.settings.data = msg.settings || null;
        state.settings.busy = {};
        if (state.settings.page) renderSettings();
        break;
      case "settings_result":
        if (msg.ok && msg.action === "addon" && msg.message !== "Saved and applied.") state.settings.addonChanged = true;
        if (msg.ok && (msg.action === "app_toggle" || msg.action === "app_sync_mcp") && typeof msg.message === "string" && msg.message.includes("Restart OpenCode")) {
          state.settings.mcpChanged = true;
        }
        if (!msg.ok && msg.action === "opencode") state.settings.agyChanged = false;
        state.settings.notice = { ok: Boolean(msg.ok), text: msg.message || (msg.ok ? "Saved" : "Something went wrong") };
        if (msg.ok && msg.action === "logout") {
          state.authRequired = true;
          sendWS({ type: "restart_acp" });
        }
        if (msg.ok) showToast(msg.message || "Saved");
        if (state.settings.page) renderSettings();
        break;
      case "queue_update":
        if (!msg.sessionId || msg.sessionId === state.sessionId) {
          state.queuedPrompts = Array.isArray(msg.queuedPrompts) ? msg.queuedPrompts : [];
          renderQueue();
        }
        break;
      case "prompt_queued":
        showToast("Follow-up queued");
        break;
      case "background_update": {
        if (!msg.sessionId || msg.sessionId === state.sessionId) {
          let systemChanged = false;
          const isSystemKind = (k) => k === "compaction" || k === "retry";
          if (Array.isArray(msg.backgroundActivities)) {
            msg.backgroundActivities.forEach((act) => {
              const k = act && (act.kind || act.type);
              if (isSystemKind(k)) {
                upsertSystemTimelineItem(k, act);
                systemChanged = true;
              }
            });
            state.backgroundActivities = msg.backgroundActivities;
            renderBackgroundActivities();
            updateRunningUI();
          } else if (isSystemKind(msg.kind)) {
            upsertSystemTimelineItem(msg.kind, msg);
            systemChanged = true;
          }
          if (systemChanged) renderTimeline();
        }
        break;
      }
      case "running_sessions": {
        const prevWaitingActive = state.waitingSessionIds.includes(state.sessionId);
        state.runningSessionIds = Array.isArray(msg.runningSessionIds) ? msg.runningSessionIds : [];
        if (Array.isArray(msg.waitingSessionIds)) {
          state.waitingSessionIds = msg.waitingSessionIds;
        }
        if (Array.isArray(msg.unreadSessionIds)) {
          state.unreadSessionIds = msg.unreadSessionIds;
        }
        updateBackgroundRunningBadge();
        renderSessions();
        if (prevWaitingActive !== state.waitingSessionIds.includes(state.sessionId)) {
          renderTimeline();
        }
        break;
      }
      case "btw_start":
        if (btwCtrl) btwCtrl.handleStart(msg);
        break;
      case "btw_chunk":
        if (btwCtrl) btwCtrl.handleChunk(msg);
        break;
      case "btw_tool":
        if (btwCtrl) btwCtrl.handleTool(msg);
        break;
      case "btw_end":
        if (btwCtrl) btwCtrl.handleEnd(msg);
        break;
      case "btw_promoted":
        if (btwCtrl) btwCtrl.handlePromoted(msg);
        break;
      case "session_forked":
        if (Array.isArray(msg.sessions)) {
          state.sessions = msg.sessions;
          renderSessions();
        }
        showToast("Conversation forked");
        break;
      case "session_diff_result":
        if (msg.messageId) {
          state.turnDiffs[msg.messageId] = Array.isArray(msg.files) ? msg.files : [];
          delete state.diffLoading[msg.messageId];
          renderTimeline();
        }
        break;
      case "revert_staged": {
        const n = Array.isArray(msg.files) ? msg.files.length : 0;
        showToast(n ? `Undo staged · ${n} file${n === 1 ? "" : "s"}` : "Undo staged");
        break;
      }
      case "revert_committed":
        state.turnDiffs = {};
        showToast("Turn undone");
        renderTimeline();
        break;
      case "revert_cleared":
        showToast("Undo cleared");
        renderTimeline();
        break;
    }
  }

  function setSessionLoading(sessionId, title) {
    state.loadingSessionId = sessionId || null;
    state.loadingSessionTitle = title || "";
    const isLoading = Boolean(state.loadingSessionId);
    if (els.sessionLoading) {
      els.sessionLoading.classList.toggle("hidden", !isLoading);
    }
    if (els.sessionLoadingText) {
      els.sessionLoadingText.textContent = "Loading conversation…";
    }
    if (isLoading) {
      els.chatTitle.textContent = title || "Conversation";
      els.emptyState.classList.add("hidden");
      els.timeline.classList.add("hidden");
      els.permissionsSlot.classList.add("hidden");
      els.bgActivitySlot.classList.add("hidden");
      els.typingIndicator.classList.add("hidden");
      els.btnScrollBottom.classList.add("hidden");
    } else {
      els.timeline.classList.remove("hidden");
      els.permissionsSlot.classList.remove("hidden");
    }
    renderSessions();
    updateSendEnabled();
  }

  function clearSessionLoadingAndRestore() {
    if (!state.loadingSessionId) return;
    state.loadingSessionId = null;
    state.loadingSessionTitle = "";
    if (els.sessionLoading) {
      els.sessionLoading.classList.add("hidden");
    }
    els.timeline.classList.remove("hidden");
    els.permissionsSlot.classList.remove("hidden");
    els.chatTitle.textContent = state.title || "New Chat";
    renderTimeline();
    renderPermissions();
    renderBackgroundActivities();
    updateRunningUI();
    renderSessions();
    updateSendEnabled();
  }

  function applyStateSync(s) {
    const prevSessionId = state.sessionId;
    state.loadingSessionId = null;
    state.loadingSessionTitle = "";
    if (els.sessionLoading) {
      els.sessionLoading.classList.add("hidden");
    }
    els.timeline.classList.remove("hidden");
    els.permissionsSlot.classList.remove("hidden");
    state.acpConnected = Boolean(s.connected);
    setConnStatus(state.wsConnected ? (state.acpConnected ? "online" : "connecting") : "offline");
    if (s.agentInfo && s.agentInfo.version) {
      setAgentVersion(s.agentInfo.version);
    }
    state.authRequired = Boolean(s.authRequired);
    state.workingDir = s.workingDir || "";
    state.sessionId = s.sessionId || null;
    if (prevSessionId !== state.sessionId) {
      resetTurnUiState();
    }
    state.title = s.title || "New Chat";
    state.isRunning = Boolean(s.isRunning);
    state.runningSessionIds = Array.isArray(s.runningSessionIds) ? s.runningSessionIds : [];
    state.waitingSessionIds = Array.isArray(s.waitingSessionIds) ? s.waitingSessionIds : [];
    state.unreadSessionIds = Array.isArray(s.unreadSessionIds) ? s.unreadSessionIds : [];
    state.modes = normalizeModeEntries(s.modes);
    state.isAdmin = s.isAdmin !== false;
    state.chatRules = {
      edits: s.chatRules && s.chatRules.edits ? s.chatRules.edits : null,
      shell: s.chatRules && s.chatRules.shell ? s.chatRules.shell : null,
    };
    if (els.pillRules) {
      els.pillRules.classList.toggle("hidden", !state.isAdmin);
    }
    if (els.btnOpenTerminal) {
      els.btnOpenTerminal.classList.toggle("hidden", !state.isAdmin);
    }
    if (els.btnOpenDesktop) {
      els.btnOpenDesktop.classList.toggle("hidden", !state.isAdmin);
    }
    state.allowTurbo = Boolean(s.allowTurbo);
    state.turboMode = Boolean(s.turboMode);
    state.configOptions = s.configOptions || [];
    state.models = Array.isArray(s.models) ? s.models : [];
    state.allowedModels = Array.isArray(s.allowedModels) ? s.allowedModels : null;
    const syncModeOpt = state.configOptions.find((c) => c.id === "mode");
    state.currentModeId =
      s.currentModeId ||
      (s.modes && !Array.isArray(s.modes) && s.modes.currentModeId) ||
      (syncModeOpt && syncModeOpt.currentValue) ||
      "default";
    state.availableCommands = s.availableCommands || [];
    state.usage = s.usage || {};
    state.accountTier = s.accountTier || state.accountTier || null;
    state.timeline = Array.isArray(s.timeline) ? s.timeline : [];
    state.timelineOffset = Number(s.timelineOffset || 0);
    state.timelineTotal = Number(s.timelineTotal || state.timeline.length);
    state.loadingOlderHistory = false;
    state.queuedPrompts = Array.isArray(s.queuedPrompts) ? s.queuedPrompts : [];
    state.backgroundActivities = Array.isArray(s.backgroundActivities) ? s.backgroundActivities : [];
    state.pendingPermissions = Array.isArray(s.pendingPermissions) ? s.pendingPermissions : [];

    els.chatTitle.textContent = state.title;
    renderControls();
    renderUsage();
    renderTimeline();
    renderPermissions();
    renderBackgroundActivities();
    renderQueue();
    if (btwCtrl) btwCtrl.syncFromState(s.btwItems || []);
    renderSessions();
    updateRunningUI();
    updateBackgroundRunningBadge();
    updateSendEnabled();

    if (s.login && (s.login.active || s.login.state === "error" || s.login.status === "error")) {
      applyLoginUpdate(s.login);
    }

    if (s.authRequired) {
      showBanner("Connect a provider to start chatting.", {
        actions:
          state.isAdmin === false
            ? []
            : [
                { label: "Connect provider", onClick: openProvidersModal },
                { label: "Terminal", onClick: openTerminalView },
              ],
      });
    } else if (s.lastError && !s.connected) {
      const actions = [];
      if (state.isAdmin !== false) {
        actions.push({ label: "Reconnect", onClick: () => sendWS({ type: "restart_acp" }) });
        actions.push({ label: "Terminal", onClick: openTerminalView });
      }
      showBanner(s.lastError, { isError: true, actions });
    } else {
      hideBanner();
    }

    if (state.settings.page) renderSettings();
    scrollToBottom(true);
  }

  function setAgentVersion(version) {
    state.agentVersion = String(version || "");
    els.agentVersion.textContent = state.agentVersion ? `OpenCode ${state.agentVersion} · Home Assistant` : "Home Assistant";
  }

  function appendTimelineText(role, text, timestamp, messageId) {
    if (!text) return;
    const last = state.timeline[state.timeline.length - 1];
    if (last && last.type === role && !(messageId && last.messageId && last.messageId !== messageId)) {
      last.text += text;
      if (timestamp && (role === "user" || role === "assistant") && !last.timestamp) {
        last.timestamp = timestamp;
      }
      if (messageId && role === "assistant" && !last.messageId) {
        last.messageId = messageId;
      }
    } else {
      const item = { type: role, text };
      if (timestamp && (role === "user" || role === "assistant")) {
        item.timestamp = timestamp;
      }
      if (messageId && role === "assistant") {
        item.messageId = messageId;
      }
      state.timeline.push(item);
    }
  }

  function normalizeModeEntries(raw) {
    if (Array.isArray(raw)) return raw.filter((m) => m && (m.id || m.name));
    if (raw && Array.isArray(raw.availableModes)) return raw.availableModes;
    return [];
  }

  function resetTurnUiState() {
    state.turnDiffs = {};
    state.diffLoading = {};
    state.openTurnFiles = new Set();
    state.confirmUndoMessageId = null;
    if (state.confirmUndoTimer) {
      clearTimeout(state.confirmUndoTimer);
      state.confirmUndoTimer = null;
    }
  }

  function parseTodoEntries(tc) {
    if (!tc || !/^(todowrite|todo)$/i.test(String(tc.name || ""))) return null;
    let args = tc.args;
    if (typeof args === "string") {
      try {
        args = JSON.parse(args);
      } catch {
        args = null;
      }
    }
    const list = args
      ? Array.isArray(args.todos)
        ? args.todos
        : Array.isArray(args.items)
        ? args.items
        : Array.isArray(args)
        ? args
        : null
      : null;
    if (!list || !list.length) return null;
    const entries = list
      .filter((t) => t && (t.content || t.text || t.title))
      .map((t) => ({
        content: t.content || t.text || t.title || "",
        status: t.status === "cancelled" ? "skipped" : t.status || "pending",
      }));
    return entries.length ? entries : null;
  }

  function upsertToolCall(tc) {
    if (!tc) return;
    const todos = parseTodoEntries(tc);
    if (todos) {
      upsertPlan(todos);
      return;
    }
    for (let i = state.timeline.length - 1; i >= 0; i--) {
      if (state.timeline[i].type === "tool_call" && state.timeline[i].toolCallId === tc.toolCallId) {
        state.timeline[i] = tc;
        return;
      }
    }
    state.timeline.push(tc);
  }

  function upsertSystemTimelineItem(type, info) {
    const data = {
      attempt: info && info.attempt !== undefined ? info.attempt : undefined,
      at: info && info.at !== undefined ? info.at : undefined,
      state: (info && (info.state || info.status)) || "",
      message: (info && (info.message || info.summary || info.text || info.error)) || "",
    };
    for (let i = state.timeline.length - 1; i >= 0; i--) {
      const it = state.timeline[i];
      if (it.type === "user") break;
      if (it.type === type) {
        Object.assign(it, data);
        return;
      }
    }
    state.timeline.push(Object.assign({ type }, data));
  }

  function isTurnEndAssistantItem(item) {
    if (!item || item.type !== "assistant") return false;
    const idx = state.timeline.indexOf(item);
    if (idx < 0) return false;
    for (let i = idx + 1; i < state.timeline.length; i++) {
      const t = state.timeline[i].type;
      if (t === "user") return true;
      if (t === "assistant") return false;
    }
    return true;
  }

  function requestTurnDiff(messageId) {
    if (!messageId || !state.sessionId) return;
    if (Array.isArray(state.turnDiffs[messageId]) || state.diffLoading[messageId]) return;
    state.diffLoading[messageId] = true;
    sendWS({ type: "session_diff", sessionId: state.sessionId, messageId });
  }

  function clearUndoConfirm() {
    if (state.confirmUndoTimer) {
      clearTimeout(state.confirmUndoTimer);
      state.confirmUndoTimer = null;
    }
    state.confirmUndoMessageId = null;
  }

  function populateAssistantBubble(div, item) {
    div.innerHTML = renderMarkdown(item.text || "");
    wireCopyButtons(div);
    const footer = document.createElement("div");
    footer.className = "msg-actions";
    if (item.text) {
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "msg-copy-btn";
      copyBtn.textContent = "Copy";
      copyBtn.setAttribute("aria-label", "Copy reply");
      copyBtn.addEventListener("click", async () => {
        const ok = await copyTextFallback(item.text);
        if (!ok) {
          showToast("Copy unavailable");
          return;
        }
        copyBtn.textContent = "Copied";
        setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1500);
      });
      footer.appendChild(copyBtn);
    }
    if (item.messageId && state.sessionId) {
      const fBtn = document.createElement("button");
      fBtn.type = "button";
      fBtn.className = "msg-fork-btn";
      fBtn.textContent = "⑂ Fork";
      fBtn.title = "Fork conversation from this message";
      fBtn.disabled = Boolean(state.isRunning || state.loadingSessionId);
      fBtn.addEventListener("click", () => {
        if (state.isRunning || state.loadingSessionId) return;
        setSessionLoading(state.sessionId, "Forking conversation…");
        sendWS({ type: "fork_session", sessionId: state.sessionId, messageId: item.messageId });
      });
      footer.appendChild(fBtn);
    }
    if (item.messageId && state.sessionId && isTurnEndAssistantItem(item)) {
      const files = state.turnDiffs[item.messageId];
      const filesBtn = document.createElement("button");
      filesBtn.type = "button";
      filesBtn.className = "msg-fork-btn turn-files-btn";
      filesBtn.textContent = Array.isArray(files) ? `Changed files (${files.length})` : "Changed files";
      filesBtn.title = "View files changed in this turn";
      filesBtn.addEventListener("click", () => {
        if (state.openTurnFiles.has(item.messageId)) {
          state.openTurnFiles.delete(item.messageId);
        } else {
          if (!Array.isArray(state.turnDiffs[item.messageId])) requestTurnDiff(item.messageId);
          state.openTurnFiles.add(item.messageId);
        }
        renderTimeline();
      });
      footer.appendChild(filesBtn);

      const undoBtn = document.createElement("button");
      undoBtn.type = "button";
      undoBtn.className = "msg-fork-btn danger";
      undoBtn.textContent = state.confirmUndoMessageId === item.messageId ? "Tap again to undo" : "Undo";
      undoBtn.title = "Undo the file changes from this turn";
      undoBtn.disabled = Boolean(state.isRunning || state.loadingSessionId);
      undoBtn.addEventListener("click", () => {
        if (undoBtn.disabled) return;
        if (state.confirmUndoMessageId === item.messageId) {
          clearUndoConfirm();
          renderTimeline();
          sendWS({ type: "revert_turn", sessionId: state.sessionId, messageId: item.messageId });
          return;
        }
        clearUndoConfirm();
        state.confirmUndoMessageId = item.messageId;
        state.confirmUndoTimer = setTimeout(() => {
          if (state.confirmUndoMessageId === item.messageId) {
            state.confirmUndoMessageId = null;
            state.confirmUndoTimer = null;
            renderTimeline();
          }
        }, 4000);
        renderTimeline();
      });
      footer.appendChild(undoBtn);
    }
    const timeEl = createMessageTimeEl(item.timestamp);
    if (timeEl) footer.appendChild(timeEl);
    if (footer.childElementCount) div.appendChild(footer);
  }

  // Streaming fast path: while a reply or reasoning stream grows, redraw only the last
  // bubble instead of rebuilding every message in the timeline on each chunk.
  function updateStreamingText(role) {
    const idx = state.timeline.length - 1;
    const item = state.timeline[idx];
    const lastEl = els.timeline.lastElementChild;
    const expectedClass = role === "assistant" ? "msg-assistant" : "thought-card";
    if (
      !item ||
      item.type !== role ||
      !lastEl ||
      !lastEl.classList.contains(expectedClass) ||
      lastEl.dataset.idx !== String(idx)
    ) {
      renderTimeline();
      return;
    }
    if (role === "assistant") {
      populateAssistantBubble(lastEl, item);
      return;
    }
    const body = lastEl.querySelector(".thought-body");
    if (!body) {
      renderTimeline();
      return;
    }
    body.textContent = item.text || "";
  }

  function upsertPlan(entries) {
    for (let i = state.timeline.length - 1; i >= 0; i--) {
      if (state.timeline[i].type === "user") {
        break;
      }
      if (state.timeline[i].type === "plan") {
        state.timeline[i].entries = entries;
        return;
      }
    }
    state.timeline.push({ type: "plan", entries });
  }

  // ========================================================================
  // Controls, Usage & Sessions Rendering
  // ========================================================================

  function getModeEntries() {
    return Array.isArray(state.modes) ? state.modes : [];
  }

  function getCurrentModeId() {
    const modeOpt = state.configOptions.find((c) => c.id === "mode");
    return state.currentModeId || (modeOpt && modeOpt.currentValue) || "default";
  }

  function normalizeAllowedModels() {
    if (!Array.isArray(state.allowedModels)) return null;
    const map = new Map();
    state.allowedModels.forEach((raw) => {
      const s = String(raw || "").trim();
      if (!s) return;
      const hash = s.indexOf("#");
      const id = hash >= 0 ? s.slice(0, hash) : s;
      const variant = hash >= 0 ? s.slice(hash + 1) : "";
      if (!id) return;
      if (hash < 0) {
        map.set(id, null);
        return;
      }
      const cur = map.get(id);
      if (cur === null) return;
      if (!cur) map.set(id, new Set([variant]));
      else cur.add(variant);
    });
    return map;
  }

  function isModelChoiceAllowed(modelId, variant) {
    if (!Array.isArray(state.allowedModels)) return true;
    return state.allowedModels.some((raw) => {
      const s = String(raw || "").trim();
      const hash = s.indexOf("#");
      const id = hash >= 0 ? s.slice(0, hash) : s;
      if (id !== modelId) return false;
      if (hash < 0) return true;
      return !variant || s.slice(hash + 1) === variant;
    });
  }

  function getModelChoices() {
    const modelOpt = state.configOptions.find((c) => c.id === "model");
    const thinkOpt = state.configOptions.find((c) => c.id === "thought_level");
    let base;
    if (Array.isArray(state.models) && state.models.length) {
      base = state.models
        .filter((m) => m && (m.id || m.value))
        .map((m) => ({
          id: m.id || m.value,
          name: m.name || m.id || m.value,
          providerName:
            m.providerName || m.provider || String(m.id || m.value || "").split("/")[0] || "Provider",
          variants: Array.isArray(m.variants) ? m.variants.slice() : [],
        }));
    } else {
      const efforts = (thinkOpt?.options || []).map((o) => o.value);
      base = (modelOpt?.options || []).map((o) => ({
        id: o.value,
        name: o.name || o.value,
        providerName: o.providerName || "Models",
        variants: efforts.slice(),
      }));
    }
    const allowed = normalizeAllowedModels();
    if (!allowed) return base;
    const out = [];
    base.forEach((m) => {
      if (!allowed.has(m.id)) return;
      const rule = allowed.get(m.id);
      if (rule === null) out.push(m);
      else out.push(Object.assign({}, m, { variants: Array.from(rule) }));
    });
    return out;
  }

  function getSessionControls() {
    const modelOpt = state.configOptions.find((c) => c.id === "model");
    const thinkOpt = state.configOptions.find((c) => c.id === "thought_level");
    const modeOpt = state.configOptions.find((c) => c.id === "mode");
    const modeEntries = getModeEntries()
      .map((m) => ({ value: m.id, name: m.name || m.id, description: m.description || "" }))
      .filter((m) => m.value);
    const rawModeOptions =
      modeEntries.length > 0 ? modeEntries : modeOpt && modeOpt.options ? modeOpt.options : [];
    const modeOptions = rawModeOptions.map((m) => ({ ...m }));
    if (state.allowTurbo && state.isAdmin !== false && !modeOptions.some((m) => m.value === "turbo")) {
      modeOptions.push({ value: "turbo", name: uiLabel("⚡", "Turbo") });
    }
    const rawCurrentMode = getCurrentModeId();
    const isTurboActive = state.turboMode && rawCurrentMode !== "plan";
    const effectiveMode = isTurboActive ? "turbo" : rawCurrentMode;

    const modelChoices = getModelChoices();
    const currentModelId = modelOpt ? modelOpt.currentValue : "";
    const activeChoice = modelChoices.find((m) => m.id === currentModelId) || null;
    const activeModel = activeChoice
      ? { value: activeChoice.id, name: activeChoice.name }
      : (modelOpt?.options || []).find((o) => o.value === currentModelId) || null;
    const currentEffort = thinkOpt ? thinkOpt.currentValue : "";
    let effortOptions;
    if (activeChoice) {
      effortOptions = activeChoice.variants.map((v) => ({
        value: v,
        name: String(v).charAt(0).toUpperCase() + String(v).slice(1),
      }));
    } else {
      effortOptions = (thinkOpt?.options || []).map((o) => ({ value: o.value, name: o.name }));
      if (!effortOptions.length && currentEffort) {
        effortOptions.push({
          value: currentEffort,
          name: String(currentEffort).charAt(0).toUpperCase() + String(currentEffort).slice(1),
        });
      }
    }
    const activeThink =
      effortOptions.find((o) => o.value === currentEffort) ||
      (currentEffort && effortOptions.length
        ? {
            value: currentEffort,
            name: String(currentEffort).charAt(0).toUpperCase() + String(currentEffort).slice(1),
          }
        : null);
    const activeMode = modeOptions.find((o) => o.value === effectiveMode) || null;
    return {
      modelOpt,
      thinkOpt,
      modeOptions,
      effectiveMode,
      currentModelId,
      currentEffort,
      modelChoices,
      effortOptions,
      isTurboActive,
      activeModel,
      activeThink,
      activeMode,
    };
  }

  function contextPercent() {
    if (state.usage && typeof state.usage.contextPct === "number") {
      return Math.max(0, Math.min(100, Math.round(state.usage.contextPct)));
    }
    const used = Number(state.usage.used || 0);
    const size = Number(state.usage.size || 0);
    return size > 0 ? Math.min(100, Math.round((used / size) * 100)) : null;
  }

  function renderControls() {
    const c = getSessionControls();
    const modelText = c.activeModel ? c.activeModel.name : "Model";
    els.pillModel.textContent = modelText + (c.activeThink ? ` · ${c.activeThink.name}` : "");
    els.pillMode.textContent = c.isTurboActive
      ? uiLabel("⚡", "Turbo")
      : c.activeMode
      ? c.activeMode.name
      : c.effectiveMode;
    els.pillMode.classList.toggle("turbo", c.isTurboActive);
    updateSettingsRowMeta();
    if (state.settings.page === "session" || state.settings.page === "index") renderSettings();
  }

  function updateSettingsRowMeta() {
    if (!els.settingsRowMeta) return;
    const c = getSessionControls();
    const model = c.activeModel ? c.activeModel.name.replace(/\s*\(.*\)$/, "") : "";
    const mode = c.isTurboActive ? "Turbo" : c.activeMode ? c.activeMode.name : "";
    els.settingsRowMeta.textContent = [model, mode].filter(Boolean).join(" · ");
  }

  function setSessionModel(value) {
    sendWS({ type: "set_config", configId: "model", value });
  }

  function setSessionEffort(value) {
    sendWS({ type: "set_config", configId: "thought_level", value });
  }

  function setSessionMode(chosen) {
    if (chosen === "turbo" && !state.turboMode) {
      showToast("Switching to Turbo…");
    } else if (state.turboMode && chosen !== "plan" && chosen !== "turbo") {
      showToast("Switching out of Turbo…");
    }
    sendWS({ type: "set_mode", modeId: chosen });
  }

  function chooseModelVariant(modelId, variant) {
    const choice = getModelChoices().find((m) => m.id === modelId);
    const v = variant && choice && choice.variants.includes(variant) ? variant : "";
    if (variant && !v) {
      showToast("That effort is not available for this model");
      return;
    }
    if (!isModelChoiceAllowed(modelId, v)) {
      showToast("That model or effort is not allowed for your account");
      return;
    }
    setSessionModel(modelId);
    if (v) setSessionEffort(v);
    closeInfoModal();
  }

  function chooseModel(modelId) {
    const choice = getModelChoices().find((m) => m.id === modelId);
    if (!choice) {
      showToast("That model is not available");
      return;
    }
    const c = getSessionControls();
    let variant = "";
    if (choice.variants.length) {
      variant = choice.variants.includes(c.currentEffort) ? c.currentEffort : choice.variants[0];
    }
    chooseModelVariant(modelId, variant);
  }

  function openModelPicker() {
    const c = getSessionControls();
    const choices = c.modelChoices;
    const wrap = document.createElement("div");
    wrap.className = "usage-modal-content model-picker";
    if (!choices.length) {
      const empty = document.createElement("p");
      empty.className = "modal-muted";
      empty.textContent = "No models are available for this account yet.";
      wrap.appendChild(empty);
      openInfoModal("Choose model", wrap);
      return;
    }
    const providerNames = [];
    choices.forEach((m) => {
      if (!providerNames.includes(m.providerName)) providerNames.push(m.providerName);
    });
    providerNames.forEach((providerName) => {
      const grp = document.createElement("div");
      grp.className = "usage-group";
      const title = document.createElement("div");
      title.className = "usage-group-title";
      title.textContent = providerName;
      grp.appendChild(title);
      choices
        .filter((m) => m.providerName === providerName)
        .forEach((m) => {
          const row = document.createElement("div");
          row.className = "model-choice";
          const modelBtn = document.createElement("button");
          modelBtn.type = "button";
          modelBtn.className =
            "secondary-btn compact model-choice-btn" + (m.id === c.currentModelId ? " active" : "");
          modelBtn.textContent = m.name;
          modelBtn.addEventListener("click", () => chooseModel(m.id));
          row.appendChild(modelBtn);
          if (m.variants.length) {
            const chips = document.createElement("div");
            chips.className = "effort-chips";
            m.variants.forEach((v) => {
              const chip = document.createElement("button");
              chip.type = "button";
              chip.className =
                "meta-pill effort-chip" +
                (m.id === c.currentModelId && v === c.currentEffort ? " active" : "");
              chip.textContent = String(v).charAt(0).toUpperCase() + String(v).slice(1);
              chip.addEventListener("click", () => chooseModelVariant(m.id, v));
              chips.appendChild(chip);
            });
            row.appendChild(chips);
          }
          grp.appendChild(row);
        });
      wrap.appendChild(grp);
    });
    openInfoModal("Choose model", wrap);
  }

  function openChatRules() {
    if (state.isAdmin === false) {
      showToast("Administrator access is required for chat rules.");
      return;
    }
    const current = state.chatRules || {};
    const wrap = document.createElement("div");
    wrap.className = "usage-modal-content";
    const effects = [
      { value: "ask", label: "Ask" },
      { value: "allow", label: "Allow" },
      { value: "deny", label: "Deny" },
    ];
    function addRuleRow(titleText, key, currentValue) {
      const row = document.createElement("div");
      row.className = "usage-group";
      const title = document.createElement("div");
      title.className = "usage-group-title";
      title.textContent = titleText;
      row.appendChild(title);
      if (!currentValue) {
        const note = document.createElement("p");
        note.className = "modal-muted";
        note.textContent = "using mode default";
        row.appendChild(note);
      }
      const seg = document.createElement("div");
      seg.className = "effort-chips";
      effects.forEach((effect) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "meta-pill effort-chip" + (currentValue === effect.value ? " active" : "");
        btn.textContent = effect.label;
        btn.addEventListener("click", () => {
          const edits = key === "edits" ? effect.value : current.edits || null;
          const shell = key === "shell" ? effect.value : current.shell || null;
          sendWS({ type: "set_chat_rules", edits, shell });
          closeInfoModal();
        });
        seg.appendChild(btn);
      });
      row.appendChild(seg);
      if (currentValue) {
        const clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.className = "secondary-btn compact";
        clearBtn.textContent = "Use mode default";
        clearBtn.addEventListener("click", () => {
          const edits = key === "edits" ? null : current.edits || null;
          const shell = key === "shell" ? null : current.shell || null;
          sendWS({ type: "set_chat_rules", edits, shell });
          closeInfoModal();
        });
        row.appendChild(clearBtn);
      }
      wrap.appendChild(row);
    }
    addRuleRow("Edits", "edits", current.edits || null);
    addRuleRow("Commands (shell)", "shell", current.shell || null);
    const note = document.createElement("p");
    note.className = "modal-muted";
    note.textContent = "Applies to this chat only; other rules are unchanged.";
    wrap.appendChild(note);
    openInfoModal("Chat rules", wrap);
  }

  function renderUsage() {
    if (els.pillContext) {
      const pct = contextPercent();
      const used = Number(state.usage.used || 0);
      const size = Number(state.usage.size || 0);
      if (pct !== null && (size > 0 || typeof state.usage.contextPct === "number")) {
        els.pillContext.textContent = `ctx ${pct}%`;
        els.pillContext.title =
          size > 0
            ? `Context: ${used.toLocaleString()} / ${size.toLocaleString()} tokens (${pct}%) — tap for /usage`
            : `Context: ${pct}% — tap for /usage`;
        els.pillContext.classList.remove("hidden");
        els.pillContext.classList.toggle("warn", pct >= 60 && pct < 85);
        els.pillContext.classList.toggle("danger", pct >= 85);
      } else {
        els.pillContext.classList.add("hidden");
        els.pillContext.classList.remove("warn", "danger");
      }
    }
    updateSettingsRowMeta();
    if (state.settings.page === "session" || state.settings.page === "index") renderSettings();
  }

  function formatCompactNum(n) {
    if (n >= 1000000) return (n / 1000000).toFixed(1) + "M";
    if (n >= 1000) return Math.round(n / 1000) + "k";
    return String(n);
  }

  function updateBackgroundRunningBadge() {
    const bgWaiting = state.waitingSessionIds.filter((id) => id && id !== state.sessionId).length;
    const bgRunning = state.runningSessionIds.filter((id) => id && id !== state.sessionId).length;
    const bgUnread = state.unreadSessionIds.filter((id) => id && id !== state.sessionId).length;
    els.btnOpenDrawer.classList.toggle("has-bg-waiting", bgWaiting > 0);
    els.btnOpenDrawer.classList.toggle("has-bg-running", bgWaiting === 0 && bgRunning > 0);
    els.btnOpenDrawer.classList.toggle("has-bg-ready", bgWaiting === 0 && bgRunning === 0 && bgUnread > 0);
    if (bgWaiting > 0) {
      els.btnOpenDrawer.title = `${bgWaiting} conversation(s) waiting for input`;
    } else if (bgRunning > 0) {
      els.btnOpenDrawer.title = `${bgRunning} conversation(s) working in background`;
    } else if (bgUnread > 0) {
      els.btnOpenDrawer.title = `${bgUnread} conversation(s) have a reply ready`;
    } else {
      els.btnOpenDrawer.title = "Open menu";
    }
  }

  function renderSessions() {
    const q = (els.sessionSearch.value || "").trim().toLowerCase();
    const filtered = state.sessions.filter((s) => {
      if (!q) return true;
      return (s.title || "").toLowerCase().includes(q) || (s.sessionId || "").toLowerCase().includes(q);
    });

    els.sessionsList.innerHTML = "";
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "sessions-empty";
      empty.textContent = q ? "No matching threads" : "No saved conversations yet";
      els.sessionsList.appendChild(empty);
      return;
    }

    filtered.forEach((s) => {
      const isLoadingTarget = state.loadingSessionId === s.sessionId;
      const isActive = state.loadingSessionId ? isLoadingTarget : s.sessionId === state.sessionId;
      const isPinned = Boolean(s.pinned);
      const isWaiting = state.waitingSessionIds.includes(s.sessionId);
      const isRunningBg = state.runningSessionIds.includes(s.sessionId);
      const isUnread = state.unreadSessionIds.includes(s.sessionId);
      const isMenuOpen = state.openSessionMenuId === s.sessionId;
      const isRenaming = state.renamingSessionId === s.sessionId;
      const isConfirming = state.confirmDeleteSessionId === s.sessionId;
      const isDeleting = state.deletingSessionId === s.sessionId;

      const row = document.createElement("div");
      row.className =
        "session-item" +
        (isActive || isLoadingTarget ? " active" : "") +
        (isPinned ? " pinned" : "") +
        (isWaiting ? " waiting" : isRunningBg ? " running" : isUnread ? " ready" : "") +
        (isConfirming ? " confirming" : "") +
        (isDeleting ? " deleting" : "");

      const topRow = document.createElement("div");
      topRow.className = "session-item-top";

      const mainBtn = document.createElement("button");
      mainBtn.type = "button";
      mainBtn.className = "session-item-main";
      mainBtn.disabled = isDeleting;
      const title = document.createElement("div");
      title.className = "session-item-title";
      if (isPinned) {
        const pinIcon = document.createElement("span");
        pinIcon.className = "session-pin-icon";
        if (activeUiTheme().emoji) {
          pinIcon.textContent = "📌";
        } else {
          pinIcon.innerHTML =
            '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5M9 3h6l-1 6 3 3H7l3-3-1-6Z"/></svg>';
          pinIcon.setAttribute("aria-label", "Pinned");
        }
        pinIcon.title = "Pinned";
        title.appendChild(pinIcon);
      }
      const titleText = document.createElement("span");
      titleText.className = "session-item-title-text";
      titleText.textContent = s.title || "Untitled conversation";
      title.appendChild(titleText);

      const meta = document.createElement("div");
      meta.className = "session-item-meta";
      if (isLoadingTarget) {
        const pill = document.createElement("span");
        pill.className = "session-status-pill working";
        const dot = document.createElement("span");
        dot.className = "session-status-dot working";
        pill.append(dot, document.createTextNode("Loading"));
        meta.appendChild(pill);
      } else if (isWaiting) {
        const pill = document.createElement("span");
        pill.className = "session-status-pill waiting";
        const dot = document.createElement("span");
        dot.className = "session-status-dot waiting";
        pill.append(dot, document.createTextNode("Needs input"));
        meta.appendChild(pill);
      } else if (isRunningBg) {
        const pill = document.createElement("span");
        pill.className = "session-status-pill working";
        const dot = document.createElement("span");
        dot.className = "session-status-dot working";
        pill.append(dot, document.createTextNode("Working"));
        meta.appendChild(pill);
      } else if (isUnread) {
        const pill = document.createElement("span");
        pill.className = "session-status-pill ready";
        const dot = document.createElement("span");
        dot.className = "session-status-dot ready";
        pill.append(dot, document.createTextNode("Ready"));
        meta.appendChild(pill);
      }
      const timeSpan = document.createElement("span");
      timeSpan.textContent = formatRelativeTime(s.updatedAt);
      meta.appendChild(timeSpan);
      mainBtn.appendChild(title);
      mainBtn.appendChild(meta);
      mainBtn.addEventListener("click", () => {
        if (isDeleting || isRenaming) return;
        closeDrawer();
        showChatView();
        if (s.sessionId === state.sessionId && !state.loadingSessionId) return;
        if (s.sessionId === state.loadingSessionId) return;
        if (sendWS({ type: "load_session", sessionId: s.sessionId, title: s.title })) {
          setSessionLoading(s.sessionId, s.title || "Conversation");
        }
      });

      const actions = document.createElement("div");
      actions.className = "session-item-actions";

      if (isDeleting) {
        const lbl = document.createElement("span");
        lbl.className = "session-deleting-label";
        lbl.textContent = "Deleting…";
        actions.appendChild(lbl);
      } else {
        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "session-more-btn" + (isMenuOpen || isRenaming || isConfirming ? " open" : "");
        moreBtn.title = "Conversation options";
        moreBtn.setAttribute("aria-label", `Options for ${s.title || "conversation"}`);
        moreBtn.innerHTML =
          '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><circle cx="12" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="19" r="2"/></svg>';
        moreBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          const wasOpen = isMenuOpen || isRenaming || isConfirming;
          clearSessionRowStates();
          if (!wasOpen) {
            state.openSessionMenuId = s.sessionId;
          }
          renderSessions();
        });
        actions.appendChild(moreBtn);
      }

      topRow.append(mainBtn, actions);
      row.appendChild(topRow);

      if (isRenaming) {
        const renameRow = document.createElement("div");
        renameRow.className = "session-rename-row";

        const input = document.createElement("input");
        input.type = "text";
        input.className = "session-rename-input";
        input.value = s.title || "";
        input.placeholder = "Conversation title (blank = reset)";
        input.maxLength = 120;

        const saveRename = () => {
          const val = input.value.trim();
          clearSessionRowStates();
          renderSessions();
          sendWS({ type: "rename_session", sessionId: s.sessionId, title: val });
        };

        input.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter") {
            ev.preventDefault();
            ev.stopPropagation();
            saveRename();
          } else if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            clearSessionRowStates();
            renderSessions();
          }
        });

        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = "session-save-btn";
        saveBtn.textContent = "Save";
        saveBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          saveRename();
        });

        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "session-cancel-btn";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          renderSessions();
        });

        renameRow.append(input, saveBtn, cancelBtn);
        row.appendChild(renameRow);
        setTimeout(() => {
          input.focus();
          input.select();
        }, 0);
      } else if (isConfirming) {
        const confirmBar = document.createElement("div");
        confirmBar.className = "session-menu-bar";

        const confirmBtn = document.createElement("button");
        confirmBtn.type = "button";
        confirmBtn.className = "session-confirm-btn";
        confirmBtn.textContent = "Confirm Delete";
        confirmBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          state.deletingSessionId = s.sessionId;
          renderSessions();
          sendWS({ type: "delete_session", sessionId: s.sessionId });
        });

        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "session-cancel-btn";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          renderSessions();
        });

        confirmBar.append(confirmBtn, cancelBtn);
        row.appendChild(confirmBar);
      } else if (isMenuOpen) {
        const menuBar = document.createElement("div");
        menuBar.className = "session-menu-bar";

        const pinBtn = document.createElement("button");
        pinBtn.type = "button";
        pinBtn.className = "session-menu-btn";
        pinBtn.textContent = isPinned ? "Unpin" : uiLabel("📌", "Pin");
        pinBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          renderSessions();
          sendWS({ type: "pin_session", sessionId: s.sessionId, pinned: !isPinned });
        });

        const renameBtn = document.createElement("button");
        renameBtn.type = "button";
        renameBtn.className = "session-menu-btn";
        renameBtn.textContent = uiLabel("✏️", "Rename");
        renameBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          state.renamingSessionId = s.sessionId;
          renderSessions();
        });

        const forkBtn = document.createElement("button");
        forkBtn.type = "button";
        forkBtn.className = "session-menu-btn";
        forkBtn.textContent = uiLabel("⑂", "Fork");
        forkBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          closeDrawer();
          showChatView();
          setSessionLoading(s.sessionId, "Forking conversation…");
          sendWS({ type: "fork_session", sessionId: s.sessionId });
        });

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "session-menu-btn danger";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          clearSessionRowStates();
          state.confirmDeleteSessionId = s.sessionId;
          state.confirmDeleteTimer = setTimeout(() => {
            if (state.confirmDeleteSessionId === s.sessionId) {
              clearDeleteConfirm();
              renderSessions();
            }
          }, 6000);
          renderSessions();
        });

        menuBar.append(pinBtn, renameBtn, forkBtn, delBtn);
        row.appendChild(menuBar);
      }

      els.sessionsList.appendChild(row);
    });
  }

  els.sessionSearch.addEventListener("input", renderSessions);
  els.btnRefreshSessions.addEventListener("click", () => sendWS({ type: "list_sessions" }));

  function startNewChat() {
    closeDrawer();
    showChatView();
    if (state.loadingSessionId) {
      setSessionLoading(null);
    }
    sendWS({ type: "new_session" });
  }
  els.btnNewChat.addEventListener("click", startNewChat);
  els.btnTopNew.addEventListener("click", startNewChat);

  function formatMessageTimestamp(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    const now = new Date();
    const sameYear = d.getFullYear() === now.getFullYear();
    const sameDay = sameYear && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
    const timeStr = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    let label = timeStr;
    if (!sameDay) {
      const dateStr = d.toLocaleDateString(
        [],
        sameYear ? { month: "short", day: "numeric" } : { year: "numeric", month: "short", day: "numeric" }
      );
      label = `${dateStr}, ${timeStr}`;
    }
    return { label, full: d.toLocaleString() };
  }

  function createMessageTimeEl(iso) {
    const formatted = formatMessageTimestamp(iso);
    if (!formatted) return null;
    const timeEl = document.createElement("time");
    timeEl.className = "msg-time";
    timeEl.setAttribute("datetime", String(iso));
    timeEl.title = formatted.full;
    timeEl.textContent = formatted.label;
    return timeEl;
  }

  function formatRelativeTime(iso) {
    if (!iso) return "";
    const diff = Math.max(0, Date.now() - new Date(iso).getTime());
    const mins = Math.floor(diff / 60000);
    if (mins < 1) return "Just now";
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.floor(hrs / 24);
    return `${days}d ago`;
  }

  // ========================================================================
  // Timeline & Markdown Rendering
  // ========================================================================

  function renderTimeline() {
    const hasItems = state.timeline.length > 0;
    els.emptyState.classList.toggle("hidden", hasItems);

    // Track which <details> elements were manually opened by the user
    const openKeys = new Set();
    els.timeline.querySelectorAll("details[data-key][open]").forEach((el) => {
      openKeys.add(el.getAttribute("data-key"));
    });

    const frag = document.createDocumentFragment();
    if (state.timelineOffset > 0) {
      const wrap = document.createElement("div");
      wrap.className = "older-history-bar";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "older-history-btn";
      btn.disabled = state.loadingOlderHistory;
      btn.textContent = state.loadingOlderHistory
        ? "Loading earlier messages…"
        : `Load earlier messages (${state.timelineOffset} more)`;
      btn.addEventListener("click", () => {
        if (state.loadingOlderHistory || state.timelineOffset <= 0) return;
        state.loadingOlderHistory = true;
        renderTimeline();
        sendWS({ type: "load_older_history", beforeOffset: state.timelineOffset });
      });
      wrap.appendChild(btn);
      frag.appendChild(wrap);
    }
    for (let idx = 0; idx < state.timeline.length; idx++) {
      const item = state.timeline[idx];

      // Group multi-step operation sequences (including interspersed reasoning thoughts)
      // whenever a contiguous run of thought/tool_call items contains 2+ tool calls.
      if (item.type === "tool_call" || item.type === "thought") {
        let end = idx;
        let toolCount = item.type === "tool_call" ? 1 : 0;
        while (
          end + 1 < state.timeline.length &&
          (state.timeline[end + 1].type === "tool_call" || state.timeline[end + 1].type === "thought")
        ) {
          end += 1;
          if (state.timeline[end].type === "tool_call") toolCount += 1;
        }
        if (toolCount >= 2) {
          const run = state.timeline.slice(idx, end + 1);
          frag.appendChild(renderToolGroup(run, idx, openKeys));
          idx = end;
          continue;
        }
      }

      if (item.type === "tool_call") {
        frag.appendChild(renderToolCard(item, openKeys));
        continue;
      }

      if (item.type === "user") {
        const div = document.createElement("div");
        div.className = "msg-user";
        if (item.text) {
          const body = document.createElement("div");
          body.className = "msg-user-text";
          body.textContent = item.text;
          div.appendChild(body);
        }
        const attList = Array.isArray(item.attachments) && item.attachments.length ? item.attachments : item.images;
        if (attList && attList.length) {
          const badges = document.createElement("div");
          badges.className = "msg-user-images";
          attList.forEach((im) => {
            const b = document.createElement("span");
            b.className = "msg-user-img-badge";
            const k = im.kind || (String(im.mimeType || "").startsWith("image/") ? "image" : "file");
            const ico = k === "pdf" ? "📄" : k === "audio" ? "🎵" : k === "text" ? "📝" : "📎";
            b.textContent = uiLabel(ico, im.name || "attachment");
            badges.appendChild(b);
          });
          div.appendChild(badges);
        }
        const timeEl = createMessageTimeEl(item.timestamp);
        if (timeEl) div.appendChild(timeEl);
        frag.appendChild(div);
      } else if (item.type === "thought") {
        const key = "thought-" + idx;
        const details = document.createElement("details");
        details.className = "thought-card";
        details.dataset.idx = String(idx);
        details.setAttribute("data-key", key);
        if (openKeys.has(key)) details.open = true;

        const sum = document.createElement("summary");
        sum.textContent = uiLabel("💭", "Reasoning");
        const body = document.createElement("div");
        body.className = "thought-body";
        body.textContent = item.text || "";
        details.appendChild(sum);
        details.appendChild(body);
        frag.appendChild(details);
      } else if (item.type === "assistant") {
        const div = document.createElement("div");
        div.className = "msg-assistant";
        div.dataset.idx = String(idx);
        populateAssistantBubble(div, item);
        frag.appendChild(div);
        if (item.messageId && state.openTurnFiles.has(item.messageId)) {
          frag.appendChild(renderTurnFilesCard(item));
        }
      } else if (item.type === "plan") {
        frag.appendChild(renderPlanCard(item));
      } else if (item.type === "compaction") {
        frag.appendChild(renderCompactionCard(item));
      } else if (item.type === "retry") {
        frag.appendChild(renderRetryCard(item));
      }
    }

    const activeAsk = findActiveAskQuestion();
    if (activeAsk) {
      frag.appendChild(renderAskQuestionCard(activeAsk));
    }

    els.timeline.innerHTML = "";
    els.timeline.appendChild(frag);
  }

  function findActiveAskQuestion() {
    if (!state.sessionId || !state.waitingSessionIds.includes(state.sessionId)) {
      return null;
    }
    for (let i = state.timeline.length - 1; i >= 0; i--) {
      const it = state.timeline[i];
      if (it.type === "user") break;
      if (
        it.type === "tool_call" &&
        String(it.name || "").toLowerCase().includes("ask_question") &&
        it.status !== "completed" &&
        it.status !== "failed" &&
        it.args &&
        Array.isArray(it.args.questions) &&
        it.args.questions.length
      ) {
        const formId = String(it.formId || it.args.formId || "").trim();
        if (!formId) continue;
        return { formId, questions: it.args.questions };
      }
    }
    return null;
  }

  function renderAskQuestionCard({ formId, questions }) {
    const card = document.createElement("div");
    card.className = "ask-options-card";
    const singleQuestion = questions.length === 1;
    const answers = {};

    const sendAnswers = (answer) => {
      sendWS({ type: "respond_form", formId, answer });
    };

    const isAnswered = (value) =>
      Array.isArray(value)
        ? value.length > 0
        : value !== undefined && value !== null && String(value).trim().length > 0;

    const sendButton = document.createElement("button");
    sendButton.type = "button";
    sendButton.className = "secondary-btn compact ask-submit-btn";
    sendButton.textContent = "Send answer";
    sendButton.disabled = true;

    const fieldKey = (q, idx) => {
      const k = q && typeof q.key === "string" ? q.key.trim() : "";
      return k || `q${idx}`;
    };

    const collectAnswers = () => {
      const out = {};
      for (let i = 0; i < questions.length; i++) {
        const key = fieldKey(questions[i], i);
        if (!isAnswered(answers[key])) return null;
        out[key] = answers[key];
      }
      return out;
    };
    const updateSendButton = () => {
      sendButton.disabled = !collectAnswers();
    };
    sendButton.addEventListener("click", () => {
      const answer = collectAnswers();
      if (answer) sendAnswers(answer);
    });

    let needsSendButton = false;
    let lastTextInput = null;

    questions.forEach((q, qIdx) => {
      const key = fieldKey(q, qIdx);
      const opts = Array.isArray(q.options) ? q.options : [];
      const isMulti = Boolean(q.is_multi_select);
      const block = document.createElement("div");
      block.className = "ask-question-block";

      const hdr = document.createElement("div");
      hdr.className = "ask-question-label";
      hdr.textContent = singleQuestion
        ? opts.length
          ? "Choose an option:"
          : q.question || "Type your answer:"
        : `Q${qIdx + 1}: ${q.question || (opts.length ? "Choose an option" : "Type your answer")}`;
      block.appendChild(hdr);

      if (opts.length) {
        const btnWrap = document.createElement("div");
        btnWrap.className = "ask-options-list";
        const buttons = [];
        opts.forEach((optText) => {
          const label = String(optText || "");
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className =
            "ask-option-btn" + (label.toLowerCase().startsWith("(recommended)") ? " recommended" : "");
          btn.textContent = label;
          btn.setAttribute("aria-pressed", "false");
          btn.addEventListener("click", () => {
            if (singleQuestion && !isMulti) {
              sendAnswers({ [key]: label });
              return;
            }
            if (isMulti) {
              const current = Array.isArray(answers[key]) ? answers[key].slice() : [];
              const at = current.indexOf(label);
              if (at >= 0) current.splice(at, 1);
              else current.push(label);
              answers[key] = current;
              buttons.forEach((b) => {
                const selected = current.includes(b.dataset.label || "");
                b.classList.toggle("selected", selected);
                b.setAttribute("aria-pressed", selected ? "true" : "false");
              });
            } else {
              answers[key] = label;
              buttons.forEach((b) => {
                const selected = b.dataset.label === label;
                b.classList.toggle("selected", selected);
                b.setAttribute("aria-pressed", selected ? "true" : "false");
              });
            }
            updateSendButton();
          });
          btn.dataset.label = label;
          buttons.push(btn);
          btnWrap.appendChild(btn);
        });
        block.appendChild(btnWrap);
        needsSendButton = true;
      } else {
        needsSendButton = true;
        const input = document.createElement("input");
        input.type = "text";
        input.className = "ask-free-input";
        input.placeholder = q.question || "Type your answer";
        input.setAttribute("aria-label", q.question || `Answer question ${qIdx + 1}`);
        input.addEventListener("input", () => {
          answers[key] = input.value;
          updateSendButton();
        });
        input.addEventListener("keydown", (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            const answer = collectAnswers();
            if (answer) sendAnswers(answer);
          }
        });
        block.appendChild(input);
        lastTextInput = input;
      }
      card.appendChild(block);
    });

    if (needsSendButton) {
      card.appendChild(sendButton);
      if (lastTextInput && singleQuestion) lastTextInput.focus();
    }
    return card;
  }

  function renderToolGroup(items, baseIdx, openKeys) {
    const toolItems = items.filter((it) => it.type === "tool_call");
    const firstTool = toolItems[0] || items[0];
    const key = "tool-group-" + (firstTool.toolCallId || firstTool.title || baseIdx);
    const details = document.createElement("details");
    details.className = "tool-group";
    details.setAttribute("data-key", key);
    if (openKeys.has(key)) details.open = true;

    const hasFailed = toolItems.some((tc) => tc.status === "failed");
    const activeItem = [...toolItems].reverse().find(
      (tc) => tc.status === "in_progress" || tc.status === "pending"
    );
    const completedCount = toolItems.filter((tc) => tc.status === "completed").length;
    const aggStatus = activeItem ? "in_progress" : hasFailed ? "failed" : "completed";

    const sum = document.createElement("summary");
    const dot = document.createElement("span");
    dot.className = "tool-status-dot " + aggStatus;

    const title = document.createElement("span");
    title.className = "tool-title";
    if (activeItem) {
      title.textContent = summarizeToolTitle(activeItem);
    } else {
      const names = [];
      toolItems.forEach((tc) => {
        const label = tc.name || tc.kind || "tool";
        if (!names.includes(label)) names.push(label);
      });
      const preview = names.slice(0, 3).join(", ") + (names.length > 3 ? "…" : "");
      title.textContent = preview
        ? `${toolItems.length} operations · ${preview}`
        : `${toolItems.length} operations`;
    }

    const badge = document.createElement("span");
    badge.className = "tool-badge";
    badge.textContent = activeItem
      ? `${completedCount}/${toolItems.length} ops`
      : `${toolItems.length} ops`;

    const chev = document.createElement("span");
    chev.className = "tool-group-chevron";
    chev.textContent = "▸";

    sum.append(dot, title, badge, chev);
    details.appendChild(sum);

    const list = document.createElement("div");
    list.className = "tool-group-list";
    items.forEach((entry, offset) => {
      if (entry.type === "tool_call") {
        list.appendChild(renderToolCard(entry, openKeys));
      } else if (entry.type === "thought") {
        const tKey = "thought-" + (baseIdx + offset);
        const tDetails = document.createElement("details");
        tDetails.className = "thought-card";
        tDetails.setAttribute("data-key", tKey);
        if (openKeys.has(tKey)) tDetails.open = true;
        const tSum = document.createElement("summary");
        tSum.textContent = uiLabel("💭", "Reasoning");
        const tBody = document.createElement("div");
        tBody.className = "thought-body";
        tBody.textContent = entry.text || "";
        tDetails.append(tSum, tBody);
        list.appendChild(tDetails);
      }
    });
    details.appendChild(list);
    return details;
  }

  function renderToolCard(tc, openKeys) {
    const key = "tool-" + (tc.toolCallId || tc.title);
    const details = document.createElement("details");
    details.className = "tool-card";
    details.setAttribute("data-key", key);
    if (openKeys.has(key)) details.open = true;

    const sum = document.createElement("summary");
    const dot = document.createElement("span");
    dot.className = "tool-status-dot " + (tc.status || "in_progress");
    const title = document.createElement("span");
    title.className = "tool-title";
    title.textContent = summarizeToolTitle(tc);
    const badge = document.createElement("span");
    badge.className = "tool-badge";
    badge.textContent = tc.name || tc.kind || "tool";
    sum.append(dot, title, badge);
    details.appendChild(sum);

    const body = document.createElement("div");
    body.className = "tool-body";

    const inlineDiff = /^(edit|write|patch)$/i.test(String(tc.name || "")) ? tc.diff : "";
    if (inlineDiff) {
      const diffDetails = document.createElement("details");
      diffDetails.className = "tool-card inline-diff";
      const dSum = document.createElement("summary");
      const dTitle = document.createElement("span");
      dTitle.className = "tool-title";
      dTitle.textContent = toolFilePath(tc) || "Diff";
      const dBadge = document.createElement("span");
      dBadge.className = "tool-badge";
      dBadge.textContent = diffStatsLabel(inlineDiff);
      dSum.append(dTitle, dBadge);
      diffDetails.appendChild(dSum);
      const dBody = document.createElement("div");
      dBody.className = "tool-body";
      const dView = document.createElement("div");
      dView.className = "diff-view";
      appendPatchLines(dView, inlineDiff);
      dBody.appendChild(dView);
      diffDetails.appendChild(dBody);
      body.appendChild(diffDetails);
      details.appendChild(body);
      return details;
    }

    if (tc.args && Object.keys(tc.args).length) {
      const pre = document.createElement("pre");
      pre.className = "tool-pre";
      pre.textContent =
        typeof tc.args === "string" ? tc.args : JSON.stringify(tc.args, null, 2);
      body.appendChild(pre);
    }

    // Render ACP content blocks (diffs or text)
    if (Array.isArray(tc.content)) {
      tc.content.forEach((c) => {
        if (c && c.type === "diff") {
          body.appendChild(renderDiffBlock(c));
        } else if (c && c.type === "content" && c.content && c.content.text) {
          const pre = document.createElement("pre");
          pre.className = "tool-pre";
          pre.textContent = c.content.text;
          body.appendChild(pre);
        }
      });
    }

    if (tc.rawOutput !== undefined && tc.rawOutput !== null) {
      const pre = document.createElement("pre");
      pre.className = "tool-pre";
      pre.textContent =
        typeof tc.rawOutput === "string" ? tc.rawOutput : JSON.stringify(tc.rawOutput, null, 2);
      body.appendChild(pre);
    }

    details.appendChild(body);
    return details;
  }

  function toolFilePath(tc) {
    const args = tc && tc.args && typeof tc.args === "object" ? tc.args : {};
    return tc.filePath || tc.file_path || tc.path || args.filePath || args.file_path || args.path || args.Path || "";
  }

  function summarizeToolTitle(tc) {
    if (tc.title && tc.title !== tc.name) return tc.title;
    const args = tc.args || {};
    if (args.CommandLine) return args.CommandLine;
    if (args.Path) return `${tc.name || "file"}: ${args.Path}`;
    const path = toolFilePath(tc);
    if (path && /^(edit|write|patch|read)$/i.test(String(tc.name || ""))) {
      return `${tc.name || "file"}: ${path}`;
    }
    if (args.toolSummary) return args.toolSummary;
    return tc.title || tc.name || "Running tool…";
  }

  function appendPatchLines(container, patch, maxLines = 400) {
    const lines = String(patch || "").split("\n");
    const shown = lines.slice(0, maxLines);
    shown.forEach((ln) => {
      const div = document.createElement("div");
      let cls = "diff-line";
      if (ln.startsWith("+") && !ln.startsWith("+++")) cls += " add";
      else if (ln.startsWith("-") && !ln.startsWith("---")) cls += " del";
      else if (ln.startsWith("@@") || ln.startsWith("diff ") || ln.startsWith("index ")) cls += " meta";
      div.className = cls;
      div.textContent = ln;
      container.appendChild(div);
    });
    if (lines.length > maxLines) {
      const more = document.createElement("div");
      more.className = "diff-line meta";
      more.textContent = `… ${lines.length - maxLines} more lines`;
      container.appendChild(more);
    }
  }

  function diffStatsLabel(patch) {
    let add = 0;
    let del = 0;
    String(patch || "")
      .split("\n")
      .forEach((ln) => {
        if (ln.startsWith("+") && !ln.startsWith("+++")) add += 1;
        else if (ln.startsWith("-") && !ln.startsWith("---")) del += 1;
      });
    return `+${add} −${del}`;
  }

  function renderDiffBlock(diff) {
    const wrap = document.createElement("div");
    wrap.className = "diff-view";
    const hdr = document.createElement("div");
    hdr.className = "diff-file";
    hdr.textContent = diff.path || "File diff";
    wrap.appendChild(hdr);

    const oldLines = (diff.oldText || "").split("\n");
    const newLines = (diff.newText || "").split("\n");
    if (diff.oldText) {
      oldLines.slice(0, 40).forEach((ln) => {
        const div = document.createElement("div");
        div.className = "diff-line del";
        div.textContent = "- " + ln;
        wrap.appendChild(div);
      });
    }
    if (diff.newText) {
      newLines.slice(0, 40).forEach((ln) => {
        const div = document.createElement("div");
        div.className = "diff-line add";
        div.textContent = "+ " + ln;
        wrap.appendChild(div);
      });
    }
    return wrap;
  }

  function renderTurnFilesCard(item) {
    const messageId = item.messageId;
    const files = state.turnDiffs[messageId];
    const details = document.createElement("details");
    details.className = "tool-card turn-files-card";
    details.setAttribute("data-key", "turn-files-" + messageId);
    details.open = true;
    details.addEventListener("toggle", () => {
      if (!details.open) {
        state.openTurnFiles.delete(messageId);
      }
    });

    const sum = document.createElement("summary");
    const title = document.createElement("span");
    title.className = "tool-title";
    title.textContent = Array.isArray(files) ? `Changed files (${files.length})` : "Changed files";
    const badge = document.createElement("span");
    badge.className = "tool-badge";
    badge.textContent = Array.isArray(files)
      ? `${files.length} file${files.length === 1 ? "" : "s"}`
      : state.diffLoading[messageId]
      ? "Loading…"
      : "Not loaded";
    sum.append(title, badge);
    details.appendChild(sum);

    const body = document.createElement("div");
    body.className = "tool-body";
    if (!Array.isArray(files)) {
      const p = document.createElement("p");
      p.className = "modal-muted";
      p.textContent = state.diffLoading[messageId]
        ? "Loading changed files…"
        : "Changed files have not been loaded for this turn.";
      body.appendChild(p);
    } else if (!files.length) {
      const p = document.createElement("p");
      p.className = "modal-muted";
      p.textContent = "No files changed in this turn.";
      body.appendChild(p);
    } else {
      files.forEach((f) => {
        const fileInfo = f || {};
        const head = document.createElement("div");
        head.className = "diff-file";
        const stats = [];
        if (fileInfo.additions !== undefined && fileInfo.additions !== null) stats.push(`+${fileInfo.additions}`);
        if (fileInfo.deletions !== undefined && fileInfo.deletions !== null) stats.push(`−${fileInfo.deletions}`);
        head.textContent = [fileInfo.file || "file", stats.join(" "), fileInfo.status || ""]
          .filter(Boolean)
          .join(" · ");
        body.appendChild(head);
        const view = document.createElement("div");
        view.className = "diff-view";
        appendPatchLines(view, fileInfo.patch || fileInfo.diff || "");
        body.appendChild(view);
      });
    }
    details.appendChild(body);
    return details;
  }

  function renderCompactionCard(item) {
    const inProgress = item.state === "started" || item.state === "in_progress" || item.status === "in_progress";
    const failed = item.state === "failed" || item.status === "failed";
    const card = document.createElement("div");
    card.className = "plan-card compaction-card";
    const header = document.createElement("div");
    header.className = "plan-card-header";
    const title = document.createElement("span");
    title.className = "plan-card-title";
    title.textContent = failed ? "Compaction failed" : inProgress ? "Compacting context…" : "Context compacted";
    const count = document.createElement("span");
    count.className = "plan-card-count" + (failed || inProgress ? "" : " done");
    count.textContent = failed ? "✕" : inProgress ? "…" : "✓";
    header.append(title, count);
    card.appendChild(header);
    const note = item.message || item.summary || item.text || item.detail || "";
    if (note) {
      const p = document.createElement("div");
      p.className = "usage-bucket-note";
      p.textContent = note;
      card.appendChild(p);
    }
    return card;
  }

  function renderRetryCard(item) {
    const card = document.createElement("div");
    card.className = "plan-card retry-card";
    const header = document.createElement("div");
    header.className = "plan-card-header";
    const title = document.createElement("span");
    title.className = "plan-card-title";
    title.textContent = "Retrying request";
    const count = document.createElement("span");
    count.className = "plan-card-count";
    count.textContent = item.attempt ? `Attempt ${item.attempt}` : "Retry";
    header.append(title, count);
    card.appendChild(header);
    const parts = [];
    if (item.message) parts.push(item.message);
    if (item.at) parts.push(`Next try at ${new Date(item.at).toLocaleTimeString()}`);
    if (parts.length) {
      const p = document.createElement("div");
      p.className = "usage-bucket-note";
      p.textContent = parts.join(" · ");
      card.appendChild(p);
    }
    return card;
  }

  function renderPlanCard(plan) {
    const entries = Array.isArray(plan.entries) ? plan.entries : [];
    const total = entries.length;
    const doneCount = entries.filter(
      (e) => e.status === "completed" || e.status === "done" || e.status === "skipped"
    ).length;
    const allDone = total > 0 && doneCount === total && !entries.some((e) => e.status === "failed");

    const card = document.createElement("div");
    card.className = "plan-card" + (allDone ? " all-done" : "");

    const header = document.createElement("div");
    header.className = "plan-card-header";
    const title = document.createElement("span");
    title.className = "plan-card-title";
    title.textContent = "Steps";
    const count = document.createElement("span");
    count.className = "plan-card-count" + (allDone ? " done" : "");
    count.textContent = allDone ? `${doneCount}/${total} ✓` : `${doneCount}/${total}`;
    header.append(title, count);
    card.appendChild(header);

    if (total > 0) {
      const bar = document.createElement("div");
      bar.className = "plan-progress-bar";
      const fill = document.createElement("div");
      fill.className = "plan-progress-fill" + (allDone ? " done" : "");
      fill.style.width = `${Math.round((doneCount / total) * 100)}%`;
      bar.appendChild(fill);
      card.appendChild(bar);
    }

    const list = document.createElement("div");
    list.className = "plan-list";
    entries.forEach((e) => {
      const st = (e.status || "pending").toLowerCase();
      const norm = st === "done" ? "completed" : st;
      const row = document.createElement("div");
      row.className = "plan-item status-" + norm;

      const icon = document.createElement("span");
      icon.className = "plan-item-icon";
      if (norm === "completed") {
        icon.textContent = "✓";
      } else if (norm === "in_progress") {
        icon.textContent = "●";
      } else if (norm === "failed") {
        icon.textContent = "✕";
      } else if (norm === "skipped") {
        icon.textContent = "—";
      } else {
        icon.textContent = "○";
      }

      const text = document.createElement("span");
      text.className = "plan-item-text";
      text.textContent = e.content || e.title || "";

      row.append(icon, text);
      list.appendChild(row);
    });
    card.appendChild(list);
    return card;
  }

  function renderPermissions() {
    els.permissionsSlot.innerHTML = "";
    state.pendingPermissions.forEach((perm) => {
      const card = document.createElement("div");
      card.className = "perm-card";

      const hdr = document.createElement("div");
      hdr.className = "perm-header";
      hdr.textContent = uiLabel("⚠️", "Approval Required");
      card.appendChild(hdr);

      const tc = perm.toolCall || {};
      const detail = document.createElement("div");
      detail.className = "perm-detail";
      detail.textContent = summarizeToolTitle(tc);
      card.appendChild(detail);

      if (tc.rawInput || tc.args) {
        const pre = document.createElement("pre");
        pre.className = "tool-pre";
        const raw = tc.rawInput || tc.args;
        pre.textContent = typeof raw === "string" ? raw : JSON.stringify(raw, null, 2);
        card.appendChild(pre);
      }

      const actions = document.createElement("div");
      actions.className = "perm-actions";

      const opts = perm.options || [];
      if (opts.length) {
        opts.forEach((opt) => {
          const btn = document.createElement("button");
          const kind = opt.kind || "";
          btn.className =
            "perm-btn " +
            (kind.includes("reject")
              ? "reject"
              : kind.includes("always")
              ? "allow-always"
              : "allow");
          btn.textContent = opt.name || opt.optionId;
          btn.addEventListener("click", () => {
            sendWS({
              type: "permission_response",
              requestId: perm.requestId,
              optionId: opt.optionId,
            });
          });
          actions.appendChild(btn);
        });
      } else {
        const cancelBtn = document.createElement("button");
        cancelBtn.className = "perm-btn reject";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", () => {
          sendWS({
            type: "permission_response",
            requestId: perm.requestId,
            cancelled: true,
          });
        });
        actions.appendChild(cancelBtn);
      }

      card.appendChild(actions);
      els.permissionsSlot.appendChild(card);
    });
  }

  function formatDurationSec(secs) {
    const s = Math.max(0, Math.round(secs));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    const rem = s % 60;
    if (m < 60) return rem > 0 ? `${m}m ${rem}s` : `${m}m`;
    const h = Math.floor(m / 60);
    return `${h}h ${m % 60}m`;
  }

  function renderBackgroundActivities() {
    if (!els.bgActivitySlot) return;
    const items = state.isRunning ? state.backgroundActivities || [] : [];
    els.bgActivitySlot.innerHTML = "";
    els.bgActivitySlot.classList.toggle("hidden", items.length === 0);

    if (items.length === 0) {
      if (state.bgTickTimer) {
        clearInterval(state.bgTickTimer);
        state.bgTickTimer = null;
      }
      return;
    }

    const nowSec = Date.now() / 1000;
    items.forEach((act) => {
      const pill = document.createElement("div");
      pill.className = "bg-activity-pill kind-" + (act.kind || "task");

      const icon = document.createElement("span");
      icon.className = "bg-activity-icon";
      const bgIcon = BG_ACTIVITY_ICONS[act.kind] || BG_ACTIVITY_ICONS.task;
      icon.textContent = activeUiTheme().emoji ? bgIcon.emoji : bgIcon.text;

      const lbl = document.createElement("span");
      lbl.className = "bg-activity-label";
      lbl.textContent =
        act.label ||
        (act.kind === "compaction"
          ? "Compacting context"
          : act.kind === "retry"
          ? "Retrying"
          : "Background task");

      const meta = document.createElement("span");
      meta.className = "bg-activity-meta";
      if (act.fireAt) {
        const rem = act.fireAt - nowSec;
        meta.textContent = rem > 0.5 ? `${formatDurationSec(rem)} left` : "waking…";
      } else if (act.startedAt) {
        meta.textContent = formatDurationSec(nowSec - act.startedAt);
      }

      pill.append(icon, lbl, meta);
      els.bgActivitySlot.appendChild(pill);
    });

    if (!state.bgTickTimer) {
      state.bgTickTimer = setInterval(() => {
        if (!state.isRunning || !(state.backgroundActivities || []).length) {
          clearInterval(state.bgTickTimer);
          state.bgTickTimer = null;
          return;
        }
        renderBackgroundActivities();
      }, 1000);
    }
  }

  function updateRunningUI() {
    els.typingIndicator.classList.toggle("hidden", !state.isRunning);
    els.btnStop.classList.toggle("hidden", !state.isRunning);
    els.btnSend.classList.toggle("queue-mode", state.isRunning);
    els.btnSend.title = state.isRunning ? "Queue follow-up message" : "Send message";
    els.promptInput.placeholder = voice && voice.isListening()
      ? `Listening (${voiceApi.getEffectiveVoiceLang()})…`
      : state.isRunning
      ? "Queue follow-up…"
      : "Message OpenCode…";
    if (els.typingLabel) {
      const bgs = state.backgroundActivities || [];
      if (state.isRunning && bgs.length > 0) {
        const kinds = new Set(bgs.map((b) => b.kind));
        if (kinds.has("timer") && kinds.size === 1) {
          els.typingLabel.textContent = "Waiting on timer…";
        } else if (kinds.has("subagent") && kinds.size === 1) {
          els.typingLabel.textContent =
            bgs.length > 1 ? `Waiting on ${bgs.length} subagents…` : "Waiting on subagent…";
        } else if (kinds.has("task") && kinds.size === 1) {
          els.typingLabel.textContent = "Waiting on background task…";
        } else {
          els.typingLabel.textContent = `Waiting on ${bgs.length} background tasks…`;
        }
      } else {
        els.typingLabel.textContent = "Thinking…";
      }
    }
    renderBackgroundActivities();
    updateSendEnabled();
  }

  function renderQueue() {
    if (!els.queuePreview) return;
    els.queuePreview.innerHTML = "";
    const items = state.queuedPrompts || [];
    els.queuePreview.classList.toggle("hidden", items.length === 0);
    items.forEach((q, idx) => {
      const chip = document.createElement("div");
      chip.className = "queue-chip";

      const badge = document.createElement("span");
      badge.className = "queue-chip-badge";
      badge.textContent = uiLabel("⏳", items.length > 1 ? `#${idx + 1}` : "Queued");

      const txt = document.createElement("span");
      txt.className = "queue-chip-text";
      const preview = (q.text || "").trim() || (q.imageCount ? `[${q.imageCount} image(s)]` : "");
      txt.textContent = preview;

      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "queue-chip-remove";
      rm.title = "Remove queued message";
      rm.setAttribute("aria-label", "Remove queued message");
      rm.textContent = "×";
      rm.addEventListener("click", () => {
        sendWS({ type: "remove_queued_prompt", id: q.id });
      });

      chip.append(badge, txt, rm);
      els.queuePreview.appendChild(chip);
    });
  }

  // ========================================================================
  // Scrolling Behavior (Auto-scroll unless user scrolled up)
  // ========================================================================

  els.messagesScroll.addEventListener("scroll", () => {
    const el = els.messagesScroll;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    state.autoScroll = distFromBottom < 80;
    els.btnScrollBottom.classList.toggle("hidden", state.autoScroll || el.scrollHeight <= el.clientHeight + 80);
  });

  els.btnScrollBottom.addEventListener("click", () => {
    state.autoScroll = true;
    scrollToBottom(true);
  });

  function scrollToBottom(force = false) {
    if (!force && !state.autoScroll) return;
    requestAnimationFrame(() => {
      els.messagesScroll.scrollTop = els.messagesScroll.scrollHeight;
    });
  }

  // ========================================================================
  // Composer, Slash Commands, Quick Chips & Image Attachments
  // ========================================================================

  function updateSendEnabled() {
    const hasText = els.promptInput.value.trim().length > 0;
    const hasAtts = state.attachments.length > 0;
    els.btnSend.disabled = Boolean(state.loadingSessionId) || (!hasText && !hasAtts);
  }

  function autoResizeInput() {
    const ta = els.promptInput;
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 150) + "px";
  }

  els.promptInput.addEventListener("input", () => {
    autoResizeInput();
    updateSendEnabled();
    updateSlashPopover();
  });

  els.promptInput.addEventListener("keydown", (e) => {
    const slashOpen = !els.slashPopover.classList.contains("hidden") && state.slashItems.length > 0;
    if (slashOpen) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSlashIndex((state.slashIndex + 1) % state.slashItems.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSlashIndex((state.slashIndex - 1 + state.slashItems.length) % state.slashItems.length);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        hideSlashPopover();
        return;
      }
      if (e.key === "Tab") {
        e.preventDefault();
        const chosen = state.slashItems[state.slashIndex];
        if (chosen) applySlashCommand(chosen, { executeInstant: false });
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const chosen = state.slashItems[state.slashIndex];
        if (chosen) applySlashCommand(chosen, { executeInstant: true });
        return;
      }
    }

    if (e.key === "Enter" && !e.shiftKey) {
      // On desktop Enter sends; on mobile soft keyboards Enter inserts newline unless enterkeyhint triggers
      const isTouch = window.matchMedia("(pointer: coarse)").matches;
      if (!isTouch) {
        e.preventDefault();
        submitPrompt();
      }
    }
  });

  // Global Escape handler for modals, drawer, and slash menu
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (voice && voice.isListening()) {
      voice.stop({ reason: "manual" });
      e.preventDefault();
      return;
    }
    if (els.infoModal && !els.infoModal.classList.contains("hidden")) {
      closeInfoModal();
      e.preventDefault();
    } else if (els.loginModal && !els.loginModal.classList.contains("hidden")) {
      closeLoginModal();
      e.preventDefault();
    } else if (els.drawer && els.drawer.classList.contains("open")) {
      closeDrawer();
      e.preventDefault();
    } else if (state.settings.page) {
      settingsGoBack();
      e.preventDefault();
    } else if (els.slashPopover && !els.slashPopover.classList.contains("hidden")) {
      hideSlashPopover();
      e.preventDefault();
    } else if (btwCtrl && btwCtrl.handleEscape()) {
      e.preventDefault();
    }
  });

  els.btnSend.addEventListener("click", submitPrompt);
  els.btnStop.addEventListener("click", () => sendWS({ type: "cancel" }));

  function submitPrompt() {
    if (state.loadingSessionId) return;
    if (voice && voice.isListening()) {
      voice.stop({ reason: "send" });
    }
    const text = els.promptInput.value.trim();
    if (!text && !state.attachments.length) return;

    // Intercept instant local slash commands even when sent manually via button/Enter
    if (!state.attachments.length && text.startsWith("/")) {
      const cmdToken = text.slice(1).split(/\s+/)[0].toLowerCase();
      const rest = text.slice(1 + cmdToken.length).trim();
      if (cmdToken === "btw") {
        els.promptInput.value = "";
        autoResizeInput();
        hideSlashPopover();
        updateSendEnabled();
        if (rest) {
          if (btwCtrl) btwCtrl.ask(rest);
        } else if (btwCtrl && !btwCtrl.reopenOrPrompt()) {
          els.promptInput.value = "/btw ";
          els.promptInput.focus();
          autoResizeInput();
          updateSendEnabled();
        }
        return;
      }
      if (cmdToken === "files" || cmdToken === "artifact" || cmdToken === "artifacts") {
        els.promptInput.value = "";
        autoResizeInput();
        hideSlashPopover();
        updateSendEnabled();
        runLocalSlashCommand("files", rest);
        return;
      }
      const localCmd = localSlashCommands.find((c) => c.name === cmdToken);
      if (localCmd && !rest) {
        els.promptInput.value = "";
        autoResizeInput();
        hideSlashPopover();
        updateSendEnabled();
        runLocalSlashCommand(localCmd.name);
        return;
      }
    }

    const ok = sendWS({
      type: "prompt",
      text,
      attachments: state.attachments.map((a) => {
        const out = { kind: a.kind, mimeType: a.mimeType, name: a.name };
        if (a.kind === "text") out.text = a.text;
        else out.data = a.base64;
        return out;
      }),
    });
    if (!ok) return;

    els.promptInput.value = "";
    autoResizeInput();
    state.attachments = [];
    renderAttachments();
    hideSlashPopover();
    updateSendEnabled();
  }

  // Quick-action chips
  document.querySelectorAll(".chip[data-prompt]").forEach((chip) => {
    chip.addEventListener("click", () => {
      els.promptInput.value = chip.getAttribute("data-prompt") || "";
      autoResizeInput();
      updateSendEnabled();
      submitPrompt();
    });
  });

  // Slash command menu (Local instant menus + ACP skills/workflows + HA shortcuts)
  const localSlashCommands = [
    { name: "btw", description: "Ask a read-only side question without interrupting the agent", tag: "app", instant: false },
    { name: "fork", description: "Fork the current conversation into a new branch", tag: "app", instant: true },
    { name: "files", description: "View session files changed in this conversation", tag: "app", instant: true },
    { name: "usage", description: "Show session tokens, cost, context & 7-day stats", tag: "app", instant: true },
    { name: "model", description: "Open model & effort picker", tag: "app", instant: true },
    { name: "mode", description: "Open agent / mode selector", tag: "app", instant: true },
    { name: "settings", description: "Open settings for OpenCode, this chat and the add-on", tag: "app", instant: true },
    { name: "conversations", description: "Browse, resume, or delete conversations", tag: "app", instant: true },
    { name: "new", description: "Start a new conversation", tag: "app", instant: true },
    { name: "clear", description: "Clear screen and start a new conversation", tag: "app", instant: true },
    { name: "mcp", description: "List configured MCP servers", tag: "cli", instant: true },
    { name: "plugins", description: "List installed OpenCode plugins", tag: "cli", instant: true },
    { name: "changelog", description: "View OpenCode release notes", tag: "cli", instant: true },
    { name: "terminal", description: "Switch to fallback Terminal shell", tag: "app", instant: true },
    { name: "restart", description: "Restart OpenCode backend", tag: "app", instant: true },
    { name: "help", description: "Show all slash commands & keyboard shortcuts", tag: "app", instant: true },
  ];

  const haQuickCommands = [
    { name: "status", description: "Check status of HA entities (e.g. /status climate)", tag: "ha" },
    { name: "debug", description: "Inspect recent Home Assistant error logs", tag: "ha" },
    { name: "reload", description: "Check and hot-reload HA automations & scripts", tag: "ha" },
    { name: "toggle", description: "Toggle a Home Assistant entity", tag: "ha" },
  ];

  function openInfoModal(title, bodyNodeOrHtml, { refreshCmd = null } = {}) {
    state.activeInfoCommand = refreshCmd;
    els.infoModalTitle.textContent = title;
    els.infoModalBody.innerHTML = "";
    if (typeof bodyNodeOrHtml === "string") {
      els.infoModalBody.innerHTML = bodyNodeOrHtml;
    } else if (bodyNodeOrHtml) {
      els.infoModalBody.appendChild(bodyNodeOrHtml);
    }
    els.btnRefreshInfo.classList.toggle("hidden", !refreshCmd);
    els.infoModal.classList.remove("hidden");
  }

  function closeInfoModal() {
    els.infoModal.classList.add("hidden");
    state.activeInfoCommand = null;
  }

  els.btnCloseInfo.addEventListener("click", closeInfoModal);
  els.infoModal.addEventListener("click", (e) => {
    if (e.target === els.infoModal) closeInfoModal();
  });
  els.btnRefreshInfo.addEventListener("click", () => {
    if (state.activeInfoCommand) {
      runLocalSlashCommand(state.activeInfoCommand);
    }
  });

  function runLocalSlashCommand(name, arg = "") {
    if (name === "files" || name === "file" || name === "artifact" || name === "artifacts") {
      const targetName = String(arg || "").trim();
      if (targetName) {
        openArtifactDetail(targetName, state.sessionId);
      } else {
        openArtifactsModal(state.sessionId);
      }
      return;
    }
    if (name === "new" || name === "clear") {
      startNewChat();
      return;
    }
    if (name === "fork") {
      if (!state.sessionId) {
        showToast("No active conversation to fork");
        return;
      }
      setSessionLoading(state.sessionId, "Forking conversation…");
      sendWS({ type: "fork_session", sessionId: state.sessionId });
      return;
    }
    if (name === "model") {
      openModelPicker();
      return;
    }
    if (name === "mode") {
      openSettings("session");
      return;
    }
    if (name === "settings") {
      openSettings("index");
      return;
    }
    if (name === "conversations") {
      openDrawer();
      setTimeout(() => els.sessionSearch.focus(), 120);
      return;
    }
    if (name === "terminal") {
      if (state.isAdmin === false) {
        showToast("Terminal access requires a Home Assistant administrator.");
        return;
      }
      openTerminalView();
      return;
    }
    if (name === "restart") {
      if (state.isAdmin === false) {
        showToast("Restart OpenCode requires a Home Assistant administrator.");
        return;
      }
      showToast("Restarting OpenCode…");
      sendWS({ type: "restart_acp" });
      return;
    }
    if (name === "help") {
      renderHelpModal();
      return;
    }
    if (name === "usage" || name === "mcp" || name === "plugins" || name === "changelog") {
      const titles = {
        usage: "Quota & Usage",
        mcp: "MCP Servers",
        plugins: "Installed Plugins",
        changelog: "OpenCode Changelog",
      };
      openInfoModal(
        titles[name],
        `<p class="modal-muted">Loading /${escapeHtml(name)}…</p>`,
        { refreshCmd: name }
      );
      sendWS({ type: "run_local_command", command: name });
    }
  }

  function formatUsageCost(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return String(value);
    return "$" + (Math.abs(n) >= 1 ? n.toFixed(2) : n.toFixed(4));
  }

  function formatUsageNumber(value) {
    const n = Number(value);
    return Number.isFinite(n) ? n.toLocaleString() : String(value);
  }

  function prettyStatLabel(key) {
    return String(key || "")
      .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
      .replace(/[_-]+/g, " ")
      .replace(/^./, (c) => c.toUpperCase());
  }

  function appendUsageStatRow(parent, label, value) {
    const stat = document.createElement("div");
    stat.className = "usage-stat-row";
    const lbl = document.createElement("span");
    lbl.textContent = String(label);
    const val = document.createElement("span");
    val.className = "usage-stat-val";
    val.textContent = String(value);
    stat.append(lbl, val);
    parent.appendChild(stat);
  }

  function appendUsageTokenRows(parent, tokens) {
    if (!tokens || typeof tokens !== "object") return;
    const labels = { input: "Input tokens", output: "Output tokens", reasoning: "Reasoning tokens" };
    Object.keys(tokens).forEach((key) => {
      const value = tokens[key];
      if (value === undefined || value === null) return;
      if (typeof value === "object" && !Array.isArray(value)) {
        Object.keys(value).forEach((k) => {
          if (value[k] === undefined || value[k] === null) return;
          appendUsageStatRow(parent, `${labels[key] || prettyStatLabel(key)} ${k}`, formatUsageNumber(value[k]));
        });
      } else {
        appendUsageStatRow(parent, labels[key] || `${prettyStatLabel(key)} tokens`, formatUsageNumber(value));
      }
    });
  }

  function appendUsageObjectRows(parent, obj, prefix) {
    if (!obj || typeof obj !== "object") return;
    Object.keys(obj).forEach((key) => {
      const value = obj[key];
      if (value === undefined || value === null) return;
      const label = prefix ? `${prefix} · ${prettyStatLabel(key)}` : prettyStatLabel(key);
      if (typeof value === "object" && !Array.isArray(value)) {
        appendUsageObjectRows(parent, value, label);
        return;
      }
      let text;
      if (Array.isArray(value)) {
        text = value.map((v) => (typeof v === "object" ? JSON.stringify(v) : String(v))).join(", ");
      } else if (/cost|price|spend/i.test(key)) {
        text = formatUsageCost(value);
      } else if (typeof value === "number") {
        text = formatUsageNumber(value);
      } else {
        text = String(value);
      }
      appendUsageStatRow(parent, label, text);
    });
  }

  function renderLocalCommandResult(msg) {
    const cmd = msg.command || "";
    if (cmd === "usage") {
      const wrap = document.createElement("div");
      wrap.className = "usage-modal-content";
      const data = msg.data && typeof msg.data === "object" ? msg.data : null;
      const groups = data && Array.isArray(data.groups) ? data.groups : [];
      const opencodeInfo = data && data.opencode && typeof data.opencode === "object" ? data.opencode : null;
      const rawSession = data && data.session && typeof data.session === "object" ? data.session : null;
      const newSession =
        rawSession && (rawSession.tokens || rawSession.cost !== undefined || rawSession.contextPct !== undefined)
          ? rawSession
          : null;
      const stats7d =
        data && data.stats && data.stats.last7d && typeof data.stats.last7d === "object"
          ? data.stats.last7d
          : null;

      let sessionInfo = rawSession && rawSession !== newSession ? rawSession : null;
      if (!sessionInfo && !newSession && !opencodeInfo && !stats7d && Number(state.usage.size || 0) > 0) {
        const u = Number(state.usage.used || 0);
        const s = Number(state.usage.size || 0);
        sessionInfo = {
          context_used: u,
          context_size: s,
          context_percent: Math.max(0, Math.min(100, Math.round((u / s) * 100))),
        };
      }

      let renderedAny = false;

      if (opencodeInfo) {
        renderedAny = true;
        const ocGrp = document.createElement("div");
        ocGrp.className = "usage-group";
        const ocHdr = document.createElement("div");
        ocHdr.className = "usage-group-title";
        ocHdr.textContent = "OpenCode";
        ocGrp.appendChild(ocHdr);
        if (opencodeInfo.version !== undefined && opencodeInfo.version !== null) {
          appendUsageStatRow(ocGrp, "Version", String(opencodeInfo.version));
        }
        wrap.appendChild(ocGrp);
      }

      if (newSession) {
        renderedAny = true;
        const sGrp = document.createElement("div");
        sGrp.className = "usage-group";
        const sHdr = document.createElement("div");
        sHdr.className = "usage-group-title";
        sHdr.textContent = "This Session";
        sGrp.appendChild(sHdr);
        if (newSession.contextPct !== undefined && newSession.contextPct !== null) {
          const pct = Math.max(0, Math.min(100, Math.round(Number(newSession.contextPct) || 0)));
          const lvl = pct >= 85 ? "low" : pct >= 60 ? "mid" : "high";
          const row = document.createElement("div");
          row.className = "usage-bucket";
          const top = document.createElement("div");
          top.className = "usage-bucket-top";
          const label = document.createElement("span");
          label.textContent = "Context Window";
          const val = document.createElement("span");
          val.className = "usage-bucket-pct " + lvl;
          val.textContent = `${pct}%`;
          top.append(label, val);
          const bar = document.createElement("div");
          bar.className = "usage-bucket-bar";
          const fill = document.createElement("div");
          fill.className = "usage-bucket-fill " + lvl;
          fill.style.width = `${pct}%`;
          bar.appendChild(fill);
          row.append(top, bar);
          sGrp.appendChild(row);
        }
        if (newSession.cost !== undefined && newSession.cost !== null) {
          appendUsageStatRow(sGrp, "Cost", formatUsageCost(newSession.cost));
        }
        appendUsageTokenRows(sGrp, newSession.tokens);
        wrap.appendChild(sGrp);
      }

      if (stats7d) {
        renderedAny = true;
        const stGrp = document.createElement("div");
        stGrp.className = "usage-group";
        const stHdr = document.createElement("div");
        stHdr.className = "usage-group-title";
        stHdr.textContent = "Last 7 days";
        stGrp.appendChild(stHdr);
        appendUsageObjectRows(stGrp, stats7d, "");
        wrap.appendChild(stGrp);
      }

      const tierInfo = (data && data.tier && typeof data.tier === "object" ? data.tier : null) || state.accountTier;
      if (tierInfo && tierInfo.name) {
        renderedAny = true;
        const tBar = document.createElement("div");
        tBar.className = "usage-tier-banner";
        const tLeft = document.createElement("span");
        tLeft.className = "usage-tier-label";
        tLeft.textContent = "Account Plan";
        const tVal = document.createElement("span");
        tVal.className = "usage-tier-badge";
        tVal.textContent = tierInfo.name;
        tBar.append(tLeft, tVal);
        wrap.appendChild(tBar);
      }

      if (sessionInfo) {
        const ctxSize = Number(sessionInfo.context_size || 0);
        const ctxUsed = Number(sessionInfo.context_used || 0);
        const hasTotal = sessionInfo.total_tokens !== undefined && sessionInfo.total_tokens !== null;
        const details = Array.isArray(sessionInfo.details) ? sessionInfo.details : [];
        if (ctxSize > 0 || hasTotal || details.length) {
          renderedAny = true;
          const sGrp = document.createElement("div");
          sGrp.className = "usage-group";
          const sHdr = document.createElement("div");
          sHdr.className = "usage-group-title";
          sHdr.textContent = "This Session";
          sGrp.appendChild(sHdr);

          if (ctxSize > 0) {
            const usedPct =
              sessionInfo.context_percent !== undefined && sessionInfo.context_percent !== null
                ? Math.max(0, Math.min(100, Math.round(Number(sessionInfo.context_percent))))
                : Math.max(0, Math.min(100, Math.round((ctxUsed / ctxSize) * 100)));
            const lvl = usedPct >= 85 ? "low" : usedPct >= 60 ? "mid" : "high";
            const row = document.createElement("div");
            row.className = "usage-bucket";

            const top = document.createElement("div");
            top.className = "usage-bucket-top";
            const label = document.createElement("span");
            label.textContent = "Context Window";
            const val = document.createElement("span");
            val.className = "usage-bucket-pct " + lvl;
            val.textContent = `${usedPct}%`;
            top.append(label, val);

            const bar = document.createElement("div");
            bar.className = "usage-bucket-bar";
            const fill = document.createElement("div");
            fill.className = "usage-bucket-fill " + lvl;
            fill.style.width = `${usedPct}%`;
            bar.appendChild(fill);

            const note = document.createElement("div");
            note.className = "usage-bucket-note";
            note.textContent = `${ctxUsed.toLocaleString()} / ${ctxSize.toLocaleString()} tokens`;

            row.append(top, bar, note);
            sGrp.appendChild(row);
          }

          if (hasTotal) {
            const stat = document.createElement("div");
            stat.className = "usage-stat-row";
            const lbl = document.createElement("span");
            lbl.textContent = "Total tokens";
            const val = document.createElement("span");
            val.className = "usage-stat-val";
            val.textContent = Number(sessionInfo.total_tokens).toLocaleString();
            stat.append(lbl, val);
            sGrp.appendChild(stat);
            if (sessionInfo.total_tokens_detail) {
              const note = document.createElement("div");
              note.className = "usage-bucket-note";
              note.textContent = String(sessionInfo.total_tokens_detail);
              sGrp.appendChild(note);
            }
          }

          details.forEach((d) => {
            if (!d || !d.label) return;
            const stat = document.createElement("div");
            stat.className = "usage-stat-row";
            const lbl = document.createElement("span");
            lbl.textContent = String(d.label);
            const val = document.createElement("span");
            val.className = "usage-stat-val";
            val.textContent = String(d.value ?? "");
            stat.append(lbl, val);
            sGrp.appendChild(stat);
          });

          wrap.appendChild(sGrp);
        }
      }

      if (groups.length) {
        renderedAny = true;
        groups.forEach((g) => {
          const grp = document.createElement("div");
          grp.className = "usage-group";
          const hdr = document.createElement("div");
          hdr.className = "usage-group-title";
          hdr.textContent = g.name || "Models";
          grp.appendChild(hdr);
          if (g.description) {
            const sub = document.createElement("div");
            sub.className = "usage-group-desc";
            sub.textContent = g.description;
            grp.appendChild(sub);
          }
          (g.buckets || []).forEach((b) => {
            const pct = Math.max(0, Math.min(100, Math.round(Number(b.remaining_fraction ?? 0) * 100)));
            const lvl = pct <= 20 ? "low" : pct <= 50 ? "mid" : "high";
            const row = document.createElement("div");
            row.className = "usage-bucket";

            const top = document.createElement("div");
            top.className = "usage-bucket-top";
            const label = document.createElement("span");
            label.textContent = b.name || b.window || "Limit";
            const val = document.createElement("span");
            val.className = "usage-bucket-pct " + lvl;
            val.textContent = `${pct}%`;
            top.append(label, val);

            const bar = document.createElement("div");
            bar.className = "usage-bucket-bar";
            const fill = document.createElement("div");
            fill.className = "usage-bucket-fill " + lvl;
            fill.style.width = `${pct}%`;
            bar.appendChild(fill);

            row.append(top, bar);
            const resetNote = b.description || b.reset_text || (b.reset_time ? `Resets ${formatResetTime(b.reset_time)}` : "");
            if (resetNote) {
              const note = document.createElement("div");
              note.className = "usage-bucket-note";
              note.textContent = resetNote;
              row.appendChild(note);
            }
            grp.appendChild(row);
          });
          wrap.appendChild(grp);
        });
      }

      if (data && data.description) {
        renderedAny = true;
        const foot = document.createElement("p");
        foot.className = "usage-footnote";
        foot.textContent = data.description;
        wrap.appendChild(foot);
      }

      if (!renderedAny) {
        const pre = document.createElement("pre");
        pre.className = "info-pre";
        pre.textContent = msg.text || "No usage data available.";
        wrap.appendChild(pre);
      }
      openInfoModal("Quota & Usage", wrap, { refreshCmd: "usage" });
      return;
    }

    const titles = {
      mcp: "MCP Servers",
      plugins: "Installed Plugins",
      changelog: "OpenCode Changelog",
    };
    const pre = document.createElement("pre");
    pre.className = "info-pre";
    pre.textContent = msg.text || "(empty output)";
    openInfoModal(titles[cmd] || "/" + cmd, pre, { refreshCmd: cmd });
  }

  function formatResetTime(iso) {
    try {
      const dt = new Date(iso);
      const diffMs = dt.getTime() - Date.now();
      if (diffMs > 0) {
        const mins = Math.round(diffMs / 60000);
        const hrs = Math.floor(mins / 60);
        const remMins = mins % 60;
        if (hrs >= 24) return `in ${Math.floor(hrs / 24)}d ${hrs % 24}h`;
        if (hrs > 0) return `in ${hrs}h ${remMins}m`;
        return `in ${remMins}m`;
      }
      return dt.toLocaleString();
    } catch {
      return iso;
    }
  }

  function renderHelpModal() {
    const wrap = document.createElement("div");
    wrap.className = "help-modal-content";

    const kbd = document.createElement("div");
    kbd.className = "help-shortcuts";
    kbd.innerHTML =
      "<strong>Slash Menu Navigation:</strong> <code>↑</code> / <code>↓</code> move · <code>Enter</code> select/run · <code>Tab</code> autocomplete · <code>Esc</code> close";
    wrap.appendChild(kbd);

    const all = getAllSlashCommands();
    const list = document.createElement("div");
    list.className = "help-cmd-list";
    all.forEach((cmd) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "help-cmd-row";
      const left = document.createElement("span");
      left.className = "slash-name";
      left.textContent = "/" + cmd.name;
      const right = document.createElement("span");
      right.className = "slash-desc";
      right.textContent = cmd.description || "";
      btn.append(left, right);
      btn.addEventListener("click", () => {
        closeInfoModal();
        applySlashCommand(cmd, { executeInstant: true });
      });
      list.appendChild(btn);
    });
    wrap.appendChild(list);
    openInfoModal("Slash Commands & Shortcuts", wrap);
  }

  function getAllSlashCommands() {
    const acpCmds = state.availableCommands.map((c) => ({
      name: c.name,
      description: c.description || "",
      tag: "oc",
      instant: false,
    }));
    const merged = [...localSlashCommands, ...acpCmds, ...haQuickCommands];
    const seen = new Set();
    return merged.filter((c) => {
      if (!c.name || seen.has(c.name)) return false;
      seen.add(c.name);
      return true;
    });
  }

  function applySlashCommand(cmd, { executeInstant = true } = {}) {
    hideSlashPopover();
    if (cmd.instant && executeInstant) {
      els.promptInput.value = "";
      autoResizeInput();
      updateSendEnabled();
      runLocalSlashCommand(cmd.name);
      return;
    }
    els.promptInput.value = "/" + cmd.name + (cmd.instant ? "" : " ");
    els.promptInput.focus();
    autoResizeInput();
    updateSendEnabled();
  }

  function setSlashIndex(idx) {
    if (!state.slashItems.length) return;
    state.slashIndex = Math.max(0, Math.min(idx, state.slashItems.length - 1));
    const nodes = els.slashPopover.querySelectorAll(".slash-item");
    nodes.forEach((el, i) => {
      const active = i === state.slashIndex;
      el.classList.toggle("selected", active);
      if (active) {
        el.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function updateSlashPopover() {
    const val = els.promptInput.value;
    if (!val.startsWith("/") || val.includes(" ")) {
      hideSlashPopover();
      return;
    }
    const q = val.slice(1).toLowerCase();
    const list = getAllSlashCommands().filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        (c.description || "").toLowerCase().includes(q)
    );

    if (!list.length) {
      hideSlashPopover();
      return;
    }

    state.slashItems = list;
    state.slashIndex = 0;

    els.slashPopover.innerHTML = "";
    list.forEach((cmd, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "slash-item" + (idx === 0 ? " selected" : "");
      const top = document.createElement("div");
      top.className = "slash-item-top";
      const n = document.createElement("span");
      n.className = "slash-name";
      n.textContent = "/" + cmd.name;
      top.appendChild(n);
      if (cmd.tag) {
        const tag = document.createElement("span");
        tag.className = "slash-tag " + cmd.tag;
        tag.textContent = cmd.tag;
        top.appendChild(tag);
      }
      const d = document.createElement("div");
      d.className = "slash-desc";
      d.textContent = cmd.description || "";
      btn.append(top, d);
      btn.addEventListener("mouseenter", () => setSlashIndex(idx));
      btn.addEventListener("click", () => applySlashCommand(cmd, { executeInstant: true }));
      els.slashPopover.appendChild(btn);
    });
    els.slashPopover.classList.remove("hidden");
  }

  function hideSlashPopover() {
    els.slashPopover.classList.add("hidden");
    state.slashItems = [];
    state.slashIndex = 0;
  }

  els.btnSlash.addEventListener("click", () => {
    if (!els.slashPopover.classList.contains("hidden")) {
      hideSlashPopover();
      return;
    }
    if (!els.promptInput.value.startsWith("/")) {
      els.promptInput.value = "/" + els.promptInput.value;
    }
    els.promptInput.focus();
    updateSlashPopover();
  });

  // File attachments (images, PDFs, audio, and text/config/code files)
  const MAX_ATTACHMENTS = 4;
  const MAX_BINARY_BYTES = 10 * 1024 * 1024;
  const MAX_TEXT_BYTES = 512 * 1024;
  const TEXT_EXT_RE = /\.(txt|md|yaml|yml|json|csv|log|py|js|ts|css|html|xml|toml|ini|conf|cfg|sh)$/i;

  function formatBytesShort(n) {
    if (!n || n < 1024) return `${n || 0} B`;
    if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  function classifyAttachment(file) {
    const mime = String(file.type || "").toLowerCase();
    const name = String(file.name || "attachment");
    if (mime.startsWith("image/")) return { kind: "image", mimeType: mime };
    if (mime === "application/pdf" || /\.pdf$/i.test(name)) return { kind: "pdf", mimeType: "application/pdf" };
    if (mime.startsWith("audio/") || /\.(mp3|wav|m4a|ogg|flac|aac)$/i.test(name)) {
      return { kind: "audio", mimeType: mime || "audio/mpeg" };
    }
    if (
      mime.startsWith("text/") ||
      mime === "application/json" ||
      mime === "application/xml" ||
      mime === "application/yaml" ||
      mime === "application/x-yaml" ||
      TEXT_EXT_RE.test(name)
    ) {
      return { kind: "text", mimeType: mime || "text/plain" };
    }
    return null;
  }

  els.btnAttach.addEventListener("click", () => els.fileInput.click());
  els.fileInput.addEventListener("change", async () => {
    const files = Array.from(els.fileInput.files || []);
    const remaining = Math.max(0, MAX_ATTACHMENTS - state.attachments.length);
    if (files.length > remaining) {
      showToast(`Up to ${MAX_ATTACHMENTS} attachments per message`);
    }
    for (const file of files.slice(0, remaining)) {
      const info = classifyAttachment(file);
      if (!info) {
        showToast(`Unsupported file type: ${file.name}`);
        continue;
      }
      try {
        if (info.kind === "image") {
          state.attachments.push(await images.shrinkImageFile(file));
          continue;
        }
        const limit = info.kind === "text" ? MAX_TEXT_BYTES : MAX_BINARY_BYTES;
        if (file.size > limit) {
          showToast(`${file.name} exceeds ${formatBytesShort(limit)} limit`);
          continue;
        }
        const att = await readAttachmentFile(file, info);
        state.attachments.push(att);
      } catch (err) {
        showToast((err && err.message) || `Could not read ${file.name}`);
      }
    }
    els.fileInput.value = "";
    renderAttachments();
    updateSendEnabled();
  });

  function readAttachmentFile(file, info) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = reject;
      if (info.kind === "text") {
        reader.onload = () => {
          resolve({
            kind: "text",
            name: file.name,
            size: file.size,
            mimeType: info.mimeType,
            text: String(reader.result || ""),
          });
        };
        reader.readAsText(file);
      } else {
        reader.onload = () => {
          const result = String(reader.result || "");
          const commaIdx = result.indexOf(",");
          resolve({
            kind: info.kind,
            name: file.name,
            size: file.size,
            mimeType: info.mimeType,
            dataUrl: info.kind === "image" ? result : "",
            base64: commaIdx >= 0 ? result.slice(commaIdx + 1) : result,
          });
        };
        reader.readAsDataURL(file);
      }
    });
  }

  function renderAttachments() {
    els.attachmentsPreview.innerHTML = "";
    els.attachmentsPreview.classList.toggle("hidden", state.attachments.length === 0);
    state.attachments.forEach((att, idx) => {
      const chip = document.createElement("div");
      if (att.kind === "image" && att.dataUrl) {
        chip.className = "att-chip";
        const img = document.createElement("img");
        img.src = att.dataUrl;
        img.alt = att.name;
        chip.appendChild(img);
      } else {
        chip.className = "att-chip att-chip-file";
        const ico = document.createElement("span");
        ico.className = "att-file-icon";
        ico.textContent = att.kind === "pdf" ? "📄" : att.kind === "audio" ? "🎵" : "📝";
        const meta = document.createElement("span");
        meta.className = "att-file-meta";
        const nm = document.createElement("span");
        nm.className = "att-file-name";
        nm.textContent = att.name || "file";
        const sz = document.createElement("span");
        sz.className = "att-file-size";
        sz.textContent = formatBytesShort(att.size);
        meta.append(nm, sz);
        chip.append(ico, meta);
      }
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "att-remove";
      rm.textContent = "×";
      rm.setAttribute("aria-label", `Remove ${att.name || "attachment"}`);
      rm.addEventListener("click", () => {
        state.attachments.splice(idx, 1);
        renderAttachments();
        updateSendEnabled();
      });
      chip.appendChild(rm);
      els.attachmentsPreview.appendChild(chip);
    });
  }


  // Initialize modular controllers & boot
  voice = voiceApi.createVoiceController({
    els,
    onUpdateRunningUI: updateRunningUI,
    showToast,
    autoResizeInput,
    updateSendEnabled,
  });
  artifacts = window.AgArtifacts.createArtifactsController({
    getSessionId: () => state.sessionId,
    sendWS,
    openInfoModal,
    showToast,
    markdown,
  });
  btwCtrl = window.AgBtw.createBtwController({
    cardEl: els.btwCard,
    state,
    sendWS,
    renderMarkdown,
    wireCopyButtons,
    showToast,
  });
  settingsCtrl = window.AgSettings.createSettingsController({
    els,
    state,
    sendWS,
    showToast,
    closeDrawer,
    openTerminalView,
    renderHelpModal,
    runLocalSlashCommand,
    openProvidersModal,
    formatResetTime,
    contextPercent,
    getSessionControls,
    setSessionModel,
    setSessionEffort,
    setSessionMode,
    chooseModel,
    themes,
    onSelectUiTheme: setUiTheme,
    voice,
    voiceApi,
  });

  initSafeArea();
  initTheme();
  voice.syncButtonVisibility();
  connectWS();
})();
