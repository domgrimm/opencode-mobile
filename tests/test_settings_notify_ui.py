"""UI regression tests for notification device selection and customization in Settings."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_JS = ROOT / "opencode-mobile" / "app" / "static" / "js" / "settings.js"

NODE_SCRIPT = r"""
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

global.Node = FakeNode;
global.window = {};
global.document = {
  createElement: (tag) => new FakeElement(tag),
  createDocumentFragment: () => new FakeElement('#fragment'),
  createTextNode: (text) => ({ textContent: String(text) }),
};

eval(fs.readFileSync(__SETTINGS_JS__, 'utf8'));

const sent = [];
const settingsBody = new FakeElement('div');
const settingsTitle = new FakeElement('h1');
const state = {
  isAdmin: true,
  authRequired: false,
  workingDir: '/homeassistant',
  settings: {
    page: 'notifications',
    busy: {},
    data: {
      addon: {
        available: true,
        notify_service: 'notify.mobile_app_legacy',
        notify_services: [],
        notify_on_finish: true,
        notify_on_failure: true,
        notify_on_attention: true,
        notify_only_when_away: true,
        notify_title: 'OpenCode',
      },
      notify_services: [
        {
          slug: 'mobile_app_pixel_8',
          service: 'notify.mobile_app_pixel_8',
          name: 'Mobile app · Pixel 8',
          description: 'Send a notification to Pixel 8',
        },
        {
          slug: 'mobile_app_iphone',
          service: 'notify.mobile_app_iphone',
          name: 'Mobile app · iPhone',
          description: '',
        },
      ],
      opencode: {},
      conversations: {},
      errors: {},
    },
  },
};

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
  startGoogleLogin: () => {},
  formatResetTime: () => '',
  contextPercent: () => 0,
  getSessionControls: () => ({}),
  setSessionModel: () => {},
  setSessionEffort: () => {},
  setSessionMode: () => {},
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

function switchByLabel(label) {
  return findAll(
    settingsBody,
    (el) => el.attributes && el.attributes.role === 'switch' && el.attributes['aria-label'] === label
  )[0];
}

function textOf(node) {
  if (!node || typeof node !== 'object') return node ? String(node) : '';
  let out = node.textContent ? String(node.textContent) : '';
  for (const c of (node.children || [])) out += ' ' + textOf(c);
  return out.replace(/\s+/g, ' ').trim();
}

function buttonByText(root, text) {
  return findAll(root, (el) => el.tagName === 'BUTTON' && el.textContent === text)[0];
}

function buttonStartingWith(text) {
  return findAll(settingsBody, (el) => el.tagName === 'BUTTON' && textOf(el).startsWith(text))[0];
}

ctrl.renderSettings();

// Discovered services plus the legacy configured notify_service are listed.
const legacySwitch = switchByLabel('Mobile app · Legacy');
const iphoneSwitch = switchByLabel('Mobile app · iPhone');
if (!legacySwitch || legacySwitch.attributes['aria-checked'] !== 'true') throw new Error('legacy device not selected');
if (!iphoneSwitch || iphoneSwitch.attributes['aria-checked'] !== 'false') throw new Error('iPhone should start unselected');

// Selecting another device saves the list and clears the legacy single service.
iphoneSwitch.trigger('click');

// Toggling off a selected device updates the list.
switchByLabel('Mobile app · Legacy').trigger('click');

// Event toggle.
switchByLabel('A chat finishes').trigger('click');

// Notification title save: the Title row opens a sheet.
buttonStartingWith('Title').trigger('click');
const titleInput = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-notify-title')[0];
titleInput.value = 'Home Bot';
titleInput.trigger('input');
buttonByText(settingsBody, 'Save').trigger('click');
if (state.settings.sheet) throw new Error('title sheet should close after saving');

// Manual custom service add, also in a sheet.
buttonStartingWith('Add a service by name').trigger('click');
const customInput = findAll(settingsBody, (el) => el.attributes && el.attributes.id === 'set-notify-service')[0];
customInput.value = 'notify.mobile_app_custom';
customInput.trigger('input');
buttonByText(settingsBody, 'Add').trigger('click');

// Send test action.
buttonByText(settingsBody, 'Send a test').trigger('click');

console.log(JSON.stringify(sent));
"""


class SettingsNotifyUiTests(unittest.TestCase):
    def test_notification_devices_customization_and_test_action(self) -> None:
        script = NODE_SCRIPT.replace("__SETTINGS_JS__", json.dumps(str(SETTINGS_JS)))
        sent = json.loads(subprocess.check_output(["node", "-e", script], text=True, timeout=20))
        self.assertEqual(
            sent,
            [
                {
                    "type": "settings_update",
                    "scope": "addon",
                    "patch": {
                        "notify_services": ["notify.mobile_app_legacy", "notify.mobile_app_iphone"],
                        "notify_service": "",
                    },
                },
                {
                    "type": "settings_update",
                    "scope": "addon",
                    "patch": {
                        "notify_services": ["notify.mobile_app_iphone"],
                        "notify_service": "",
                    },
                },
                {
                    "type": "settings_update",
                    "scope": "addon",
                    "patch": {"notify_on_finish": False},
                },
                {
                    "type": "settings_update",
                    "scope": "addon",
                    "patch": {"notify_title": "Home Bot"},
                },
                {
                    "type": "settings_update",
                    "scope": "addon",
                    "patch": {
                        "notify_services": ["notify.mobile_app_iphone", "notify.mobile_app_custom"],
                        "notify_service": "",
                    },
                },
                {
                    "type": "settings_action",
                    "action": "notify_test",
                    "args": {},
                },
            ],
        )


if __name__ == "__main__":
    unittest.main()
