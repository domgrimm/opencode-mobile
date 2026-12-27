# Changelog

All notable changes to **OpenCode HA** (formerly OpenCode Mobile for Home Assistant) are documented in this file.

## 1.0.17 (2026-12-27)

- Fixed `Unknown form field: q0` errors when answering OpenCode forms whose field keys are not `q0`/`q1` (such as Web Search prompts):
  - Preserved each field's `key` when building question cards in `oc_client.py` and used `q.key` in `app.js` instead of hardcoding `q0`, `q1`, ….
  - Normalized form replies in `respond_form()` to remap positional `q{i}` keys for older cached browser clients and map selected option labels back to their underlying option values (for both single-choice and multi-select fields, while preserving custom text and reversed `q1`/`q0` keys).
- Bumped pinned `OPENCODE_VERSION` from `2.6.4` to `2.6.7`.

## 1.0.16 (2026-12-20)

- Added search and provider filters to Settings model lists.

## 1.0.15 (2026-12-20)

- Allowed picking an effort variant per restricted model for non-admin users.

## 1.0.14 (2026-12-20)

- Allowed selecting per-user models from the full catalog for non-admin users.
- Updated model picker frontend tests and assertions.

## 1.0.13 (2026-12-20)

- Added a **Disconnect** action for connected providers.

## 1.0.12 (2026-12-20)

- Allowed existing permission presets to be edited.

## 1.0.11 (2026-12-20)

- Normalized saved model variant config on startup.

## 1.0.10 (2026-12-20)

- Applied the default model with effort variant as an OpenCode config object and passed the default model to new chats.

## 1.0.9 (2026-12-20)

- Guarded the credential DB lookup when `/root` is unreadable.

## 1.0.8 (2026-12-20)

- Made the Statistics section readable and refreshable.

## 1.0.7 (2026-12-20)

- Fetched OpenCode Go usage directly and added a provider dropdown.

## 1.0.6 (2026-12-20)

- Added a per-provider switcher with model and session usage in **Usage & plan**.

## 1.0.5 (2026-12-20)

- Fixed **Usage & plan** rendering and refresh.

## 1.0.4 (2026-12-20)

- Shown connected providers on **Models & providers**.

## 1.0.3 (2026-12-19)

- Updated the Home Assistant store description.

## 1.0.2 (2026-12-19)

- Updated the app description and README metadata.

## 1.0.1 (2026-12-19)

- Marked the add-on stage as `stable`.

## 1.0.0 (2026-12-19)

- First stable release of **OpenCode HA**.
- Refreshed `README.md` with screenshots.
- Removed the redundant **Providers** entry from the side menu.

## 0.1.0-beta.12 (2026-12-19)

- Redesigned Settings into 14 task-named pages grouped under **OpenCode**, **Home Assistant**, **On this device**, and **System**, with icons, one-line status summaries, and search (including config keys).
- Moved mode for new chats, safety/YAML-backup toggles, and working folder to **Permissions & safety**, and moved custom rules to a sub-page with plain-language actions.
- Opened add/edit forms (rules, MCP servers, custom providers, scheduled prompts, notify services, working folder, notification title) in a bottom sheet on phones and a dialog on wide screens.
- Added a sidebar with search and full page navigation on wide screens, improved back navigation (sheet → parent page → home), hid admin-only pages from non-admins, and kept legacy page name redirects working.

## 0.1.0-beta.11 (2026-12-19)

- Renamed the add-on to **OpenCode HA** and switched to a distinct sidebar icon (`mdi:message-processing`).
- Reorganized Settings into navigable sub-menus.

## 0.1.0-beta.10 (2026-12-19)

- Added admin per-chat edit and shell rules.

## 0.1.0-beta.9 (2026-12-19)

- Added an admin-only **Home status** panel.

## 0.1.0-beta.8 (2026-12-19)

- Added an admin-only Home Assistant backups list and create action.

## 0.1.0-beta.7 (2026-12-19)

- Added zero-token Home Assistant diagnostics actions.

## 0.1.0-beta.6 (2026-12-19)

- Added admin-only custom OpenAI-compatible providers.

## 0.1.0-beta.5 (2026-12-19)

- Added admin scheduled prompts.

## 0.1.0-beta.4 (2026-12-19)

- Added the nightly Home Assistant health report.

## 0.1.0-beta.3 (2026-12-19)

- Replaced branding assets (`icon.png`, `logo.png`) with official OpenCode assets.
- Added a token-gated Home Assistant event webhook endpoint (`POST /api/ha-event`).

## 0.1.0-beta.2 (2026-12-19)

- Reduced pasted OAuth redirect URLs to their authorization code.
- Exposed and preserved sign-in `methodType` in the login snapshot and updates.
- Hid the sign-in link when no URL is present.
- Displayed OpenCode's Desktop UI in an in-page iframe.

## 0.1.0-beta.1 (2026-12-19)

- **Converted the add-on from Google Antigravity (`agy`) to OpenCode (`opencode serve`)**:
  - Renamed the add-on directory to `opencode-mobile`, the slug to `opencode_mobile`, and the image to `ghcr.io/domgrimm/opencode-mobile-{arch}`.
  - Replaced the Antigravity CLI installer and ACP stdio client with a standalone OpenCode binary pinned by the `OPENCODE_VERSION` Dockerfile build argument (`2.6.4` at conversion time) and an HTTP + SSE bridge adapter.
  - Installed the app at `/opt/opencode-mobile/` starting with `python3 /opt/opencode-mobile/server.py` on port `7681`, and served OpenCode's web UI under `/desktop/`.
  - Ported the Home Assistant harness to an OpenCode plugin and generated config.
  - Adapted the web UI, settings screens, quick replies, provider sign-in dialog, model picker (listing only models from signed-in providers), undo/diff commands, form replies, user permission rules, model restrictions, and notifications for OpenCode.
  - Replaced add-on options: `opencode_auto_update`, `working_directory`, `execution_mode` (`default|accept-edits|plan|auto`), `allow_full_auto`, `enable_safety_hooks`, `auto_backup_before_edit`, `backup_retention_days`, `ha_mcp`, `enable_terminal_tab`, `allowed_non_admin_users`, `allowed_apps`, `per_user_chats`, `notify_service`, and `event_token`. Dropped `gemini_api_key` and legacy Antigravity notification/model options.
  - Updated `translations/en.yaml`, packaging tests, `README.md`, `DOCS.md`, `opencode-mobile/README.md`, and `repository.yaml`.
  - Replaced the `agy` upstream watcher and probe script with `watch-opencode-upstream.yml`, which checks for new OpenCode releases daily and opens a pull request bumping `OPENCODE_VERSION`.
