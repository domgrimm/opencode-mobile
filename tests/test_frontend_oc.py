"""String-level contract checks for the OpenCode front-end swap.

These tests read the static front-end source (no live server, no browser) and
assert the protocol names, element ids and visible labels the bridge relies on.
"""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "opencode-mobile" / "app" / "static"
INDEX = STATIC / "index.html"
APP_JS = STATIC / "app.js"
SETTINGS_JS = STATIC / "js" / "settings.js"
ARTIFACTS_JS = STATIC / "js" / "artifacts.js"
THEMES_JS = STATIC / "js" / "themes.js"
STYLE_CSS = STATIC / "style.css"
SERVER = ROOT / "opencode-mobile" / "app" / "server.py"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class BrandingTests(unittest.TestCase):
    def test_visible_branding_is_opencode(self) -> None:
        html = read(INDEX)
        app = read(APP_JS)
        settings = read(SETTINGS_JS)
        for needle in (
            "<title>OpenCode — Home Assistant</title>",
            '<div class="brand-title">OpenCode</div>',
            "<h2>OpenCode for Home Assistant</h2>",
            'placeholder="Message OpenCode…"',
        ):
            self.assertIn(needle, html)
        self.assertIn('"Message OpenCode…"', app)
        self.assertIn('`OpenCode ${state.agentVersion} · Home Assistant`', app)
        for source in (html, app, settings, read(ARTIFACTS_JS)):
            self.assertNotIn("Antigravity", source)
        # Users keep their stored preferences: localStorage key names stay.
        self.assertIn("agy_theme", read(THEMES_JS))
        self.assertIn("agy_ui_theme", read(THEMES_JS))


class ProvidersModalTests(unittest.TestCase):
    def test_provider_flow_commands_events_and_ids(self) -> None:
        html = read(INDEX)
        app = read(APP_JS)

        for elem_id in (
            "login-modal",
            "btn-close-login",
            "login-providers",
            "login-provider-search",
            "login-provider-list",
            "login-loading",
            "login-body",
            "login-open-link",
            "btn-copy-login-url",
            "btn-new-login-url",
            "login-url-raw",
            "login-code-input",
            "btn-submit-login-code",
            "login-error",
        ):
            self.assertIn(f'id="{elem_id}"', html)
        self.assertIn("Connect provider", html)
        self.assertIn("btn-open-providers", html)
        self.assertIn("Providers", html)
        self.assertIn('id="btn-open-providers" class="drawer-footer-row hidden"', html)

        self.assertIn('{ type: "providers_list" }', app)
        self.assertIn('case "providers_list":', app)
        self.assertIn("state.login.providers = Array.isArray(msg.providers)", app)
        self.assertIn('badge.textContent = "Connected"', app)
        self.assertIn(
            "sendWS({ type: \"start_login\", providerId: provider.id || \"\", methodId: providerMethodId(method) })",
            app,
        )
        self.assertIn('{ type: "submit_login_code", attemptId: state.login.attemptId, code }', app)
        self.assertIn('{ type: "cancel_login", attemptId: state.login.attemptId }', app)
        self.assertIn('{ type: "sync" }', app)
        self.assertIn('"No providers available. Open the Terminal tab and run opencode auth login."', app)
        self.assertIn('case "login_update":', app)
        for state_name in ("success", "error", "link", "wait_code"):
            self.assertIn(f'"{state_name}"', app)
        self.assertIn('els.loginModal.classList.add("hidden");', app)
        self.assertIn('showToast("Connected")', app)
        self.assertIn('els.loginError.textContent = state.login.error;', app)
        self.assertIn('opencode auth login', html)
        # Admin-only drawer gating from the snapshot.
        self.assertIn('els.btnOpenProviders.classList.toggle("hidden", !state.isAdmin)', app)

    def test_key_and_oauth_methods_share_the_modal_fields(self) -> None:
        app = read(APP_JS)
        self.assertIn('const isKey = state.login.methodType === "key";', app)
        self.assertIn("els.loginStepPasteLabel.textContent = \"Enter API key\";", app)
        self.assertIn("els.loginCodeInput.type = \"password\";", app)
        self.assertIn('els.loginStepPasteLabel.textContent = "2. Paste redirect URL or code";', app)
        self.assertIn('els.loginOpenLink.href = state.login.url;', app)
        self.assertIn("if (upd.methodType) state.login.methodType = upd.methodType;", app)
        self.assertIn('els.loginStepOpen.classList.toggle("hidden", !hasUrl);', app)

    def test_sign_in_wording_explains_browser_handoff(self) -> None:
        html = read(INDEX)
        app = read(APP_JS)
        note = "Opens in your browser app. Come back here afterwards — this sign-in stays open."
        desc = (
            "After you sign in, the browser shows either a code or a page that cannot load "
            "(its address starts with http://127.0.0.1 or http://localhost). That is expected. "
            "Copy the code, or the whole address of that page (on a phone: tap the address bar, "
            "then long-press and Copy), and paste it here:"
        )
        self.assertIn(note, html)
        self.assertEqual(html.count(desc), 1)
        self.assertIn(f'"{desc}"', app)
        self.assertIn(
            'id="login-open-link" class="primary-btn full-width" href="#" target="_blank" rel="noopener noreferrer"',
            html,
        )


