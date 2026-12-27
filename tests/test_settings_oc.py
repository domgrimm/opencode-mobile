"""OpenCode settings UI and quick-reply form tests."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_JS = ROOT / "opencode-mobile" / "app" / "static" / "js" / "settings.js"
APP_JS = ROOT / "opencode-mobile" / "app" / "static" / "app.js"


SETTINGS_NODE = r"""
const assert = require('assert');
const fs = require('fs');

class FakeNode {}
class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tagName = String(tag || '').toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = '';
    this.textContent = '';
    this.innerHTML = '';
    this.value = '';
    this.disabled = false;
    this.dataset = {};
    this.classList = {
      add() {},
      remove() {},
      toggle() {},
    };
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k]; }
  addEventListener(evt, fn) {
    if (!this.listeners[evt]) this.listeners[evt] = [];
    this.listeners[evt].push(fn);
  }
  trigger(evt, extra = {}) {
    for (const fn of (this.listeners[evt] || [])) {
      fn({ target: this, preventDefault() {}, ...extra });
    }
  }
  append(...nodes) {
    for (const n of nodes) {
      if (n !== null && n !== undefined && n !== false) this.children.push(n);
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }
  appendChild(n) { this.children.push(n); return n; }
  querySelectorAll() { return []; }
}

function findAll(root, pred, out = []) {
  if (!root || typeof root !== 'object') return out;
  if (pred(root)) out.push(root);
  for (const c of (root.children || [])) findAll(c, pred, out);
  return out;
}

function textOf(node) {
  if (node === null || node === undefined) return '';
  if (typeof node !== 'object') return String(node);
  let out = node.textContent ? String(node.textContent) : '';
  for (const c of (node.children || [])) out += ' ' + textOf(c);
  return out;
}

function bodyText(root) {
  return textOf(root).replace(/\s+/g, ' ').trim();
}

function buttonByText(root, text) {
  return findAll(root, (el) => el.tagName === 'BUTTON' && textOf(el).trim() === text)[0];
}

function switchByLabel(root, label) {
  return findAll(
    root,
    (el) => el.attributes && el.attributes.role === 'switch' && el.attributes['aria-label'] === label
  )[0];
}

global.Node = FakeNode;
global.window = {};
global.document = {
  createElement: (tag) => new FakeElement(tag),
  createDocumentFragment: () => new FakeElement('#fragment'),
  createTextNode: (text) => ({ textContent: String(text) }),
};

eval(fs.readFileSync(__SETTINGS_JS__, 'utf8'));

function makeController(state) {
  const sent = [];
  const settingsBody = new FakeElement('div');
  const settingsTitle = new FakeElement('h1');
  const els = new Proxy(
    { settingsBody, settingsTitle },
    {
      get(target, prop) {
        if (!target[prop]) target[prop] = new FakeElement('div');
        return target[prop];
      },
    }
  );
  const ctrl = window.AgSettings.createSettingsController({
    els,
    state,
    sendWS: (msg) => sent.push(msg),
    showToast: () => {},
    closeDrawer: () => {},
    openTerminalView: () => {},
    renderHelpModal: () => {},
    runLocalSlashCommand: () => {},
    openProvidersModal: () => {},
    startGoogleLogin: () => {},
    formatResetTime: () => '',
    contextPercent: () => 0,
    getSessionControls: () => state._sessionControls || {},
    setSessionModel: () => {},
    setSessionEffort: () => {},
    setSessionMode: () => {},
    chooseModel: () => {},
    themes: {
      UI_THEMES: [],
      activeUiTheme: () => ({ id: 'default', name: 'Default' }),
      getThemePreference: () => 'auto',
      getUiThemeId: () => 'default',
      setThemePreference: () => {},
    },
    onSelectUiTheme: () => {},
    voice: { setEnabled() {}, setLang() {} },
    voiceApi: {
      VOICE_LANG_OPTIONS: [],
      isVoiceInputSupported: () => false,
      getVoiceInputEnabled: () => false,
      getVoiceLangPreference: () => 'auto',
      getEffectiveVoiceLang: () => 'en-US',
    },
  });
  return { ctrl, sent, settingsBody };
}

function baseState(page, data, extra = {}) {
  return {
    isAdmin: true,
    authRequired: false,
    workingDir: '/homeassistant',
    ...extra,
    settings: {
      page,
      busy: {},
      usage: null,
      usageLoading: false,
      data: {
        opencode: {},
        addon: { available: true },
        apps: [],
        mcp: [],
        plugins: [],
        skills: [],
        commands: [],
        conversations: { count: 0, size: '' },
        usage: {},
        stats: {},
        harness: { installed: true, pluginPath: '/data/.config/opencode/plugins/ha-harness' },
        model_restrictions: {},
        errors: {},
        ...data,
      },
    },
  };
}

