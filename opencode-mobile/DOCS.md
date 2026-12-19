# OpenCode Mobile — Documentation

**OpenCode Mobile** embeds a mobile-first chat interface for **OpenCode** directly inside Home Assistant Ingress. A small Python bridge (`server.py`) speaks the mobile WebSocket protocol and talks to one `opencode serve` process over HTTP and its event stream on loopback.

Prebuilt multi-architecture Docker images (**`amd64`** & **`aarch64`**) are published to **GitHub Container Registry (GHCR)** as `ghcr.io/domgrimm/opencode-mobile-{arch}`.

> **Status:** this add-on is the experimental conversion from Antigravity Mobile. The **Phase 1 walking skeleton** is the current milestone (chat text/reasoning/tool cards, approvals, turn start/end, session list/new/load/delete/send, and provider sign-in from the Terminal tab). Features marked *(planned)* come in later phases from `PLAN.md`.

---

## Security & Permissions (At a Glance)

- **Interactive approvals by default**: starts in `execution_mode: default` with **`allow_full_auto: false`**. OpenCode's default is permissive, so the add-on always generates a `permissions` block that asks before shell commands and edits. The no-prompt `ha-full-auto` agent is only generated when `allow_full_auto: true`.
- **Hard guardrails**: generated `policies` deny edits to `.storage/*`, which approvals cannot override *(planned)*.
- **Loopback-only engine**: `opencode serve` listens on `127.0.0.1:4096` only. The server password is generated once, stored in `/data/opencode_password` (mode `0600`), and added by the bridge to every upstream request.
- **Ingress-only, zero exposed ports**: the chat UI and optional `ttyd` terminal are served strictly behind Home Assistant Ingress (`ingress: true`, port `7681`) using Home Assistant authentication.
- **Transparent Home Assistant permissions**: requests `homeassistant_api: true`, `hassio_api: true` (`hassio_role: manager`), and mounts `homeassistant_config:rw` (`/homeassistant`), `app_config:rw`, `share:rw`, `ssl:ro`, and `backup:rw` so `ha` and `ha-api` can inspect entities, validate configs, create backups, and reload automations.
- **Shared account and workspace**: all users share one OpenCode server, one provider account, credentials, and `/homeassistant`. Access control (`allowed_non_admin_users`) and per-user chats (`per_user_chats`) are planned (Phase 2) and are UI-level separation only, not filesystem or sandbox isolation.

---

## First-Time Setup & Sign-In

1. Install and start **OpenCode Mobile (Beta)** from the Home Assistant App Store.
2. Enable **Show in sidebar** and open **OpenCode Beta** from your Home Assistant sidebar or Companion App.
3. Sign in to a provider from the Terminal tab:
   1. Open **Terminal** (enabled by `enable_terminal_tab: true`).
   2. Run `opencode auth login` and complete the provider sign-in flow.
   3. Credentials persist under `/data` across app restarts and updates.
4. Return to the chat view and start a session.

In-app provider sign-in (API key and OAuth modal), local OpenAI-compatible model settings, and a Connect provider flow are planned (Phases 3–4).

---

## Configuration Options

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `opencode_auto_update` | `bool` | `true` | Check for OpenCode updates in the background on add-on start *(planned)*. |
| `working_directory` | `str` | `/homeassistant` | Default workspace directory opened by the agent. |
| `execution_mode` | `list` | `default` | Initial approval mode for new sessions: `default`, `accept-edits`, `plan`, or `auto` (when `allow_full_auto` is enabled). |
| `allow_full_auto` | `bool` | `false` | Opt-in toggle that enables the Auto mode (no prompts) in the Mode selector and generated config. |
| `enable_safety_hooks` | `bool` | `true` | Enables the harness plugin's pre-edit backups and post-edit YAML validation *(planned)*. |
| `auto_backup_before_edit` | `bool` | `true` | Saves timestamped YAML backups under `/data/backups/` before edits *(planned)*. |
| `backup_retention_days` | `int` (min `1`) | `14` | Deletes pre-edit YAML backups older than this many days *(planned)*. |
| `ha_mcp` | `bool` | `true` | Probes Home Assistant's built-in *Model Context Protocol Server* integration (`/api/mcp`) on startup and wires it into OpenCode with Supervisor authentication; cleanly skipped if not installed *(planned)*. |
| `enable_terminal_tab` | `bool` | `true` | Runs an internal `ttyd` web terminal on loopback, proxied behind Ingress, for `opencode auth login` and raw CLI access. |
| `allowed_non_admin_users` | `list(str)` | `[]` | Optional allowlist of exact Home Assistant `username` or user `id` values permitted for Ingress UI access (empty default = admins only), verified via HA Core `config/auth/list`. Only add trusted household accounts: allowed users can prompt an agent with the add-on's Home Assistant capabilities. Settings changes, restarts, the Terminal tab, provider sign-in, and full-auto mode stay admin-only *(planned)*. |
| `allowed_apps` | `list(str)` | `[]` | Per-app opt-in allowlist of Home Assistant app slugs (default off) that the agent may inspect/control via `ha-api app` and auto-wire MCP servers for, managed in **Settings → Connected apps** *(planned)*. |
| `per_user_chats` | `bool` | `false` | Gives each Home Assistant user their own chat view and sidebar list (UI-level conversation separation only; users still share the OpenCode server, `/homeassistant`, and provider credentials) *(planned)*. |
| `notify_service` | `str` | `""` | Home Assistant notify service (for example `notify.mobile_app_your_phone`) for notifications when a turn finishes or needs input *(planned)*. |
| `event_token` | `password` | `""` | When set, allows Home Assistant automations to send events to OpenCode through the bridge's authenticated endpoint (`/api/ha-event`). |

