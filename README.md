<p align="center">
  <img src="./opencode-mobile/logo.png" alt="OpenCode Mobile for Home Assistant" width="520" />
</p>

<h1 align="center">OpenCode Mobile for Home Assistant</h1>

<p align="center">
  A mobile-first native chat Web UI for <strong>OpenCode</strong> inside Home Assistant Ingress, powered by the <strong><code>opencode serve</code> HTTP API</strong>.
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fdomgrimm%2Fopencode-mobile" target="_blank">
    <img src="https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg" alt="Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled." />
  </a>
</p>

---

## Overview

**OpenCode Mobile** brings an AI coding and smart-home agent into the **Home Assistant sidebar** and **iOS / Android Companion App** — without squinting at a tiny mobile terminal.

The add-on runs one `opencode serve` process on loopback and a small Python bridge (`server.py`) behind Home Assistant Ingress. The bridge keeps the existing mobile WebSocket UI protocol and maps it to OpenCode's HTTP API and event stream. Home Assistant's own authentication protects ingress, and no host ports are exposed.

This add-on is the conversion of the Antigravity Mobile add-on from the Google Antigravity engine (`agy acp`) to OpenCode. The **Phase 1 walking skeleton** is the current milestone: chat with text, reasoning, tool cards, approvals, turn start/end, session list/new/load/delete/send, and provider sign-in from the Terminal tab. Everything marked *planned* below comes from later phases in `PLAN.md`.

- **Prebuilt multi-arch images (`amd64` & `aarch64`)**: published to GitHub Container Registry (`ghcr.io/domgrimm/opencode-mobile-{arch}`) so installation and updates do not need local builds.
- **Safe defaults & transparent permissions**: starts in interactive approval mode (`allow_full_auto: false`), serves strictly through Home Assistant Ingress, and generates OpenCode permission rules and guardrails on start.

---

## What's Supported

### Chat and streaming (Phase 1)
- **Native Ingress Web UI**: mobile viewport layout with Home Assistant safe-area handling, zero external CDN dependencies, and automatic light/dark color scheme.
- **Live text and reasoning streaming**: assistant text and reasoning stream over the bridge from OpenCode's event stream.
- **Tool cards**: running, succeeded, and failed tool calls, including command output and progress.
- **Interactive approval cards**: Allow once, Always allow, or Reject with a reason. Pending approvals are re-read from OpenCode after a phone sleeps or the WebSocket reconnects.
- **Session list, new chat, load, delete, and send**: basic conversation management backed by OpenCode's session API.

### Later phases (planned)
- **Queue a follow-up while busy**, `/btw` read-only side questions, and tappable quick replies for agent questions (Phase 2).
- **Full conversation drawer**: search, pin, rename, fork, background-session status badges (`Working` / `Needs input` / `Ready`), and "Load earlier messages" pagination (Phase 2).
- **Slash commands, skills, and plan cards**: commands and skills from OpenCode, `todowrite` steps, retry and compaction cards, and subagent pills (Phase 2–3).
- **Model, effort, and agent controls**: model/effort picker, mode pill switching agents (`default`, `accept-edits`, `plan`, `auto`), saved "Always allow" rule review, and guardrails that approvals cannot bypass (Phase 2–3).
- **Connections and providers**: provider API key and OAuth sign-in from the app, local OpenAI-compatible models, connected apps allowlist, and model/effort restrictions per non-admin user (Phase 2–4).
- **Session files and undo**: changed files from the session diff, per-turn changed-files card, and undo a turn via snapshots (Phase 2–3).
- **Usage and diagnostics**: context pill, token and cost stats, OpenCode plan allowance, `/status`, `/mcp`, `/plugins`, `/help` sheets, and an "Update available" pill (Phase 3).
- **Attachments**: photo, PDF, audio, and file attachments up to 20 MiB each (Phase 2).
- **Settings screen**: OpenCode defaults, MCP servers, plugins, skills, commands, connected apps, and session cleanup (Phase 2–3).
- **Notifications**: turn finished or needs input notifications sent to a Home Assistant notify service (Phase 2).
- **Automation**: scheduled prompts, Home Assistant events sent to OpenCode through an authenticated endpoint, and a nightly health report (Phase 4).
- **Optional extras** (gated by spikes): OpenCode's own web UI in an in-page Desktop UI panel, session media gallery, and speech/transcription features (Phase 4).

### Built-In Home Assistant Harness
- **Auto-wired Home Assistant MCP Server (`ha_mcp: true`)** *(planned)*: probes `/api/mcp` on startup and registers it with OpenCode using Supervisor authentication.
- **TypeScript harness plugin** *(planned)*: pre-edit YAML backups (pruned after `backup_retention_days`), post-edit YAML validation, and hard guardrails protecting `.storage` and `secrets.yaml`.
- Pre-installed **`ha`** Supervisor CLI, **`ha-api`** REST helper, **`yq`**, **`jq`**, **`yamllint`**, and **`ripgrep`**.
- HA skills under `opencode-mobile/harness/ha/skills/` for automations, dashboards, device control, diagnostics, helpers, and notifications.

---

## Security & Permissions (At a Glance)