// --- Permissions page: new-chat mode, presets off by default; rules sub-page with add/remove sheet ---
{
  const existing = { action: 'shell', resource: 'ha core check *', effect: 'allow' };
  const state = baseState('permissions', {
    opencode: { permissions: [existing] },
    addon: { available: true, allow_full_auto: true, working_directory: '/homeassistant', execution_mode: 'default' },
  });
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.renderSettings();
  let text = bodyText(settingsBody);
  assert(text.includes('Auto mode is enabled in the Home Assistant app configuration by allow_full_auto.'), text);
  for (const needle of ['New chats start in', 'Ask first', 'Accept edits', 'Plan', 'Allow without asking', 'Guardrails', 'Safety checks', 'Back up YAML before edits', 'Working folder', 'Custom rules']) {
    assert(text.includes(needle), needle);
  }
  for (const removed of ['Terminal sandbox', 'Extra directories', 'Trusted workspaces', 'Access outside workspace', 'Offer Turbo', 'execution_mode']) {
    assert(!text.includes(removed), removed);
  }

  // Mode for new chats (an add-on option) now lives here.
  const plan = findAll(settingsBody, (el) => el.attributes && el.attributes.role === 'radio' && textOf(el).includes('Only reads'))[0];
  assert(plan, 'plan radio missing');
  plan.trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], { type: 'settings_update', scope: 'addon', patch: { execution_mode: 'plan' } });

  const preset = switchByLabel(settingsBody, 'Read workspace files');
  assert(preset, 'read preset missing');
  assert.strictEqual(preset.attributes['aria-checked'], 'false');
  preset.trigger('click');
  let msg = sent[sent.length - 1];
  assert.strictEqual(msg.type, 'settings_update');
  assert.strictEqual(msg.scope, 'opencode');
  assert.deepStrictEqual(msg.patch.permissions, [
    existing,
    { action: 'read', resource: '/homeassistant/*', effect: 'allow' },
  ]);

  // Advanced › Custom rules opens the sub-page; back returns to Permissions.
  findAll(settingsBody, (el) => el.tagName === 'BUTTON' && textOf(el).trim().startsWith('Custom rules'))[0].trigger('click');
  assert.strictEqual(state.settings.page, 'rules');
  text = bodyText(settingsBody);
  assert(text.includes('Run a command') && text.includes('ha core check *') && text.includes('allow'), text);
  assert(text.includes("some guardrails can't be overridden"), text);

  assert(!findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-rule-action')[0], 'rule form should start closed');
  buttonByText(settingsBody, 'New rule').trigger('click');
  const actionSelect = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-rule-action')[0];
  assert(actionSelect, 'rule sheet missing');
  const actionValues = actionSelect.children.map((o) => o.value);
  assert(actionValues.includes('shell') && actionValues.includes('ha_api') && actionValues.includes('opencode_read_mcp_resource'));
  actionSelect.value = 'webfetch';
  actionSelect.trigger('change');
  buttonByText(settingsBody, 'Deny').trigger('click');
  const resourceInput = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-rule-resource')[0];
  resourceInput.value = 'https://example.com/*';
  resourceInput.trigger('input');
  buttonByText(settingsBody, 'Add rule').trigger('click');
  msg = sent[sent.length - 1];
  assert.deepStrictEqual(msg.patch.permissions, [
    existing,
    { action: 'read', resource: '/homeassistant/*', effect: 'allow' },
    { action: 'webfetch', resource: 'https://example.com/*', effect: 'deny' },
  ]);
  assert(!state.settings.sheet, 'rule sheet should close after adding');

  const removeBtn = findAll(settingsBody, (el) => el.tagName === 'BUTTON' && String(el.attributes['aria-label'] || '').startsWith('Remove rule'))[0];
  removeBtn.trigger('click');
  msg = sent[sent.length - 1];
  assert.strictEqual(msg.scope, 'opencode');
  assert.strictEqual(msg.patch.permissions.length, 2);

  // Back closes an open sheet first, then goes to the parent page, then home.
  buttonByText(settingsBody, 'New rule').trigger('click');
  assert.strictEqual(state.settings.sheet, 'rule');
  ctrl.settingsGoBack();
  assert.strictEqual(state.settings.sheet, null);
  assert.strictEqual(state.settings.page, 'rules');
  ctrl.settingsGoBack();
  assert.strictEqual(state.settings.page, 'permissions');
  ctrl.settingsGoBack();
  assert.strictEqual(state.settings.page, 'index');
}

// --- Settings home: grouped pages with summaries, search, and old page names ---
{
  const state = baseState('index', {
    mcp: [{ name: 'github', status: 'connected', enabled: true }],
    skills: [{ name: 'ha-automations' }],
  });
  const { ctrl, settingsBody } = makeController(state);
  ctrl.renderSettings();
  let text = bodyText(settingsBody);
  for (const needle of ['This chat', 'OpenCode', 'Home Assistant', 'On this device', 'System', 'Models & providers', 'Permissions & safety', 'Tools & extensions', '1 MCP server', 'Home health', 'Notifications', 'Appearance', 'Usage & plan', 'Users & access', 'Saved chats', 'Updates & restart', 'Terminal', 'Slash commands']) {
    assert(text.includes(needle), needle);
  }
  const search = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-search-index')[0];
  search.value = 'esphome';
  search.trigger('input');
  text = bodyText(findAll(settingsBody, (el) => el.className === 'set-page set-page-index')[0]);
  assert(text.includes('Tools & extensions') && !text.includes('Backups'), text);
  search.value = 'notify_title';
  search.trigger('input');
  text = bodyText(findAll(settingsBody, (el) => el.className === 'set-page set-page-index')[0]);
  assert(text.includes('Notifications'), text);
  state.settings.searchQuery = '';

  ctrl.openSettings('integrations');
  assert.strictEqual(state.settings.page, 'tools');
  ctrl.openSettings('account');
  assert.strictEqual(state.settings.page, 'index');

  const nonAdminState = baseState('index', {}, { isAdmin: false });
  const nonAdmin = makeController(nonAdminState);
  nonAdmin.ctrl.renderSettings();
  text = bodyText(nonAdmin.settingsBody);
  for (const hidden of ['Home health', 'Backups', 'Scheduled prompts', 'Users & access', 'Terminal']) {
    assert(!text.includes(hidden), hidden);
  }
  nonAdmin.ctrl.openSettings('backups');
  assert.strictEqual(nonAdminState.settings.page, 'index');
}