### Execution Modes Explained

- **`default`**: asks for approval before running shell commands and before editing files.
- **`accept-edits`**: allows file edits while still asking before shell commands.
- **`plan`**: uses OpenCode's built-in read-only `plan` agent for planning before making changes.
- **`auto`**: no approval prompts. Requires **`allow_full_auto: true`**; otherwise it is unavailable and the add-on falls back to asking.

Modes map to OpenCode agents in the generated config (`ha-safe`, `ha-accept-edits`, `ha-full-auto`, plus the built-in `plan` agent). The generated `permissions` and `policies` are always present so approvals cannot remove guardrails.

### Per-chat rules

Administrators can override **Edits** and **Commands (shell)** for one chat at a time from the **Rules** pill in the chat header. Each can be set to **Ask**, **Allow**, or **Deny** independently of the selected mode/agent; **Use mode default** removes that chat's override. The rules are saved on the OpenCode session's `permissions` and only edit/shell `*` entries are replaced — other permission rules remain unchanged. This control is admin-only.

---

## Custom Providers

Administrators can add an OpenAI-compatible provider (for example Ollama, LM Studio, vLLM, or an OpenAI-compatible gateway) in **Settings → Custom providers** on the Settings screen. Enter a provider ID (lowercase letters, digits, dashes), display name, base URL (include `/v1` when the endpoint expects it), optional API key, and one model ID per line (`model-id: Display name` or just `model-id`). Its models appear in the model picker and can be selected as the default model.

Custom providers are written to the add-on's OpenCode config under `providers`. The API key is stored in that protected config file (mode `0600`) and is not sent back to the browser; leave the API key field blank when editing to keep the existing key. Deleting a provider removes it and its models from the picker. This section is admin-only and not available to non-admin users.

---

## Nightly Health Report

When `notify_service` is set (for example `notify.mobile_app_pixel`), the add-on runs a fixed Home Assistant health-check prompt through OpenCode once a day at **03:00 local time** and sends the reply to that notify service with the title **OpenCode health report**. The prompt asks for a short summary of unavailable entities, log errors, configuration problems, and failed backups. Leave `notify_service` empty to disable the report.

The report runs in `working_directory` (default `/homeassistant`). Failures are logged to the add-on log and never stop the scheduler.

---

## Home status

Administrators get a read-only **Home status** panel in **Settings** showing unavailable or unknown entities, devices with battery below 20% (`battery_level` or `battery` attribute), and the count and tail of recent error-log lines. It reads Home Assistant states through the Supervisor (`GET /core/api/states`) and the last 20 error-log lines through `ha-api logs --tail 20`. Use **Refresh** to re-read; nothing is polled automatically. Requires `homeassistant_api` enabled in the add-on configuration, and uses no model tokens.

---

## Home Assistant diagnostics

Administrators can run three read-only checks from **Settings → Home Assistant diagnostics**:

- **Check configuration** validates the Home Assistant configuration (`ha-api check`).
- **Show recent errors** shows the last 30 lines of the Home Assistant core error log (`ha-api logs --tail 30`).
- **List unavailable entities** lists entities whose state is `unavailable` or `unknown` (`ha-api states`).

These run directly through the `ha-api` helper using the same Supervisor token as the notifier (`homeassistant_api: true`). They are admin-only, make no changes to Home Assistant, and use no model tokens.

---

## Backups

Administrators can list full and partial Home Assistant backups and create a new full backup from **Settings → Backups**. The list comes from the Supervisor (`GET /backups`) and shows each backup's name, date, size, type, and whether it is protected. **Create full backup** starts a full backup in the background through the Supervisor (`POST /backups/new/full`).

Restoring a backup is deliberately not available here: it can roll back Home Assistant state and is done from the Home Assistant UI (**Settings → System → Backups**). This section is admin-only, requires the Supervisor token (`homeassistant_api` / `hassio_api`), and uses no model tokens.

---

## Scheduled Prompts

