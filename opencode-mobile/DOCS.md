# Antigravity Mobile — Documentation

**Antigravity Mobile** embeds a mobile-first chat interface for Google Antigravity (`agy`) directly inside Home Assistant Ingress, powered by the **Agent Client Protocol (`agy acp`)**.

Prebuilt multi-architecture Docker images (**`amd64`** & **`aarch64`**) are published to **GitHub Container Registry (GHCR)** for fast installation and updates without local builds.

---

## Security & Permissions (At a Glance)

- **Safe defaults**: Starts in `execution_mode: default` with **`allow_turbo_mode: false`** — every command and file edit asks for approval unless you explicitly opt in to Turbo mode (`--dangerously-skip-permissions`) in Configuration.
- **Ingress-only, zero exposed ports**: Both the chat UI and optional `ttyd` terminal are served strictly behind Home Assistant Ingress (`ingress: true`) using Home Assistant authentication. No host ports are opened on your network.
- **Automatic backups & guardrails**: Pre-edit YAML backups are saved to `/data/backups/` (`auto_backup_before_edit: true`) with safety hooks enabled (`enable_safety_hooks: true`). Built-in rules forbid printing `secrets.yaml` values or directly editing `.storage/` or the SQLite recorder database.
- **Home Assistant permissions**: Requests `homeassistant_api: true`, `hassio_api: true` (`hassio_role: manager`), and mounts `homeassistant_config:rw` (`/homeassistant`), `share:rw`, `backup:rw`, `app_config:rw`, and `ssl:ro` so `ha` and `ha-api` can inspect entities, validate configs, create backups, and hot-reload automations.

---

## First-Time Setup & Sign-In

1. Install and start **Antigravity Mobile** from the Home Assistant App Store.
2. Enable **Show in sidebar** and open **Antigravity** from your Home Assistant sidebar or Companion App.
3. Choose an authentication method:
   - **Option A — Interactive Google Account / Google AI Subscription (Recommended):**
     1. Tap **Sign in with Google** on the top banner (or open **☰ → Sign In**).
     2. Tap **Open Google Sign-In ↗** (or **Copy Sign-In Link** to open in Safari/Chrome).
     3. Authorize with your Google account, copy the authorization code (or full callback URL), paste it into Step 2, and tap **Complete Sign-In**.
     4. Credentials persist in `/data/.gemini` across app restarts and updates.
   - **Option B — Gemini API Key:**
     1. Paste your key into the `gemini_api_key` field under the **Configuration** tab.
     2. Save and restart the app.

---