// --- Model and effort page uses provider/model#variant for opencode.model ---
{
  const state = baseState('session', { opencode: { model: '' } });
  state._sessionControls = {
    activeModel: { name: 'Stub Text' },
    activeThink: { name: 'High' },
    activeMode: { name: 'ha-safe' },
    modeOptions: [{ value: 'ha-safe', name: 'ha-safe', description: '' }],
    effectiveMode: 'ha-safe',
    currentModelId: 'stub/text',
    currentEffort: 'high',
    modelChoices: [
      { id: 'stub/text', name: 'Stub Text', providerName: 'Stub', variants: ['low', 'high'] },
      { id: 'acme/alpha', name: 'Acme Alpha', providerName: 'Acme', variants: [] },
    ],
    effortOptions: [{ value: 'high', name: 'High' }],
    isTurboActive: false,
  };
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.renderSettings();
  buttonByText(settingsBody, 'Use this model for new chats').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'settings_update',
    scope: 'opencode',
    patch: { model: 'stub/text#high' },
  });
  assert.strictEqual(state.settings.data.opencode.model, 'stub/text#high');
  const reset = buttonByText(settingsBody, 'Reset default');
  assert(reset, 'reset button missing after setting default');
  reset.trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'settings_update',
    scope: 'opencode',
    patch: { model: '' },
  });

  const sessionPage = () => findAll(settingsBody, (el) => el.className === 'set-page set-page-session')[0];
  const filterInput = () =>
    findAll(settingsBody, (el) => el.tagName === 'INPUT' && el.attributes['aria-label'] === 'Filter models')[0];
  const providerSelect = () =>
    findAll(settingsBody, (el) => el.tagName === 'SELECT' && el.attributes['aria-label'] === 'Filter models by provider')[0];
  const modelRadios = () =>
    findAll(settingsBody, (el) => el.attributes && el.attributes.role === 'radio' && /Stub Text|Acme Alpha/.test(textOf(el)));
  assert.strictEqual(modelRadios().length, 2);
  let input = filterInput();
  assert(input && providerSelect(), 'session model filter controls missing');
  assert.deepStrictEqual(providerSelect().children.map((o) => o.value), ['', 'Acme', 'Stub']);
  input.value = 'alpha';
  input.trigger('input');
  assert.strictEqual(state.settings.sessionModelQuery, 'alpha');
  let names = modelRadios().map((el) => textOf(el));
  assert(names.length === 1 && names[0].includes('Acme Alpha'), names.join(' | '));
  let select = providerSelect();
  select.value = 'Stub';
  select.trigger('change');
  assert.strictEqual(state.settings.sessionModelProvider, 'Stub');
  assert(bodyText(sessionPage()).includes('No models match these filters.'), bodyText(sessionPage()));
  assert(filterInput(), 'filter bar should stay visible when nothing matches');
  buttonByText(settingsBody, 'Clear filters').trigger('click');
  assert.strictEqual(state.settings.sessionModelQuery, '');
  assert.strictEqual(state.settings.sessionModelProvider, '');
  assert.strictEqual(modelRadios().length, 2);
  select = providerSelect();
  select.value = 'Acme';
  select.trigger('change');
  names = modelRadios().map((el) => textOf(el));
  assert(names.length === 1 && names[0].includes('Acme Alpha'), names.join(' | '));
  select = providerSelect();
  select.value = '';
  select.trigger('change');
  assert.strictEqual(modelRadios().length, 2);

  // An empty model list keeps the original note and hides the filter bar.
  state._sessionControls.modelChoices = [];
  state.settings.sessionModelQuery = '';
  state.settings.sessionModelProvider = '';
  ctrl.renderSettings();
  assert(!filterInput(), 'filter bar should hide when no models are reported');
  assert(bodyText(sessionPage()).includes('No models reported by OpenCode yet.'));
}