class SessionFilesTests(unittest.TestCase):
    def test_files_labels_and_slash_command(self) -> None:
        artifacts = read(ARTIFACTS_JS)
        app = read(APP_JS)
        self.assertIn('openInfoModal("Session files"', artifacts)
        self.assertIn('openInfoModal(`Session files (${items.length})`', artifacts)
        self.assertIn("No session files have been changed in this conversation yet.", artifacts)
        self.assertIn('backBtn.textContent = "← All files";', artifacts)
        self.assertIn('{ name: "files", description: "View session files changed in this conversation"', app)
        self.assertNotIn('{ name: "artifact"', app)
        self.assertIn('runLocalSlashCommand("files", rest)', app)
        # Wire protocol names stay unchanged.
        self.assertIn('{ type: "list_artifacts"', artifacts)
        self.assertIn('{ type: "get_artifact"', artifacts)
        self.assertIn('case "artifacts_list":', app)
        self.assertIn('case "artifact_content":', app)


class UsageModalTests(unittest.TestCase):
    def test_usage_new_cards_render_when_present(self) -> None:
        app = read(APP_JS)
        self.assertIn("data.opencode", app)
        self.assertIn("data.stats && data.stats.last7d", app)
        self.assertIn("rawSession.tokens || rawSession.cost !== undefined || rawSession.contextPct !== undefined", app)
        self.assertIn('ocHdr.textContent = "OpenCode";', app)
        self.assertIn('sHdr.textContent = "This Session";', app)
        self.assertIn('stHdr.textContent = "Last 7 days";', app)
        self.assertIn("appendUsageTokenRows(sGrp, newSession.tokens);", app)
        self.assertIn('appendUsageStatRow(sGrp, "Cost", formatUsageCost(newSession.cost));', app)
        self.assertIn("appendUsageObjectRows(stGrp, stats7d, \"\")", app)


class ModelAndModePickerTests(unittest.TestCase):
    def test_models_allowed_models_and_modes_from_state_sync(self) -> None:
        app = read(APP_JS)
        self.assertIn("state.models = Array.isArray(s.models) ? s.models : [];", app)
        self.assertIn("state.allowedModels = Array.isArray(s.allowedModels) ? s.allowedModels : null;", app)
        self.assertIn("state.modes = normalizeModeEntries(s.modes);", app)
        self.assertIn("function normalizeModeEntries(raw)", app)
        self.assertIn("function normalizeAllowedModels()", app)
        self.assertIn("function getModelChoices()", app)
        self.assertIn("providerName", app)
        self.assertIn('const hash = s.indexOf("#");', app)
        self.assertIn("function chooseModelVariant(modelId, variant)", app)
        self.assertIn('showToast("That model or effort is not allowed for your account");', app)
        self.assertIn("els.pillModel.addEventListener(\"click\", () => openModelPicker());", app)
        self.assertIn('openInfoModal("Choose model", wrap);', app)
        self.assertIn('"meta-pill effort-chip"', app)
        self.assertIn("m.variants.forEach((v) => {", app)
        # Mode pill values come from state.modes entries and show their name.
        self.assertIn("const modeEntries = getModeEntries()", app)
        self.assertIn("value: m.id, name: m.name || m.id, description: m.description || \"\"", app)
        self.assertIn("els.pillMode.textContent = c.isTurboActive", app)


