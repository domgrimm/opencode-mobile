/* ==========================================================================
   OpenCode Mobile — Settings View & Default-Off Permission Presets
   ========================================================================== */

(() => {
  "use strict";

  const SETTINGS_PAGES = {
    index: "Settings",
    session: "This chat",
    permissions: "Permissions",
    integrations: "Integrations",
    apps: "Connected apps",
    account: "Account & system",
  };

  const MODE_DESCRIPTIONS = {
    default: "Asks before every file edit and command.",
    "accept-edits": "Approves workspace file edits; still asks before commands and MCP calls.",
    auto: "Approves edits and runs commands without asking.",
    plan: "Reads only and proposes a plan before changing anything.",
  };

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
  const PERMISSION_EFFECTS = ["allow", "ask", "deny"];
  const PERMISSION_PRESETS = [
    {
      id: "read_ha",
      label: "Read files in workspace",
      desc: "Read YAML, logs, and config in /homeassistant without asking.",
      rules: [{ action: "read", resource: "/homeassistant/*", effect: "allow" }],
    },
    {
      id: "write_ha",
      label: "Edit files in workspace",
      desc: "Create and edit files in /homeassistant (YAML backups still run).",
      rules: [{ action: "edit", resource: "/homeassistant/*", effect: "allow" }],
    },
    {
      id: "ha_read",
      label: "Read-only Home Assistant queries",
      desc: "Check states, logs, templates, dashboards, and config (ha_api / ha-api / ha).",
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
      label: "Device control & reloads",
      desc: "Toggle entities, call HA services, and hot-reload YAML (ha-api).",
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
      label: "Read-only shell inspection",
      desc: "List files, search YAML, and lint syntax (ls, cat, head, tail, grep, rg, yamllint).",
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
      desc: "List and read Home Assistant MCP resources without asking.",
      rules: [
        { action: "opencode_list_mcp_resources", resource: "home-assistant/*", effect: "allow" },
        { action: "opencode_read_mcp_resource", resource: "home-assistant/*", effect: "allow" },
      ],
    },
  ];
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
      activeUiTheme,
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

    function openSettings(page = "index") {
      closeDrawer();
      els.terminalView.classList.add("hidden");
      els.chatView.classList.add("hidden");
      els.settingsView.classList.remove("hidden");
      const changedPage = state.settings.page !== page;
      state.settings.page = page;
      sendWS({ type: "settings_get" });
      if (page === "index" && state.isAdmin !== false) {
        sendWS({ type: "automations_list" });
      }
      if ((page === "account" || page === "index") && !state.settings.usage && !state.settings.usageLoading) {
        requestSettingsUsage();
      }
      renderSettings();
      if (changedPage) els.settingsScroll.scrollTop = 0;
    }

    function closeSettingsView({ silent = false } = {}) {
      if (!state.settings.page) return;
      state.settings.page = null;
      els.settingsView.classList.add("hidden");
      if (!silent) els.chatView.classList.remove("hidden");
    }

    function settingsGoBack() {
      if (state.settings.page && state.settings.page !== "index") openSettings("index");
      else closeSettingsView();
    }

    function requestSettingsUsage() {
      state.settings.usageLoading = true;
      sendWS({ type: "run_local_command", command: "usage" });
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

    function setHeader(title, key) {
      return h("div", { class: "set-h" }, h("h2", { text: title }), key ? h("span", { class: "set-key", text: key }) : null);
    }

    function setGroup(...rows) {
      return h("div", { class: "set-group" }, rows);
    }

    function setNote(text, cls = "") {
      return h("p", { class: "set-note " + cls, text });
    }

    function labelBlock(label, key, desc) {
      return h(
        "span",
        { class: "set-label" },
        label,
        key ? h("span", { class: "set-key", text: key }) : null,
        desc ? h("span", { class: "set-desc", text: desc }) : null
      );
    }

    function linkRow(label, value, page, key) {
      return h(
        "button",
        { class: "set-row set-link", type: "button", onclick: () => openSettings(page) },
        labelBlock(label, key),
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

    function radioRow(title, desc, tag, selected, onPick, { disabled = false } = {}) {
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
        labelBlock(title, null, desc),
        tag ? h("span", { class: "set-key set-tag", text: tag }) : null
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

    function takeDraft(key, fallback = "") {
      const raw = settingsDrafts[key] !== undefined ? settingsDrafts[key] : fallback;
      const v = String(raw || "").trim();
      delete settingsDrafts[key];
      return v;
    }

    function fieldLabel(forKey, text, key) {
      return h("label", { class: "set-field-label", for: "set-" + forKey }, text, key ? h("span", { class: "set-key", text: key }) : null);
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
            { class: "set-notice" },
            h("span", { text: "Add-on options saved. They apply after the add-on restarts." }),
            btn("Restart add-on", () => settingsAction("addon_restart"), { busy: isBusy("addon_restart") })
          )
        );
      } else if (state.settings.mcpChanged) {
        out.push(
          h(
            "div",
            { class: "set-notice" },
            h("span", { text: "MCP configuration updated. Restart OpenCode to connect." }),
            btn("Restart OpenCode", () => {
              state.settings.mcpChanged = false;
              showToast("Restarting OpenCode…");
              sendWS({ type: "restart_acp" });
              renderSettings();
            })
          )
        );
      } else if (state.settings.agyChanged) {
        out.push(
          h(
            "div",
            { class: "set-notice" },
            h("span", { text: "Saved. Restart OpenCode to apply it to running chats." }),
            btn("Restart OpenCode", () => {
              state.settings.agyChanged = false;
              state.settings.mcpChanged = false;
              showToast("Restarting OpenCode…");
              sendWS({ type: "restart_acp" });
              renderSettings();
            })
          )
        );
      }
      return out;
    }

    // --- pages -------------------------------------------------------------

    function renderSettings() {
      const page = state.settings.page;
      if (!page) return;
      els.settingsTitle.textContent = SETTINGS_PAGES[page] || "Settings";
      els.settingsBackLabel.textContent = page === "index" ? "Chat" : "Settings";
      els.btnSettingsDone.classList.toggle("hidden", page !== "index");

      const active = document.activeElement;
      const focusKey = active && active.dataset ? active.dataset.draft : null;
      const selStart = focusKey && active.selectionStart;
      const scrollTop = els.settingsScroll.scrollTop;

      const builders = {
        index: renderSettingsIndex,
        session: renderSettingsSession,
        permissions: renderSettingsPermissions,
        integrations: renderSettingsIntegrations,
        apps: renderSettingsApps,
        account: renderSettingsAccount,
      };
      const body = h("div", { class: "set-page" }, noticeBlock(), (builders[page] || renderSettingsIndex)());
      els.settingsBody.replaceChildren(body);
      els.settingsScroll.scrollTop = scrollTop;

      if (focusKey) {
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
          labelBlock(p.name || p.id, p.id, summary),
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

      const form = formOpen
        ? h(
            "div",
            { class: "set-form" },
            fieldLabel("cp-id", "Provider ID", "e.g. ollama"),
            draftInput("cp-id", { disabled: Boolean(editingId), placeholder: "ollama" }),
            fieldLabel("cp-name", "Name"),
            draftInput("cp-name", { placeholder: "Ollama" }),
            fieldLabel("cp-baseurl", "Base URL"),
            draftInput("cp-baseurl", { placeholder: "http://host:11434/v1" }),
            fieldLabel("cp-apikey", "API key"),
            draftInput("cp-apikey", { placeholder: "leave blank to keep the current key" }),
            fieldLabel("cp-models", "Models (one per line)"),
            draftInput("cp-models", { multiline: true, placeholder: "model-id: Display name\nmodel-id" }),
            h(
              "div",
              { class: "set-actions" },
              btn(editingId ? "Save changes" : "Add provider", submit, { cls: "primary" }),
              btn("Cancel", cancelEdit)
            )
          )
        : h("div", { class: "set-actions" }, btn("Add provider", () => startEdit(null)));

      return [
        setHeader("Custom providers", "providers"),
        setGroup(rows),
        setNote(
          "Admin-only. Add an OpenAI-compatible endpoint such as Ollama, LM Studio or vLLM; its models appear in the model picker. The API key is stored in the add-on's protected config."
        ),
        form,
      ];
    }

    function renderModelRestrictions() {
      const restrictions =
        sData().model_restrictions && typeof sData().model_restrictions === "object"
          ? sData().model_restrictions
          : {};
      const rows = [];
      Object.keys(restrictions).forEach((userId) => {
        const info = restrictions[userId] || {};
        const entries = Array.isArray(info.entries) ? info.entries : [];
        const draftKey = "restrict-" + userId;
        const save = () => {
          const lines = takeDraft(draftKey, entries.join("\n"))
            .split(/\r?\n/)
            .map((x) => x.trim())
            .filter(Boolean);
          sendWS({ type: "settings_update", scope: "model_restrictions", patch: { [userId]: lines } });
          if (state.settings.data) {
            state.settings.data.model_restrictions = Object.assign({}, restrictions, {
              [userId]: Object.assign({}, info, { entries: lines }),
            });
          }
          renderSettings();
        };
        rows.push(
          h(
            "div",
            { class: "set-form" },
            fieldLabel(draftKey, info.name || userId, userId),
            draftInput(draftKey, {
              multiline: true,
              initial: entries.join("\n"),
              placeholder: "provider/model#high\nprovider/model",
            }),
            btn("Save", save)
          )
        );
      });
      if (!rows.length) rows.push(h("div", { class: "set-row set-empty", text: "No non-admin users configured." }));
      return [
        setHeader("Model and effort restrictions", "model_restrictions"),
        setGroup(rows),
        setNote("One entry per line: provider/model or provider/model#effort. A user with no entries gets the default model and effort only."),
      ];
    }

    function usageSummary() {
      const u = state.settings.usage;
      if (!u) return state.settings.usageLoading ? "Loading…" : "";
      if (u.session && typeof u.session === "object") {
        if (typeof u.session.contextPct === "number") return `ctx ${Math.round(u.session.contextPct)}%`;
        if (u.session.cost !== undefined) return `$${Number(u.session.cost).toFixed(4)}`;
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
        renderSettings();
      };

      const cancelEdit = () => {
        clearAutomationDrafts();
        state.settings.automationEditId = null;
        renderSettings();
      };

      const rows = items.map((item) => {
        const parts = [item.status || "active"];
        if (typeof item.runCount === "number") parts.push(`${item.runCount} run${item.runCount === 1 ? "" : "s"}`);
        if (item.lastOutcome) parts.push(`last: ${item.lastOutcome}`);
        const paused = item.status === "paused";
        return h(
          "div",
          { class: "set-row" },
          labelBlock(
            item.name || "Scheduled prompt",
            formatAutomationTrigger(item.trigger),
            [item.prompt || "", parts.join(" · ")].filter(Boolean).join(" — ")
          ),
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
        );
      });
      if (!rows.length) {
        rows.push(h("div", { class: "set-row set-empty", text: "No scheduled prompts yet." }));
      }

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
        const editingId = state.settings.automationEditId;
        if (editingId) {
          sendWS({ type: "automation_update", id: editingId, name, trigger, prompt });
        } else {
          sendWS({ type: "automation_create", name, trigger, prompt });
        }
        state.settings.automationEditId = null;
        state.settings.notice = null;
        clearAutomationDrafts();
        renderSettings();
      };

      return [
        setHeader("Scheduled prompts", "OpenCode automations"),
        setGroup(rows),
        setNote("Admin-only. Each scheduled prompt runs in its linked OpenCode chat session, and the result appears there."),
        h(
          "div",
          { class: "set-form" },
          fieldLabel("automation-name", "Name"),
          draftInput("automation-name", { placeholder: "Morning summary" }),
          fieldLabel("automation-trigger-type", "Schedule"),
          triggerTypeSelect,
          triggerType === "every"
            ? fieldLabel("automation-every-n", "Interval")
            : fieldLabel("automation-cron", "Cron expression (5 fields)"),
          scheduleField,
          fieldLabel("automation-prompt", "Prompt"),
          draftInput("automation-prompt", { multiline: true, placeholder: "Summarize today's Home Assistant alerts." }),
          h(
            "div",
            { class: "set-actions" },
            btn(editingId ? "Save changes" : "Add scheduled prompt", submitAutomation, { cls: "primary" }),
            editingId ? btn("Cancel", cancelEdit) : null
          )
        ),
        h(
          "div",
          { class: "set-actions" },
          btn("Refresh scheduled prompts", () => sendWS({ type: "automations_list" }))
        ),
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
        setHeader("Backups", "Supervisor /backups"),
        setGroup(
          list.length
            ? list.map((b) => {
                const tags = [b.type, b.protected ? "protected" : ""].filter(Boolean).join(" · ");
                return h(
                  "div",
                  { class: "set-row" },
                  labelBlock(String(b.name || b.slug || "Backup"), formatBackupDate(b.date), formatBackupSize(b.size)),
                  tags ? h("span", { class: "set-key set-tag", text: tags }) : null
                );
              })
            : h("div", { class: "set-row" }, h("span", { class: "set-desc", text: "No Home Assistant backups yet." })),
          h(
            "div",
            { class: "set-actions" },
            btn("Create full backup", () => settingsAction("backup_create", {}), { busy: isBusy("backup_create") })
          )
        ),
        setNote("Backups are restored from Home Assistant itself (Settings → System → Backups)."),
      ];
    }

    function renderHomeStatus() {
      const hs = sData().home_status || {};
      if (!hs.available) {
        return [
          setHeader("Home status", "read-only · zero tokens"),
          setNote("Home Assistant status is unavailable (homeassistant_api must be enabled)."),
        ];
      }
      const unavailable = Array.isArray(hs.unavailable) ? hs.unavailable : [];
      const lowBattery = Array.isArray(hs.lowBattery) ? hs.lowBattery : [];
      const errors = String(hs.errors || "");
      return [
        setHeader("Home status", "read-only · zero tokens"),
        setGroup(
          valueRow("Unavailable entities", String(hs.unavailableCount || 0)),
          valueRow("Low battery", String(hs.lowBatteryCount || 0)),
          valueRow("Recent error lines", String(hs.errorCount || 0)),
          h("div", { class: "set-actions" }, btn("Refresh", () => sendWS({ type: "settings_get" })))
        ),
        setHeader("Unavailable entities"),
        setGroup(
          unavailable.length
            ? h(
                "div",
                { style: "max-height:200px; overflow:auto;" },
                unavailable.map((e) =>
                  h(
                    "div",
                    { class: "set-row" },
                    labelBlock(String(e.name || e.entity_id || ""), String(e.entity_id || ""), String(e.state || ""))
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
                { style: "max-height:200px; overflow:auto;" },
                lowBattery.map((e) =>
                  h(
                    "div",
                    { class: "set-row" },
                    labelBlock(String(e.name || e.entity_id || ""), String(e.entity_id || "")),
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
                class: "set-mono-text",
                style: "margin:0; white-space:pre-wrap; overflow:auto; max-height:240px;",
                text: errors,
              })
            : h("div", { class: "set-row" }, h("span", { class: "set-desc", text: "No recent errors." }))
        ),
        setNote("Read-only Home Assistant status using the Supervisor token. No model tokens are used."),
      ];
    }

    function renderHaDiagnostics() {
      return [
        setHeader("Home Assistant diagnostics", "read-only · zero tokens"),
        setGroup(
          h(
            "div",
            { class: "set-actions" },
            btn("Check configuration", () => settingsAction("ha_check"), { busy: isBusy("ha_check") }),
            btn("Show recent errors", () => settingsAction("ha_log"), { busy: isBusy("ha_log") }),
            btn("List unavailable entities", () => settingsAction("ha_unavailable"), { busy: isBusy("ha_unavailable") })
          )
        ),
        setNote("Runs read-only Home Assistant checks through ha-api using the Supervisor token. No model tokens are used."),
      ];
    }

    function renderSettingsIndex() {
      const d = sData();
      const opencode = d.opencode || {};
      const addon = d.addon || {};
      const c = getSessionControls();
      const pct = contextPercent();
      const readOnlyNonAdmin = state.isAdmin === false;
      const addonLocked = !addon.available || readOnlyNonAdmin;
      const mcp = d.mcp || [];
      const mcpOn = mcp.filter((m) => m.enabled).length;
      const apps = d.apps || [];
      const appsOn = apps.filter((a) => a.enabled).length;
      const harness = d.harness || {};
      const conv = d.conversations || {};

      const status = h(
        "div",
        { class: "set-status" },
        h("span", { class: "conn-dot " + (state.acpConnected ? "online" : "offline"), "aria-hidden": "true" }),
        h("span", { class: "set-status-text", text: `OpenCode ${d.version || state.agentVersion || ""} · ${state.acpConnected ? "connected" : "not connected"}` }),
        readOnlyNonAdmin
          ? null
          : btn("Restart OpenCode", () => {
              state.settings.agyChanged = false;
              state.settings.mcpChanged = false;
              showToast("Restarting OpenCode…");
              sendWS({ type: "restart_acp" });
            })
      );

      const allowedList = Array.isArray(addon.allowed_non_admin_users) ? addon.allowed_non_admin_users : [];
      const modeOptions = ["default", "accept-edits", "auto", "plan"];

      return [
        status,
        readOnlyNonAdmin
          ? setNote("Signed in as a non-admin Home Assistant user. Add-on options, settings updates, provider connections, and Terminal access require an administrator.")
          : null,
        loadingNote(),
        setHeader("This chat", "session/set_config_option"),
        setGroup(
          linkRow("Model", c.activeModel ? c.activeModel.name : "—", "session"),
          linkRow("Effort", c.activeThink ? c.activeThink.name : "—", "session"),
          linkRow("Mode", c.activeMode ? c.activeMode.name : "—", "session"),
          contextRow(pct)
        ),

        setHeader("OpenCode defaults", "opencode.json"),
        setGroup(
          linkRow("Default model", opencode.model || "OpenCode default", "session", "model"),
          linkRow("Working directory", addon.working_directory || state.workingDir || "/homeassistant", "permissions", "working_directory")
        ),

        setHeader("Permissions", "permissions"),
        setGroup(
          linkRow("User rules", `${(opencode.permissions || []).length} rules`, "permissions")
        ),
        setNote("The add-on always asks before commands and edits unless a rule here allows them; some guardrails cannot be overridden."),

        setHeader("Integrations"),
        setGroup(
          linkRow("Connected apps", appsOn ? `${appsOn} on · ${apps.length} installed` : apps.length ? `0 on · ${apps.length} installed` : "None", "apps"),
          linkRow("MCP servers", mcp.length ? `${mcpOn} on · ${mcp.length - mcpOn} off` : "None", "integrations"),
          linkRow("Plugins", `${(d.plugins || []).length} installed`, "integrations"),
          linkRow("Skills", String((d.skills || []).length), "integrations"),
          linkRow("Commands", String((d.commands || []).length), "integrations"),
          linkRow("Harness", harness.installed ? "Installed" : "Not installed", "integrations")
        ),

        setHeader("Home Assistant add-on", "options.json"),
        setGroup(
          h(
            "div",
            { class: "set-row" },
            labelBlock("Mode for new chats", "execution_mode"),
            h(
              "select",
              {
                class: "set-select",
                "aria-label": "Mode for new chats",
                disabled: addonLocked,
                onchange: (e) => addonUpdate({ execution_mode: e.target.value }),
              },
              modeOptions.map((m) =>
                h("option", { value: m, selected: (addon.execution_mode || "default") === m, text: m })
              )
            )
          ),
          toggleRow("Safety and validation hooks", "enable_safety_hooks", addon.enable_safety_hooks !== false, (on) => addonUpdate({ enable_safety_hooks: on }), { disabled: addonLocked }),
          toggleRow("Back up YAML before edits", "auto_backup_before_edit", addon.auto_backup_before_edit !== false, (on) => addonUpdate({ auto_backup_before_edit: on }), { disabled: addonLocked }),
          toggleRow("Connect Home Assistant MCP", "ha_mcp", addon.ha_mcp !== false, (on) => addonUpdate({ ha_mcp: on }), { disabled: addonLocked }),
          valueRow(
            "Non-admin access",
            allowedList.length ? `${allowedList.length} allowed · HA config` : "Admins only · HA config",
            "allowed_non_admin_users"
          ),
          toggleRow("Per-user chats", "per_user_chats", addon.per_user_chats === true, (on) => addonUpdate({ per_user_chats: on }), { disabled: addonLocked }),
          valueRow("Terminal tab", addon.enable_terminal_tab === false ? "Off · HA config" : "On · HA config", "enable_terminal_tab")
        ),
        setNote(
          readOnlyNonAdmin
            ? "Add-on configuration is managed by a Home Assistant administrator in Settings → Apps → OpenCode Mobile → Configuration."
            : addonLocked
            ? "Add-on options can only be changed when this runs as a Home Assistant add-on."
            : "Per-user chats applies immediately as UI conversation separation (not container isolation); most other add-on options take effect after restart. Non-admin allowlist, Auto mode (allow_full_auto), and Terminal tab are managed in Home Assistant: Settings → Apps → OpenCode Mobile → Configuration."
        ),

        ...(readOnlyNonAdmin ? [] : renderCustomProviders()),
        ...(readOnlyNonAdmin ? [] : renderModelRestrictions()),
        ...(readOnlyNonAdmin ? [] : renderAutomations()),
        ...(readOnlyNonAdmin ? [] : renderHomeStatus()),
        ...(readOnlyNonAdmin ? [] : renderHaDiagnostics()),
        ...(readOnlyNonAdmin ? [] : renderBackups()),

        setHeader("Account & system"),
        setGroup(
          linkRow("Providers", state.authRequired ? "Not connected" : "Connected", "account"),
          linkRow("Usage", usageSummary(), "account"),
          linkRow("CLI updates", addon.opencode_auto_update === false ? "Manual" : "Automatic", "account", "opencode_auto_update"),
          linkRow("Saved conversations", conv.count ? (conv.size ? `${conv.count} · ${conv.size}` : String(conv.count)) : "", "account"),
          linkRow("Notifications", notifySummary(addon), "account", "notify_services"),
          linkRow("Voice dictation", getVoiceInputEnabled() ? (isVoiceInputSupported() ? `On · ${getEffectiveVoiceLang()}` : "Unavailable") : "Off", "account"),
          linkRow(
            "Appearance",
            `${{ system: "System", light: "Light", dark: "Dark" }[getThemePreference()]} · ${activeUiTheme().label}`,
            "account"
          )
        ),
        h(
          "div",
          { class: "set-actions" },
          readOnlyNonAdmin ? null : btn("Open terminal", openTerminalView),
          btn("Slash commands", () => renderHelpModal())
        ),
      ];
    }

    function contextRow(pct) {
      return h(
        "div",
        { class: "set-row set-meter" },
        h("div", { class: "set-meter-top" }, h("span", { text: "Context window" }), h("span", { class: "set-mono-text muted", text: pct === null ? "—" : pct + "%" })),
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
      const modeRows = c.modeOptions
        .filter((m) => m.value !== "turbo")
        .map((m) =>
          radioRow(m.name, m.description || MODE_DESCRIPTIONS[m.value] || "", m.value, m.value === c.effectiveMode, () => setSessionMode(m.value))
        );
      const pct = contextPercent();
      const defaultModel = currentModelId
        ? currentEffort && currentEffort !== "default"
          ? `${currentModelId}#${currentEffort}`
          : currentModelId
        : "";
      const isDefault = Boolean(opencode.model && defaultModel && opencode.model === defaultModel);

      return [
        !state.acpConnected && !models.length ? setNote("These load once OpenCode is connected.") : null,
        setHeader("Model", "model"),
        models.length
          ? setGroup(
              models.map((m) =>
                radioRow(m.name, m.providerName || "", "", m.id === currentModelId, () =>
                  chooseModel ? chooseModel(m.id) : setSessionModel(m.id)
                )
              )
            )
          : setGroup(h("div", { class: "set-row set-empty", text: "No models reported by OpenCode yet." })),

        setHeader("Effort", "thought_level"),
        efforts.length
          ? segmented("Effort", efforts, currentEffort, setSessionEffort)
          : setGroup(h("div", { class: "set-row set-empty", text: "This model has no effort levels." })),
        setNote("Higher effort thinks longer and uses more quota."),

        setHeader("Mode", "session/set_mode"),
        setGroup(modeRows),

        setHeader("Context"),
        setGroup(contextRow(pct)),

        h(
          "div",
          { class: "set-actions" },
          btn(isDefault ? "Default for new chats" : "Use this model for new chats", () => agyUpdate({ model: defaultModel }), {
            disabled: !defaultModel || isDefault,
          }),
          opencode.model ? btn("Reset default", () => agyUpdate({ model: "" })) : null
        ),
        setNote(`Applies to new chats automatically. Current default: ${opencode.model || "OpenCode default"}.`),
      ];
    }

    function renderSettingsPermissions() {
      const d = sData();
      const opencode = d.opencode || {};
      const addon = d.addon || {};
      const rules = Array.isArray(opencode.permissions) ? opencode.permissions : [];
      const showAll = state.settings.showAllRules;
      const shown = rules.slice(0, showAll ? rules.length : 12);
      const ruleKey = (rule) => `${rule.action}\u0000${rule.resource}\u0000${rule.effect}`;
      const formatRule = (rule) => `${rule.action}: ${rule.resource} → ${rule.effect}`;

      const ruleRows = shown.map((rule, index) =>
        h(
          "div",
          { class: "set-row set-list-row" },
          h("span", { class: "set-mono-text", text: formatRule(rule) }),
          iconBtn(`Remove rule ${formatRule(rule)}`, () =>
            agyUpdate({ permissions: rules.filter((_, i) => i !== index) })
          )
        )
      );
      if (!rules.length) ruleRows.push(h("div", { class: "set-row set-empty", text: "No user rules." }));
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

      const addRule = () => {
        const resource = takeDraft("rule-resource");
        const action = settingsDrafts["rule-action"] || "shell";
        const effect = settingsDrafts["rule-effect"] || "allow";
        if (!resource || !PERMISSION_ACTIONS.includes(action) || !PERMISSION_EFFECTS.includes(effect)) {
          state.settings.notice = { ok: false, text: "Enter an action, a resource and an effect." };
          renderSettings();
          return;
        }
        agyUpdate({ permissions: [...rules, { action, resource, effect }] });
      };
      const actionSelect = h(
        "select",
        {
          class: "set-select mono",
          id: "set-rule-action",
          "aria-label": "Rule action",
          onchange: (e) => {
            settingsDrafts["rule-action"] = e.target.value;
          },
        },
        PERMISSION_ACTIONS.map((a) =>
          h("option", { value: a, selected: (settingsDrafts["rule-action"] || "shell") === a, text: a })
        )
      );
      const effectSelect = h(
        "select",
        {
          class: "set-select mono",
          id: "set-rule-effect",
          "aria-label": "Rule effect",
          onchange: (e) => {
            settingsDrafts["rule-effect"] = e.target.value;
          },
        },
        PERMISSION_EFFECTS.map((e) =>
          h("option", { value: e, selected: (settingsDrafts["rule-effect"] || "allow") === e, text: e })
        )
      );

      const saveWorkdir = () => {
        const v = takeDraft("workdir");
        if (v) addonUpdate({ working_directory: v });
      };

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

      const presetRows = PERMISSION_PRESETS.map((preset) => {
        const isOn = preset.rules.every((r) => rules.some((x) => ruleKey(x) === ruleKey(r)));
        return toggleRow(preset.label, null, isOn, (on) => togglePreset(preset, on), { desc: preset.desc });
      });

      const fullAuto = typeof addon.allow_full_auto === "boolean" ? addon.allow_full_auto : null;
      const safetyLine =
        fullAuto === null
          ? "Auto mode is enabled in the Home Assistant app configuration by allow_full_auto."
          : `Auto mode is ${fullAuto ? "enabled" : "disabled"} in the Home Assistant app configuration by allow_full_auto.`;

      return [
        loadingNote(),
        setHeader("Quick presets", "default off"),
        setGroup(presetRows),
        setNote("Toggle any preset to add or remove its rules below. Presets are off by default."),

        setHeader("Permission rules", "permissions"),
        setNote("The add-on always asks before commands and edits unless a rule here allows them; some guardrails cannot be overridden."),
        setGroup(ruleRows),
        h(
          "div",
          { class: "set-form" },
          fieldLabel("rule-action", "Add a rule: action"),
          actionSelect,
          fieldLabel("rule-resource", "Resource"),
          draftInput("rule-resource", { placeholder: "ha core check *", onEnter: addRule }),
          fieldLabel("rule-effect", "Effect"),
          effectSelect,
          btn("Add rule", addRule)
        ),

        setHeader("Workspace"),
        setGroup(
          h(
            "div",
            { class: "set-row set-field" },
            fieldLabel("workdir", "Working directory", "working_directory"),
            h(
              "div",
              { class: "set-inline" },
              draftInput("workdir", { initial: addon.working_directory || state.workingDir || "/homeassistant", disabled: !addon.available, onEnter: saveWorkdir }),
              btn("Save", saveWorkdir, { disabled: !addon.available })
            )
          )
        ),

        setHeader("Safety"),
        setNote(safetyLine),
      ];
    }

    function renderSettingsIntegrations() {
      const d = sData();
      const errors = d.errors || {};
      const harness = d.harness || {};
      const mcp = d.mcp || [];
      const plugins = d.plugins || [];

      const mcpRows = mcp.map((s) =>
        h(
          "div",
          { class: "set-row" },
          labelBlock(s.name, null, [s.status || s.type, s.target, s.error].filter(Boolean).join(" · ")),
          switchEl(s.enabled, `Enable ${s.name}`, (on) => settingsAction(on ? "mcp_enable" : "mcp_disable", { name: s.name }), isBusy("mcp_enable", s.name) || isBusy("mcp_disable", s.name)),
          confirmBtn("mcp-rm:" + s.name, "Remove", () => settingsAction("mcp_remove", { name: s.name }), { cls: "danger compact", busy: isBusy("mcp_remove", s.name) })
        )
      );
      if (!mcp.length) mcpRows.push(h("div", { class: "set-row set-empty", text: errors.mcp ? "Could not list MCP servers." : "No MCP servers configured." }));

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
        settingsAction("mcp_add", { name, target, headers, env });
      };

      const pluginRows = plugins.map((p) =>
        h(
          "div",
          { class: "set-row" },
          labelBlock(p.name, null, [p.status, p.version && "v" + p.version, p.source, p.description].filter(Boolean).join(" · "))
        )
      );
      if (!plugins.length) pluginRows.push(h("div", { class: "set-row set-empty", text: errors.plugins ? "Could not list plugins." : "No plugins installed." }));

      const addon = d.addon || {};
      const apps = d.apps || [];
      const appsOn = apps.filter((a) => a.enabled).length;
      const skills = d.skills || [];
      const commands = d.commands || [];

      return [
        loadingNote(),
        setHeader("Connected apps", "allowed_apps"),
        setGroup(
          linkRow("Manage Home Assistant apps", appsOn ? `${appsOn} on · ${apps.length} installed` : `${apps.length} installed`, "apps")
        ),
        setHeader("MCP servers", "opencode mcp"),
        setGroup(mcpRows),
        errors.mcp ? setNote(errors.mcp, "error") : null,
        h(
          "div",
          { class: "set-form" },
          fieldLabel("mcp-name", "Add a server"),
          draftInput("mcp-name", { placeholder: "Name, e.g. github" }),
          draftInput("mcp-target", { placeholder: addon.enable_terminal_tab === false ? "https:// or http:// URL" : "Command, or https:// URL" }),
          fieldLabel("mcp-headers", "Headers, one per line (optional)"),
          draftInput("mcp-headers", { multiline: true, placeholder: "Authorization: Bearer …" }),
          fieldLabel("mcp-env", "Environment, one KEY=value per line (optional)"),
          draftInput("mcp-env", { multiline: true, placeholder: "GITHUB_TOKEN=…" }),
          btn("Add server", addServer, { busy: isBusy("mcp_add") })
        ),
        setNote("The home-assistant server is added at start-up while “Connect Home Assistant MCP” is on."),

        setHeader("Plugins", "opencode plugin"),
        setGroup(pluginRows),
        errors.plugins ? setNote(errors.plugins, "error") : null,

        setHeader("Skills", "skills"),
        setGroup(
          skills.length
            ? skills.map((s) => h("div", { class: "set-row" }, labelBlock(s.name, null, s.description)))
            : h("div", { class: "set-row set-empty", text: errors.skills ? "Could not list skills." : "No skills installed." })
        ),
        errors.skills ? setNote(errors.skills, "error") : null,

        setHeader("Commands", "commands"),
        setGroup(
          commands.length
            ? commands.map((c) => h("div", { class: "set-row" }, labelBlock(c.name, null, c.description)))
            : h("div", { class: "set-row set-empty", text: errors.commands ? "Could not list commands." : "No commands installed." })
        ),
        errors.commands ? setNote(errors.commands, "error") : null,

        setHeader("Harness", "ha-harness"),
        setGroup(
          valueRow("Bundled plugin", harness.installed ? "Installed" : "Not installed", harness.pluginPath || "")
        ),
      ];
    }

    function renderSettingsApps() {
      const d = sData();
      const addon = d.addon || {};
      const apps = d.apps || [];
      const errors = d.errors || {};
      const readOnlyNonAdmin = state.isAdmin === false;
      const addonLocked = !addon.available || readOnlyNonAdmin;

      const appRows = apps.map((app) => {
        const parts = [app.state === "started" ? "running" : app.state || "unknown"];
        if (app.version) parts.push("v" + app.version);
        if (app.mcp) {
          if (app.enabled && app.mcp.wired) parts.push(`MCP wired (${app.mcp.name})`);
          else if (app.enabled) parts.push(`MCP not wired (${app.mcp.name})`);
          else parts.push(`auto-wires ${app.mcp.name} MCP`);
        }
        return h(
          "div",
          { class: "set-row" },
          labelBlock(app.name, app.slug, parts.join(" · ")),
          app.enabled && (!app.mcp || !app.mcp.wired) && (app.mcp || app.state === "started")
            ? btn("Check MCP", () => settingsAction("app_sync_mcp", { slug: app.slug }), {
                cls: "compact",
                disabled: addonLocked,
                busy: isBusy("app_sync_mcp", app.slug),
              })
            : null,
          switchEl(
            app.enabled,
            `Enable ${app.name}`,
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
              ? "Connected apps are managed by a Home Assistant administrator."
              : addonLocked
                ? "Connected apps are only available when running as a Home Assistant add-on."
                : errors.apps
                  ? "Could not list installed apps."
                  : "No other Home Assistant apps installed.",
          })
        );
      }

      return [
        loadingNote(),
        setHeader("Home Assistant apps", "default off"),
        setGroup(appRows),
        readOnlyNonAdmin
          ? setNote("Signed in as a non-admin Home Assistant user. Enabling apps or syncing MCP integrations requires an administrator.")
          : null,
        errors.apps ? setNote(errors.apps, "error") : null,
        h(
          "div",
          { class: "set-actions" },
          btn("Refresh apps", () => {
            showToast("Refreshing apps…");
            sendWS({ type: "settings_get" });
          })
        ),
        setNote(
          "All apps start off by default. Enabling an app grants ha-api app access (info, logs, start, stop, restart) and automatically discovers MCP servers: ESPHome Device Builder (/api/mcp), ha-mcp (auto-detected from logs), and a generic /api/mcp or /mcp probe on exposed ports of other enabled apps. Disabling removes managed MCP entries."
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

    function renderSettingsAccount() {
      const d = sData();
      const addon = d.addon || {};
      const conv = d.conversations || {};
      const errors = d.errors || {};
      const usage = state.settings.usage;

      const usageRows = [];
      if (usage && Array.isArray(usage.groups) && usage.groups.length) {
        usage.groups.forEach((g) => {
          const buckets = Array.isArray(g.buckets) ? g.buckets : [];
          if (!buckets.length && g.description) {
            usageRows.push(
              h("div", { class: "set-row" }, labelBlock(g.name || "Models", null, g.description))
            );
            return;
          }
          buckets.forEach((b) => {
            const left = Math.max(0, Math.min(100, Math.round(Number(b.remaining_fraction ?? 0) * 100)));
            const label = `${g.name || "Models"} · ${(b.name || b.window || "Limit").replace(/ Limit Remaining$/, "")}`;
            const resetDesc = b.reset_time ? `Resets ${formatResetTime(b.reset_time)}` : b.reset_text || b.description || "";
            usageRows.push(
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
      }
      if (!usageRows.length && usage && usage.session && typeof usage.session === "object") {
        const parts = [];
        if (usage.opencode && usage.opencode.version) parts.push(`OpenCode ${usage.opencode.version}`);
        if (typeof usage.session.contextPct === "number") parts.push(`Context ${Math.round(usage.session.contextPct)}%`);
        if (usage.session.cost !== undefined) parts.push(`Cost $${Number(usage.session.cost).toFixed(4)}`);
        usageRows.push(
          h("div", { class: "set-row set-empty", text: parts.length ? parts.join(" · ") : "No usage data yet." })
        );
      }
      const snapshotUsageRows = snapshotRows(d.usage || {});
      const snapshotStatsRows = snapshotRows(d.stats || {});
      if (!usageRows.length && snapshotUsageRows.length) {
        usageRows.push(...snapshotUsageRows);
      }
      if (!usageRows.length) {
        usageRows.push(
          h("div", { class: "set-row set-empty", text: state.settings.usageLoading ? "Loading usage…" : usage && (usage.description || usage.text) ? (usage.description || usage.text) : "Usage not loaded." })
        );
      }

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
        toggleNotifyDevice(service, true);
      };
      const saveNotifyTitle = () => {
        const title = takeDraft("notify-title", addon.notify_title || "OpenCode").slice(0, 100);
        addonUpdate({ notify_title: title || "OpenCode" });
      };
      const notifyDeviceRows = notifyDevices.length
        ? notifyDevices.map((device) =>
            toggleRow(
              device.name,
              device.service,
              selectedNotify.has(device.service),
              (on) => toggleNotifyDevice(device.service, on),
              { disabled: !addon.available, desc: device.description }
            )
          )
        : [
            h("div", {
              class: "set-row set-empty",
              text: errors.notify_services
                ? `Could not load notification devices: ${errors.notify_services}`
                : "No Home Assistant notify services found. Install the Companion App or add a notify service, then Refresh.",
            }),
          ];
      const ageDraft = settingsDrafts["conv-age"] || "30d";

      const tier = state.accountTier || (usage && usage.tier) || null;
      const tierUpgrade = tier && typeof tier.upgradeUri === "string" && tier.upgradeUri.startsWith("https://") ? tier.upgradeUri : "";

      return [
        loadingNote(),
        setHeader("Providers"),
        setGroup(
          h(
            "div",
            { class: "set-row" },
            labelBlock("Providers", null, state.authRequired ? "Not connected" : "Connect API-key and sign-in providers to use their models."),
            btn("Connect provider", openProvidersModal, { cls: "primary" })
          ),
          tier && tier.name
            ? h(
                "div",
                { class: "set-row" },
                labelBlock("Plan", tier.id || null, tier.name),
                tierUpgrade
                  ? h("a", { class: "text-btn", href: tierUpgrade, target: "_blank", rel: "noopener noreferrer", text: "Manage ↗" })
                  : null
              )
            : null
        ),

        h("div", { class: "set-h" }, h("h2", { text: "Usage" }), h("button", { type: "button", class: "text-btn", text: "Refresh", onclick: () => { requestSettingsUsage(); renderSettings(); } })),
        setGroup(usageRows),

        setHeader("Statistics", "stats"),
        setGroup(
          snapshotStatsRows.length
            ? snapshotStatsRows
            : h("div", { class: "set-row set-empty", text: errors.stats ? "Could not load statistics." : "No statistics available." })
        ),
        errors.stats ? setNote(errors.stats, "error") : null,
        errors.usage ? setNote(errors.usage, "error") : null,

        setHeader("OpenCode CLI", "opencode update"),
        setGroup(
          h("div", { class: "set-row" }, labelBlock("Version", null, d.version ? d.version : errors.version || "Unknown"), btn("Update now", () => settingsAction("cli_update"), { busy: isBusy("cli_update") })),
          toggleRow("Update on add-on start", "opencode_auto_update", addon.opencode_auto_update !== false, (on) => addonUpdate({ opencode_auto_update: on }), { disabled: !addon.available }),
          h("button", { type: "button", class: "set-row set-link", onclick: () => runLocalSlashCommand("changelog") }, labelBlock("Release notes"), h("span", { class: "set-chevron", html: CHEVRON }))
        ),

        setHeader("Saved conversations"),
        setGroup(
          valueRow("Stored", conv.count ? `${conv.count}${conv.size ? " · " + conv.size : ""}` : "None"),
          h("div", { class: "set-row" }, labelBlock("Compact idle", null, "Queues compaction for idle conversations."), btn("Compact", () => settingsAction("conversations_compact"), { busy: isBusy("conversations_compact") })),
          h(
            "div",
            { class: "set-row" },
            labelBlock("Delete older than"),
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
        ),

        setHeader("Notifications", "notify_services"),
        setGroup(...notifyDeviceRows),
        setNote(
          addon.available
            ? "Pick one or more Home Assistant notification devices. Devices are discovered from Home Assistant automatically; tap Refresh after adding a new Companion App device."
            : "Notification settings can only be changed when this runs as a Home Assistant add-on."
        ),
        errors.notify_services ? setNote(errors.notify_services, "error") : null,
        setGroup(
          toggleRow("Chat finished", "notify_on_finish", addon.notify_on_finish !== false, (on) => addonUpdate({ notify_on_finish: on }), { disabled: !addon.available }),
          toggleRow("Chat failed", "notify_on_failure", addon.notify_on_failure !== false, (on) => addonUpdate({ notify_on_failure: on }), { disabled: !addon.available }),
          toggleRow("Approval or answer needed", "notify_on_attention", addon.notify_on_attention !== false, (on) => addonUpdate({ notify_on_attention: on }), { disabled: !addon.available }),
          toggleRow(
            "Only when I'm not viewing the chat",
            "notify_only_when_away",
            addon.notify_only_when_away !== false,
            (on) => addonUpdate({ notify_only_when_away: on }),
            { disabled: !addon.available, desc: "Turn off to always notify, even while that chat is open on a screen." }
          )
        ),
        setGroup(
          h(
            "div",
            { class: "set-row set-field" },
            fieldLabel("notify-title", "Notification title", "notify_title"),
            h(
              "div",
              { class: "set-inline" },
              draftInput("notify-title", {
                initial: addon.notify_title || "OpenCode",
                placeholder: "OpenCode",
                disabled: !addon.available,
                onEnter: saveNotifyTitle,
              }),
              btn("Save", saveNotifyTitle, { disabled: !addon.available })
            )
          ),
          h(
            "div",
            { class: "set-row set-field" },
            labelBlock("Custom notify service", "notify_service", "Not listed? Enter a service like notify.mobile_app_your_phone and tap Add."),
            h(
              "div",
              { class: "set-inline" },
              draftInput("notify-service", {
                placeholder: "notify.mobile_app_your_phone",
                disabled: !addon.available,
                onEnter: addNotifyService,
              }),
              btn("Add", addNotifyService, { disabled: !addon.available })
            )
          )
        ),
        h(
          "div",
          { class: "set-actions" },
          btn("Refresh devices", () => sendWS({ type: "settings_get" }), { disabled: !addon.available }),
          btn("Send test", () => settingsAction("notify_test"), {
            disabled: !addon.available || selectedNotify.size === 0,
            busy: isBusy("notify_test"),
          })
        ),
        setNote("Send test uses saved settings. If nothing arrives, check that the device has Home Assistant Companion App notifications enabled and review Home Assistant logs for the notify service error."),

        setHeader("Voice dictation"),
        setGroup(
          toggleRow(
            "Voice dictation button",
            "agy_voice_input",
            getVoiceInputEnabled(),
            (on) => {
              setVoiceInputEnabled(on);
              renderSettings();
            },
            {
              disabled: !isVoiceInputSupported(),
              desc: "Show a mic button in the composer (manual pause + 4s silence auto-stop; never auto-sends).",
            }
          ),
          h(
            "div",
            { class: "set-row" },
            labelBlock("Dictation language", "agy_voice_lang", `Currently expecting: ${getEffectiveVoiceLang()}`),
            h(
              "select",
              {
                class: "set-select",
                "aria-label": "Dictation language",
                disabled: !isVoiceInputSupported(),
                onchange: (e) => {
                  setVoiceLangPreference(e.target.value);
                  renderSettings();
                },
              },
              VOICE_LANG_OPTIONS.map(([val, label]) =>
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
          isVoiceInputSupported()
            ? "Uses browser SpeechRecognition (on-device on Apple devices; Google Speech on Chrome/Android). Audio is never sent to this add-on or Home Assistant. Dictated text stays in the prompt box until you press Send."
            : "Unavailable in this browser or context — SpeechRecognition requires HTTPS (or localhost) and a supported browser. Your device keyboard's built-in mic still works."
        ),

        setHeader("Appearance"),
        segmented(
          "Appearance",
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
          UI_THEMES.map((t) =>
            radioRow(t.label, t.desc, t.id, t.id === getUiThemeId(), () => {
              setUiTheme(t.id);
              renderSettings();
            })
          )
        ),

        h(
          "div",
          { class: "set-actions" },
          btn("Restart OpenCode", () => {
            showToast("Restarting OpenCode…");
            sendWS({ type: "restart_acp" });
          }, { cls: "danger" }),
          addon.available ? confirmBtn("addon-restart", "Restart add-on", () => settingsAction("addon_restart"), { busy: isBusy("addon_restart") }) : null
        ),
        setNote("Restarting OpenCode stops the running turn and reloads its configuration."),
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