// --- Tools page uses real snapshot sections and removes unsupported controls ---
{
  const state = baseState('tools', {
    addon: { available: true, ha_mcp: true },
    mcp: [{ name: 'home-assistant', status: 'connected', enabled: true, target: 'Home Assistant' }],
    plugins: [{ name: 'ha-harness', status: 'active', enabled: true, source: '/data/plugin.ts' }],
    skills: [{ name: 'ha-automations', description: 'Build automations' }],
    commands: [{ name: 'review', description: 'Review code' }],
    apps: [{ slug: 'esphome', name: 'ESPHome Device Builder', state: 'started', enabled: false }],
  });
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.renderSettings();
  let text = bodyText(settingsBody);
  for (const needle of ['MCP servers', 'Home Assistant MCP', 'home-assistant', 'Home Assistant apps', 'ESPHome Device Builder', 'Installed in OpenCode', 'Skills', 'Bundled plugin', 'Installed', '/data/.config/opencode/plugins/ha-harness']) {
    assert(text.includes(needle), needle);
  }
  // Read-only lists start folded and open on tap.
  assert(!text.includes('Build automations'), 'skills should start folded');
  for (const label of ['Skills', 'Commands', 'Plugins']) {
    findAll(settingsBody, (el) => el.tagName === 'BUTTON' && el.attributes['aria-expanded'] && textOf(el).trim().startsWith(label))[0].trigger('click');
  }
  text = bodyText(settingsBody);
  for (const needle of ['ha-automations', 'Build automations', 'review', 'Review code', 'ha-harness']) {
    assert(text.includes(needle), needle);
  }
  for (const removed of ['Install from a folder', 'Uninstall', 'Hooks', 'hooks.json', 'gemini', 'allowed_apps']) {
    assert(!text.includes(removed), removed);
  }

  switchByLabel(settingsBody, 'Home Assistant MCP').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], { type: 'settings_update', scope: 'addon', patch: { ha_mcp: false } });
  switchByLabel(settingsBody, 'Allow ESPHome Device Builder').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], { type: 'settings_action', action: 'app_toggle', args: { slug: 'esphome', enabled: true } });

  buttonByText(settingsBody, 'New server').trigger('click');
  const name = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-mcp-name')[0];
  name.value = 'github';
  name.trigger('input');
  const target = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-mcp-target')[0];
  target.value = 'https://example.com/mcp';
  target.trigger('input');
  buttonByText(settingsBody, 'Add server').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'settings_action',
    action: 'mcp_add',
    args: { name: 'github', target: 'https://example.com/mcp', headers: [], env: [] },
  });
}

// --- Usage and Updates pages render snapshot usage/stats and real add-on fields ---
{
  const state = baseState('usage', {
    addon: { available: true, opencode_auto_update: false },
    usage: { go: { rolling: { percent: 25 } } },
    stats: { sessions: 2, prompts: 3, cost: 1.5 },
    conversations: { count: 3, size: '' },
  });
  const { ctrl, settingsBody } = makeController(state);
  ctrl.renderSettings();
  let text = bodyText(settingsBody);
  for (const needle of ['rolling', 'percent', '25', 'Sessions', 'Prompts', 'Cost', '$1.5000', 'Across all chats and providers.']) {
    assert(text.includes(needle), needle + ': ' + text);
  }
  assert(!text.includes('range · from'), 'raw stats range should not render: ' + text);
  for (const removed of ['Remote control', 'Terminal colour scheme', 'colorScheme']) {
    assert(!text.includes(removed), removed);
  }
  ctrl.openSettings('updates');
  const autoToggle = switchByLabel(settingsBody, 'Update on add-on start');
  assert(autoToggle);
  assert.strictEqual(autoToggle.attributes['aria-checked'], 'false');
  text = bodyText(settingsBody);
  for (const needle of ['Update now', 'Release notes', 'Restart OpenCode', 'Restart add-on']) {
    assert(text.includes(needle), needle);
  }
}

// --- Admin-only Scheduled prompts page with its add/edit sheet ---
{
  const state = baseState('automations', {});
  state.settings.automations = [{
    id: 'aut_1',
    name: 'Morning summary',
    trigger: { type: 'cron', cron: '0 9 * * *' },
    prompt: 'Summarize alerts',
    sessionID: 'ses_1',
    status: 'active',
    nextDueAt: null,
    runCount: 2,
    lastRunAt: null,
    lastOutcome: 'fired',
  }];
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.openSettings('automations');
  ctrl.renderSettings();
  assert(sent.some((m) => m.type === 'automations_list'), 'automations_list not requested');
  let text = bodyText(settingsBody);
  for (const needle of ['Scheduled prompts', 'Morning summary', 'Cron 0 9 * * *', 'Summarize alerts', '2 runs', 'fired']) {
    assert(text.includes(needle), needle);
  }
  buttonByText(settingsBody, 'Pause').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], { type: 'automation_pause', id: 'aut_1' });

  assert(!findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-name')[0], 'form should start closed');
  buttonByText(settingsBody, 'New scheduled prompt').trigger('click');

  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-name')[0].value = 'Weekly check';
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-name')[0].trigger('input');
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-cron')[0].value = '0 9 * * 1';
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-cron')[0].trigger('input');
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-prompt')[0].value = 'Weekly check prompt';
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-prompt')[0].trigger('input');
  buttonByText(settingsBody, 'Add scheduled prompt').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'automation_create',
    name: 'Weekly check',
    trigger: { type: 'cron', cron: '0 9 * * 1' },
    prompt: 'Weekly check prompt',
  });
  assert(!state.settings.sheet, 'sheet should close after adding');

  buttonByText(settingsBody, 'New scheduled prompt').trigger('click');

  const triggerType = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-trigger-type')[0];
  triggerType.value = 'every';
  triggerType.trigger('change');
  const everyN = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-every-n')[0];
  everyN.value = '2';
  everyN.trigger('input');
  const everyUnit = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-every-unit')[0];
  everyUnit.value = 'hours';
  everyUnit.trigger('change');
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-name')[0].value = 'Every two hours';
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-name')[0].trigger('input');
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-prompt')[0].value = 'Check status';
  findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-prompt')[0].trigger('input');
  buttonByText(settingsBody, 'Add scheduled prompt').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'automation_create',
    name: 'Every two hours',
    trigger: { type: 'every', every: '2 hours' },
    prompt: 'Check status',
  });

  buttonByText(settingsBody, 'Edit').trigger('click');
  assert(buttonByText(settingsBody, 'Save changes'), 'edit form missing');
  const editPrompt = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-automation-prompt')[0];
  editPrompt.value = 'Updated prompt';
  editPrompt.trigger('input');
  buttonByText(settingsBody, 'Save changes').trigger('click');
  assert.strictEqual(sent[sent.length - 1].type, 'automation_update');
  assert.strictEqual(sent[sent.length - 1].id, 'aut_1');
  assert.strictEqual(sent[sent.length - 1].prompt, 'Updated prompt');
  assert.deepStrictEqual(sent[sent.length - 1].trigger, { type: 'cron', cron: '0 9 * * *' });

  const nonAdminState = baseState('automations', {});
  nonAdminState.isAdmin = false;
  const nonAdmin = makeController(nonAdminState);
  nonAdmin.ctrl.openSettings('automations');
  nonAdmin.ctrl.renderSettings();
  assert(!bodyText(nonAdmin.settingsBody).includes('Scheduled prompts'), 'non-admin saw scheduled prompts');
}

