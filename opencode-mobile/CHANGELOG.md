# Changelog

All notable changes to **OpenCode Mobile for Home Assistant** are documented in this file.

## Unreleased

- **Converted the add-on from Google Antigravity (`agy`) to OpenCode (`opencode serve`)**:
  - Renamed the add-on directory to `opencode-mobile`, the slug to `opencode_mobile`, and the image to `ghcr.io/domgrimm/opencode-mobile-{arch}`.
  - Replaced the Antigravity CLI installer and ACP stdio client with a standalone OpenCode binary pinned by the `OPENCODE_VERSION` Dockerfile build argument (`2.6.4` at conversion time) and an HTTP + SSE bridge.
  - App now installs at `/opt/opencode-mobile/` and starts with `python3 /opt/opencode-mobile/server.py` on port `7681`.
  - Replaced add-on options: `opencode_auto_update`, `working_directory`, `execution_mode` (`default|accept-edits|plan|auto`), `allow_full_auto`, `enable_safety_hooks`, `auto_backup_before_edit`, `backup_retention_days`, `ha_mcp`, `enable_terminal_tab`, `allowed_non_admin_users`, `allowed_apps`, `per_user_chats`, `notify_service`, and `event_token`. Dropped `gemini_api_key` and the legacy Antigravity notification/model options.
  - Updated `translations/en.yaml` to match the new options exactly.
  - Replaced the `agy` upstream watcher and probe script with `watch-opencode-upstream.yml`, which checks for new OpenCode releases daily and opens a pull request bumping `OPENCODE_VERSION`.
  - Updated the packaging tests for the new layout, option names, slug, image, scripts, and branding; removed the Antigravity probe test.
  - Rewrote `README.md`, `DOCS.md`, `opencode-mobile/README.md`, and `repository.yaml` for OpenCode Mobile.
  - Branding images (`icon.png`, `logo.png`) are unchanged and still need new OpenCode artwork.