- **Interactive approvals by default**: ships with `execution_mode: default` and `allow_full_auto: false`. OpenCode's own default is permissive, so the add-on generates a `permissions` block that asks before shell commands and edits; this block is not removable from the Settings screen. `allow_full_auto: true` gates the no-prompt `ha-full-auto` agent.
- **Hard guardrails**: generated `policies` deny edits to `.storage/*` regardless of approvals.
- **Loopback-only engine**: `opencode serve` binds to `127.0.0.1:4096`; the server password is generated once, stored in `/data/opencode_password` with mode `0600`, and added by the bridge to upstream requests. Ingress is the only way in.
- **Ingress-only, zero exposed ports**: the chat UI and optional `ttyd` terminal are served behind Home Assistant Ingress (`ingress: true`, port `7681`) using Home Assistant authentication.
- **Transparent Home Assistant permissions**: requests `homeassistant_api: true`, `hassio_api: true` (`hassio_role: manager`), and mounts `/homeassistant` (`rw`), `/share` (`rw`), `/backup` (`rw`), `/addon_config` (`rw`), and `/ssl` (`ro`).
- **Shared account and workspace**: all users share one OpenCode server, one provider account, and `/homeassistant`; non-admin access and per-user chat separation are planned (Phase 2) and are UI-level separation only.

---

## Installation

### One-Click Add Repository (Recommended)

1. Go to **Settings → Apps (Add-ons) → App Store → ⋮ → Repositories**.
2. Add:
   ```text
   https://github.com/domgrimm/opencode-mobile
   ```
   Or click the **Add Repository** badge at the top of this README.
3. Install **OpenCode Mobile (Beta)**, enable **Show in sidebar**, and click **Start**.

Prebuilt `amd64` and `aarch64` images are pulled from GHCR. Building locally is also supported with `docker build opencode-mobile --build-arg BUILD_ARCH=amd64`.

### First-Time Sign-In

1. Open **OpenCode Beta** from your Home Assistant sidebar.
2. Open the **Terminal** tab (enabled by `enable_terminal_tab: true`).
3. Run `opencode auth login` and complete the provider sign-in flow.
4. Return to the chat tab and start a session. Provider keys and OAuth are stored under `/data` and survive restarts and updates.

---

## Configuration

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `opencode_auto_update` | `bool` | `true` | Check for OpenCode updates in the background on add-on start (planned). |
| `working_directory` | `str` | `/homeassistant` | Default workspace directory opened by the agent. |
| `execution_mode` | `list` | `default` | Initial approval mode for new chats: `default`, `accept-edits`, `plan`, or `auto` (when `allow_full_auto` is enabled). |
| `allow_full_auto` | `bool` | `false` | Opt-in toggle that enables the no-prompt Auto mode. |
| `enable_safety_hooks` | `bool` | `true` | Enables the harness plugin's pre-edit backups and post-edit validation (planned). |
| `auto_backup_before_edit` | `bool` | `true` | Saves timestamped YAML backups under `/data/backups/` before edits (planned). |
| `backup_retention_days` | `int` (min `1`) | `14` | Deletes pre-edit YAML backups older than this many days (planned). |
| `ha_mcp` | `bool` | `true` | Auto-wires Home Assistant's built-in MCP Server (`/api/mcp`) when enabled (planned). |
| `enable_terminal_tab` | `bool` | `true` | Enables the internal `ttyd` terminal tab for `opencode auth login` and raw CLI access. |
| `allowed_non_admin_users` | `list(str)` | `[]` | Optional allowlist of trusted non-admin HA usernames or user IDs (empty = admins only; planned). |
| `allowed_apps` | `list(str)` | `[]` | Per-app allowlist (default off) for `ha-api app` controls and auto-wired app MCP servers (planned). |
| `per_user_chats` | `bool` | `false` | Gives each Home Assistant user a separate chat list and view; UI-level separation only (planned). |
| `notify_service` | `str` | `""` | Home Assistant notify service for turn-finished or needs-input notifications (planned). |
| `event_token` | `password` | `""` | When set, allows Home Assistant automations to send events to OpenCode via the bridge endpoint (planned). |

See [`opencode-mobile/DOCS.md`](./opencode-mobile/DOCS.md) for execution mode explanations and operational notes.

---

## Known Limitations

- **Early-stage conversion**: the add-on is experimental. Features marked *planned* above are not built yet; only the Phase 1 walking skeleton is the current scope.
- **Shared workspace and credentials**: all users of the add-on share one OpenCode server, provider account, credentials, and `/homeassistant`; per-user isolation is not container, filesystem, or sandbox isolation.
- **Architectures**: prebuilt images exist for `amd64` and `aarch64` only. OpenCode requires SSE4.2 on x86-64 and has no armv7 or i386 build.
- **Memory**: OpenCode used about 140 MB RSS idle and about 260 MB after a prompt in Phase 0 measurements (peak about 312 MB). Plan for roughly 300–450 MB on small boxes.
- **Experimental API surface**: the bridge uses some experimental OpenCode endpoints; OpenCode is pinned in the Dockerfile (`OPENCODE_VERSION`), and a scheduled workflow proposes version bumps for review.
- **OpenCode's default permissions are permissive**: the add-on's safety comes from its generated permission rules and policies, so those are always written on start.
- **Branding artwork**: `opencode-mobile/icon.png` and `opencode-mobile/logo.png` still carry the previous add-on's artwork and need replacement.

---

## Development & Tests

Run the test suite from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

Run the packaging test on its own:

```bash
python3 -m unittest tests.test_addon_packaging -v
```

Build the image locally:

```bash
docker build opencode-mobile --build-arg BUILD_ARCH=amd64
```

`tests.yml` runs the suite on Python 3.11 and Node 20 with `pyyaml` and `aiohttp` installed. `build.yml` builds and publishes `opencode-mobile-{arch}` images for `amd64` and `aarch64`. `watch-opencode-upstream.yml` checks for a new OpenCode release daily and opens a pull request bumping `OPENCODE_VERSION` in the Dockerfile.

---

## License & Disclaimer

Released under the [MIT License](./LICENSE).

> *OpenCode Mobile for Home Assistant is an unofficial, independent community project and is not affiliated with, endorsed by, or sponsored by OpenCode or Home Assistant / Nabu Casa.*