// --- Models & providers: connected providers are listed ---
{
  const state = baseState('models', {
    providers: [
      { id: 'anthropic', name: 'Anthropic', connected: true, methods: [{ type: 'key' }] },
      { id: 'mistral', name: 'Mistral', connected: false, methods: [{ type: 'oauth' }] },
    ],
  });
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.renderSettings();
  const text = bodyText(settingsBody);
  assert(text.includes('Connected providers'), text);
  assert(text.includes('Anthropic'), text);
  assert(!text.includes('Mistral'), text);
  buttonByText(settingsBody, 'Disconnect').trigger('click');
  assert.strictEqual(sent[sent.length - 1], undefined);
  buttonByText(settingsBody, 'Tap again to confirm').trigger('click');
  assert.strictEqual(sent[sent.length - 1].type, 'provider_disconnect');
  assert.strictEqual(sent[sent.length - 1].providerId, 'anthropic');

  const emptyState = baseState('models', { providers: [{ id: 'openai', name: 'OpenAI', connected: false }] });
  const empty = makeController(emptyState);
  empty.ctrl.renderSettings();
  assert(bodyText(empty.settingsBody).includes('No provider connected'), 'empty provider state missing');
}

// --- Usage & plan: switch between providers, plan limits, models, session, stats ---
{
  const state = baseState('usage', {
    addon: { available: true },
    providers: [{ id: 'anthropic', name: 'Anthropic', connected: true }],
    stats: { sessions: 1, prompts: 2 },
  });
  state.settings.usage = {
    source: 'opencode',
    groups: [{ name: 'OpenCode Go', buckets: [{ name: 'Rolling', remaining_fraction: 0.75, description: 'Resets 2h' }] }],
    providers: [
      {
        id: 'stub',
        name: 'Stub Provider',
        groups: [],
        models: [{ id: 'echo', steps: 3, tokens: { input: 100, output: 20, reasoning: 5, cacheRead: 10, cacheWrite: 2 }, cost: 0.25 }],
        totals: {},
      },
      {
        id: 'opencode-go',
        name: 'OpenCode Go',
        groups: [
          { name: 'OpenCode Go', buckets: [{ name: 'Rolling', remaining_fraction: 0.75, description: 'Resets 2h' }] },
          { name: 'Budgets', buckets: [{ name: 'b1', remaining_fraction: 0.5, description: '$5.00 / $10.00' }] },
        ],
        models: [],
        totals: {},
      },
    ],
    session: {
      providerID: 'stub',
      context_used: 1000,
      context_size: 4000,
      context_percent: 25,
      total_tokens: 12345,
      total_tokens_detail: 'input 10000, output 2345',
      details: [{ label: 'Cost', value: '$0.0123' }, { label: 'Model', value: 'stub/text' }],
    },
    text: 'OpenCode Go',
  };
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.openSettings('usage');
  assert(sent.some((m) => m.type === 'run_local_command' && m.command === 'usage'), 'usage not refreshed on open');
  let text = bodyText(settingsBody);
  for (const needle of ['Provider', 'Anthropic', 'Stub Provider', 'OpenCode Go · Rolling', '75% left', 'Budgets · b1', '$5.00 / $10.00']) {
    assert(text.includes(needle), needle + ' missing: ' + text);
  }
  assert(!text.includes('Context window'), 'session should hide for another provider: ' + text);
  const select = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-usage-provider')[0];
  assert(select, 'provider dropdown missing');
  assert.deepStrictEqual(select.children.map((o) => o.value), ['anthropic', 'stub', 'opencode-go']);
  assert('selected' in select.children.find((o) => o.value === 'opencode-go').attributes);
  select.value = 'stub';
  select.trigger('change');
  assert.strictEqual(state.settings.usageProvider, 'stub');
  text = bodyText(settingsBody);
  for (const needle of ['Stub Provider', 'Models used', 'echo', '3 steps', '137 tokens', '$0.2500', 'Context window', '25% used', '1,000 / 4,000 tokens', 'Total tokens', '12,345', '$0.0123', 'Statistics']) {
    assert(text.includes(needle), needle + ' missing: ' + text);
  }
  assert(!text.includes('OpenCode Go · Rolling'), 'plan meter shown for wrong provider: ' + text);
  const select2 = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-usage-provider')[0];
  select2.value = 'anthropic';
  select2.trigger('change');
  text = bodyText(settingsBody);
  assert(text.includes('No plan quota reported for Anthropic'), text);
  assert(!text.includes('Models used'), text);

  const homeState = baseState('index', { usage: { go: { rolling: { percent: 25 } } } });
  homeState.settings.usage = { source: 'opencode', groups: [], session: { context_percent: 40 } };
  const home = makeController(homeState);
  home.ctrl.renderSettings();
  assert(bodyText(home.settingsBody).includes('Context 40%'), bodyText(home.settingsBody));

  const emptyState = baseState('usage', {});
  emptyState.settings.usage = { source: 'opencode', groups: [], providers: [], text: 'No usage data available.' };
  const empty = makeController(emptyState);
  empty.ctrl.renderSettings();
  assert(bodyText(empty.settingsBody).includes('No usage data available.'), 'usage text missing');
}