class TimelineCardsTests(unittest.TestCase):
    def test_changed_files_and_undo_commands_events(self) -> None:
        app = read(APP_JS)
        self.assertIn('sendWS({ type: "session_diff", sessionId: state.sessionId, messageId })', app)
        self.assertIn('case "session_diff_result":', app)
        self.assertIn('sendWS({ type: "revert_turn", sessionId: state.sessionId, messageId: item.messageId })', app)
        self.assertIn('case "revert_staged":', app)
        self.assertIn('case "revert_committed":', app)
        self.assertIn('case "revert_cleared":', app)
        self.assertIn("Changed files", app)
        self.assertIn("`Changed files (${files.length})`", app)
        self.assertIn('undoBtn.textContent = state.confirmUndoMessageId === item.messageId ? "Tap again to undo" : "Undo";', app)
        self.assertIn("function renderTurnFilesCard(item)", app)
        self.assertIn("function renderCompactionCard(item)", app)
        self.assertIn("function renderRetryCard(item)", app)
        self.assertIn('item.type === "compaction"', app)
        self.assertIn('item.type === "retry"', app)
        self.assertIn('upsertSystemTimelineItem(k, act);', app)
        self.assertIn("function upsertSystemTimelineItem(type, info)", app)
        self.assertIn("renderCompactionCard(item)", app)
        self.assertIn("renderRetryCard(item)", app)

    def test_edit_write_patch_inline_diff_and_todo_plan(self) -> None:
        app = read(APP_JS)
        self.assertIn("/^(edit|write|patch)$/i.test(String(tc.name || \"\")) ? tc.diff : \"\"", app)
        self.assertIn("function appendPatchLines(container, patch, maxLines = 400)", app)
        self.assertIn("diffStatsLabel(inlineDiff)", app)
        self.assertIn("toolFilePath(tc)", app)
        self.assertIn("/^(todowrite|todo)$/i.test(String(tc.name || \"\"))", app)
        self.assertIn("function parseTodoEntries(tc)", app)
        self.assertIn("upsertPlan(todos);", app)


class SettingsRestrictionsTests(unittest.TestCase):
    def test_model_restrictions_section_and_save_command(self) -> None:
        settings = read(SETTINGS_JS)
        self.assertIn("function renderModelRestrictions()", settings)
        self.assertIn('setHeader("Models each user can pick")', settings)
        self.assertIn('sendWS({ type: "settings_update", scope: "model_restrictions", patch: { [userId]: lines } });', settings)
        self.assertIn("A user with no entries gets the default model and effort only.", settings)
        self.assertIn("sData().model_restrictions", settings)
        self.assertIn("...renderModelRestrictions(),", settings)


class CustomProvidersTests(unittest.TestCase):
    def test_custom_providers_section_and_save_command(self) -> None:
        settings = read(SETTINGS_JS)
        self.assertIn("function renderCustomProviders()", settings)
        self.assertIn('setHeader("Custom providers", { label: "New provider"', settings)
        self.assertIn('sendWS({ type: "settings_update", scope: "custom_providers", patch });', settings)
        self.assertIn("leave blank to keep the current key", settings)
        self.assertIn("key set", settings)
        self.assertIn("no key", settings)
        self.assertIn("sData().custom_providers", settings)
        self.assertIn("...(readOnlyNonAdmin ? [] : renderCustomProviders())", settings)


class HaDiagnosticsTests(unittest.TestCase):
    def test_ha_diagnostics_section_and_actions(self) -> None:
        settings = read(SETTINGS_JS)
        for needle in (
            "function renderHaDiagnostics()",
            'setHeader("Run a check")',
            'btn("Check configuration", () => settingsAction("ha_check")',
            'btn("Show recent errors", () => settingsAction("ha_log")',
            'btn("List unavailable entities", () => settingsAction("ha_unavailable")',
            "setNote(",
            "h(\"pre\"",
            "white-space:pre-wrap",
            "...renderHaDiagnostics(),",
        ):
            self.assertIn(needle, settings)


