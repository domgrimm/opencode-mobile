<p align="center">
  <img src="./opencode-mobile/logo.png" alt="OpenCode HA" width="520" />
</p>

<h1 align="center">OpenCode HA</h1>

<p align="center">
  A mobile-first AI coding &amp; smart-home agent for <strong>OpenCode</strong>, running inside <strong>Home Assistant</strong> — in the sidebar and in the iOS / Android Companion App.
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fdomgrimm%2Fopencode-mobile" target="_blank">
    <img src="https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg" alt="Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled." />
  </a>
</p>

---

## Screenshots

<p align="center">
  <img src="./docs/screenshots/chat.png" alt="Chat" width="32%" />
  <img src="./docs/screenshots/drawer.png" alt="Conversations drawer" width="32%" />
  <img src="./docs/screenshots/settings.png" alt="Settings" width="32%" />
</p>

<p align="center">
  <img src="./docs/screenshots/models.png" alt="Models & providers" width="49%" />
  <img src="./docs/screenshots/desktop.png" alt="Desktop UI" width="49%" />
</p>

---

## Overview

**OpenCode HA** brings an AI coding and smart-home agent into the **Home Assistant sidebar** and **iOS / Android Companion App** — without squinting at a tiny mobile terminal.

The add-on runs one `opencode serve` process on loopback and a small Python bridge (`server.py`) behind Home Assistant Ingress. The bridge keeps the existing mobile WebSocket UI protocol and maps it to OpenCode's HTTP API and event stream. Home Assistant's own authentication protects ingress, and no host ports are exposed.

- **Prebuilt multi-arch images (`amd64` & `aarch64`)**: published to GitHub Container Registry (`ghcr.io/domgrimm/opencode-mobile-{arch}`) so installation and updates do not need local builds.
- **Safe defaults & transparent permissions**: starts in interactive approval mode (`allow_full_auto: false`), serves strictly through Home Assistant Ingress, and generates OpenCode permission rules and guardrails on start.

---

## Features

### Chat & streaming
- **Native Ingress Web UI**: mobile viewport layout with Home Assistant safe-area handling, zero external CDN dependencies, and automatic light/dark color scheme.
- **Live text and reasoning streaming** from OpenCode's event stream.
- **Tool cards** with running / succeeded / failed states, command output, and progress.
- **Interactive approvals** — Allow once, Always allow, or Reject with a reason; pending approvals survive phone sleep and reconnects.
- **Queue a follow-up while busy**, `/btw` read-only side questions, and tappable quick replies for agent questions.
- **Plan cards** (`todowrite` steps), retry and compaction cards, and subagent pills.
- **Slash commands and skills** from OpenCode, plus photo, PDF, audio, and file attachments (up to 20 MiB each).
- **Opt-in browser voice dictation** (never auto-sends).

### Sessions
- **Conversation drawer** with search, pin, rename, delete, and fork.
- **Background-session badges** (Working / Needs input / Ready) and "Load earlier messages" pagination.
- **Session files and changed-files card** per turn, plus **undo a turn** via OpenCode snapshots.

### Models, agents & permissions
- **Model and effort picker**, and a **mode pill** that switches agents (`default`, `accept-edits`, `plan`, `auto`).
- **Saved "Always allow" rule review** and **guardrails** that approvals cannot bypass.
- **Per-chat rules** — override edit/shell permissions (allow / ask / deny) for a single conversation.
- **Custom providers** — connect any OpenAI-compatible endpoint (Ollama, LM Studio, vLLM, or a gateway) from Settings.
- **Per-user model & effort restrictions** for non-admin users.

### Providers & sign-in
- **API-key and OAuth provider sign-in** from the app, or `opencode auth login` from the Terminal tab.
- Provider keys and OAuth tokens are stored under `/data` and survive restarts and updates.

### Home Assistant harness
- **Auto-wired Home Assistant MCP server** (`ha_mcp: true`).
- **TypeScript harness plugin**: pre-edit YAML backups (pruned after `backup_retention_days`), post-edit YAML validation, and hard guardrails protecting `.storage` and `secrets.yaml`.
- Pre-installed **`ha`** Supervisor CLI, **`ha-api`** REST helper, **`yq`**, **`jq`**, **`yamllint`**, and **`ripgrep`**.
- **HA skills** for automations, dashboards, device control, diagnostics, helpers, and notifications.
- **Zero-token Home Assistant diagnostics** — validate configuration, show recent errors, and list unavailable entities straight from Settings (no model round-trip).

### Automation & monitoring
- **Scheduled prompts** — recurring cron/interval prompts that run on OpenCode's scheduler.
- **Home Assistant events webhook** (`/api/ha-event`) — turn an HA automation into a chat prompt.
- **Nightly health report** delivered to a Home Assistant notify service.
- **Home status panel** — unavailable entities, low-battery devices, and recent errors at a glance.
- **Backups** — list full Home Assistant backups and create one on demand from Settings.

### Access & settings
- **Ingress-only**; admins by default, with an optional non-admin allowlist and per-user chats.
- **Admin-only** settings, terminal, restart, and full-auto mode.
- A reorganized **Settings screen** with sub-menus (Models & providers, Permissions & safety, Home Assistant, Integrations, Add-on options, Account & system).
- **Desktop UI** — OpenCode's own web UI in an in-page panel (admins only).

---

## Security & Permissions (At a Glance)