// --- Users & access: per-user model selection for non-admin users ---
{
  const state = baseState('users', {
    addon: { available: true, allowed_non_admin_users: ['bob', 'carol'] },
    ha_users: [
      { userId: 'uid-bob', username: 'bob', name: 'Bob', allowed: true },
      { userId: 'uid-carol', username: 'carol', name: 'Carol', allowed: true },
    ],
    models: [
      { id: 'opencode-go/glm-5', name: 'GLM 5', provider: 'opencode-go', variants: ['high', 'low'] },
      { id: 'stub/text', name: 'Stub Text', provider: 'stub', variants: [] },
    ],
    model_restrictions: { 'uid-bob': { name: 'Bob', entries: ['opencode-go/glm-5#high'] } },
  });
  const { ctrl, sent, settingsBody } = makeController(state);
  ctrl.openSettings('users');
  let text = bodyText(settingsBody);
  for (const needle of ['Models each user can pick', 'Bob', 'Carol', '1 model allowed', 'Default model only', 'Choose models']) {
    assert(text.includes(needle), needle + ' missing: ' + text);
  }
  assert.strictEqual(sent[sent.length - 1].type, 'settings_get');
  // Bob already has a model; open the picker, add Stub Text and save.
  buttonByText(settingsBody, 'Choose models').trigger('click');
  assert.strictEqual(state.settings.sheet, 'restrictions');
  text = bodyText(settingsBody);
  assert(text.includes('Models for Bob'), text);
  assert.strictEqual(switchByLabel(settingsBody, 'GLM 5 (opencode-go)').attributes['aria-checked'], 'true');
  assert.strictEqual(switchByLabel(settingsBody, 'Stub Text (stub)').attributes['aria-checked'], 'false');
  const bobEffort = findAll(settingsBody, (el) => el.tagName === 'SELECT' && el.attributes['aria-label'] === 'Effort for GLM 5 (opencode-go)')[0];
  assert(bobEffort, 'effort picker missing');
  assert('selected' in bobEffort.children.find((o) => o.value === 'high').attributes);
  assert.strictEqual(switchByLabel(settingsBody, 'Stub Text (stub)').attributes['aria-checked'], 'false');

  const sheetFilterInput = () =>
    findAll(settingsBody, (el) => el.tagName === 'INPUT' && el.attributes['aria-label'] === 'Filter models')[0];
  const sheetProviderSelect = () =>
    findAll(settingsBody, (el) => el.tagName === 'SELECT' && el.attributes['aria-label'] === 'Filter models by provider')[0];
  let rInput = sheetFilterInput();
  assert(rInput && sheetProviderSelect(), 'restriction model filter controls missing');
  assert.deepStrictEqual(sheetProviderSelect().children.map((o) => o.value), ['', 'opencode-go', 'stub']);
  rInput.value = 'stub';
  rInput.trigger('input');
  assert.strictEqual(state.settings.restrictionModelQuery, 'stub');
  assert(switchByLabel(settingsBody, 'Stub Text (stub)'));
  assert(!switchByLabel(settingsBody, 'GLM 5 (opencode-go)'), 'search filter should hide GLM 5');
  let rSelect = sheetProviderSelect();
  rSelect.value = 'opencode-go';
  rSelect.trigger('change');
  assert.strictEqual(state.settings.restrictionModelProvider, 'opencode-go');
  assert(bodyText(settingsBody).includes('No models match these filters.'));
  buttonByText(settingsBody, 'Clear filters').trigger('click');
  assert.strictEqual(state.settings.restrictionModelQuery, '');
  assert.strictEqual(state.settings.restrictionModelProvider, '');
  assert(switchByLabel(settingsBody, 'GLM 5 (opencode-go)') && switchByLabel(settingsBody, 'Stub Text (stub)'));
  rSelect = sheetProviderSelect();
  rSelect.value = 'opencode-go';
  rSelect.trigger('change');
  assert(switchByLabel(settingsBody, 'GLM 5 (opencode-go)'));
  assert(!switchByLabel(settingsBody, 'Stub Text (stub)'), 'provider filter should hide Stub Text');
  rSelect = sheetProviderSelect();
  rSelect.value = '';
  rSelect.trigger('change');
  assert(switchByLabel(settingsBody, 'GLM 5 (opencode-go)') && switchByLabel(settingsBody, 'Stub Text (stub)'));

  switchByLabel(settingsBody, 'Stub Text (stub)').trigger('click');
  assert.strictEqual(switchByLabel(settingsBody, 'Stub Text (stub)').attributes['aria-checked'], 'true');
  // Filtering does not drop the saved selection.
  rInput = sheetFilterInput();
  rInput.value = 'stub';
  rInput.trigger('input');
  assert.strictEqual(switchByLabel(settingsBody, 'Stub Text (stub)').attributes['aria-checked'], 'true');
  assert(!switchByLabel(settingsBody, 'GLM 5 (opencode-go)'));
  buttonByText(settingsBody, 'Save models').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'settings_update',
    scope: 'model_restrictions',
    patch: { 'uid-bob': ['opencode-go/glm-5#high', 'stub/text'] },
  });
  assert.strictEqual(state.settings.sheet, null);

  // Carol has no record yet; choose a model for her.
  const carolBtn = findAll(settingsBody, (el) => el.tagName === 'BUTTON' && textOf(el).trim() === 'Choose models')[1];
  carolBtn.trigger('click');
  assert.strictEqual(state.settings.restrictionModelQuery, '');
  assert.strictEqual(state.settings.restrictionModelProvider, '');
  assert(textOf(settingsBody).includes('Models for Carol'));
  assert(switchByLabel(settingsBody, 'Stub Text (stub)'), 'filters should reset when opening another user');
  assert.strictEqual(switchByLabel(settingsBody, 'GLM 5 (opencode-go)').attributes['aria-checked'], 'false');
  assert(!findAll(settingsBody, (el) => el.tagName === 'SELECT' && el.attributes['aria-label'] === 'Effort for GLM 5 (opencode-go)')[0], 'effort picker should hide until the model is checked');
  switchByLabel(settingsBody, 'GLM 5 (opencode-go)').trigger('click');
  const carolEffort = findAll(settingsBody, (el) => el.tagName === 'SELECT' && el.attributes['aria-label'] === 'Effort for GLM 5 (opencode-go)')[0];
  assert(carolEffort, 'effort picker missing after checking model');
  assert.deepStrictEqual(carolEffort.children.map((o) => o.value), ['', 'high', 'low']);
  carolEffort.value = 'low';
  carolEffort.trigger('change');
  buttonByText(settingsBody, 'Save models').trigger('click');
  assert.deepStrictEqual(sent[sent.length - 1], {
    type: 'settings_update',
    scope: 'model_restrictions',
    patch: { 'uid-carol': ['opencode-go/glm-5#low'] },
  });
}

