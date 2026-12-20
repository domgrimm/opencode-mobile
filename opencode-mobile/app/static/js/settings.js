/* ==========================================================================
   OpenCode Mobile — Settings View & Default-Off Permission Presets
   ========================================================================== */

(() => {
  "use strict";

  const SETTINGS_PAGES = {
    index: "Settings",
    session: "This chat",
    models: "Models & providers",
    permissions: "Permissions & safety",
    rules: "Custom rules",
    tools: "Tools & extensions",
    automations: "Scheduled prompts",
    health: "Home health",
    backups: "Backups",
    notifications: "Notifications",
    appearance: "Appearance",
    voice: "Voice dictation",
    usage: "Usage & plan",
    users: "Users & access",
    storage: "Saved chats",
    updates: "Updates & restart",
  };

  // Sub-pages go back to their parent instead of the Settings home.
  const PAGE_PARENT = { rules: "permissions" };

  // Page names from earlier releases still open the right place.
  const PAGE_ALIASES = {
    home: "health",
    addon: "permissions",
    account: "index",
    integrations: "tools",
    apps: "tools",
  };

  // Pages that need a Home Assistant administrator.
  const ADMIN_PAGES = new Set(["automations", "health", "backups", "users"]);

  // The Settings home and the desktop sidebar list these groups in this order.
  // Keywords (including config keys) make each page findable from search.
  const NAV_GROUPS = [
    {
      title: "OpenCode",
      items: [
        { page: "models", icon: "chip", tone: "accent", keywords: "provider connect sign in api key custom ollama lm studio vllm default model plan subscription" },
        { page: "permissions", icon: "shield", tone: "warning", keywords: "mode new chats execution_mode ask first accept edits auto plan shortcuts presets rules allow ask deny safety hooks enable_safety_hooks backup yaml auto_backup_before_edit working folder directory working_directory allow_full_auto" },
        { page: "tools", icon: "plug", tone: "accent", keywords: "mcp servers ha_mcp home assistant apps allowed_apps esphome node-red plugins skills commands harness extensions integrations" },
        { page: "automations", icon: "clock", tone: "accent", keywords: "scheduled prompts automations cron schedule interval recurring" },
      ],
    },
    {
      title: "Home Assistant",
      items: [
        { page: "health", icon: "pulse", tone: "success", keywords: "home status unavailable entities low battery errors logs diagnostics check configuration" },
        { page: "backups", icon: "archive", tone: "success", keywords: "backup supervisor restore" },
        { page: "notifications", icon: "bell", tone: "success", keywords: "notify notify_services notify_service devices companion app phone finished failed approval attention away notify_on_finish notify_on_failure notify_on_attention notify_only_when_away title notify_title test" },
      ],
    },
    {
      title: "On this device",
      items: [
        { page: "appearance", icon: "sun", tone: "muted", keywords: "theme dark light system minimal default colours colors look" },
        { page: "voice", icon: "mic", tone: "muted", keywords: "voice dictation microphone mic speech language agy_voice_input agy_voice_lang" },
      ],
    },
    {
      title: "System",
      items: [
        { page: "usage", icon: "gauge", tone: "muted", keywords: "usage quota limits remaining statistics stats cost tokens plan" },
        { page: "users", icon: "users", tone: "muted", keywords: "users access non-admin allowed_non_admin_users per_user_chats separate chats restrictions model_restrictions effort terminal enable_terminal_tab" },
        { page: "storage", icon: "db", tone: "muted", keywords: "saved chats conversations compact delete clean storage disk" },
        { page: "updates", icon: "refresh", tone: "muted", keywords: "update upgrade version opencode_auto_update release notes changelog restart add-on" },
      ],
    },
  ];
  const SESSION_KEYWORDS = "this chat model effort thought_level mode context window current";

  const MODE_DESCRIPTIONS = {
    default: "Asks before every file edit and command.",
    "accept-edits": "Edits workspace files without asking. Still asks before commands and MCP calls.",
    auto: "Edits files and runs commands without asking.",
    plan: "Only reads, then proposes a plan before changing anything.",
  };
  const NEW_CHAT_MODES = [
    { value: "default", name: "Ask first" },
    { value: "accept-edits", name: "Accept edits" },
    { value: "auto", name: "Auto" },
    { value: "plan", name: "Plan" },
  ];

  const PERMISSION_ACTIONS = [
    "read",
    "edit",
    "shell",
    "glob",
    "grep",
    "webfetch",
    "websearch",
    "skill",
    "subagent",
    "question",
    "external_directory",
    "ha_api",
    "ha_supervisor",
    "opencode_list_mcp_resources",
    "opencode_read_mcp_resource",
  ];
  const ACTION_LABELS = {
    read: "Read a file",
    edit: "Edit a file",
    shell: "Run a command",
    glob: "Find files",
    grep: "Search file contents",
    webfetch: "Fetch a web page",
    websearch: "Search the web",
    skill: "Use a skill",
    subagent: "Start a subagent",
    question: "Ask you a question",
    external_directory: "Use a folder outside the workspace",
    ha_api: "Call the Home Assistant API",
    ha_supervisor: "Call the Supervisor API",
    opencode_list_mcp_resources: "List MCP resources",
    opencode_read_mcp_resource: "Read an MCP resource",
  };
  const PERMISSION_EFFECTS = ["allow", "ask", "deny"];
  const PERMISSION_PRESETS = [
    {
      id: "read_ha",
      label: "Read workspace files",
      desc: "YAML, logs and config in /homeassistant.",
      rules: [{ action: "read", resource: "/homeassistant/*", effect: "allow" }],
    },
    {
      id: "write_ha",
      label: "Edit workspace files",
      desc: "Create and edit files in /homeassistant. YAML backups still run first.",
      rules: [{ action: "edit", resource: "/homeassistant/*", effect: "allow" }],
    },
    {
      id: "ha_read",
      label: "Look up Home Assistant",
      desc: "Check states, logs, templates, dashboards and config.",
      rules: [
        { action: "ha_api", resource: "GET /api/*", effect: "allow" },
        { action: "shell", resource: "ha-api states *", effect: "allow" },
        { action: "shell", resource: "ha-api state *", effect: "allow" },
        { action: "shell", resource: "ha-api services *", effect: "allow" },
        { action: "shell", resource: "ha-api logs *", effect: "allow" },
        { action: "shell", resource: "ha-api check *", effect: "allow" },
        { action: "shell", resource: "ha-api template *", effect: "allow" },
        { action: "shell", resource: "ha-api cache *", effect: "allow" },
        { action: "shell", resource: "ha-api dashboards *", effect: "allow" },
        { action: "shell", resource: "ha core check *", effect: "allow" },
        { action: "read", resource: "/tmp/ha_entity_cache.tsv", effect: "allow" },
      ],
    },
    {
      id: "ha_control",
      label: "Control devices & reload",
      desc: "Toggle entities, call services and reload YAML.",
      rules: [
        { action: "ha_api", resource: "POST /api/*", effect: "allow" },
        { action: "shell", resource: "ha-api toggle *", effect: "allow" },
        { action: "shell", resource: "ha-api quick-call *", effect: "allow" },
        { action: "shell", resource: "ha-api call *", effect: "allow" },
        { action: "shell", resource: "ha-api reload *", effect: "allow" },
      ],
    },
    {
      id: "shell_read",
      label: "Read-only shell commands",
      desc: "ls, cat, head, tail, grep, rg and yamllint.",
      rules: [
        { action: "shell", resource: "ls *", effect: "allow" },
        { action: "shell", resource: "cat *", effect: "allow" },
        { action: "shell", resource: "head *", effect: "allow" },
        { action: "shell", resource: "tail *", effect: "allow" },
        { action: "shell", resource: "grep *", effect: "allow" },
        { action: "shell", resource: "rg *", effect: "allow" },
        { action: "shell", resource: "yamllint *", effect: "allow" },
      ],
    },
    {
      id: "ha_mcp",
      label: "Home Assistant MCP tools",
      desc: "List and read Home Assistant MCP resources.",
      rules: [
        { action: "opencode_list_mcp_resources", resource: "home-assistant/*", effect: "allow" },
        { action: "opencode_read_mcp_resource", resource: "home-assistant/*", effect: "allow" },
      ],
    },
  ];

  const SVG_OPEN =
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
  const ICONS = {
    chat: '<path d="M4 5h16v11H8l-4 4z"/>',
    chip: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    plug: '<path d="M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0zM12 18v4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    pulse: '<path d="M3 11l9-7 9 7v9H3z"/><path d="M7 15h3l1.5-2 2 4 1.5-2h2"/>',
    archive: '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v10h14V9M10 13h4"/>',
    bell: '<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 21h4"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    gauge: '<path d="M4 18a8 8 0 1 1 16 0"/><path d="M12 18l4-6"/>',
    users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6 6 0 0 1 3.5 6"/>',
    db: '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    refresh: '<path d="M20 11a8 8 0 0 0-14.5-4.5L4 8M4 4v4h4M4 13a8 8 0 0 0 14.5 4.5L20 16M20 20v-4h-4"/>',
    terminal: '<path d="M4 6l5 5-5 5M12 18h8"/>',
    slash: '<path d="M15 4L9 20"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
  };
  function icon(name) {
    return SVG_OPEN + (ICONS[name] || "") + "</svg>";
  }
  const CHEVRON =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
  const CROSS =
    '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12"/></svg>';


  function createSettingsController({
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
    onSelectUiTheme,
    voice,
    voiceApi,
  }) {
    const {
      UI_THEMES,
      getThemePreference,
      getUiThemeId,
      setThemePreference,
    } = themes;
    const setUiTheme = onSelectUiTheme;
    const {
      VOICE_LANG_OPTIONS,
      isVoiceInputSupported,
      getVoiceInputEnabled,
      getVoiceLangPreference,
      getEffectiveVoiceLang,
    } = voiceApi;
    const setVoiceInputEnabled = (on) => voice.setEnabled(on);
    const setVoiceLangPreference = (lang) => voice.setLang(lang);

    const settingsDrafts = {};
    let restrictionUserId = "";
    let restrictionSelection = null;
    let restrictionEfforts = {};
    // A page builder sets this while it renders to show its bottom sheet.
    let pendingSheet = null;

    function h(tag, props, ...kids) {
      const el = document.createElement(tag);
      if (props) {
        Object.entries(props).forEach(([k, v]) => {
          if (v === null || v === undefined || v === false) return;
          if (k === "class") el.className = v;
          else if (k === "text") el.textContent = v;
          else if (k === "html") el.innerHTML = v;
          else if (k === "value") el.value = v;
          else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
          else if (v === true) el.setAttribute(k, "");
          else el.setAttribute(k, String(v));
        });
      }
      kids.flat(Infinity).forEach((c) => {
        if (c === null || c === undefined || c === false) return;
        el.append(c instanceof Node ? c : document.createTextNode(String(c)));
      });
      return el;
    }

    function sData() {
      return state.settings.data || {};
    }

    function isAdminUser() {
      return state.isAdmin !== false;
    }

    function pageVisible(page) {
      return !ADMIN_PAGES.has(page) || isAdminUser();
    }

    function openSettings(page = "index") {
      page = PAGE_ALIASES[page] || page;
      if (!SETTINGS_PAGES[page] || !pageVisible(page)) page = "index";
      closeDrawer();
      els.terminalView.classList.add("hidden");
      els.chatView.classList.add("hidden");
      els.settingsView.classList.remove("hidden");
      const changedPage = state.settings.page !== page;
      state.settings.page = page;
      if (changedPage) clearSheets();
      sendWS({ type: "settings_get" });
      if ((page === "automations" || page === "index") && isAdminUser()) {
        sendWS({ type: "automations_list" });
      }
      if (page === "usage" || (page === "index" && !state.settings.usage && !state.settings.usageLoading)) {
        requestSettingsUsage();
      }
      renderSettings();
      if (changedPage) els.settingsScroll.scrollTop = 0;
    }

    function closeSettingsView({ silent = false } = {}) {
      if (!state.settings.page) return;
      clearSheets();
      state.settings.page = null;
      els.settingsView.classList.add("hidden");
      if (!silent) els.chatView.classList.remove("hidden");
    }

    function sheetOpen() {
      const s = state.settings;
      return Boolean(
        s.sheet ||
          (s.customProviderEdit !== null && s.customProviderEdit !== undefined) ||
          s.automationEditId
      );
    }

    function clearSheets() {
      state.settings.sheet = null;
      state.settings.customProviderEdit = null;
      state.settings.automationEditId = null;
    }

    function openSheet(name) {
      state.settings.sheet = name;
      state.settings.focusSheet = true;
      renderSettings();
    }

    function closeSheet() {
      clearSheets();
      renderSettings();
    }

    function settingsGoBack() {
      if (sheetOpen()) {
        closeSheet();
        return;
      }
      const page = state.settings.page;
      if (page && PAGE_PARENT[page]) openSettings(PAGE_PARENT[page]);
      else if (page && page !== "index") openSettings("index");
      else closeSettingsView();
    }

    function requestSettingsUsage() {
      state.settings.usageLoading = true;
      sendWS({ type: "run_local_command", command: "usage" });
    }

    function restartOpenCode() {
      state.settings.agyChanged = false;
      state.settings.mcpChanged = false;
      showToast("Restarting OpenCode…");
      sendWS({ type: "restart_acp" });
      renderSettings();
    }

    function agyUpdate(patch) {
      if (state.isAdmin === false) {
        showToast("Administrator access required.");
        return;
      }
      const d = sData();
      if (d.opencode) Object.assign(d.opencode, patch);
      const keys = Object.keys(patch || {});
      if (keys.some((k) => k !== "model")) {
        state.settings.agyChanged = true;
      }
      sendWS({ type: "settings_update", scope: "opencode", patch });
      renderSettings();
    }

    function addonUpdate(patch) {
      if (state.isAdmin === false) {
        showToast("Administrator access required.");
        return;
      }
      const d = sData();
      if (d.addon) Object.assign(d.addon, patch);
      sendWS({ type: "settings_update", scope: "addon", patch });
      renderSettings();
    }

    function settingsAction(action, args = {}) {
      if (state.isAdmin === false) {
        showToast("Administrator access required.");
        return;
      }
      const key = args.name || args.slug || "";
      state.settings.busy[action + ":" + key] = true;
      state.settings.confirmKey = null;
      sendWS({ type: "settings_action", action, args });
      renderSettings();
    }

    function isBusy(action, name) {
      if (name !== undefined) return Boolean(state.settings.busy[action + ":" + name]);
      return Object.keys(state.settings.busy).some((k) => k.startsWith(action + ":"));
    }

    // --- building blocks ---------------------------------------------------

    // Section heading. An optional action (label + handler) sits on the right.
    function setHeader(title, action) {
      return h(
        "div",
        { class: "set-h" },
        h("h2", { text: title }),
        action && action.label
          ? h("button", { type: "button", class: "text-btn", text: action.label, disabled: Boolean(action.disabled), onclick: action.onClick })
          : null
      );
    }

    function setGroup(...rows) {
      return h("div", { class: "set-group" }, rows);
    }

    function setNote(text, cls = "") {
      return h("p", { class: "set-note " + cls, text });
    }

    function setIntro(text) {
      return h("p", { class: "set-intro", text });
    }

    // Config keys stay out of sight; they show as a tooltip and feed search.
    function labelBlock(label, key, desc) {
      return h(
        "span",
        { class: "set-label", title: key ? "Config: " + key : null },
        h("span", { class: "set-title", text: label }),
        desc ? h("span", { class: "set-desc", text: desc }) : null
      );
    }

    function linkRow(label, value, page, desc) {
      return h(
        "button",
        { class: "set-row set-link", type: "button", onclick: () => openSettings(page) },
        labelBlock(label, null, desc),
        value !== undefined && value !== null && value !== "" ? h("span", { class: "set-value", text: value }) : null,
        h("span", { class: "set-chevron", html: CHEVRON })
      );
    }

    function actionRow(label, value, onClick, desc, { disabled = false } = {}) {
      return h(
        "button",
        { class: "set-row set-link", type: "button", disabled, onclick: onClick },
        labelBlock(label, null, desc),
        value !== undefined && value !== null && value !== "" ? h("span", { class: "set-value", text: value }) : null,
        h("span", { class: "set-chevron", html: CHEVRON })
      );
    }

    function valueRow(label, value, key, desc) {
      return h("div", { class: "set-row" }, labelBlock(label, key, desc), h("span", { class: "set-value", text: value }));
    }

    function switchEl(on, label, onToggle, disabled) {
      return h(
        "button",
        {
          class: "set-switch" + (on ? " on" : ""),
          type: "button",
          role: "switch",
          "aria-checked": on ? "true" : "false",
          "aria-label": label,
          disabled: Boolean(disabled),
          onclick: () => onToggle(!on),
        },
        h("i")
      );
    }

    function toggleRow(label, key, on, onToggle, { disabled = false, desc = "" } = {}) {
      return h("div", { class: "set-row" }, labelBlock(label, key, desc), switchEl(on, label, onToggle, disabled));
    }

    function segmented(label, options, current, onPick, { disabled = false } = {}) {
      return h(
        "div",
        { class: "set-seg", role: "group", "aria-label": label },
        options.map((o) =>
          h("button", {
            type: "button",
            class: o.value === current ? "on" : "",
            "aria-pressed": o.value === current ? "true" : "false",
            disabled: disabled || Boolean(o.disabled),
            text: o.name,
            onclick: () => onPick(o.value),
          })
        )
      );
    }

    function radioRow(title, desc, tag, selected, onPick, { disabled = false, note = "" } = {}) {
      return h(
        "button",
        {
          class: "set-row set-radio" + (selected ? " on" : ""),
          type: "button",
          role: "radio",
          "aria-checked": selected ? "true" : "false",
          disabled,
          onclick: onPick,
        },
        h("span", { class: "set-radio-dot", "aria-hidden": "true" }, h("i")),
        h(
          "span",
          { class: "set-label" },
          h("span", { class: "set-title", text: title }),
          desc ? h("span", { class: "set-desc", text: desc }) : null,
          note ? h("span", { class: "set-pill", text: note }) : null
        ),
        tag ? h("span", { class: "set-tag", text: tag }) : null
      );
    }

    function btn(label, onClick, { cls = "", disabled = false, busy = false } = {}) {
      return h("button", {
        type: "button",
        class: "set-btn " + cls,
        disabled: disabled || busy,
        text: busy ? "Working…" : label,
        onclick: onClick,
      });
    }

    // Two-tap confirm for anything that deletes or signs out.
    function confirmBtn(key, label, onConfirm, { cls = "danger", disabled = false, busy = false } = {}) {
      const armed = state.settings.confirmKey === key;
      return btn(armed ? "Tap again to confirm" : label, () => {
        if (armed) {
          clearTimeout(state.settings.confirmTimer);
          state.settings.confirmKey = null;
          onConfirm();
          return;
        }
        state.settings.confirmKey = key;
        clearTimeout(state.settings.confirmTimer);
        state.settings.confirmTimer = setTimeout(() => {
          if (state.settings.confirmKey === key) {
            state.settings.confirmKey = null;
            renderSettings();
          }
        }, 4000);
        renderSettings();
      }, { cls: cls + (armed ? " armed" : ""), disabled, busy });
    }

    function iconBtn(label, onClick, { disabled = false } = {}) {
      return h("button", { type: "button", class: "set-icon-btn", "aria-label": label, title: label, html: CROSS, disabled, onclick: onClick });
    }

    function draftInput(key, attrs = {}) {
      const input = h(attrs.multiline ? "textarea" : "input", {
        class: "set-input" + (attrs.mono === false ? "" : " mono"),
        "data-draft": key,
        id: "set-" + key,
        type: attrs.multiline ? null : attrs.type || "text",
        placeholder: attrs.placeholder || "",
        autocomplete: "off",
        autocapitalize: "off",
        spellcheck: "false",
        rows: attrs.multiline ? 3 : null,
        disabled: Boolean(attrs.disabled),
      });
      input.value = settingsDrafts[key] !== undefined ? settingsDrafts[key] : attrs.initial || "";
      input.addEventListener("input", () => {
        settingsDrafts[key] = input.value;
      });
      if (attrs.onEnter && !attrs.multiline) {
        input.addEventListener("keydown", (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            attrs.onEnter();
          }
        });
      }
      return input;
    }

    function fieldLabel(forKey, text, hint) {
      return h("label", { class: "set-field-label", for: "set-" + forKey }, text, hint ? h("span", { class: "set-hint", text: hint }) : null);
    }

    function takeDraft(key, fallback = "") {
      const raw = settingsDrafts[key] !== undefined ? settingsDrafts[key] : fallback;
      const v = String(raw || "").trim();
      delete settingsDrafts[key];
      return v;
    }

    // Queue a bottom sheet (dialog on desktop) for the page being rendered.
    function sheet(title, body, { onCancel = closeSheet } = {}) {
      pendingSheet = { title, body, onCancel };
      return null;
    }

    function renderSheet() {
      if (!pendingSheet) return null;
      const { title, body, onCancel } = pendingSheet;
      return h(
        "div",
        { class: "set-sheet-wrap" },
        h("div", { class: "set-sheet-scrim", "aria-hidden": "true", onclick: onCancel }),
        h(
          "section",
          { class: "set-sheet", role: "dialog", "aria-modal": "true", "aria-labelledby": "set-sheet-title" },
          h(
            "div",
            { class: "set-sheet-head" },
            h("h2", { id: "set-sheet-title", text: title }),
            h("button", { type: "button", class: "text-btn", text: "Cancel", onclick: onCancel })
          ),
          h("div", { class: "set-sheet-body" }, body)
        )
      );
    }

    function normalizeNotifyService(raw) {
      const value = String(raw || "").trim().toLowerCase();
      if (!value) return "";
      const slug = value.startsWith("notify.") ? value.slice(7) : value;
      return /^[a-z0-9_]{1,128}$/.test(slug) ? "notify." + slug : "";
    }

    function fallbackNotifyName(service) {
      const slug = String(service || "").replace(/^notify\./, "");
      if (slug.startsWith("mobile_app_")) {
        const device = slug.slice("mobile_app_".length).replace(/_/g, " ").trim();
        const label = device ? device.replace(/\b\w/g, (c) => c.toUpperCase()) : "Mobile app";
        return "Mobile app · " + label;
      }
      if (slug === "persistent_notification") return "Home Assistant notifications";
      if (slug === "notify") return "All notify services";
      return slug ? slug.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) : "Notification service";
    }

    function configuredNotifyServices(addon) {
      const merged = [];
      if (Array.isArray(addon.notify_services)) merged.push(...addon.notify_services);
      if (addon.notify_service) merged.push(addon.notify_service);
      const out = [];
      merged.forEach((raw) => {
        const service = normalizeNotifyService(raw);
        if (service && !out.includes(service)) out.push(service);
      });
      return out;
    }

    function notifyDevicesFor(data) {
      const addon = data.addon || {};
      const seen = new Set();
      const items = [];
      (Array.isArray(data.notify_services) ? data.notify_services : []).forEach((item) => {
        const service = normalizeNotifyService(item && (item.service || item.slug));
        if (!service || seen.has(service)) return;
        seen.add(service);
        items.push({
          service,
          name: String((item && item.name) || fallbackNotifyName(service)),
          description: String((item && item.description) || ""),
        });
      });
      configuredNotifyServices(addon).forEach((service) => {
        if (seen.has(service)) return;
        seen.add(service);
        items.push({ service, name: fallbackNotifyName(service), description: "" });
      });
      return items;
    }

    function notifySummary(addon) {
      const count = configuredNotifyServices(addon).length;
      if (!count) return "Off";
      return `${count} device${count === 1 ? "" : "s"}`;
    }

    function noticeBlock() {
      const out = [];
      const n = state.settings.notice;
      if (n) {
        const text = String(n.text || "");
        const body =
          text.includes("\n") || text.length > 120
            ? h("pre", {
                class: "set-mono-text",
                style: "flex:1; margin:0; white-space:pre-wrap; overflow:auto; max-height:240px;",
                text,
              })
            : h("span", { text });
        out.push(
          h(
            "div",
            { class: "set-notice" + (n.ok ? "" : " error"), role: n.ok ? "status" : "alert" },
            body,
            h("button", { type: "button", class: "text-btn", text: "Dismiss", onclick: () => { state.settings.notice = null; renderSettings(); } })
          )
        );
      }
      if (state.settings.addonChanged) {
        out.push(
          h(
            "div",
            { class: "set-notice restart", role: "status" },
            h("span", { text: "Add-on options saved. They apply after the add-on restarts." }),
            btn("Restart add-on", () => settingsAction("addon_restart"), { cls: "primary", busy: isBusy("addon_restart") })
          )
        );
      } else if (state.settings.mcpChanged) {
        out.push(
          h(
            "div",
            { class: "set-notice restart", role: "status" },
            h("span", { text: "MCP servers changed. Restart OpenCode to connect." }),
            btn("Restart OpenCode", restartOpenCode, { cls: "primary" })
          )
        );
      } else if (state.settings.agyChanged) {
        out.push(
          h(
            "div",
            { class: "set-notice restart", role: "status" },
            h("span", { text: "Saved. Running chats pick this up after a restart." }),
            btn("Restart OpenCode", restartOpenCode, { cls: "primary" })
          )
        );
      }
      return out;
    }

    // --- navigation: summaries, search, sidebar ------------------------------

    function modeName(value) {
      const m = NEW_CHAT_MODES.find((x) => x.value === value);
      return m ? m.name : value || "Ask first";
    }

    function presetIsOn(preset, rules) {
      const key = (r) => `${r.action}\u0000${r.resource}\u0000${r.effect}`;
      return preset.rules.every((r) => rules.some((x) => key(x) === key(r)));
    }

    function plural(n, word) {
      return `${n} ${word}${n === 1 ? "" : "s"}`;
    }

    // One-line state summary for each page row, plus whether it needs attention.
    function pageSummary(page) {
      const d = sData();
      const opencode = d.opencode || {};
      const addon = d.addon || {};
      switch (page) {
        case "models": {
          const provider = state.authRequired ? "No provider connected" : "Connected";
          return { text: `${provider} · default ${opencode.model || "OpenCode default"}`, attention: Boolean(state.authRequired) };
        }
        case "permissions": {
          const rules = Array.isArray(opencode.permissions) ? opencode.permissions : [];
          const on = PERMISSION_PRESETS.filter((p) => presetIsOn(p, rules)).length;
          return { text: `${modeName(addon.execution_mode || "default")} · ${on} shortcut${on === 1 ? "" : "s"} on` };
        }
        case "tools": {
          const apps = (d.apps || []).filter((a) => a.enabled).length;
          const parts = [plural((d.mcp || []).length, "MCP server")];
          if (apps) parts.push(plural(apps, "app"));
          parts.push(plural((d.skills || []).length, "skill"));
          return { text: parts.join(" · ") };
        }
        case "automations": {
          const items = Array.isArray(state.settings.automations) ? state.settings.automations : [];
          const active = items.filter((a) => a.status !== "paused").length;
          return { text: items.length ? `${active} active${items.length > active ? ` · ${items.length - active} paused` : ""}` : "None yet" };
        }
        case "health": {
          const hs = d.home_status || {};
          if (!hs.available) return { text: "Status unavailable" };
          const un = Number(hs.unavailableCount) || 0;
          const low = Number(hs.lowBatteryCount) || 0;
          if (!un && !low) return { text: "All entities available" };
          return { text: `${un} unavailable · ${low} low battery`, attention: true };
        }
        case "backups": {
          const list = Array.isArray(d.backups) ? d.backups : [];
          if (!list.length) return { text: "No backups yet" };
          const latest = list.map((b) => String(b.date || "")).sort().pop();
          return { text: `${plural(list.length, "backup")}${latest ? " · latest " + formatBackupDate(latest) : ""}` };
        }
        case "notifications":
          return { text: notifySummary(addon) };
        case "appearance": {
          const pref = getThemePreference();
          const theme = (UI_THEMES || []).find((t) => t.id === getUiThemeId());
          const prefLabel = { system: "System", light: "Light", dark: "Dark" }[pref] || "System";
          return { text: theme ? `${prefLabel} · ${theme.label} theme` : prefLabel };
        }
        case "voice":
          if (!isVoiceInputSupported()) return { text: "Not available in this browser" };
          return { text: `${getVoiceInputEnabled() ? "On" : "Off"} · ${getEffectiveVoiceLang()}` };
        case "usage":
          return { text: usageSummary() || "Not loaded" };
        case "users": {
          const allowed = Array.isArray(addon.allowed_non_admin_users) ? addon.allowed_non_admin_users.length : 0;
          return { text: `${allowed ? plural(allowed, "non-admin") : "Admins only"} · ${addon.per_user_chats ? "separate chats" : "shared chats"}` };
        }
        case "storage": {
          const conv = d.conversations || {};
          return { text: conv.count ? `${plural(conv.count, "chat")}${conv.size ? " · " + conv.size : ""}` : "None" };
        }
        case "updates":
          return { text: `${d.version ? "v" + d.version : "Version unknown"} · auto-update ${addon.opencode_auto_update === false ? "off" : "on"}` };
        default:
          return { text: "" };
      }
    }

    function navRow(item) {
      const summary = pageSummary(item.page);
      return h(
        "button",
        { class: "set-row set-link set-nav-row", type: "button", onclick: () => openSettings(item.page) },
        h("span", { class: "set-ic tone-" + item.tone, html: icon(item.icon) }),
        labelBlock(SETTINGS_PAGES[item.page], null, summary.text),
        summary.attention ? h("span", { class: "set-attn", role: "img", "aria-label": "Needs attention" }) : null,
        h("span", { class: "set-chevron", html: CHEVRON })
      );
    }

    function visibleGroups() {
      return NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => pageVisible(i.page)) })).filter((g) => g.items.length);
    }

    function modelProviderName(m, useProviderField) {
      const raw = useProviderField
        ? String(m.provider || String(m.id || "").split("/")[0] || "").trim()
        : String(m.providerName || "").trim();
      return raw || "Other";
    }

    function modelFilterEmpty(clear) {
      return h(
        "div",
        { class: "set-row set-empty" },
        h("span", { class: "set-label", text: "No models match these filters." }),
        btn("Clear filters", clear, { cls: "compact" })
      );
    }

    function filterModelList(models, keys, providerOf) {
      const query = String(state.settings[keys.query] || "").trim().toLowerCase();
      const providers = Array.from(new Set(models.map(providerOf))).sort((a, b) => a.localeCompare(b));
      const desired = String(state.settings[keys.provider] || "");
      const provider = providers.length > 1 && providers.includes(desired) ? desired : "";
      const filtered = models.filter((m) => {
        const p = providerOf(m);
        if (provider && p !== provider) return false;
        if (!query) return true;
        return `${m.name || ""} ${m.id || ""} ${p}`.toLowerCase().includes(query);
      });
      const clear = () => {
        state.settings[keys.query] = "";
        state.settings[keys.provider] = "";
        renderSettings();
      };
      const input = h("input", {
        class: "set-search-input",
        type: "search",
        id: "set-filter-" + keys.query,
        "data-draft": "filter-" + keys.query,
        placeholder: "Filter models",
        "aria-label": "Filter models",
        autocomplete: "off",
        spellcheck: "false",
      });
      input.value = state.settings[keys.query] || "";
      input.addEventListener("input", () => {
        state.settings[keys.query] = input.value;
        renderSettings();
      });
      const bar = h(
        "div",
        { class: "set-filter" },
        h("label", { class: "set-search" }, h("span", { class: "set-search-icon", html: icon("search") }), input),
        providers.length > 1
          ? h(
              "select",
              {
                class: "set-select set-filter-provider",
                "aria-label": "Filter models by provider",
                "data-draft": "filter-provider-" + keys.query,
                onchange: (e) => {
                  state.settings[keys.provider] = e.target.value;
                  renderSettings();
                },
              },
              h("option", { value: "", selected: provider === "", text: "All providers" }),
              providers.map((p) => h("option", { value: p, selected: provider === p, text: p }))
            )
          : null
      );
      return { filtered, bar, clear };
    }

    function searchInput(where) {
      const input = h("input", {
        class: "set-search-input",
        type: "search",
        id: "set-search-" + where,
        "data-draft": "search-" + where,
        placeholder: "Search settings",
        "aria-label": "Search settings",
        autocomplete: "off",
        spellcheck: "false",
      });
      input.value = state.settings.searchQuery || "";
      input.addEventListener("input", () => {
        state.settings.searchQuery = input.value;
        if (state.settings.page !== "index") {
          state.settings.page = "index";
          clearSheets();
        }
        renderSettings();
      });
      return h("label", { class: "set-search" }, h("span", { class: "set-search-icon", html: icon("search") }), input);
    }

    function searchMatches(query) {
      const words = query.toLowerCase().split(/\s+/).filter(Boolean);
      const matches = (hay) => words.every((w) => hay.includes(w));
      const out = [];
      if (matches(("this chat " + SESSION_KEYWORDS).toLowerCase())) {
        out.push({ page: "session", icon: "chat", tone: "accent" });
      }
      visibleGroups().forEach((g) =>
        g.items.forEach((item) => {
          const hay = `${SETTINGS_PAGES[item.page]} ${g.title} ${item.keywords}`.toLowerCase();
          if (matches(hay)) out.push(item);
        })
      );
      return out;
    }

    function renderSideNav() {
      const current = PAGE_PARENT[state.settings.page] || state.settings.page;
      const item = (page, iconName, label) =>
        h(
          "button",
          {
            type: "button",
            class: "set-sidenav-item" + (current === page ? " on" : ""),
            "aria-current": current === page ? "page" : null,
            onclick: () => openSettings(page),
          },
          h("span", { class: "set-sidenav-ic", html: icon(iconName) }),
          h("span", { text: label })
        );
      return h(
        "nav",
        { class: "set-sidenav", "aria-label": "Settings sections" },
        searchInput("nav"),
        item("index", "gauge", "Overview"),
        item("session", "chat", "This chat"),
        visibleGroups().map((g) => [
          h("p", { class: "set-sidenav-h", text: g.title }),
          g.items.map((i) => item(i.page, i.icon, SETTINGS_PAGES[i.page])),
        ])
      );
    }

    // --- pages -------------------------------------------------------------

    function renderSettings() {
      let page = state.settings.page;
      if (!page) return;
      if (PAGE_ALIASES[page]) page = state.settings.page = PAGE_ALIASES[page];
      els.settingsTitle.textContent = SETTINGS_PAGES[page] || "Settings";
      els.settingsBackLabel.textContent =
        page === "index" ? "Chat" : PAGE_PARENT[page] ? "Back" : "Settings";
      els.btnSettingsDone.classList.toggle("hidden", page !== "index");

      const active = typeof document !== "undefined" ? document.activeElement : null;
      const focusKey = active && active.dataset ? active.dataset.draft : null;
      const selStart = focusKey && active.selectionStart;
      const scrollTop = els.settingsScroll.scrollTop;

      const builders = {
        index: renderSettingsIndex,
        session: renderSettingsSession,
        models: renderSettingsModels,
        permissions: renderSettingsPermissions,
        rules: renderSettingsRules,
        tools: renderSettingsTools,
        automations: renderSettingsAutomations,
        health: renderSettingsHealth,
        backups: renderSettingsBackups,
        notifications: renderSettingsNotifications,
        appearance: renderSettingsAppearance,
        voice: renderSettingsVoice,
        usage: renderSettingsUsage,
        users: renderSettingsUsers,
        storage: renderSettingsStorage,
        updates: renderSettingsUpdates,
      };
      pendingSheet = null;
      const content = (builders[page] || renderSettingsIndex)();
      const body = h(
        "div",
        { class: "set-layout" },
        renderSideNav(),
        h(
          "div",
          { class: "set-page set-page-" + page },
          h("h2", { class: "set-page-title", text: SETTINGS_PAGES[page] }),
          noticeBlock(),
          content
        ),
        renderSheet()
      );
      els.settingsBody.replaceChildren(body);
      els.settingsScroll.scrollTop = scrollTop;

      const canQuery = typeof els.settingsBody.querySelector === "function";
      if (canQuery && state.settings.focusSheet) {
        state.settings.focusSheet = false;
        const first = els.settingsBody.querySelector(".set-sheet input, .set-sheet textarea, .set-sheet select");
        if (first) first.focus();
      } else if (canQuery && focusKey) {
        const again = els.settingsBody.querySelector(`[data-draft="${CSS.escape(focusKey)}"]`);
        if (again) {
          again.focus();
          try {
            if (typeof selStart === "number") again.setSelectionRange(selStart, selStart);
          } catch (_) {}
        }
      }
    }

    function loadingNote() {
      return state.settings.data ? null : setNote("Loading settings…");
    }

    function renderSettingsIndex() {
      const d = sData();
      const c = getSessionControls();
      const pct = contextPercent();
      const readOnlyNonAdmin = state.isAdmin === false;
      const query = String(state.settings.searchQuery || "").trim();

      const status = h(
        "div",
        { class: "set-status" },
        h("span", { class: "conn-dot " + (state.acpConnected ? "online" : "offline"), "aria-hidden": "true" }),
        h(
          "span",
          { class: "set-status-text" },
          h("span", { class: "set-status-title", text: state.acpConnected ? "OpenCode is connected" : "OpenCode is not connected" }),
          h("span", { class: "set-status-sub", text: d.version || state.agentVersion ? `v${d.version || state.agentVersion}` : "" })
        ),
        readOnlyNonAdmin ? null : btn("Restart", restartOpenCode)
      );

      const search = h("div", { class: "set-index-search" }, searchInput("index"));

      if (query) {
        const results = searchMatches(query);
        return [
          search,
          setHeader(results.length ? "Results" : "No results"),
          results.length
            ? setGroup(results.map(navRow))
            : setNote(`Nothing matches “${query}”. Try a word like model, MCP, backup or notify.`),
        ];
      }

      return [
        search,
        status,
        readOnlyNonAdmin
          ? setNote("You're signed in as a Home Assistant user without admin rights, so some settings are view-only.")
          : null,
        loadingNote(),
        setHeader("This chat"),
        setGroup(
          linkRow("Model", c.activeModel ? c.activeModel.name : "—", "session"),
          linkRow("Effort", c.activeThink ? c.activeThink.name : "—", "session"),
          linkRow("Mode", c.activeMode ? c.activeMode.name : "—", "session"),
          contextRow(pct)
        ),
        visibleGroups().map((g) => [setHeader(g.title), setGroup(g.items.map(navRow))]),
        h(
          "div",
          { class: "set-actions set-index-actions" },
          readOnlyNonAdmin
            ? null
            : h("button", { type: "button", class: "set-btn set-btn-icon", onclick: openTerminalView }, h("span", { html: icon("terminal") }), "Terminal"),
          h("button", { type: "button", class: "set-btn set-btn-icon", onclick: () => renderHelpModal() }, h("span", { html: icon("slash") }), "Slash commands")
        ),
      ];
    }

    function contextRow(pct) {
      return h(
        "div",
        { class: "set-row set-meter" },
        h("div", { class: "set-meter-top" }, h("span", { text: "Context used" }), h("span", { class: "set-mono-text muted", text: pct === null ? "—" : pct + "%" })),
        h("div", { class: "set-bar" }, h("div", { class: "set-bar-fill", style: `width:${pct || 0}%` }))
      );
    }

    function renderSettingsSession() {
      const c = getSessionControls();
      const opencode = sData().opencode || {};
      const models = c.modelChoices || [];
      const efforts = c.effortOptions || [];
      const currentModelId = c.currentModelId || "";
      const currentEffort = c.currentEffort || "";
      const modeRows = (c.modeOptions || [])
        .filter((m) => m.value !== "turbo")
        .map((m) =>
          radioRow(m.name, m.description || MODE_DESCRIPTIONS[m.value] || "", "", m.value === c.effectiveMode, () => setSessionMode(m.value))
        );
      const pct = contextPercent();
      const defaultModel = currentModelId
        ? currentEffort && currentEffort !== "default"
          ? `${currentModelId}#${currentEffort}`
          : currentModelId
        : "";
      const isDefault = Boolean(opencode.model && defaultModel && opencode.model === defaultModel);
      const sessionFilter = models.length
        ? filterModelList(models, { query: "sessionModelQuery", provider: "sessionModelProvider" }, (m) =>
            modelProviderName(m, false)
          )
        : null;

      return [
        !state.acpConnected && !models.length ? setNote("These load once OpenCode is connected.") : null,
        setHeader("Model"),
        models.length
          ? [
              sessionFilter.bar,
              setGroup(
                sessionFilter.filtered.length
                  ? sessionFilter.filtered.map((m) =>
                      radioRow(m.name, m.providerName || "", "", m.id === currentModelId, () =>
                        chooseModel ? chooseModel(m.id) : setSessionModel(m.id)
                      )
                    )
                  : modelFilterEmpty(sessionFilter.clear)
              ),
            ]
          : setGroup(h("div", { class: "set-row set-empty", text: "No models reported by OpenCode yet." })),

        setHeader("Effort"),
        efforts.length
          ? segmented("Effort", efforts, currentEffort, setSessionEffort)
          : setGroup(h("div", { class: "set-row set-empty", text: "This model has no effort levels." })),
        setNote("Higher effort thinks longer and uses more quota."),

        setHeader("Mode"),
        modeRows.length ? setGroup(modeRows) : setGroup(h("div", { class: "set-row set-empty", text: "No modes reported by OpenCode yet." })),

        setHeader("Context"),
        setGroup(contextRow(pct)),

        setHeader("New chats"),
        h(
          "div",
          { class: "set-actions" },
          btn(isDefault ? "Default for new chats" : "Use this model for new chats", () => agyUpdate({ model: defaultModel }), {
            disabled: !defaultModel || isDefault,
          }),
          opencode.model ? btn("Reset default", () => agyUpdate({ model: "" })) : null
        ),
        setNote(`New chats start with ${opencode.model || "OpenCode's default model"}.`),
      ];
    }

    function renderCustomProviders() {
      const providers = Array.isArray(sData().custom_providers) ? sData().custom_providers : [];
      const editingId = state.settings.customProviderEdit;
      const formOpen = editingId !== null && editingId !== undefined;
      const readDraft = (key, fallback = "") =>
        String(settingsDrafts[key] !== undefined ? settingsDrafts[key] : fallback).trim();
      const clearDrafts = () => {
        ["cp-id", "cp-name", "cp-baseurl", "cp-apikey", "cp-models"].forEach((key) => delete settingsDrafts[key]);
      };
      const buildPatch = () => {
        const patch = {};
        providers.forEach((p) => {
          const models = {};
          (p.models || []).forEach((m) => {
            models[m.id] = m.name || m.id;
          });
          patch[p.id] = { name: p.name, baseURL: p.baseURL, models };
        });
        return patch;
      };
      const startEdit = (provider) => {
        clearDrafts();
        settingsDrafts["cp-id"] = provider ? provider.id : "";
        settingsDrafts["cp-name"] = provider ? provider.name : "";
        settingsDrafts["cp-baseurl"] = provider ? provider.baseURL : "";
        settingsDrafts["cp-models"] = provider
          ? (provider.models || []).map((m) => (m.name && m.name !== m.id ? `${m.id}: ${m.name}` : m.id)).join("\n")
          : "";
        state.settings.customProviderEdit = provider ? provider.id : "";
        state.settings.focusSheet = true;
        renderSettings();
      };
      const cancelEdit = () => {
        clearDrafts();
        state.settings.customProviderEdit = null;
        renderSettings();
      };
      const submit = () => {
        const id = editingId === "" ? readDraft("cp-id") : editingId;
        const name = readDraft("cp-name");
        const baseURL = readDraft("cp-baseurl");
        const apiKey = readDraft("cp-apikey");
        const models = {};
        readDraft("cp-models")
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean)
          .forEach((line) => {
            const match = line.match(/^(.*?):\s+(.+)$/);
            const mid = (match ? match[1] : line).trim();
            const mname = (match ? match[2] : line).trim();
            if (mid) models[mid] = mname || mid;
          });
        if (!id || !name || !baseURL || !Object.keys(models).length) {
          state.settings.notice = {
            ok: false,
            text: "Enter a provider ID, name, base URL, and at least one model.",
          };
          renderSettings();
          return;
        }
        const patch = buildPatch();
        const entry = { name, baseURL, models };
        if (apiKey) entry.apiKey = apiKey;
        patch[id] = entry;
        sendWS({ type: "settings_update", scope: "custom_providers", patch });
        cancelEdit();
      };
      const remove = (pid) => {
        const patch = buildPatch();
        delete patch[pid];
        if (state.settings.customProviderEdit === pid) {
          clearDrafts();
          state.settings.customProviderEdit = null;
        }
        sendWS({ type: "settings_update", scope: "custom_providers", patch });
        renderSettings();
      };

      const rows = providers.map((p) => {
        const modelList = (p.models || []).map((m) => m.id).join(", ");
        const summary = [p.baseURL, modelList, p.apiKeySet ? "key set" : "no key"].filter(Boolean).join(" · ");
        return h(
          "div",
          { class: "set-row" },
          labelBlock(p.name || p.id, null, summary),
          btn("Edit", () => startEdit(p), { cls: "compact" }),
          confirmBtn(
            "custom-provider-delete:" + p.id,
            "Delete",
            () => remove(p.id),
            { cls: "danger compact" }
          )
        );
      });
      if (!rows.length) rows.push(h("div", { class: "set-row set-empty", text: "No custom providers." }));

      if (formOpen) {
        sheet(
          editingId ? "Edit provider" : "New provider",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("cp-id", "Provider ID", "e.g. ollama"),
            draftInput("cp-id", { disabled: Boolean(editingId), placeholder: "ollama" }),
            fieldLabel("cp-name", "Name"),
            draftInput("cp-name", { placeholder: "Ollama", mono: false }),
            fieldLabel("cp-baseurl", "Base URL"),
            draftInput("cp-baseurl", { placeholder: "http://host:11434/v1" }),
            fieldLabel("cp-apikey", "API key"),
            draftInput("cp-apikey", { placeholder: "leave blank to keep the current key" }),
            fieldLabel("cp-models", "Models, one per line"),
            draftInput("cp-models", { multiline: true, placeholder: "model-id: Display name\nmodel-id" }),
            btn(editingId ? "Save changes" : "Add provider", submit, { cls: "primary" })
          ),
          { onCancel: cancelEdit }
        );
      }

      return [
        setHeader("Custom providers", { label: "New provider", onClick: () => startEdit(null) }),
        setGroup(rows),
        setNote(
          "Any OpenAI-compatible endpoint, such as Ollama, LM Studio or vLLM. Its models appear in the model picker; the API key is kept in the add-on's protected config."
        ),
      ];
    }

    function renderModelRestrictions() {
      const d = sData();
      const restrictions =
        d.model_restrictions && typeof d.model_restrictions === "object"
          ? d.model_restrictions
          : {};
      const models = Array.isArray(d.models) ? d.models : [];
      const haUsers = Array.isArray(d.ha_users) ? d.ha_users : [];
      const addon = d.addon && typeof d.addon === "object" ? d.addon : {};
      const allowedEntries = Array.isArray(addon.allowed_non_admin_users)
        ? addon.allowed_non_admin_users.map((x) => String(x).trim()).filter(Boolean)
        : [];
      const users = [];
      const seen = new Set();
      const addUser = (userId, name, subtitle) => {
        const uid = String(userId || "").trim();
        if (!uid || seen.has(uid)) return;
        seen.add(uid);
        users.push({ userId: uid, name: String(name || uid), subtitle: String(subtitle || "") });
      };
      haUsers.forEach((u) => {
        if (!u || typeof u !== "object") return;
        const uid = String(u.userId || "").trim();
        if (!uid) return;
        if (!u.allowed && !Object.prototype.hasOwnProperty.call(restrictions, uid)) return;
        addUser(
          uid,
          u.name || u.username || uid,
          [u.username ? "@" + u.username : "", u.allowed ? "" : "Not in allowed_non_admin_users"].filter(Boolean).join(" · ")
        );
      });
      allowedEntries.forEach((entry) => {
        if (haUsers.some((u) => u && (String(u.userId || "") === entry || String(u.username || "") === entry))) return;
        if (haUsers.length === 0) addUser(entry, entry, "Configured user");
      });
      Object.keys(restrictions).forEach((uid) => {
        if (seen.has(uid)) return;
        const info = restrictions[uid] || {};
        addUser(uid, info.name || uid, "Saved restrictions");
      });

      const rows = users.map((u) => {
        const info = restrictions[u.userId] || {};
        const entries = Array.isArray(info.entries) ? info.entries : [];
        const invalid = Array.isArray(info.invalid) ? info.invalid : [];
        const summary = entries.length
          ? `${entries.length} model${entries.length === 1 ? "" : "s"} allowed` + (invalid.length ? ` · ${invalid.length} unavailable` : "")
          : "Default model only";
        const startEdit = () => {
          state.settings.restrictionModelQuery = "";
          state.settings.restrictionModelProvider = "";
          restrictionUserId = u.userId;
          restrictionSelection = Array.from(new Set(entries.map((e) => String(e).split("#")[0])));
          restrictionEfforts = {};
          entries.forEach((entry) => {
            const text = String(entry);
            const hash = text.indexOf("#");
            if (hash > 0) {
              const base = text.slice(0, hash);
              if (!Object.prototype.hasOwnProperty.call(restrictionEfforts, base)) {
                restrictionEfforts[base] = text.slice(hash + 1);
              }
            }
          });
          openSheet("restrictions");
        };
        return h(
          "div",
          { class: "set-row" },
          labelBlock(u.name, null, [u.subtitle, summary].filter(Boolean).join(" · ")),
          btn("Choose models", startEdit, { cls: "compact" })
        );
      });
      if (!rows.length) {
        rows.push(
          h("div", {
            class: "set-row set-empty",
            text: "No non-admin users found yet. Add a user under allowed_non_admin_users in the add-on configuration, then reopen Settings.",
          })
        );
      }

      if (state.settings.sheet === "restrictions") {
        const target = users.find((u) => u.userId === restrictionUserId);
        const record = restrictions[restrictionUserId] || {};
        const selected = new Set(Array.isArray(restrictionSelection) ? restrictionSelection : []);
        const toggleModel = (id, on) => {
          if (on) selected.add(id);
          else selected.delete(id);
          restrictionSelection = Array.from(selected);
          renderSettings();
        };
        const saveSelection = () => {
          const uid = restrictionUserId;
          const chosen = Array.isArray(restrictionSelection) ? restrictionSelection : [];
          const next = [];
          Array.from(new Set(chosen)).forEach((base) => {
            const variant = String(restrictionEfforts[base] || "");
            next.push(variant ? `${base}#${variant}` : base);
          });
          state.settings.sheet = null;
          if (state.settings.data) {
            state.settings.data.model_restrictions = Object.assign({}, restrictions, {
              [uid]: Object.assign({}, record, { entries: next, invalid: [] }),
            });
          }
          sendWS({ type: "settings_update", scope: "model_restrictions", patch: { [uid]: next } });
          renderSettings();
        };
        const available = models.filter((m) => m && m.id);
        const restrictionFilter = available.length
          ? filterModelList(
              available,
              { query: "restrictionModelQuery", provider: "restrictionModelProvider" },
              (m) => modelProviderName(m, true)
            )
          : null;
        const modelRows = (restrictionFilter ? restrictionFilter.filtered : []).map((m) => {
          const id = String(m.id);
          const label = `${m.name || id}${m.provider ? ` (${m.provider})` : ""}`;
          const variants = Array.isArray(m.variants) ? m.variants : [];
          const effortSelect =
            selected.has(id) && variants.length
              ? h(
                  "select",
                  {
                    class: "set-select",
                    "aria-label": `Effort for ${label}`,
                    "data-restrict-effort": id,
                    onchange: (e) => {
                      restrictionEfforts[id] = e.target.value;
                    },
                  },
                  [["", "Any effort"], ...variants.map((v) => [String(v), String(v).charAt(0).toUpperCase() + String(v).slice(1)])].map(
                    ([value, text]) =>
                      h("option", {
                        value,
                        selected: String(restrictionEfforts[id] || "") === value,
                        text,
                      })
                  )
                )
              : null;
          return h(
            "div",
            { class: "set-row" },
            labelBlock(label, null, ""),
            h(
              "div",
              { class: "set-row-actions" },
              effortSelect,
              switchEl(selected.has(id), label, (next) => toggleModel(id, next))
            )
          );
        });
        sheet(
          `Models for ${target ? target.name : restrictionUserId || "user"}`,
          h(
            "div",
            { class: "set-form" },
            setNote("Checked models are selectable for this user; each can be restricted to one effort. With none checked they get the default model and effort only."),
            available.length
              ? [
                  restrictionFilter.bar,
                  h(
                    "div",
                    { class: "set-group" },
                    modelRows.length ? modelRows : modelFilterEmpty(restrictionFilter.clear)
                  ),
                ]
              : setNote("No models available. Connect a provider first."),
            h(
              "div",
              { class: "set-actions set-actions-tight" },
              btn("Save models", saveSelection, { cls: "primary" }),
              btn("Cancel", closeSheet)
            )
          )
        );
      }

      return [
        setHeader("Models each user can pick"),
        setGroup(rows),
        setNote("Select which models each non-admin user can pick. Anyone with no models selected gets the default model and effort only."),
      ];
    }

    function usageSummary() {
      const u = state.settings.usage;
      if (!u) return state.settings.usageLoading ? "Loading…" : "";
      if (u.session && typeof u.session === "object") {
        const pct =
          typeof u.session.contextPct === "number"
            ? u.session.contextPct
            : typeof u.session.context_percent === "number"
              ? u.session.context_percent
              : null;
        if (pct !== null) return `Context ${Math.round(pct)}%`;
        if (u.session.cost !== undefined) return `$${Number(u.session.cost).toFixed(4)} this chat`;
        const cost = (Array.isArray(u.session.details) ? u.session.details : []).find((x) => x && /^cost$/i.test(String(x.label || "")));
        if (cost) return `${cost.value} this chat`;
      }
      if (!Array.isArray(u.groups)) return state.settings.usageLoading ? "Loading…" : "";
      let lowest = null;
      u.groups.forEach((g) =>
        (g.buckets || []).forEach((b) => {
          const f = Number(b.remaining_fraction);
          if (!Number.isNaN(f) && (lowest === null || f < lowest)) lowest = f;
        })
      );
      return lowest === null ? "" : `${Math.round(lowest * 100)}% left`;
    }

    function formatAutomationTrigger(trigger) {
      const t = trigger && typeof trigger === "object" ? trigger : {};
      if (t.type === "cron") return `Cron ${t.cron || ""}`.trim();
      if (t.type === "every") return `Every ${t.every || ""}`.trim();
      return String(t.type || "Schedule");
    }

    function clearAutomationDrafts() {
      [
        "automation-name",
        "automation-prompt",
        "automation-trigger-type",
        "automation-cron",
        "automation-every-n",
        "automation-every-unit",
      ].forEach((key) => delete settingsDrafts[key]);
    }

    function renderAutomations() {
      const items = Array.isArray(state.settings.automations) ? state.settings.automations : [];
      const editingId = state.settings.automationEditId || "";
      const formOpen = Boolean(editingId) || state.settings.sheet === "automation";
      const readDraft = (key, fallback = "") =>
        String(settingsDrafts[key] !== undefined ? settingsDrafts[key] : fallback).trim();

      const startEdit = (item) => {
        const trigger = item.trigger && typeof item.trigger === "object" ? item.trigger : {};
        const type = trigger.type === "every" ? "every" : "cron";
        clearAutomationDrafts();
        settingsDrafts["automation-name"] = item.name || "";
        settingsDrafts["automation-prompt"] = item.prompt || "";
        settingsDrafts["automation-trigger-type"] = type;
        if (type === "cron") {
          settingsDrafts["automation-cron"] = trigger.cron || "";
        } else {
          const match = /^\s*(\d+)\s+(minute|minutes|hour|hours|day|days)\s*$/i.exec(String(trigger.every || ""));
          settingsDrafts["automation-every-n"] = match ? match[1] : "1";
          settingsDrafts["automation-every-unit"] = match ? match[2].toLowerCase() : "hours";
        }
        state.settings.automationEditId = item.id || "";
        state.settings.focusSheet = true;
        renderSettings();
      };

      const startCreate = () => {
        clearAutomationDrafts();
        state.settings.automationEditId = null;
        openSheet("automation");
      };

      const cancelEdit = () => {
        clearAutomationDrafts();
        state.settings.automationEditId = null;
        state.settings.sheet = null;
        renderSettings();
      };

      const rows = items.map((item) => {
        const parts = [item.status || "active"];
        if (typeof item.runCount === "number") parts.push(`${item.runCount} run${item.runCount === 1 ? "" : "s"}`);
        if (item.lastOutcome) parts.push(`last: ${item.lastOutcome}`);
        const paused = item.status === "paused";
        return h(
          "div",
          { class: "set-row set-row-wrap" },
          h(
            "span",
            { class: "set-label" },
            h("span", { class: "set-title", text: item.name || "Scheduled prompt" }),
            h("span", { class: "set-desc set-mono-desc", text: formatAutomationTrigger(item.trigger) }),
            h("span", { class: "set-desc", text: [item.prompt || "", parts.join(" · ")].filter(Boolean).join(" — ") })
          ),
          h(
            "div",
            { class: "set-row-actions" },
            btn(
              paused ? "Resume" : "Pause",
              () => sendWS({ type: paused ? "automation_resume" : "automation_pause", id: item.id }),
              { cls: "compact" }
            ),
            btn("Edit", () => startEdit(item), { cls: "compact" }),
            confirmBtn(
              "automation-delete:" + item.id,
              "Delete",
              () => sendWS({ type: "automation_delete", id: item.id }),
              { cls: "danger compact" }
            )
          )
        );
      });
      if (!rows.length) {
        rows.push(h("div", { class: "set-row set-empty", text: "No scheduled prompts yet." }));
      }

      if (formOpen) {
        const triggerType = settingsDrafts["automation-trigger-type"] === "every" ? "every" : "cron";
        const triggerTypeSelect = h(
          "select",
          {
            class: "set-select",
            id: "set-automation-trigger-type",
            "aria-label": "Schedule type",
            onchange: (e) => {
              settingsDrafts["automation-trigger-type"] = e.target.value;
              renderSettings();
            },
          },
          [
            ["cron", "Cron expression"],
            ["every", "Every interval"],
          ].map(([value, label]) => h("option", { value, selected: triggerType === value, text: label }))
        );

        const scheduleField =
          triggerType === "every"
            ? h(
                "div",
                { class: "set-inline" },
                draftInput("automation-every-n", { type: "number", placeholder: "1" }),
                h(
                  "select",
                  {
                    class: "set-select",
                    id: "set-automation-every-unit",
                    "aria-label": "Interval unit",
                    onchange: (e) => {
                      settingsDrafts["automation-every-unit"] = e.target.value;
                    },
                  },
                  ["minutes", "hours", "days"].map((unit) =>
                    h("option", {
                      value: unit,
                      selected: (settingsDrafts["automation-every-unit"] || "hours") === unit,
                      text: unit,
                    })
                  )
                )
              )
            : draftInput("automation-cron", { placeholder: "0 9 * * *" });

        const submitAutomation = () => {
          const name = readDraft("automation-name");
          const prompt = readDraft("automation-prompt");
          const fail = (text) => {
            state.settings.notice = { ok: false, text };
            renderSettings();
          };
          if (!name || !prompt) {
            fail("Enter a name and a prompt for the scheduled prompt.");
            return;
          }
          let trigger;
          if (triggerType === "cron") {
            const cron = readDraft("automation-cron").replace(/\s+/g, " ");
            if (cron.split(" ").filter(Boolean).length !== 5) {
              fail("Enter a 5-field cron expression, e.g. 0 9 * * *.");
              return;
            }
            trigger = { type: "cron", cron };
          } else {
            const n = Number(readDraft("automation-every-n", "1"));
            const unit = settingsDrafts["automation-every-unit"] || "hours";
            if (!Number.isInteger(n) || n < 1 || !["minutes", "hours", "days"].includes(unit)) {
              fail("Enter a positive interval.");
              return;
            }
            const singular = { minutes: "minute", hours: "hour", days: "day" };
            trigger = { type: "every", every: `${n} ${n === 1 ? singular[unit] : unit}` };
          }
          if (editingId) {
            sendWS({ type: "automation_update", id: editingId, name, trigger, prompt });
          } else {
            sendWS({ type: "automation_create", name, trigger, prompt });
          }
          state.settings.automationEditId = null;
          state.settings.sheet = null;
          state.settings.notice = null;
          clearAutomationDrafts();
          renderSettings();
        };

        sheet(
          editingId ? "Edit scheduled prompt" : "New scheduled prompt",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("automation-name", "Name"),
            draftInput("automation-name", { placeholder: "Morning summary", mono: false }),
            fieldLabel("automation-trigger-type", "Schedule"),
            triggerTypeSelect,
            triggerType === "every"
              ? fieldLabel("automation-every-n", "Interval")
              : fieldLabel("automation-cron", "Cron expression", "5 fields, e.g. 0 9 * * * for 09:00 daily"),
            scheduleField,
            fieldLabel("automation-prompt", "Prompt"),
            draftInput("automation-prompt", { multiline: true, mono: false, placeholder: "Summarize today's Home Assistant alerts." }),
            btn(editingId ? "Save changes" : "Add scheduled prompt", submitAutomation, { cls: "primary" }),
            editingId ? btn("Cancel", cancelEdit) : null
          ),
          { onCancel: cancelEdit }
        );
      }

      return [
        setIntro("Run a prompt on a schedule. Each one runs in its own linked chat, and the result appears there."),
        setHeader("Scheduled prompts", { label: "Refresh", onClick: () => sendWS({ type: "automations_list" }) }),
        setGroup(rows),
        h("div", { class: "set-actions" }, btn("New scheduled prompt", startCreate, { cls: "primary" })),
      ];
    }

    function formatBackupSize(bytes) {
      const n = Number(bytes);
      if (!Number.isFinite(n) || n < 0) return "—";
      if (n < 1024) return `${n} B`;
      const units = ["KB", "MB", "GB", "TB"];
      let value = n / 1024;
      let i = 0;
      while (value >= 1024 && i < units.length - 1) {
        value /= 1024;
        i++;
      }
      return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[i]}`;
    }

    function formatBackupDate(value) {
      const d = new Date(String(value || ""));
      return value && !Number.isNaN(d.getTime()) ? d.toLocaleString() : String(value || "");
    }

    function renderBackups() {
      const list = Array.isArray(sData().backups) ? sData().backups : [];
      return [
        setHeader("Backups"),
        setGroup(
          list.length
            ? list.map((b) => {
                const tags = [b.type, b.protected ? "protected" : ""].filter(Boolean).join(" · ");
                return h(
                  "div",
                  { class: "set-row" },
                  labelBlock(String(b.name || b.slug || "Backup"), null, `${formatBackupDate(b.date)} · ${formatBackupSize(b.size)}`),
                  tags ? h("span", { class: "set-tag", text: tags }) : null
                );
              })
            : h("div", { class: "set-row" }, h("span", { class: "set-desc", text: "No Home Assistant backups yet." }))
        ),
        h(
          "div",
          { class: "set-actions" },
          btn("Create full backup", () => settingsAction("backup_create", {}), { busy: isBusy("backup_create") })
        ),
        setNote("Backups are restored from Home Assistant itself (Settings → System → Backups)."),
      ];
    }

    function renderHomeStatus() {
      const hs = sData().home_status || {};
      if (!hs.available) {
        return [
          setHeader("Home status"),
          setNote("Home Assistant status is unavailable (homeassistant_api must be enabled)."),
        ];
      }
      const unavailable = Array.isArray(hs.unavailable) ? hs.unavailable : [];
      const lowBattery = Array.isArray(hs.lowBattery) ? hs.lowBattery : [];
      const errors = String(hs.errors || "");
      return [
        setHeader("Home status", { label: "Refresh", onClick: () => sendWS({ type: "settings_get" }) }),
        setGroup(
          valueRow("Unavailable entities", String(hs.unavailableCount || 0)),
          valueRow("Low battery", String(hs.lowBatteryCount || 0)),
          valueRow("Recent error lines", String(hs.errorCount || 0)),
          h("div", { class: "set-actions set-actions-inset" }, btn("Refresh", () => sendWS({ type: "settings_get" })))
        ),
        setHeader("Unavailable entities"),
        setGroup(
          unavailable.length
            ? h(
                "div",
                { class: "set-scroll-list" },
                unavailable.map((e) =>
                  h(
                    "div",
                    { class: "set-row" },
                    labelBlock(String(e.name || e.entity_id || ""), null, [String(e.entity_id || ""), String(e.state || "")].filter(Boolean).join(" · "))
                  )
                )
              )
            : h("div", { class: "set-row" }, h("span", { class: "set-desc", text: "No unavailable entities." }))
        ),
        setHeader("Low battery"),
        setGroup(
          lowBattery.length
            ? h(
                "div",
                { class: "set-scroll-list" },
                lowBattery.map((e) =>
                  h(
                    "div",
                    { class: "set-row" },
                    labelBlock(String(e.name || e.entity_id || ""), null, String(e.entity_id || "")),
                    h("span", { class: "set-value", text: `${Number(e.level) || 0}%` })
                  )
                )
              )
            : h("div", { class: "set-row" }, h("span", { class: "set-desc", text: "No low-battery devices." }))
        ),
        setHeader("Recent errors"),
        setGroup(
          errors
            ? h("pre", {
                class: "set-mono-text set-pre",
                style: "margin:0; white-space:pre-wrap; overflow:auto; max-height:240px;",
                text: errors,
              })
            : h("div", { class: "set-row" }, h("span", { class: "set-desc", text: "No recent errors." }))
        ),
      ];
    }

    function renderHaDiagnostics() {
      return [
        setHeader("Run a check"),
        h(
          "div",
          { class: "set-actions set-actions-tight" },
          btn("Check configuration", () => settingsAction("ha_check"), { busy: isBusy("ha_check") }),
          btn("Show recent errors", () => settingsAction("ha_log"), { busy: isBusy("ha_log") }),
          btn("List unavailable entities", () => settingsAction("ha_unavailable"), { busy: isBusy("ha_unavailable") })
        ),
        setNote("Results appear at the top of this page."),
      ];
    }

    function renderSettingsHealth() {
      if (state.isAdmin === false) return [];
      return [
        loadingNote(),
        setIntro("Read-only checks of your Home Assistant. They use the Supervisor token, not the model, so they cost no tokens."),
        ...renderHomeStatus(),
        ...renderHaDiagnostics(),
      ];
    }

    function renderSettingsBackups() {
      if (state.isAdmin === false) return [];
      return [loadingNote(), ...renderBackups()];
    }

    function renderSettingsAutomations() {
      if (state.isAdmin === false) return [];
      return [...renderAutomations()];
    }

    function renderSettingsModels() {
      const opencode = sData().opencode || {};
      const readOnlyNonAdmin = state.isAdmin === false;
      const tier = state.accountTier || (state.settings.usage && state.settings.usage.tier) || null;
      const tierUpgrade = tier && typeof tier.upgradeUri === "string" && tier.upgradeUri.startsWith("https://") ? tier.upgradeUri : "";
      const providers = Array.isArray(sData().providers) ? sData().providers : [];
      const connected = providers.filter((p) => p && p.connected);
      return [
        loadingNote(),
        setHeader("Connected providers"),
        setGroup(
          ...(connected.length
            ? connected.map((p) =>
                h(
                  "div",
                  { class: "set-row" },
                  labelBlock(String(p.name || p.id || "Provider"), null, "Connected"),
                  readOnlyNonAdmin
                    ? null
                    : confirmBtn(
                        "provider-disconnect:" + p.id,
                        "Disconnect",
                        () => sendWS({ type: "provider_disconnect", providerId: p.id }),
                        { cls: "danger compact" }
                      )
                )
              )
            : [
                h(
                  "div",
                  { class: "set-row" },
                  labelBlock(
                    "No provider connected",
                    null,
                    state.authRequired ? "Connect one to start chatting." : "Connect an API-key or sign-in provider to use its models."
                  )
                ),
              ]),
          h(
            "div",
            { class: "set-row" },
            labelBlock("Add or manage providers", null, "Sign in with an API key or OAuth, or run opencode auth login in Terminal."),
            btn("Connect provider", openProvidersModal, { cls: "primary" })
          ),
          tier && tier.name
            ? h(
                "div",
                { class: "set-row" },
                labelBlock("Plan", null, tier.name),
                tierUpgrade
                  ? h("a", { class: "text-btn", href: tierUpgrade, target: "_blank", rel: "noopener noreferrer", text: "Manage ↗" })
                  : null
              )
            : null
        ),
        setHeader("New chats"),
        setGroup(linkRow("Default model", opencode.model || "OpenCode default", "session")),
        setNote("To change it, pick a model in This chat, then choose “Use this model for new chats”."),
        ...(readOnlyNonAdmin ? [] : renderCustomProviders()),
      ];
    }

    function renderSettingsPermissions() {
      const d = sData();
      const opencode = d.opencode || {};
      const addon = d.addon || {};
      const readOnlyNonAdmin = state.isAdmin === false;
      const addonLocked = !addon.available || readOnlyNonAdmin;
      const rules = Array.isArray(opencode.permissions) ? opencode.permissions : [];
      const ruleKey = (rule) => `${rule.action}\u0000${rule.resource}\u0000${rule.effect}`;
      const currentMode = addon.execution_mode || "default";
      const fullAuto = typeof addon.allow_full_auto === "boolean" ? addon.allow_full_auto : null;

      const modeRows = NEW_CHAT_MODES.map((m) => {
        const autoOff = m.value === "auto" && fullAuto === false && currentMode !== "auto";
        return radioRow(
          m.name,
          MODE_DESCRIPTIONS[m.value],
          m.value === "default" ? "Recommended" : "",
          m.value === currentMode,
          () => addonUpdate({ execution_mode: m.value }),
          {
            disabled: addonLocked || autoOff,
            note: autoOff ? "Turned off in the add-on configuration" : "",
          }
        );
      });

      const togglePreset = (preset, enable) => {
        if (enable) {
          const seen = new Set(rules.map(ruleKey));
          const next = [...rules];
          preset.rules.forEach((rule) => {
            const key = ruleKey(rule);
            if (!seen.has(key)) {
              seen.add(key);
              next.push({ ...rule });
            }
          });
          agyUpdate({ permissions: next });
          return;
        }
        const removeSet = new Set(preset.rules.map(ruleKey));
        agyUpdate({ permissions: rules.filter((r) => !removeSet.has(ruleKey(r))) });
      };

      const presetRows = PERMISSION_PRESETS.map((preset) =>
        toggleRow(preset.label, null, presetIsOn(preset, rules), (on) => togglePreset(preset, on), { desc: preset.desc, disabled: readOnlyNonAdmin })
      );

      const workdir = addon.working_directory || state.workingDir || "/homeassistant";
      const saveWorkdir = () => {
        const v = takeDraft("workdir");
        if (v) addonUpdate({ working_directory: v });
        state.settings.sheet = null;
        renderSettings();
      };
      if (state.settings.sheet === "workdir") {
        sheet(
          "Working folder",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("workdir", "Folder OpenCode reads and edits"),
            draftInput("workdir", { initial: workdir, disabled: addonLocked, onEnter: saveWorkdir }),
            btn("Save", saveWorkdir, { cls: "primary", disabled: addonLocked })
          )
        );
      }

      const autoLine =
        fullAuto === null
          ? "Auto mode is enabled in the Home Assistant app configuration by allow_full_auto."
          : `Auto mode is ${fullAuto ? "enabled" : "disabled"} in the Home Assistant app configuration by allow_full_auto.`;

      return [
        loadingNote(),
        setIntro("Choose how much OpenCode can do on its own. Anything not allowed here, it asks you first."),
        setHeader("New chats start in"),
        h("div", { class: "set-group", role: "radiogroup", "aria-label": "Mode for new chats" }, modeRows),
        setNote("To switch the chat you're in, use This chat › Mode. " + autoLine),

        setHeader("Allow without asking"),
        setGroup(presetRows),

        setHeader("Guardrails"),
        setGroup(
          toggleRow("Safety checks", "enable_safety_hooks", addon.enable_safety_hooks !== false, (on) => addonUpdate({ enable_safety_hooks: on }), {
            disabled: addonLocked,
            desc: "Block risky commands and validate YAML.",
          }),
          toggleRow("Back up YAML before edits", "auto_backup_before_edit", addon.auto_backup_before_edit !== false, (on) => addonUpdate({ auto_backup_before_edit: on }), {
            disabled: addonLocked,
            desc: "Keeps a copy of each file it changes.",
          }),
          actionRow("Working folder", workdir, () => openSheet("workdir"), null, { disabled: addonLocked })
        ),
        readOnlyNonAdmin
          ? setNote("A Home Assistant administrator manages these.")
          : addonLocked
          ? setNote("Add-on options can only be changed when this runs as a Home Assistant add-on.")
          : null,

        setHeader("Advanced"),
        setGroup(linkRow("Custom rules", String(rules.length), "rules", "Allow, ask or deny by pattern. The shortcuts above add their rules here.")),
      ];
    }

    function renderSettingsRules() {
      const opencode = sData().opencode || {};
      const rules = Array.isArray(opencode.permissions) ? opencode.permissions : [];
      const showAll = state.settings.showAllRules;
      const shown = rules.slice(0, showAll ? rules.length : 12);
      const formatRule = (rule) => `${rule.action}: ${rule.resource} → ${rule.effect}`;

      const ruleRows = shown.map((rule, index) =>
        h(
          "div",
          { class: "set-row set-list-row" },
          h(
            "span",
            { class: "set-label" },
            h("span", { class: "set-desc set-rule-action", text: ACTION_LABELS[rule.action] || rule.action }),
            h("span", { class: "set-mono-text", text: rule.resource })
          ),
          h("span", { class: "set-chip " + (PERMISSION_EFFECTS.includes(rule.effect) ? rule.effect : ""), text: rule.effect }),
          iconBtn(`Remove rule ${formatRule(rule)}`, () =>
            agyUpdate({ permissions: rules.filter((_, i) => i !== index) })
          )
        )
      );
      if (!rules.length) ruleRows.push(h("div", { class: "set-row set-empty", text: "No custom rules." }));
      if (rules.length > 12) {
        ruleRows.push(
          h("button", {
            type: "button",
            class: "set-row set-more",
            text: showAll ? "Show fewer" : `Show ${rules.length - 12} more`,
            onclick: () => {
              state.settings.showAllRules = !showAll;
              renderSettings();
            },
          })
        );
      }

      if (state.settings.sheet === "rule") {
        const addRule = () => {
          const resource = takeDraft("rule-resource");
          const action = settingsDrafts["rule-action"] || "shell";
          const effect = settingsDrafts["rule-effect"] || "allow";
          if (!resource || !PERMISSION_ACTIONS.includes(action) || !PERMISSION_EFFECTS.includes(effect)) {
            state.settings.notice = { ok: false, text: "Enter an action, a pattern and an effect." };
            renderSettings();
            return;
          }
          state.settings.sheet = null;
          agyUpdate({ permissions: [...rules, { action, resource, effect }] });
        };
        const actionSelect = h(
          "select",
          {
            class: "set-select set-select-block",
            id: "set-rule-action",
            onchange: (e) => {
              settingsDrafts["rule-action"] = e.target.value;
            },
          },
          PERMISSION_ACTIONS.map((a) =>
            h("option", { value: a, selected: (settingsDrafts["rule-action"] || "shell") === a, text: `${ACTION_LABELS[a] || a} (${a})` })
          )
        );
        sheet(
          "New rule",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("rule-action", "When OpenCode wants to"),
            actionSelect,
            fieldLabel("rule-resource", "Matching", "* matches anything"),
            draftInput("rule-resource", { placeholder: "ha core check *", onEnter: addRule }),
            h("span", { class: "set-field-label", id: "set-rule-effect-label" }, "Then"),
            segmented(
              "Then",
              PERMISSION_EFFECTS.map((e) => ({ value: e, name: e.charAt(0).toUpperCase() + e.slice(1) })),
              settingsDrafts["rule-effect"] || "allow",
              (v) => {
                settingsDrafts["rule-effect"] = v;
                renderSettings();
              }
            ),
            btn("Add rule", addRule, { cls: "primary" })
          )
        );
      }

      return [
        loadingNote(),
        setIntro("Each rule says what OpenCode may do with a matching command, path or URL. The add-on asks before anything no rule allows, and some guardrails can't be overridden."),
        setHeader("Rules", state.isAdmin === false ? null : { label: "New rule", onClick: () => openSheet("rule") }),
        setGroup(ruleRows),
      ];
    }

    function renderSettingsTools() {
      const d = sData();
      const errors = d.errors || {};
      const harness = d.harness || {};
      const mcp = d.mcp || [];
      const plugins = d.plugins || [];
      const skills = d.skills || [];
      const commands = d.commands || [];
      const addon = d.addon || {};
      const readOnlyNonAdmin = state.isAdmin === false;
      const addonLocked = !addon.available || readOnlyNonAdmin;
      const expanded = state.settings.expanded || (state.settings.expanded = {});

      const mcpRows = [
        toggleRow("Home Assistant MCP", "ha_mcp", addon.ha_mcp !== false, (on) => addonUpdate({ ha_mcp: on }), {
          disabled: addonLocked,
          desc: "Built-in server for your home, connected at start-up.",
        }),
        ...mcp.map((s) =>
          h(
            "div",
            { class: "set-row" },
            labelBlock(s.name, null, [s.status || s.type, s.target, s.error].filter(Boolean).join(" · ")),
            switchEl(s.enabled, `Enable ${s.name}`, (on) => settingsAction(on ? "mcp_enable" : "mcp_disable", { name: s.name }), isBusy("mcp_enable", s.name) || isBusy("mcp_disable", s.name)),
            confirmBtn("mcp-rm:" + s.name, "Remove", () => settingsAction("mcp_remove", { name: s.name }), { cls: "compact", busy: isBusy("mcp_remove", s.name) })
          )
        ),
      ];
      if (!mcp.length) mcpRows.push(h("div", { class: "set-row set-empty", text: errors.mcp ? "Could not list MCP servers." : "No other MCP servers." }));

      if (state.settings.sheet === "mcp") {
        const addServer = () => {
          const name = takeDraft("mcp-name");
          const target = takeDraft("mcp-target");
          const headers = takeDraft("mcp-headers").split("\n").map((x) => x.trim()).filter(Boolean);
          const env = takeDraft("mcp-env").split("\n").map((x) => x.trim()).filter(Boolean);
          if (!name || !target) {
            state.settings.notice = { ok: false, text: "Enter a name and a command or URL." };
            renderSettings();
            return;
          }
          state.settings.sheet = null;
          settingsAction("mcp_add", { name, target, headers, env });
        };
        const terminalOff = addon.enable_terminal_tab === false;
        sheet(
          "New MCP server",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("mcp-name", "Name"),
            draftInput("mcp-name", { placeholder: "github" }),
            fieldLabel("mcp-target", terminalOff ? "URL" : "Command or URL", terminalOff ? "https:// or http://" : "A URL connects to a remote server; a command starts one here"),
            draftInput("mcp-target", { placeholder: terminalOff ? "https://example.com/mcp" : "npx some-mcp-server, or https://…" }),
            fieldLabel("mcp-headers", "Headers, one per line", "optional"),
            draftInput("mcp-headers", { multiline: true, placeholder: "Authorization: Bearer …" }),
            fieldLabel("mcp-env", "Environment, one KEY=value per line", "optional"),
            draftInput("mcp-env", { multiline: true, placeholder: "GITHUB_TOKEN=…" }),
            btn("Add server", addServer, { cls: "primary", busy: isBusy("mcp_add") })
          )
        );
      }

      const apps = d.apps || [];
      const appRows = apps.map((app) => {
        const parts = [app.state === "started" ? "Running" : app.state || "unknown"];
        if (app.version) parts.push("v" + app.version);
        if (app.mcp) {
          if (app.enabled && app.mcp.wired) parts.push(`MCP connected (${app.mcp.name})`);
          else if (app.enabled) parts.push(`MCP not connected (${app.mcp.name})`);
          else parts.push(`has ${app.mcp.name} MCP`);
        }
        return h(
          "div",
          { class: "set-row" },
          labelBlock(app.name, app.slug, parts.join(" · ")),
          app.enabled && (!app.mcp || !app.mcp.wired) && (app.mcp || app.state === "started")
            ? btn("Find MCP", () => settingsAction("app_sync_mcp", { slug: app.slug }), {
                cls: "compact",
                disabled: addonLocked,
                busy: isBusy("app_sync_mcp", app.slug),
              })
            : null,
          switchEl(
            app.enabled,
            `Allow ${app.name}`,
            (on) => settingsAction("app_toggle", { slug: app.slug, enabled: on }),
            addonLocked || isBusy("app_toggle", app.slug)
          )
        );
      });
      if (!apps.length) {
        appRows.push(
          h("div", {
            class: "set-row set-empty",
            text: readOnlyNonAdmin
              ? "A Home Assistant administrator manages connected apps."
              : !addon.available
                ? "Only available when this runs as a Home Assistant add-on."
                : errors.apps
                  ? "Could not list installed apps."
                  : "No other Home Assistant apps installed.",
          })
        );
      }

      const disclosure = (key, label, list, errorText, emptyText, describe) => {
        const open = Boolean(expanded[key]);
        const rows = [
          h(
            "button",
            {
              type: "button",
              class: "set-row set-link set-disclosure" + (open ? " open" : ""),
              "aria-expanded": open ? "true" : "false",
              onclick: () => {
                expanded[key] = !open;
                renderSettings();
              },
            },
            labelBlock(label),
            h("span", { class: "set-value", text: String(list.length) }),
            h("span", { class: "set-chevron", html: CHEVRON })
          ),
        ];
        if (open) {
          if (list.length) list.forEach((item) => rows.push(h("div", { class: "set-row set-sub" }, labelBlock(item.name, null, describe(item)))));
          else rows.push(h("div", { class: "set-row set-sub set-empty", text: errorText || emptyText }));
        }
        return rows;
      };

      return [
        loadingNote(),
        setIntro("Extra tools OpenCode can use: MCP servers, your other Home Assistant apps, and what's installed in OpenCode."),
        setHeader("MCP servers", readOnlyNonAdmin ? null : { label: "New server", onClick: () => openSheet("mcp") }),
        setGroup(mcpRows),
        errors.mcp ? setNote(errors.mcp, "error") : null,

        setHeader("Home Assistant apps", {
          label: "Refresh",
          onClick: () => {
            showToast("Refreshing apps…");
            sendWS({ type: "settings_get" });
          },
        }),
        setGroup(appRows),
        errors.apps ? setNote(errors.apps, "error") : null,
        setNote("Apps start off. Turning one on lets OpenCode read its logs and start, stop or restart it, and connects its MCP server if it has one (ESPHome, ha-mcp, or a /api/mcp or /mcp endpoint). Turning it off removes that server."),

        setHeader("Installed in OpenCode"),
        setGroup(
          disclosure("skills", "Skills", skills, errors.skills && "Could not list skills.", "No skills installed.", (s) => s.description),
          disclosure("commands", "Commands", commands, errors.commands && "Could not list commands.", "No commands installed.", (c) => c.description),
          disclosure("plugins", "Plugins", plugins, errors.plugins && "Could not list plugins.", "No plugins installed.", (p) =>
            [p.status, p.version && "v" + p.version, p.source, p.description].filter(Boolean).join(" · ")
          ),
          valueRow("Bundled plugin", harness.installed ? "Installed" : "Not installed", null, harness.pluginPath || "Home Assistant harness")
        ),
        errors.skills ? setNote(errors.skills, "error") : null,
        errors.commands ? setNote(errors.commands, "error") : null,
        errors.plugins ? setNote(errors.plugins, "error") : null,
      ];
    }

    function renderSettingsNotifications() {
      const d = sData();
      const addon = d.addon || {};
      const errors = d.errors || {};
      const locked = !addon.available;
      const notifyDevices = notifyDevicesFor(d);
      const selectedNotify = new Set(configuredNotifyServices(addon));
      const toggleNotifyDevice = (service, on) => {
        const target = normalizeNotifyService(service);
        if (!target) return;
        const current = configuredNotifyServices(addon);
        const next = on
          ? current.includes(target) ? current : [...current, target]
          : current.filter((item) => item !== target);
        addonUpdate({ notify_services: next, notify_service: "" });
      };
      const addNotifyService = () => {
        const service = normalizeNotifyService(takeDraft("notify-service", ""));
        if (!service) {
          state.settings.notice = { ok: false, text: "Enter a notify service like notify.mobile_app_your_phone" };
          renderSettings();
          return;
        }
        state.settings.sheet = null;
        toggleNotifyDevice(service, true);
      };
      const saveNotifyTitle = () => {
        const title = takeDraft("notify-title", addon.notify_title || "OpenCode").slice(0, 100);
        state.settings.sheet = null;
        addonUpdate({ notify_title: title || "OpenCode" });
      };

      if (state.settings.sheet === "notify-service") {
        sheet(
          "Add a notify service",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("notify-service", "Service name", "For a service not listed, e.g. notify.mobile_app_your_phone"),
            draftInput("notify-service", { placeholder: "notify.mobile_app_your_phone", disabled: locked, onEnter: addNotifyService }),
            btn("Add", addNotifyService, { cls: "primary", disabled: locked })
          )
        );
      } else if (state.settings.sheet === "notify-title") {
        sheet(
          "Notification title",
          h(
            "div",
            { class: "set-form" },
            fieldLabel("notify-title", "Title"),
            draftInput("notify-title", { initial: addon.notify_title || "OpenCode", placeholder: "OpenCode", mono: false, disabled: locked, onEnter: saveNotifyTitle }),
            btn("Save", saveNotifyTitle, { cls: "primary", disabled: locked })
          )
        );
      }

      const deviceRows = notifyDevices.length
        ? notifyDevices.map((device) =>
            toggleRow(device.name, device.service, selectedNotify.has(device.service), (on) => toggleNotifyDevice(device.service, on), {
              disabled: locked,
              desc: device.description,
            })
          )
        : [
            h("div", {
              class: "set-row set-empty",
              text: errors.notify_services
                ? `Could not load notification devices: ${errors.notify_services}`
                : "No notify services found. Install the Companion App or add a notify service, then tap Find new devices.",
            }),
          ];

      return [
        loadingNote(),
        setIntro("Get a Home Assistant notification when a chat finishes or needs you."),
        locked ? setNote("Notification settings can only be changed when this runs as a Home Assistant add-on.") : null,
        setHeader("Send to"),
        setGroup(
          ...deviceRows,
          actionRow("Add a service by name", null, () => openSheet("notify-service"), "For a notify service not listed above", { disabled: locked })
        ),
        errors.notify_services ? setNote(errors.notify_services, "error") : null,
        setHeader("Notify me when"),
        setGroup(
          toggleRow("A chat finishes", "notify_on_finish", addon.notify_on_finish !== false, (on) => addonUpdate({ notify_on_finish: on }), { disabled: locked }),
          toggleRow("A chat fails", "notify_on_failure", addon.notify_on_failure !== false, (on) => addonUpdate({ notify_on_failure: on }), { disabled: locked }),
          toggleRow("It needs an approval or answer", "notify_on_attention", addon.notify_on_attention !== false, (on) => addonUpdate({ notify_on_attention: on }), { disabled: locked })
        ),
        setHeader("Options"),
        setGroup(
          toggleRow("Only when I'm away", "notify_only_when_away", addon.notify_only_when_away !== false, (on) => addonUpdate({ notify_only_when_away: on }), {
            disabled: locked,
            desc: "Skip it while that chat is open on a screen.",
          }),
          actionRow("Title", addon.notify_title || "OpenCode", () => openSheet("notify-title"), null, { disabled: locked })
        ),
        h(
          "div",
          { class: "set-actions" },
          btn("Send a test", () => settingsAction("notify_test"), {
            disabled: locked || selectedNotify.size === 0,
            busy: isBusy("notify_test"),
          }),
          btn("Find new devices", () => sendWS({ type: "settings_get" }), { disabled: locked })
        ),
        setNote("Nothing arrived? Check the device allows Companion App notifications, and look for the notify service error in the Home Assistant logs."),
      ];
    }

    function renderSettingsAppearance() {
      return [
        setHeader("Light or dark"),
        segmented(
          "Light or dark",
          [
            { value: "system", name: "System" },
            { value: "light", name: "Light" },
            { value: "dark", name: "Dark" },
          ],
          getThemePreference(),
          (v) => {
            setThemePreference(v);
            renderSettings();
          }
        ),
        setHeader("Theme"),
        setGroup(
          (UI_THEMES || []).map((t) =>
            radioRow(t.label, t.desc, "", t.id === getUiThemeId(), () => {
              setUiTheme(t.id);
              renderSettings();
            })
          )
        ),
        setNote("Saved on this device only."),
      ];
    }

    function renderSettingsVoice() {
      const supported = isVoiceInputSupported();
      return [
        setGroup(
          toggleRow(
            "Dictation button",
            "agy_voice_input",
            getVoiceInputEnabled(),
            (on) => {
              setVoiceInputEnabled(on);
              renderSettings();
            },
            {
              disabled: !supported,
              desc: "Shows a mic in the message box. Stops after you pause for 4 seconds, and never sends by itself.",
            }
          ),
          h(
            "div",
            { class: "set-row" },
            labelBlock("Language", "agy_voice_lang", `Listening for ${getEffectiveVoiceLang()}`),
            h(
              "select",
              {
                class: "set-select",
                "aria-label": "Dictation language",
                disabled: !supported,
                onchange: (e) => {
                  setVoiceLangPreference(e.target.value);
                  renderSettings();
                },
              },
              (VOICE_LANG_OPTIONS || []).map(([val, label]) =>
                h("option", {
                  value: val,
                  selected: val === getVoiceLangPreference(),
                  text: val === "" ? `${label} (${(typeof navigator !== "undefined" && navigator.language) || "en-US"})` : `${label} (${val})`,
                })
              )
            )
          )
        ),
        setNote(
          supported
            ? "Uses your browser's speech recognition (on-device on Apple devices; Google Speech on Chrome and Android). Audio never goes to this add-on or Home Assistant. Saved on this device only."
            : "Not available here: speech recognition needs HTTPS (or localhost) and a supported browser. Your keyboard's own mic still works."
        ),
      ];
    }

    function snapshotRows(obj, prefix = "") {
      const rows = [];
      if (!obj || typeof obj !== "object") return rows;
      Object.keys(obj).forEach((key) => {
        const value = obj[key];
        if (value === null || value === undefined || value === "") return;
        const label = prefix ? `${prefix} · ${key}` : key;
        if (typeof value === "object" && !Array.isArray(value)) {
          rows.push(...snapshotRows(value, label));
        } else if (Array.isArray(value)) {
          if (!value.length) return;
          rows.push(
            valueRow(
              label,
              value.map((v) => (typeof v === "object" ? JSON.stringify(v) : String(v))).join(", ")
            )
          );
        } else if (typeof value === "boolean") {
          rows.push(valueRow(label, value ? "Yes" : "No"));
        } else {
          rows.push(valueRow(label, String(value)));
        }
      });
      return rows;
    }

    function sessionUsageRows(session) {
      const s = session && typeof session === "object" ? session : null;
      if (!s) return [];
      const rows = [];
      const size = Number(s.context_size || 0);
      const used = Number(s.context_used || 0);
      if (size > 0) {
        const pct =
          s.context_percent !== undefined && s.context_percent !== null
            ? Math.max(0, Math.min(100, Math.round(Number(s.context_percent))))
            : Math.max(0, Math.min(100, Math.round((used / size) * 100)));
        rows.push(
          h(
            "div",
            { class: "set-row set-meter" },
            h("div", { class: "set-meter-top" }, h("span", { text: "Context window" }), h("span", { class: "set-mono-text muted", text: `${pct}% used` })),
            h("div", { class: "set-bar" }, h("div", { class: "set-bar-fill" + (pct >= 85 ? " low" : ""), style: `width:${pct}%` })),
            h("span", { class: "set-desc", text: `${used.toLocaleString()} / ${size.toLocaleString()} tokens` })
          )
        );
      }
      if (s.total_tokens !== undefined && s.total_tokens !== null) {
        rows.push(valueRow("Total tokens", Number(s.total_tokens).toLocaleString(), null, s.total_tokens_detail || ""));
      }
      (Array.isArray(s.details) ? s.details : []).forEach((d) => {
        if (d && d.label) rows.push(valueRow(String(d.label), String(d.value === undefined || d.value === null ? "" : d.value)));
      });
      return rows;
    }

    function planLimitRows(groups) {
      const rows = [];
      (Array.isArray(groups) ? groups : []).forEach((g) => {
        const buckets = Array.isArray(g.buckets) ? g.buckets : [];
        if (!buckets.length && g.description) {
          rows.push(h("div", { class: "set-row" }, labelBlock(g.name || "Models", null, g.description)));
          return;
        }
        buckets.forEach((b) => {
          const left = Math.max(0, Math.min(100, Math.round(Number(b.remaining_fraction ?? 0) * 100)));
          const label = `${g.name || "Models"} · ${(b.name || b.window || "Limit").replace(/ Limit Remaining$/, "")}`;
          const resetDesc = b.reset_time ? `Resets ${formatResetTime(b.reset_time)}` : b.description || "";
          rows.push(
            h(
              "div",
              { class: "set-row set-meter" },
              h("div", { class: "set-meter-top" }, h("span", { text: label }), h("span", { class: "set-mono-text muted", text: `${left}% left` })),
              h("div", { class: "set-bar" }, h("div", { class: "set-bar-fill" + (left <= 20 ? " low" : ""), style: `width:${left}%` })),
              resetDesc ? h("span", { class: "set-desc", text: resetDesc }) : null
            )
          );
        });
      });
      return rows;
    }

    function modelUsageRows(models) {
      return (Array.isArray(models) ? models : []).map((m) => {
        const toks = m && m.tokens && typeof m.tokens === "object" ? m.tokens : {};
        const total =
          Number(toks.input || 0) +
          Number(toks.output || 0) +
          Number(toks.reasoning || 0) +
          Number(toks.cacheRead || 0) +
          Number(toks.cacheWrite || 0);
        const cost = Number(m && m.cost);
        const desc = `${Number(m && m.steps) || 0} steps · ${total.toLocaleString()} tokens`;
        return h(
          "div",
          { class: "set-row" },
          labelBlock(String((m && (m.name || m.id)) || "Model"), null, desc),
          h("span", { class: "set-value", text: `$${(Number.isFinite(cost) ? cost : 0).toFixed(4)}` })
        );
      });
    }

    function statsSummaryRows(stats) {
      const s = stats && typeof stats === "object" ? stats : null;
      if (!s) return [];
      const rows = [];
      if (typeof s.sessions === "number") rows.push(valueRow("Sessions", s.sessions.toLocaleString()));
      if (typeof s.prompts === "number") rows.push(valueRow("Prompts", s.prompts.toLocaleString()));
      if (typeof s.steps === "number") rows.push(valueRow("Steps", s.steps.toLocaleString()));
      const toks = s.tokens && typeof s.tokens === "object" ? s.tokens : {};
      const cache = toks.cache && typeof toks.cache === "object" ? toks.cache : {};
      const input = Number(toks.input || 0);
      const output = Number(toks.output || 0);
      const reasoning = Number(toks.reasoning || 0);
      const cacheRead = Number(cache.read || 0);
      const cacheWrite = Number(cache.write || 0);
      const total = input + output + reasoning + cacheRead + cacheWrite;
      if (total > 0) {
        rows.push(
          valueRow("Tokens", total.toLocaleString(), null, `input ${input.toLocaleString()} · output ${output.toLocaleString()} · reasoning ${reasoning.toLocaleString()}${cacheRead + cacheWrite > 0 ? ` · cache ${(cacheRead + cacheWrite).toLocaleString()}` : ""}`)
        );
      }
      if (typeof s.cost === "number") rows.push(valueRow("Cost", `$${s.cost.toFixed(4)}`));
      if (typeof s.activeDays === "number") rows.push(valueRow("Active days", s.activeDays.toLocaleString()));
      if (typeof s.streak === "number") rows.push(valueRow("Streak", `${s.streak} ${s.streak === 1 ? "day" : "days"}`));
      return rows;
    }

    function renderSettingsUsage() {
      const d = sData();
      const errors = d.errors || {};
      const usage = state.settings.usage;

      const byId = new Map();
      (Array.isArray(d.providers) ? d.providers : []).forEach((p) => {
        const id = String((p && p.id) || "").trim();
        if (!id || !p.connected) return;
        byId.set(id, { id, name: String(p.name || id), groups: [], models: [], totals: null });
      });
      const usageProviders = usage && Array.isArray(usage.providers) ? usage.providers : [];
      usageProviders.forEach((p) => {
        const id = String((p && p.id) || "").trim();
        if (!id) return;
        const prev = byId.get(id) || { id, name: id, groups: [], models: [], totals: null };
        byId.set(id, {
          ...prev,
          ...p,
          id,
          name: String(p.name || prev.name || id),
          groups: Array.isArray(p.groups) ? p.groups : [],
          models: Array.isArray(p.models) ? p.models : [],
        });
      });
      const providers = Array.from(byId.values());
      const session = usage && usage.session && typeof usage.session === "object" ? usage.session : null;
      const sessionProvider = session && session.providerID ? String(session.providerID) : "";
      const planProvider = providers.find((p) => p.groups.length);
      const withModels = providers.find((p) => p.models.length) || planProvider;
      let selectedId = String(state.settings.usageProvider || "");
      if (!byId.has(selectedId)) {
        if (planProvider) selectedId = planProvider.id;
        else if (sessionProvider && byId.has(sessionProvider)) selectedId = sessionProvider;
        else if (withModels) selectedId = withModels.id;
        else if (providers.length) selectedId = providers[0].id;
        else selectedId = "";
      }
      state.settings.usageProvider = selectedId || null;
      const selected = selectedId ? byId.get(selectedId) : null;
      const snapshotUsageRows = snapshotRows(d.usage || {});
      const snapshotStatsRows = statsSummaryRows(d.stats || {});

      const usageRows = [];
      if (selected) {
        if (selected.groups.length) usageRows.push(...planLimitRows(selected.groups));
        else if (state.settings.usageLoading && !usage) usageRows.push(h("div", { class: "set-row set-empty", text: "Loading usage…" }));
        else usageRows.push(h("div", { class: "set-row set-empty", text: `No plan quota reported for ${selected.name}.` }));
      } else if (usage && Array.isArray(usage.groups) && usage.groups.length) {
        usageRows.push(...planLimitRows(usage.groups));
      } else if (!usage && state.settings.usageLoading) {
        usageRows.push(h("div", { class: "set-row set-empty", text: "Loading usage…" }));
      } else if (!usage && snapshotUsageRows.length) {
        usageRows.push(...snapshotUsageRows);
      } else {
        usageRows.push(
          h("div", {
            class: "set-row set-empty",
            text: (usage && (usage.text || usage.description)) || "No data yet.",
          })
        );
      }

      const modelRows = selected ? modelUsageRows(selected.models) : [];
      const sessionRows = session && (!sessionProvider || sessionProvider === selectedId) ? sessionUsageRows(session) : [];

      return [
        loadingNote(),
        providers.length
          ? h(
              "div",
              { class: "set-row" },
              labelBlock("Provider", null, "Switch to see this provider's usage."),
              h(
                "select",
                {
                  class: "set-select",
                  id: "set-usage-provider",
                  "aria-label": "Usage provider",
                  onchange: (e) => {
                    state.settings.usageProvider = e.target.value;
                    renderSettings();
                  },
                },
                providers.map((p) =>
                  h("option", {
                    value: p.id,
                    selected: p.id === selectedId,
                    text: p.name || p.id,
                  })
                )
              )
            )
          : null,
        setHeader("Usage", {
          label: "Refresh",
          onClick: () => {
            requestSettingsUsage();
            renderSettings();
          },
        }),
        setGroup(usageRows),
        errors.usage ? setNote(errors.usage, "error") : null,
        modelRows.length ? setHeader("Models used") : null,
        modelRows.length ? setGroup(modelRows) : null,
        sessionRows.length ? setHeader("This session") : null,
        sessionRows.length ? setGroup(sessionRows) : null,
        setHeader("Statistics", { label: "Refresh", onClick: () => sendWS({ type: "settings_get" }) }),
        setNote("Across all chats and providers."),
        setGroup(
          snapshotStatsRows.length
            ? snapshotStatsRows
            : h("div", { class: "set-row set-empty", text: errors.stats ? "Could not load statistics." : "No statistics available yet." })
        ),
        errors.stats ? setNote(errors.stats, "error") : null,
      ];
    }

    function renderSettingsUsers() {
      if (state.isAdmin === false) return [];
      const addon = sData().addon || {};
      const addonLocked = !addon.available;
      const allowedList = Array.isArray(addon.allowed_non_admin_users) ? addon.allowed_non_admin_users : [];
      return [
        loadingNote(),
        setHeader("Chats"),
        setGroup(
          toggleRow("Separate chats per user", "per_user_chats", addon.per_user_chats === true, (on) => addonUpdate({ per_user_chats: on }), {
            disabled: addonLocked,
            desc: "Each Home Assistant user sees only their own chats. Takes effect now; it separates conversations, not files.",
          })
        ),
        setHeader("Who can use OpenCode"),
        setGroup(
          valueRow("Non-admin users", allowedList.length ? `${allowedList.length} allowed` : "Admins only", "allowed_non_admin_users"),
          valueRow("Terminal tab", addon.enable_terminal_tab === false ? "Off" : "On", "enable_terminal_tab")
        ),
        setNote("Change these in Home Assistant: Settings → Apps → OpenCode HA → Configuration."),
        ...renderModelRestrictions(),
      ];
    }

    function renderSettingsStorage() {
      const conv = sData().conversations || {};
      const ageDraft = settingsDrafts["conv-age"] || "30d";
      return [
        loadingNote(),
        setGroup(
          valueRow("Stored", conv.count ? `${conv.count}${conv.size ? " · " + conv.size : ""}` : "None"),
          h(
            "div",
            { class: "set-row" },
            labelBlock("Compact idle chats", null, "Summarises idle conversations to save space."),
            btn("Compact", () => settingsAction("conversations_compact"), { busy: isBusy("conversations_compact") })
          ),
          h(
            "div",
            { class: "set-row set-row-wrap" },
            labelBlock("Delete chats older than"),
            h(
              "div",
              { class: "set-row-actions" },
              h(
                "select",
                {
                  class: "set-select",
                  "aria-label": "Delete conversations older than",
                  onchange: (e) => {
                    settingsDrafts["conv-age"] = e.target.value;
                  },
                },
                [["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["180d", "180 days"]].map(([v, t]) => h("option", { value: v, selected: v === ageDraft, text: t }))
              ),
              confirmBtn("conv-clean", "Delete", () => settingsAction("conversations_clean", { olderThan: settingsDrafts["conv-age"] || "30d" }), { cls: "danger compact", busy: isBusy("conversations_clean") })
            )
          )
        ),
        setNote("Deleting can't be undone."),
      ];
    }

    function renderSettingsUpdates() {
      const d = sData();
      const addon = d.addon || {};
      const errors = d.errors || {};
      return [
        loadingNote(),
        setHeader("OpenCode"),
        setGroup(
          h(
            "div",
            { class: "set-row" },
            labelBlock("Version", null, d.version ? d.version : errors.version || "Unknown"),
            btn("Update now", () => settingsAction("cli_update"), { busy: isBusy("cli_update") })
          ),
          toggleRow("Update on add-on start", "opencode_auto_update", addon.opencode_auto_update !== false, (on) => addonUpdate({ opencode_auto_update: on }), { disabled: !addon.available }),
          actionRow("Release notes", null, () => runLocalSlashCommand("changelog"))
        ),
        setHeader("Restart"),
        setGroup(
          h(
            "div",
            { class: "set-row" },
            labelBlock("Restart OpenCode", null, "Stops the running turn and reloads its configuration."),
            btn("Restart", restartOpenCode, { cls: "danger" })
          ),
          addon.available
            ? h(
                "div",
                { class: "set-row" },
                labelBlock("Restart add-on", null, "Applies changed add-on options. The app reconnects by itself."),
                confirmBtn("addon-restart", "Restart", () => settingsAction("addon_restart"), { busy: isBusy("addon_restart") })
              )
            : null
        ),
      ];
    }

    els.btnOpenSettings.addEventListener("click", () => openSettings("index"));
    els.btnSettingsBack.addEventListener("click", settingsGoBack);
    els.btnSettingsDone.addEventListener("click", () => closeSettingsView());

    return {
      openSettings,
      closeSettingsView,
      settingsGoBack,
      requestSettingsUsage,
      renderSettings,
    };
  }

  window.AgSettings = {
    PERMISSION_PRESETS,
    createSettingsController,
  };
})();