- **Interactive approvals by default**: ships with `execution_mode: default` and `allow_full_auto: false`. OpenCode's own default is permissive, so the add-on generates a `permissions` block that asks before shell commands and edits; this block is not removable from the Settings screen. `allow_full_auto: true` gates the no-prompt `ha-full-auto` agent.
- **Hard guardrails**: generated `policies` deny edits to `.storage/*` and reads of OpenCode's credential store regardless of approvals.
- **Loopback-only engine**: `opencode serve` binds to `127.0.0.1:4096`; the server password is generated once, stored in `/data/opencode_password` with mode `0600`, and added by the bridge to upstream requests. Ingress is the only way in.
- **Ingress-only, zero exposed ports**: the chat UI and optional `ttyd` terminal are served behind Home Assistant Ingress (`ingress: true`, port `7681`) using Home Assistant authentication.
- **Transparent Home Assistant permissions**: requests `homeassistant_api: true`, `hassio_api: true` (`hassio_role: manager`), and mounts `/homeassistant` (`rw`), `/share` (`rw`), `/backup` (`rw`), `/addon_config` (`rw`), and `/ssl` (`ro`).
- **Shared account and workspace**: all users share one OpenCode server, one provider account, and `/homeassistant`; per-user chat separation is UI-level only, not container or filesystem isolation.

---

## Installation

### One-Click Add Repository (Recommended)

1. Go to **Settings → Apps (Add-ons) → Add-on Store → ⋮ → Repositories**.
2. Add:
   ```text
   https://github.com/domgrimm/opencode-mobile
   ```
   Or click the **Add Repository** badge at the top of this README.
3. Install **OpenCode HA**, enable **Show in sidebar**, and click **Start**.

Prebuilt `amd64` and `aarch64` images are pulled from GHCR. Building locally is also supported with `docker build opencode-mobile --build-arg BUILD_ARCH=amd64`.

### First-Time Sign-In

1. Open **OpenCode HA** from your Home Assistant sidebar.
2. In **Settings → Models & providers → Providers**, connect a provider (API key or OAuth). Alternatively, open the **Terminal** tab and run `opencode auth login`.
3. Return to the chat and start a session. Provider keys and OAuth are stored under `/data` and survive restarts and updates.

---

## Configuration

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `opencode_auto_update` | `bool` | `true` | Check for OpenCode updates in the background on add-on start. |
| `working_directory` | `str` | `/homeassistant` | Default workspace directory opened by the agent. |
| `execution_mode` | `list` | `default` | Initial approval mode for new chats: `default`, `accept-edits`, `plan`, or `auto` (when `allow_full_auto` is enabled). |
| `allow_full_auto` | `bool` | `false` | Opt-in toggle that enables the no-prompt Auto mode. |
| `enable_safety_hooks` | `bool` | `true` | Enables the harness plugin's pre-edit backups and post-edit validation. |
| `auto_backup_before_edit` | `bool` | `true` | Saves timestamped YAML backups under `/data/backups/` before edits. |
| `backup_retention_days` | `int` (min `1`) | `14` | Deletes pre-edit YAML backups older than this many days. |
| `ha_mcp` | `bool` | `true` | Auto-wires Home Assistant's built-in MCP Server (`/api/mcp`) when enabled. |
| `enable_terminal_tab` | `bool` | `true` | Enables the internal `ttyd` terminal tab for `opencode auth login` and raw CLI access. |
| `allowed_non_admin_users` | `list(str)` | `[]` | Optional allowlist of trusted non-admin HA usernames or user IDs (empty = admins only). |
| `allowed_apps` | `list(str)` | `[]` | Per-app allowlist for `ha-api app` controls and auto-wired app MCP servers. |
| `per_user_chats` | `bool` | `false` | Gives each Home Assistant user a separate chat list and view; UI-level separation only. |
| `notify_service` | `str` | `""` | Home Assistant notify service for turn-finished, needs-input, and health-report notifications. |
| `event_token` | `password` | `""` | When set, allows Home Assistant automations to send events to OpenCode via the bridge endpoint. |

See [`opencode-mobile/DOCS.md`](./opencode-mobile/DOCS.md) for execution mode explanations and operational notes.

---

## Known Limitations

- **Shared workspace and credentials**: all users of the add-on share one OpenCode server, provider account, credentials, and `/homeassistant`; per-user isolation is not container, filesystem, or sandbox isolation.
- **Architectures**: prebuilt images exist for `amd64` and `aarch64` only. OpenCode requires SSE4.2 on x86-64 and has no armv7 or i386 build.
- **Memory**: OpenCode uses roughly 140 MB RSS idle and 260 MB after a prompt; plan for about 300–450 MB on small boxes.
- **Experimental API surface**: the bridge uses some experimental OpenCode endpoints (e.g. automations); OpenCode is pinned in the Dockerfile (`OPENCODE_VERSION`), and a scheduled workflow proposes version bumps for review.
- **Experimental stage**: the add-on is published under `stage: experimental` and may change without notice.

---

## Development & Tests

Run the test suite from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

Build the image locally:

```bash
docker build opencode-mobile --build-arg BUILD_ARCH=amd64
```

- `tests.yml` runs the unit suite on Python 3.11 and Node 20.
- `contract.yml` runs a real `opencode serve` against a stub provider to catch API breakage.
- `build.yml` builds and publishes `opencode-mobile-{arch}` images for `amd64` and `aarch64` to GHCR.
- `watch-opencode-upstream.yml` checks for a new OpenCode release daily and opens a pull request bumping `OPENCODE_VERSION`.

---

## License & Disclaimer

Released under the [MIT License](./LICENSE).

> *OpenCode HA is an unofficial, independent community project and is not affiliated with, endorsed by, or sponsored by OpenCode or Home Assistant / Nabu Casa.*