console.log('ok');
"""


QUICK_REPLY_NODE = r"""
const assert = require('assert');
const fs = require('fs');

class El {
  constructor(tag) {
    this.tagName = String(tag || '').toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = '';
    this.textContent = '';
    this.value = '';
    this.disabled = false;
    this.dataset = {};
    const classes = new Set();
    this.classList = {
      toggle: (name, on) => {
        if (on === undefined) {
          if (classes.has(name)) classes.delete(name);
          else classes.add(name);
        } else if (on) classes.add(name);
        else classes.delete(name);
      },
      add: (name) => classes.add(name),
      remove: (name) => classes.delete(name),
      contains: (name) => classes.has(name),
    };
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k]; }
  addEventListener(evt, fn) {
    if (!this.listeners[evt]) this.listeners[evt] = [];
    this.listeners[evt].push(fn);
  }
  trigger(evt, extra = {}) {
    for (const fn of (this.listeners[evt] || [])) {
      fn({ target: this, preventDefault() {}, ...extra });
    }
  }
  appendChild(n) { this.children.push(n); return n; }
  focus() {}
}

function findAll(root, pred, out = []) {
  if (!root || typeof root !== 'object') return out;
  if (pred(root)) out.push(root);
  for (const c of (root.children || [])) findAll(c, pred, out);
  return out;
}

const src = fs.readFileSync(__APP_JS__, 'utf8');
const start = src.indexOf('function findActiveAskQuestion()');
const end = src.indexOf('\n  function renderToolGroup', start);
assert(start >= 0 && end > start, 'quick reply functions not found');
const slice = src.slice(start, end);

const state = { sessionId: 's1', isRunning: true, waitingSessionIds: ['s1'], timeline: [] };
const sent = [];
const els = { promptInput: { value: '' } };
function sendWS(msg) { sent.push(msg); return true; }
global.document = { createElement: (tag) => new El(tag) };

eval(slice);

// The card must be found while the turn is still running.
state.timeline = [{
  type: 'tool_call',
  name: 'ask_question',
  status: 'in_progress',
  formId: 'frm_1',
  args: { formId: 'frm_1', questions: [{ question: 'Which color?', options: ['Red', 'Blue'] }] },
}];
const active = findActiveAskQuestion();
assert(active);
assert.strictEqual(active.formId, 'frm_1');

// Single-choice quick reply sends respond_form, not a prompt.
const single = renderAskQuestionCard(active);
const red = findAll(single, (el) => el.tagName === 'BUTTON' && el.textContent === 'Red')[0];
assert(red);
red.trigger('click');
assert.deepStrictEqual(sent[sent.length - 1], {
  type: 'respond_form',
  formId: 'frm_1',
  answer: { q0: 'Red' },
});
assert.strictEqual(state.timeline.length, 1);