## Configuration Options

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `agy_auto_update` | `bool` | `true` | Checks for Antigravity CLI (`agy`) updates in the background when the app starts. |
| `working_directory` | `str` | `/homeassistant` | Default workspace directory opened by the Antigravity agent. |
| `execution_mode` | `list` | `default` | Initial approval mode for new sessions: `default`, `accept-edits`, `auto`, `turbo` (when `allow_turbo_mode` is enabled), or `plan`. |
| `allow_turbo_mode` | `bool` | `false` | Opt-in toggle that enables **`⚡ Turbo`** (`--dangerously-skip-permissions`) in the chat Mode selector and config. |
| `enable_safety_hooks` | `bool` | `true` | Enables Home Assistant YAML safety & validation hooks (backs up YAML before edits and runs checks afterward). |
| `auto_backup_before_edit` | `bool` | `true` | Saves timestamped copies of edited YAML files to `/data/backups/`. Copies older than 14 days are removed automatically. |
| `enable_ha_mcp` | `bool` | `true` | Automatically probes Home Assistant's built-in *Model Context Protocol Server* integration (`/api/mcp`) on startup and wires it into `agy` using Supervisor authentication (cleanly skipped if not installed). |
| `enable_terminal_tab` | `bool` | `true` | Runs an internal `ttyd` web terminal proxied inside the UI (accessible via **☰ → Terminal** or `/terminal`). |
| `notify_services` | `list(str)` | `[]` | Home Assistant notification devices/services (discovered automatically from Home Assistant and selectable in **Settings → Account & system → Notifications**; e.g. `notify.mobile_app_your_phone`). Multiple devices can be selected. |
| `notify_on_finish` / `notify_on_failure` / `notify_on_attention` | `bool` | `true` | Choose whether to notify when a chat finishes, fails, or needs approval/an answer. |
| `notify_only_when_away` | `bool` | `true` | Skip notifications while a visible screen is viewing that chat. Turn off to always notify, even while the chat is open. |
| `notify_title` | `str` | `"Antigravity"` | Title used for Home Assistant notifications. |
| `notify_service` | `str` | `""` | Legacy single notify service (e.g. `notify.mobile_app_your_phone`) still honored for compatibility. Prefer `notify_services`. |
| `allowed_non_admin_users` | `list(str)` | `[]` | Optional allowlist of exact Home Assistant `username` or user `id` values permitted for Ingress UI access (empty by default = admins only), verified authoritatively via HA Core `config/auth/list`. Configurable only in HA App Configuration (never in-app). **Security warning:** anyone who can prompt the agent effectively inherits the add-on's HA/Supervisor capabilities (`hassio_role: manager`, `homeassistant_config:rw`) — only add trusted household accounts, never guests or wall tablets. Non-admins remain blocked from `/terminal`, `settings_update`, `settings_action`, `restart_acp`, Google sign-in flows, and `turbo` mode. Due to Home Assistant's static `panel_admin: false`, the sidebar entry remains visible to non-admin users (returning `403` when denied); if upgrading from an older version, toggle **Show in sidebar** off and back on after adding a user. |
| `allowed_apps` | `list(str)` | `[]` | Per-app opt-in allowlist of Home Assistant app slugs (default off) that Antigravity may interact with via `ha-api app` and auto-wire MCP servers for (ESPHome `/api/mcp`, `ha-mcp` via log discovery, and generic `/api/mcp` or `/mcp` probes on app ports). Toggle per app in **Settings → Connected apps**. |
| `per_user_chats` | `bool` | `false` | When enabled (`true`), gives each Home Assistant user their own sidebar conversation list, active chat view, live response streams, `/btw` side questions, and artifact UI (`New Chat` sessions are tagged with the creating user's ID). Existing unowned legacy conversations remain visible to admins only. **Isolation boundary:** this provides **UI conversation separation only**, not container, filesystem, or sandbox isolation — all enabled users still share a single `agy` process, `/homeassistant`, on-disk session/brain storage, and the same Google account quota/credentials. Applies immediately when toggled in Settings or Configuration. |
| `gemini_api_key` | `password` | `""` | Optional Gemini API key. Leave blank to use interactive Google OAuth sign-in. |

### Execution Modes Explained
- **`default`**: Prompts for approval before running commands or editing files.
- **`accept-edits`**: Automatically approves file edits inside the workspace while still asking before shell commands.
- **`auto`**: Uses `agy`'s built-in auto mode (note: `agy` automatically enables nested sandboxing in `auto`, which is restricted inside HA OS containers — prefer `turbo` for zero-prompt container execution).
- **`turbo` (opt-in)**: Requires **`allow_turbo_mode: true`** in Configuration. Launches `agy acp --dangerously-skip-permissions` with nested `sbox` disabled (`enableTerminalSandbox: false`), providing smooth zero-prompt execution inside the Home Assistant container. Once opted in, you can switch live between `Default`, `Accept edits`, `Plan`, and **`⚡ Turbo`** right from the Mode dropdown.
- **`plan`**: Read-only planning mode before making any changes.

---

## Slash Commands & Keyboard Shortcuts

Type `/` (or tap the **`/`** button next to the composer) to open the searchable command menu:

### Built-In Client & CLI Menus (Zero LLM Tokens)
- **`/btw <question>`** — Ask a quick read-only side question in a parallel fork without interrupting the active turn (bare `/btw` reopens the latest answer for the current chat).
- **`/artifact`** (or `/artifact <filename>`) — Browse, preview, download, and share conversation artifacts and `scratch/` files (tapping artifact `file://` links in chat also opens the viewer directly).
- **`/usage`** — Opens the live Quota & Usage modal with your Account Plan banner, a **This Session** context window & token card, and model quota bars with reset timers (hybrid ACP-first with `agy usage --json` fallback).
- **`/settings`** — Opens the full Settings view for `agy` defaults, account plan, default-off Home Assistant permission presets, Connected apps, UI appearance themes (`Default` / `Minimal`), opt-in browser voice dictation, MCP/plugin integrations, and add-on options.
- **`/model`** — Opens the session settings screen for Model & Thinking Level.
- **`/mode`** — Opens the session settings screen for Execution Mode.
- **`/conversations`** — Opens the drawer and focuses the conversation search/switcher.
- **`/fork`** — Forks the current conversation into a new branch (you can also fork from any specific assistant bubble via its **`⑂ Fork`** button).
- **`/new`** / **`/clear`** — Starts a fresh conversation.
- **`/mcp`** — Lists configured MCP servers (`agy mcp list`).
- **`/plugins`** — Lists installed Antigravity plugins (`agy plugin list`).
- **`/changelog`** — Displays Antigravity CLI release notes.
- **`/terminal`** — Switches to the fallback Terminal shell view.
- **`/restart`** — Restarts the `agy acp` subprocess cleanly.
- **`/help`** — Lists all available commands and keyboard shortcuts.

### ACP Skills & Home Assistant Shortcuts
All skills and workflows advertised by `agy acp` (such as `/compact`, `/plan`, `/goal`, `/grill-me`, `/boost`, `/swarm`, `/ha-automations`, `/ha-dashboards`, `/ha-diagnostics`, etc.) plus `/status`, `/debug`, `/reload`, and `/toggle` are available directly in the `/` menu.

### Keyboard Navigation
- **`↑` / `↓`**: Move selection in the `/` command menu
- **`Enter`**: Run instant commands immediately or insert prompt commands (sends messages on desktop when menu is closed)
- **`Tab`**: Autocomplete the selected command
- **`Esc`**: Close the `/` menu, Usage/Info modal, Login modal, or slide-out drawer

---

## Conversations & Background Tasks

- **Switch chats without interrupting active runs**: Moving between conversations never cancels an in-progress turn. The drawer and top-left **☰** button display live status indicators:
  - **`● Working`** (blue pulse) — agent is actively processing in the background.
  - **`● Needs input`** (amber pulse) — agent is waiting on an approval prompt or an interactive `ask_question` choice (tap any option button right in chat to reply).
  - **`● Ready`** (green) — a background turn finished while you were viewing another conversation.
- **Pin, Rename, Fork & Delete**: Tap **`⋮`** on any conversation row to **Pin** (`📌`, sorted to the top), **Rename** inline, **Fork** (`⑂`), or **Delete** (2-tap confirmation). You can also branch from any assistant turn with its **`⑂ Fork`** button, and attach up to 4 images, PDFs, audio clips, or UTF-8 text/code files via the paperclip button. Pin and custom title metadata persist in `/data/session_meta.json`.
- **Mid-turn follow-up queueing**: You can type and send follow-up prompts while the agent is still working. Queued messages appear in an **`⏳ Queued`** bar above the input box (with `×` to cancel) and dispatch automatically as soon as the current turn completes.
- **Live background-activity pills**: When the agent schedules a timer (`⏱️` with live countdown), launches a subagent (`🤖`), or runs a background command (`⚙️`), live status pills appear directly above the typing indicator.
- **Completion notifications (optional, customizable)**: In **Settings → Account & system → Notifications**, pick one or more discovered Home Assistant notification devices (e.g. your Companion App phone), choose whether to notify on finish, failure, or approval/answer needed, optionally turn off “Only when I’m not viewing the chat,” set a custom title, and tap **Send test** to verify delivery. The legacy `notify_service` option is still respected.
- **Compact drawer layout**: **Session Controls** (showing a live mode & context summary) and **Tools & Settings** start collapsed to give conversations more vertical room, and expand automatically when tapping top-bar pills or running `/model` / `/mode`.

---

## Known Limitations

- **Google Antigravity account required**: Requires a Google account with Antigravity access or a `GEMINI_API_KEY`. The `agy` CLI binary is bundled in the prebuilt GHCR image and optionally checked for updates on startup (`agy_auto_update`).
- **Architectures**: Prebuilt GHCR images are provided for `amd64` and `aarch64` only (32-bit `armv7`/`armhf`/`i386` are not supported by the upstream Antigravity CLI).
- **No nested `sbox` sandbox**: Home Assistant OS's Docker AppArmor/seccomp profile restricts nested Linux user namespaces (`CLONE_NEWUSER`), so `enableTerminalSandbox` is automatically set to `false` in `/data/.gemini/antigravity-cli/settings.json`. Container-level isolation is still enforced by Home Assistant Supervisor.
- **Delete only (no Archive)**: The conversation switcher supports permanent deletion via `agy conversations clean --yes <id>`. Neither `agy acp` nor `agy` CLI exposes a native archive operation.
- **Large conversation windowing**: To stay safely below Home Assistant Ingress's ~4 MiB WebSocket frame limit and keep mobile WebViews responsive, initial sync caps tool outputs to 8 KB per field and loads the latest ~80 items / 900 KB first. Older history can be loaded on demand with **"Load earlier messages"**, and Antigravity's model context still retains the full session.

---

## Troubleshooting

- **Stuck on old UI after updating**: Versions `1.0.6+` include automatic `?v=<hash>` cache-busting. If upgrading from `1.0.5` or earlier in the HA Companion App, reset the frontend cache once (**Settings → Companion App → Debugging → Reset frontend cache**).
- **Shell commands failing with `connecting to sandbox server`**: Ensure you are on `v1.0.3+`, switch `execution_mode` from `auto` to `turbo` (or `default`), and restart the app.
- **Need to re-authenticate**: Open **☰ → Sign In** (or switch to **☰ → Terminal** and run `agy login`).