class HomeStatusTests(unittest.TestCase):
    def test_home_status_section_counts_and_refresh(self) -> None:
        settings = read(SETTINGS_JS)
        for needle in (
            "function renderHomeStatus()",
            'setHeader("Home status", { label: "Refresh"',
            "sData().home_status",
            '"Unavailable entities"',
            '"Low battery"',
            '"Recent error lines"',
            '"No unavailable entities."',
            '"No low-battery devices."',
            '"No recent errors."',
            "Home Assistant status is unavailable (homeassistant_api must be enabled).",
            'btn("Refresh", () => sendWS({ type: "settings_get" }))',
            "h(\"pre\"",
            "white-space:pre-wrap",
            "...renderHomeStatus(),",
        ):
            self.assertIn(needle, settings)
        self.assertNotIn('settingsAction("home_status"', settings)


class BackupsTests(unittest.TestCase):
    def test_backups_section_and_create_button(self) -> None:
        settings = read(SETTINGS_JS)
        for needle in (
            "function renderBackups()",
            'setHeader("Backups")',
            "sData().backups",
            '"No Home Assistant backups yet."',
            'btn("Create full backup", () => settingsAction("backup_create", {}), { busy: isBusy("backup_create") })',
            "Backups are restored from Home Assistant itself",
            "function formatBackupSize(bytes)",
            "...renderBackups()",
        ):
            self.assertIn(needle, settings)


class ScheduledPromptsTests(unittest.TestCase):
    def test_scheduled_prompts_section_commands_and_event(self) -> None:
        settings = read(SETTINGS_JS)
        app = read(APP_JS)
        server = read(SERVER)
        for needle in (
            "function renderAutomations()",
            'setHeader("Scheduled prompts", { label: "Refresh"',
            "...renderAutomations()",
            '"New scheduled prompt"',
            'sendWS({ type: "automations_list" })',
            '"automation_create"',
            '"automation_update"',
            '"automation_delete"',
            '"automation_pause"',
            '"automation_resume"',
            '"Add scheduled prompt"',
            '"Save changes"',
            '"Pause"',
            '"Resume"',
            '"Edit"',
            '"Cancel"',
        ):
            self.assertIn(needle, settings)
        self.assertIn('case "automations_state":', app)
        self.assertIn("state.settings.automations = Array.isArray(msg.automations) ? msg.automations : [];", app)
        for command in (
            "automations_list",
            "automation_create",
            "automation_update",
            "automation_delete",
            "automation_pause",
            "automation_resume",
        ):
            self.assertIn(f'"{command}"', server)