Administrators can create recurring prompts in **Settings → Scheduled prompts**. Each scheduled prompt is stored in OpenCode's own automations scheduler and runs a prompt action on either:

- a 5-field cron schedule (for example `0 9 * * *` for daily at 09:00), or
- an interval such as every 1 hour, N minutes, or N days.

Creating a scheduled prompt links it to a new chat session; each run's result appears in that chat session. The list shows the schedule, prompt, status, run count, and last outcome, with Pause/Resume, Edit, and Delete controls. Scheduled prompts and their controls are admin-only. OpenCode's automations API is experimental and may change between OpenCode versions.

---

## Home Assistant Automations (Webhook Events)

Set `event_token` in the add-on configuration to enable `POST /api/ha-event`. While it is empty the endpoint returns `404`. The endpoint is reachable only inside Home Assistant's network (the add-on port is not exposed to the host/LAN): Home Assistant Core calls the add-on's own hostname or internal IP.

The add-on hostname is the app slug with dashes, for example `d5dfaefb-opencode-mobile` (or use the add-on's internal IP from the Supervisor network). Configure a `rest_command` in `configuration.yaml`:

```yaml
rest_command:
  opencode_event:
    url: "http://d5dfaefb-opencode-mobile:7681/api/ha-event"
    method: POST
    headers:
      X-Event-Token: !secret opencode_event_token
      Content-Type: application/json
    payload: '{"prompt": "{{ prompt }}"}'
```

The request body is JSON with a required `prompt` string and an optional `session_id` string:

```json
{"prompt": "The front door was unlocked", "session_id": "ses_optional"}
```

Without `session_id` the prompt is sent to the active/default session. Responses: `202` `{"ok": true, "sessionId": "..."}`, `400` for a missing/empty prompt or invalid body, `401` `{"error": "unauthorized"}` for a missing/wrong `X-Event-Token`, `404` when `event_token` is not configured, and `502` if OpenCode fails to accept the prompt.

Example automation action:

```yaml
action:
  - service: rest_command.opencode_event
    data:
      prompt: "Front door was unlocked at {{ now().strftime('%H:%M') }}"
```

---

## Home Assistant Harness *(Phase 2, planned)*

- Pre-edit YAML backups under `/data/backups/` pruned after `backup_retention_days`.
- Post-edit YAML validation with errors returned to the model.
- Hard guardrails protecting `.storage` registries and `secrets.yaml`.
- Auto-wired Home Assistant MCP server (`/api/mcp`) and connected-apps MCP discovery.
- HA skills for automations, dashboards, device control, diagnostics, helpers, and notifications.
- Custom agent tools for HA REST/Supervisor calls and slash commands (`/ha-status`, `/ha-validate`, `/ha-reload`, `/ha-backup`).
- The `ha`, `ha-api`, `yq`, `jq`, `yamllint`, and `ripgrep` tools are pre-installed in the image.

---

## Known Limitations

- **Experimental status**: only the Phase 1 walking skeleton is in current scope; anything marked *(planned)* is not built yet.
- **Shared workspace and credentials**: all enabled users share one OpenCode server, one provider account, `/homeassistant`, and on-disk session storage.
- **Architectures**: prebuilt images are provided for `amd64` and `aarch64` only. OpenCode needs SSE4.2 on x86-64 and has no armv7 or i386 build.
- **Memory**: OpenCode measured about 140 MB RSS idle and about 260 MB after one small prompt (peak about 312 MB) in Phase 0; expect roughly 300–450 MB per server.
- **Pinned upstream version**: OpenCode is pinned with the `OPENCODE_VERSION` Dockerfile build argument. A daily workflow opens a pull request when a new version is available; review the OpenCode changelog before merging because some experimental endpoints may change.
- **OpenCode's default permissions are permissive**: the add-on's generated `permissions` block and `policies` are what make it safe, so they cannot be removed from the Settings screen.
- **No provider key option in Configuration**: provider credentials are entered via `opencode auth login` in the Terminal tab; an in-app provider modal and local model settings are planned.
- **Large history**: the bridge keeps field truncation (8 KB) and a windowed first frame so WebSocket frames stay below Home Assistant Ingress's roughly 4 MiB limit; "Load earlier messages" pagination is planned (Phase 2).
- **Branding**: `icon.png` and `logo.png` still show the previous add-on's artwork and will be replaced.

---

## Troubleshooting

- **Cannot start a chat / no provider**: open the Terminal tab and run `opencode auth login`, then return to the chat.
- **Stuck on old UI after an update**: clear the Companion App frontend cache (**Settings → Companion App → Debugging → Reset frontend cache**) or reload the browser.
- **Need to check the engine**: the `opencode` service log shows `opencode serve` startup and requests; the bridge restarts the event stream automatically if the server restarts.
- **Terminal tab missing**: ensure `enable_terminal_tab` is `true` in the add-on Configuration and restart the add-on.
