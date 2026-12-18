/* ==========================================================================
   Antigravity Mobile for Home Assistant — WebSocket ACP Client & UI
   Ingress-safe relative paths (./ws, ./terminal/)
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
    loginLoading: $("login-loading"),
    loginBody: $("login-body"),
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

  const state = {
    ws: null,
    wsConnected: false,
    reconnectTimer: null,
    reconnectAttempt: 0,
    acpConnected: false,
    sessionId: null,
    title: "New Chat",
    isRunning: false,
    modes: {},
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
    login: { active: false, status: "idle", url: "", error: "" },
    authRequired: false,
    agentVersion: "",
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
  els.pillModel.addEventListener("click", () => openSettings("session"));
  els.pillMode.addEventListener("click", () => openSettings("session"));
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
  // Native Google OAuth Sign-In Modal
  // ========================================================================

  function startGoogleLogin() {
    closeDrawer();
    els.loginModal.classList.remove("hidden");
    els.loginLoading.classList.remove("hidden");
    els.loginBody.classList.add("hidden");
    els.loginError.classList.add("hidden");
    els.loginCodeInput.value = "";
    sendWS({ type: "start_login" });
  }

  function closeLoginModal() {
    els.loginModal.classList.add("hidden");
    if (state.login && state.login.active) {
      sendWS({ type: "cancel_login" });
    }
  }

  function applyLoginState(login) {
    if (!login) return;
    const prevStatus = state.login?.status;
    state.login = login;

    if (login.status === "success") {
      els.loginModal.classList.add("hidden");
      hideBanner();
      if (prevStatus !== "success") {
        showToast("Signed in to Google Antigravity!");
      }
      return;
    }

    if (login.active || login.status === "error") {
      els.loginModal.classList.remove("hidden");
    }

    const hasUrl = Boolean(login.url);
    els.loginLoading.classList.toggle("hidden", hasUrl || login.status === "error");
    els.loginBody.classList.toggle("hidden", !hasUrl);

    if (hasUrl) {
      els.loginOpenLink.href = login.url;
      els.loginUrlRaw.value = login.url;
    }

    const verifying = login.status === "verifying";
    els.btnSubmitLoginCode.disabled = verifying;
    els.btnSubmitLoginCode.textContent = verifying ? "Verifying…" : "Complete Sign-In";

    if (login.error) {
      els.loginError.textContent = login.error;
      els.loginError.classList.remove("hidden");
    } else {
      els.loginError.classList.add("hidden");
    }
  }

  async function copyTextFallback(text) {
    return markdown.copyText(text);
  }

  els.btnCloseLogin.addEventListener("click", closeLoginModal);
  els.btnNewLoginUrl.addEventListener("click", startGoogleLogin);
  els.btnCopyLoginUrl.addEventListener("click", async () => {
    const ok = await copyTextFallback(state.login?.url || els.loginUrlRaw.value);
    showToast(ok ? "Sign-in link copied!" : "Select the URL box below to copy");
  });
  els.loginUrlRaw.addEventListener("focus", () => els.loginUrlRaw.select());
  els.btnSubmitLoginCode.addEventListener("click", () => {
    const code = els.loginCodeInput.value.trim();
    if (!code) {
      showToast("Paste the authorization code or callback URL first");
      return;
    }
    sendWS({ type: "submit_login_code", code });
  });
  els.loginCodeInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      els.btnSubmitLoginCode.click();
    }
  });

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
        showBanner("Sign in with Google to start chatting.", {
          isError: false,
          actions:
            state.isAdmin === false
              ? []
              : [
                  { label: "Sign in with Google", onClick: startGoogleLogin },
                  { label: "Terminal", onClick: openTerminalView },
                ],
        });
        break;
      case "login_update":
        applyLoginState(msg.login);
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
        if (msg.modes) state.modes = msg.modes;
        if (msg.currentModeId) {
          state.modes.currentModeId = msg.currentModeId;
          const modeOpt = state.configOptions.find((c) => c.id === "mode");
          if (modeOpt) modeOpt.currentValue = msg.currentModeId;
        }
        if (typeof msg.turboMode === "boolean") state.turboMode = msg.turboMode;
        renderControls();
        break;
      case "config_update":
        state.configOptions = msg.configOptions || [];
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
          state.settings.usage = msg.data || { text: msg.text || "" };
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
        if (msg.ok && (msg.action === "app_toggle" || msg.action === "app_sync_mcp") && typeof msg.message === "string" && msg.message.includes("Restart agy")) {
          state.settings.mcpChanged = true;
        }
        if (!msg.ok && msg.action === "agy") state.settings.agyChanged = false;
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
      case "background_update":
        if (!msg.sessionId || msg.sessionId === state.sessionId) {
          state.backgroundActivities = Array.isArray(msg.backgroundActivities)
            ? msg.backgroundActivities
            : [];
          renderBackgroundActivities();
          updateRunningUI();
        }
        break;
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
    state.title = s.title || "New Chat";
    state.isRunning = Boolean(s.isRunning);
    state.runningSessionIds = Array.isArray(s.runningSessionIds) ? s.runningSessionIds : [];
    state.waitingSessionIds = Array.isArray(s.waitingSessionIds) ? s.waitingSessionIds : [];
    state.unreadSessionIds = Array.isArray(s.unreadSessionIds) ? s.unreadSessionIds : [];
    state.modes = s.modes || {};
    state.isAdmin = s.isAdmin !== false;
    if (els.btnOpenTerminal) {
      els.btnOpenTerminal.classList.toggle("hidden", !state.isAdmin);
    }
    state.allowTurbo = Boolean(s.allowTurbo);
    state.turboMode = Boolean(s.turboMode);
    state.configOptions = s.configOptions || [];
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

    if (s.login && (s.login.active || s.login.status === "error")) {
      applyLoginState(s.login);
    }

    if (s.authRequired) {
      showBanner("Sign in with Google to start chatting.", {
        actions:
          state.isAdmin === false
            ? []
            : [
                { label: "Sign in with Google", onClick: startGoogleLogin },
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
    els.agentVersion.textContent = state.agentVersion ? `agy ${state.agentVersion} · Home Assistant` : "Home Assistant";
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

  function upsertToolCall(tc) {
    if (!tc) return;
    for (let i = state.timeline.length - 1; i >= 0; i--) {
      if (state.timeline[i].type === "tool_call" && state.timeline[i].toolCallId === tc.toolCallId) {
        state.timeline[i] = tc;
        return;
      }
    }
    state.timeline.push(tc);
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

  function getSessionControls() {
    const modelOpt = state.configOptions.find((c) => c.id === "model");
    const thinkOpt = state.configOptions.find((c) => c.id === "thought_level");
    const modeOpt = state.configOptions.find((c) => c.id === "mode");
    const rawModeOptions =
      modeOpt && modeOpt.options
        ? modeOpt.options
        : (state.modes.availableModes || []).map((m) => ({ value: m.id, name: m.name, description: m.description }));
    const modeOptions = rawModeOptions.map((m) => ({ ...m }));
    if (state.allowTurbo && state.isAdmin !== false && !modeOptions.some((m) => m.value === "turbo")) {
      modeOptions.push({ value: "turbo", name: uiLabel("⚡", "Turbo") });
    }
    const rawCurrentMode =
      state.modes.currentModeId || (modeOpt && modeOpt.currentValue) || "default";
    const isTurboActive = state.turboMode && rawCurrentMode !== "plan";
    const effectiveMode = isTurboActive ? "turbo" : rawCurrentMode;
    const activeModel = (modelOpt?.options || []).find((o) => o.value === modelOpt?.currentValue) || null;
    const activeThink = (thinkOpt?.options || []).find((o) => o.value === thinkOpt?.currentValue) || null;
    const activeMode = modeOptions.find((o) => o.value === effectiveMode) || null;
    return { modelOpt, thinkOpt, modeOptions, effectiveMode, isTurboActive, activeModel, activeThink, activeMode };
  }

  function contextPercent() {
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

  function renderUsage() {
    if (els.pillContext) {
      const pct = contextPercent();
      const used = Number(state.usage.used || 0);
      const size = Number(state.usage.size || 0);
      if (pct !== null && size > 0) {
        els.pillContext.textContent = `ctx ${pct}%`;
        els.pillContext.title = `Context: ${used.toLocaleString()} / ${size.toLocaleString()} tokens (${pct}%) — tap for /usage`;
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
      } else if (item.type === "plan") {
        frag.appendChild(renderPlanCard(item));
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
    if (state.isRunning || !state.sessionId || !state.waitingSessionIds.includes(state.sessionId)) {
      return null;
    }
    for (let i = state.timeline.length - 1; i >= 0; i--) {
      const it = state.timeline[i];
      if (it.type === "user") break;
      if (
        it.type === "tool_call" &&
        String(it.name || "").toLowerCase().includes("ask_question") &&
        it.args &&
        Array.isArray(it.args.questions) &&
        it.args.questions.length
      ) {
        return it.args.questions;
      }
    }
    return null;
  }

  function renderAskQuestionCard(questions) {
    const card = document.createElement("div");
    card.className = "ask-options-card";
    const singleQuestion = questions.length === 1;

    questions.forEach((q, qIdx) => {
      const opts = Array.isArray(q.options) ? q.options : [];
      if (!opts.length) return;
      const isMulti = Boolean(q.is_multi_select);

      const block = document.createElement("div");
      block.className = "ask-question-block";

      const hdr = document.createElement("div");
      hdr.className = "ask-question-label";
      hdr.textContent = singleQuestion
        ? "Choose an option:"
        : `Q${qIdx + 1}: ${q.question || "Choose an option"}`;
      block.appendChild(hdr);

      const btnWrap = document.createElement("div");
      btnWrap.className = "ask-options-list";
      opts.forEach((optText) => {
        const label = String(optText || "");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className =
          "ask-option-btn" + (label.toLowerCase().startsWith("(recommended)") ? " recommended" : "");
        btn.textContent = label;
        btn.addEventListener("click", () => {
          if (singleQuestion && !isMulti) {
            els.promptInput.value = label;
            submitPrompt();
          } else {
            const cur = els.promptInput.value.trim();
            els.promptInput.value = cur ? `${cur}\n${label}` : label;
            els.promptInput.focus();
            autoResizeInput();
            updateSendEnabled();
          }
        });
        btnWrap.appendChild(btn);
      });
      block.appendChild(btnWrap);
      card.appendChild(block);
    });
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

  function summarizeToolTitle(tc) {
    if (tc.title && tc.title !== tc.name) return tc.title;
    const args = tc.args || {};
    if (args.CommandLine) return args.CommandLine;
    if (args.Path) return `${tc.name || "file"}: ${args.Path}`;
    if (args.toolSummary) return args.toolSummary;
    return tc.title || tc.name || "Running tool…";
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
      lbl.textContent = act.label || "Background task";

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
      : "Message Antigravity…";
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
      if (cmdToken === "artifact" || cmdToken === "artifacts") {
        els.promptInput.value = "";
        autoResizeInput();
        hideSlashPopover();
        updateSendEnabled();
        runLocalSlashCommand("artifact", rest);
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
    { name: "artifact", description: "View artifacts produced in this conversation", tag: "app", instant: true },
    { name: "usage", description: "Show session tokens, context & account quota", tag: "app", instant: true },
    { name: "model", description: "Open model & thinking level selector", tag: "app", instant: true },
    { name: "mode", description: "Open execution mode selector", tag: "app", instant: true },
    { name: "settings", description: "Open settings for agy, this chat and the add-on", tag: "app", instant: true },
    { name: "conversations", description: "Browse, resume, or delete conversations", tag: "app", instant: true },
    { name: "new", description: "Start a new conversation", tag: "app", instant: true },
    { name: "clear", description: "Clear screen and start a new conversation", tag: "app", instant: true },
    { name: "mcp", description: "List configured MCP servers", tag: "cli", instant: true },
    { name: "plugins", description: "List installed Antigravity plugins", tag: "cli", instant: true },
    { name: "changelog", description: "View Antigravity CLI release notes", tag: "cli", instant: true },
    { name: "terminal", description: "Switch to fallback Terminal shell", tag: "app", instant: true },
    { name: "restart", description: "Restart Antigravity ACP backend", tag: "app", instant: true },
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
    if (name === "artifact" || name === "artifacts") {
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
    if (name === "model" || name === "mode") {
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
        showToast("Restarting ACP requires a Home Assistant administrator.");
        return;
      }
      showToast("Restarting ACP…");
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
        changelog: "Antigravity CLI Changelog",
      };
      openInfoModal(
        titles[name],
        `<p class="modal-muted">Loading /${escapeHtml(name)}…</p>`,
        { refreshCmd: name }
      );
      sendWS({ type: "run_local_command", command: name });
    }
  }

  function renderLocalCommandResult(msg) {
    const cmd = msg.command || "";
    if (cmd === "usage") {
      const wrap = document.createElement("div");
      wrap.className = "usage-modal-content";
      const data = msg.data && typeof msg.data === "object" ? msg.data : null;
      const groups = data && Array.isArray(data.groups) ? data.groups : [];

      let sessionInfo = data && data.session && typeof data.session === "object" ? data.session : null;
      if (!sessionInfo && Number(state.usage.size || 0) > 0) {
        const u = Number(state.usage.used || 0);
        const s = Number(state.usage.size || 0);
        sessionInfo = {
          context_used: u,
          context_size: s,
          context_percent: Math.max(0, Math.min(100, Math.round((u / s) * 100))),
        };
      }

      let renderedAny = false;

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
      changelog: "Antigravity CLI Changelog",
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
      tag: "agy",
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
    startGoogleLogin,
    formatResetTime,
    contextPercent,
    getSessionControls,
    setSessionModel,
    setSessionEffort,
    setSessionMode,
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