class SettingsNavigationTests(unittest.TestCase):
    def test_settings_pages_are_named_for_tasks(self) -> None:
        settings = read(SETTINGS_JS)
        for needle in (
            'models: "Models & providers"',
            'permissions: "Permissions & safety"',
            'rules: "Custom rules"',
            'tools: "Tools & extensions"',
            'automations: "Scheduled prompts"',
            'health: "Home health"',
            'backups: "Backups"',
            'notifications: "Notifications"',
            'appearance: "Appearance"',
            'voice: "Voice dictation"',
            'usage: "Usage & plan"',
            'users: "Users & access"',
            'storage: "Saved chats"',
            'updates: "Updates & restart"',
            "models: renderSettingsModels,",
            "health: renderSettingsHealth,",
            "users: renderSettingsUsers,",
            'const PAGE_PARENT = { rules: "permissions" };',
            'const ADMIN_PAGES = new Set(["automations", "health", "backups", "users"]);',
            'if ((page === "automations" || page === "index") && isAdminUser())',
            "...(readOnlyNonAdmin ? [] : renderCustomProviders())",
            "...renderModelRestrictions(),",
            "...renderHomeStatus(),",
            "...renderHaDiagnostics(),",
            "...renderBackups()",
            "...renderAutomations()",
            "Change these in Home Assistant: Settings → Apps → OpenCode HA → Configuration.",
        ):
            self.assertIn(needle, settings)
        # Retired catch-all pages are gone, but their old names still open the right place.
        for removed in ('addon: "Add-on options"', 'account: "Account & system"', 'integrations: "Integrations"'):
            self.assertNotIn(removed, settings)
        for alias in ('home: "health"', 'addon: "permissions"', 'account: "index"', 'integrations: "tools"', 'apps: "tools"'):
            self.assertIn(alias, settings)

    def test_settings_home_lists_groups_not_inline_sections(self) -> None:
        settings = read(SETTINGS_JS)
        start = settings.index("function renderSettingsIndex() {")
        end = settings.index("function contextRow(pct) {")
        index = settings[start:end]
        for needle in (
            "renderCustomProviders()",
            "renderModelRestrictions()",
            "renderAutomations()",
            "renderHomeStatus()",
            "renderHaDiagnostics()",
            "renderBackups()",
        ):
            self.assertNotIn(needle, index)
        self.assertIn('setHeader("This chat")', index)
        self.assertIn("visibleGroups().map((g) => [setHeader(g.title), setGroup(g.items.map(navRow))])", index)
        self.assertIn('searchInput("index")', index)
        self.assertIn("searchMatches(query)", index)
        for group in ('title: "OpenCode"', 'title: "Home Assistant"', 'title: "On this device"', 'title: "System"'):
            self.assertIn(group, settings)


class DesktopUiTests(unittest.TestCase):
    def test_desktop_ui_button_opens_in_page_iframe(self) -> None:
        html = read(INDEX)
        app = read(APP_JS)
        server = read(SERVER)
        self.assertIn('id="btn-open-desktop" class="drawer-footer-row hidden"', html)
        self.assertIn('<span class="drawer-footer-label">Desktop UI</span>', html)
        self.assertIn('els.btnOpenDesktop.classList.toggle("hidden", !state.isAdmin)', app)
        self.assertIn('id="desktop-view" class="desktop-view hidden"', html)
        self.assertIn('id="desktop-frame" class="desktop-frame"', html)
        self.assertIn('id="btn-desktop-back"', html)
        self.assertIn("Back to chat", html)
        self.assertIn('<div class="chat-title">Desktop UI</div>', html)
        self.assertIn('els.desktopFrame.src = "./desktop/";', app)
        self.assertIn('els.desktopFrame.src = "about:blank";', app)
        self.assertIn('els.btnOpenDesktop.addEventListener("click", openDesktopUI);', app)
        self.assertNotIn('window.open(new URL("./desktop/"', app)
        self.assertNotIn("Pop-ups are blocked", app)
        self.assertNotIn('label: "Copy link"', app)
        self.assertIn('"content-security-policy", "x-frame-options"', server)
        self.assertIn("frame-src 'self'; ", server)


class ChatRulesTests(unittest.TestCase):
    def test_chat_rules_sheet_commands_and_admin_gating(self) -> None:
        app = read(APP_JS)
        self.assertIn('openInfoModal("Chat rules", wrap);', app)
        self.assertIn('pillRules.textContent = "Rules";', app)
        self.assertIn('type: "set_chat_rules"', app)
        self.assertIn('els.pillRules.classList.toggle("hidden", !state.isAdmin);', app)
        self.assertIn('showToast("Administrator access is required for chat rules.");', app)
        for effect in ('{ value: "ask", label: "Ask" }', '{ value: "allow", label: "Allow" }', '{ value: "deny", label: "Deny" }'):
            self.assertIn(effect, app)
        self.assertIn('"using mode default"', app)
        self.assertIn('"Commands (shell)"', app)
        self.assertIn('state.chatRules = {', app)
        self.assertIn("s.chatRules", app)


class StaticSyntaxTests(unittest.TestCase):
    def test_all_static_js_passes_node_syntax_check(self) -> None:
        files = sorted(STATIC.rglob("*.js"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=str(path.relative_to(ROOT))):
                subprocess.run(["node", "--check", str(path)], check=True, timeout=20)


if __name__ == "__main__":
    unittest.main()