// Multi-question answers are keyed q0, q1 and sent together.
const multi = renderAskQuestionCard({
  formId: 'frm_2',
  questions: [
    { question: 'Color', options: ['Red', 'Blue'] },
    { question: 'Size', options: ['S', 'M'] },
  ],
});
const send = findAll(multi, (el) => el.tagName === 'BUTTON' && el.textContent === 'Send answer')[0];
assert(send && send.disabled);
findAll(multi, (el) => el.tagName === 'BUTTON' && el.textContent === 'Red')[0].trigger('click');
findAll(multi, (el) => el.tagName === 'BUTTON' && el.textContent === 'M')[0].trigger('click');
assert.strictEqual(send.disabled, false);
send.trigger('click');
assert.deepStrictEqual(sent[sent.length - 1], {
  type: 'respond_form',
  formId: 'frm_2',
  answer: { q0: 'Red', q1: 'M' },
});

// Free-text answer is sent as a string under q0.
const free = renderAskQuestionCard({
  formId: 'frm_3',
  questions: [{ question: 'Name?' }],
});
const input = findAll(free, (el) => el.tagName === 'INPUT')[0];
assert(input);
input.value = 'Pantry';
input.trigger('input');
const freeSend = findAll(free, (el) => el.tagName === 'BUTTON' && el.textContent === 'Send answer')[0];
assert.strictEqual(freeSend.disabled, false);
freeSend.trigger('click');
assert.deepStrictEqual(sent[sent.length - 1], {
  type: 'respond_form',
  formId: 'frm_3',
  answer: { q0: 'Pantry' },
});

// Multi-select answers are sent as an array.
const multiSelect = renderAskQuestionCard({
  formId: 'frm_4',
  questions: [{ question: 'Pick', options: ['A', 'B'], is_multi_select: true }],
});
findAll(multiSelect, (el) => el.tagName === 'BUTTON' && el.textContent === 'A')[0].trigger('click');
findAll(multiSelect, (el) => el.tagName === 'BUTTON' && el.textContent === 'B')[0].trigger('click');
findAll(multiSelect, (el) => el.tagName === 'BUTTON' && el.textContent === 'Send answer')[0].trigger('click');
assert.deepStrictEqual(sent[sent.length - 1], {
  type: 'respond_form',
  formId: 'frm_4',
  answer: { q0: ['A', 'B'] },
});

// Custom field keys are preserved instead of always sending q0/q1.
const customSingle = renderAskQuestionCard({
  formId: 'frm_5',
  questions: [{ key: 'choice', question: 'Allow search?', options: ['Allow', 'Disable'] }],
});
findAll(customSingle, (el) => el.tagName === 'BUTTON' && el.textContent === 'Allow')[0].trigger('click');
assert.deepStrictEqual(sent[sent.length - 1], {
  type: 'respond_form',
  formId: 'frm_5',
  answer: { choice: 'Allow' },
});

const customMulti = renderAskQuestionCard({
  formId: 'frm_6',
  questions: [
    { key: 'provider', question: 'Providers', options: ['Exa', 'Tavily'], is_multi_select: true },
    { key: 'note', question: 'Note?' },
  ],
});
findAll(customMulti, (el) => el.tagName === 'BUTTON' && el.textContent === 'Exa')[0].trigger('click');
const customInput = findAll(customMulti, (el) => el.tagName === 'INPUT')[0];
customInput.value = 'ok';
customInput.trigger('input');
findAll(customMulti, (el) => el.tagName === 'BUTTON' && el.textContent === 'Send answer')[0].trigger('click');
assert.deepStrictEqual(sent[sent.length - 1], {
  type: 'respond_form',
  formId: 'frm_6',
  answer: { provider: ['Exa'], note: 'ok' },
});

// Completed ask cards are not active.
state.timeline[0].status = 'completed';
assert.strictEqual(findActiveAskQuestion(), null);

console.log('ok');
"""


class SettingsOcTests(unittest.TestCase):
    def test_settings_ui_uses_opencode_scope_rules_and_snapshot_sections(self) -> None:
        script = SETTINGS_NODE.replace("__SETTINGS_JS__", json.dumps(str(SETTINGS_JS)))
        out = subprocess.check_output(["node", "-e", script], text=True, timeout=30)
        self.assertEqual(out.strip(), "ok")

    def test_quick_replies_show_mid_turn_and_send_respond_form(self) -> None:
        script = QUICK_REPLY_NODE.replace("__APP_JS__", json.dumps(str(APP_JS)))
        out = subprocess.check_output(["node", "-e", script], text=True, timeout=30)
        self.assertEqual(out.strip(), "ok")

    def test_no_legacy_settings_wire_names_or_visible_branding(self) -> None:
        settings = SETTINGS_JS.read_text(encoding="utf-8")
        app = APP_JS.read_text(encoding="utf-8")
        for needle in (
            "d.agy",
            'scope: "agy"',
            'msg.action === "agy"',
            "permissionsAllow",
            "additionalDirectories",
            "trustedWorkspaces",
            "allowNonWorkspaceAccess",
            "enableTerminalSandbox",
            "allow_turbo_mode",
            "enable_ha_mcp",
            "agy_auto_update",
            "d.remote",
            "remote_start",
            "remote_stop",
            "colorScheme",
            "Antigravity",
        ):
            self.assertNotIn(needle, settings)
        self.assertNotIn("Antigravity", app)
        self.assertIn('scope: "opencode"', settings)
        self.assertIn('type: "respond_form"', app)
        self.assertIn("formId", app)


if __name__ == "__main__":
    unittest.main()
