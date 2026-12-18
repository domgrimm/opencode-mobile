# Changelog

All notable changes to **Antigravity Mobile for Home Assistant** are documented in this file.

## 1.8.0-beta.3
- **Synced Fork with Current Upstream Beta**:
  - Rebased onto upstream beta with the streaming bubble fast-path (#16), plain-HTTP clipboard fallback (#17), and refreshed `agy` 1.6.0 CLI/ACP baseline
- **Remote Control Status Fix**:
  - Recognizes `Daemon status: active (background process, PID …)` reported inside the add-on container so **Settings → Remote control** shows **On** correctly, and ignores the unassigned placeholder instance name
- **Notification Devices & Customization**:
  - Discovers Home Assistant `notify.*` devices/services directly in **Settings → Account & system → Notifications**, supports selecting multiple devices (legacy `notify_service` still honored), and adds a **Refresh devices** action
  - Adds per-event toggles (**Chat finished**, **Chat failed**, **Approval or answer needed**), an **Only when I’m not viewing the chat** toggle (turn off to always notify), custom **Notification title**, custom service entry, and **Send test** with visible/logged errors

## 1.8.0-beta.2
- **Fork Rebased onto Upstream `1.8.0-beta.1`**:
  - Synced with upstream beta: PDF/audio/text file attachments, conversation & per-message Fork (`⑂ Fork`, `/fork`), account tier display and live header `ctx N%` context pill, plus the upstream `agy` CLI/ACP release watcher workflow
  - Kept fork repository metadata (`domgrimm/antigravity-mobile-addon` and `ghcr.io/domgrimm/antigravity-mobile-{arch}`) and preserved all fork features: optional Home Assistant completion notifications (`notify_service`), per-reply Copy pill, streaming bubble fast-path, client-side photo shrinking, plain-HTTP clipboard fallback, harness post-edit validation reporting, `ha-api`/router failure reporting, and 14-day backup pruning
  - Assistant reply footer now combines the Copy pill, `⑂ Fork` action, and timestamp for both rendered history and streaming updates

## 1.8.0-beta.1
- **PDF, Audio & File Attachments**:
  - Expanded the paperclip attachment picker (and paste/drag-and-drop) beyond images to accept **PDFs**, **audio clips**, and **UTF-8 text/YAML/JSON/CSV/log/code files** (up to 4 attachments per prompt; 10 MB binary / 512 KB text cap)
  - Maps attachments to native ACP `1.5.32+` `image`, `audio`, and `resource` (`blob` / `text`) prompt blocks with filename sanitization, MIME validation, attachment preview chips, and compact file badges on user bubbles
- **Conversation & Per-Message Forking**:
  - Added **Fork** from the Conversations drawer (clones the active conversation), per-message **`⑂ Fork`** on assistant bubbles (branches from that exact turn via ACP `_meta.jetbrains.air.fork.messageId`), and a `/fork` slash command
  - Respects `per_user_chats` ownership and switches the requesting device straight into the newly forked chat
- **Account Tier & Live Header Context `%` Pill**:
  - Surfaces the authenticated Antigravity account plan (`_meta.antigravity.tier`) in **Settings → Account** (with a safe `https://` *Manage ↗* link) and as a banner in the `/usage` modal
  - Added a live tappable **`ctx N%`** pill in the chat header (turning amber at ≥60% and red at ≥85% context window usage) that opens `/usage` on tap
- **Housekeeping**:
  - Clears stale `/btw` side-question caches and cached account tier metadata on ACP `restart()`

## 1.7.0-beta.6
- **UI Bug Fixes**:
  - Preserved the configured `notify_service` when tapping **Save** in **Settings → Account & system → Notifications** without editing the field (clearing the field still disables notifications)
  - Kept the per-reply **Copy** pill and `.msg-actions` footer intact across streaming chunks and `turn_error` states by sharing `populateAssistantBubble` between `renderTimeline()` and `updateStreamingText()`

## 1.7.0-beta.5
- **Optional Completion Notifications (`notify_service`)**:
  - Added `notify_service` (e.g. `notify.mobile_app_your_phone`, editable in **Settings → Account & system → Notifications**) that sends one Home Assistant notify message when a turn finishes, fails, or waits for approval/`ask_question` while no visible screen is viewing that chat
  - The browser reports screen visibility (`set_visible`) so locked/backgrounded phones still notify; best-effort and off by default
- **UI & Streaming QoL**:
  - Added a **Copy** pill on every assistant reply, and moved the plain-HTTP `execCommand` clipboard fallback into `AgMarkdown.copyText` so code-block Copy and `file://` badges work on non-HTTPS LAN Ingress too
  - Streaming redraws only the active assistant bubble / reasoning card on each chunk instead of rebuilding the whole timeline
- **Photo Upload Reliability**:
  - Photos are resized on the device (≤1600px, JPEG quality ladder with a ~900k-char base64 budget, PNG kept when it fits) before upload; up to 4 attachments are capped with clear error toasts instead of silently dropping messages above the WebSocket limit
- **Per-User Chats Multi-Device Fix** (PR #9 follow-up `9fc8adf`):
  - Each WebSocket connection now tracks its own viewed conversation, so the same HA account open on two screens (e.g. phone + desktop) no longer stops live updates or routes prompts to the wrong chat
- **Home Assistant Harness Reliability**:
  - `post_edit_check.sh` now validates edited YAML (HA tags allowed) and JSON, queueing failures for the new PreInvocation hook `post_edit_report.sh`, which injects them into the agent's next step (PostToolUse still always prints `{}` and exits 0)
  - `ha-api` service calls now use `pipefail` and a `call_service()` helper that surfaces Home Assistant's error message and reports changed entity states or "no entity state changed"; fixed `ha-api call`'s stray-brace payload bug, and `user_prompt_router.sh` now reports failures instead of false success
  - Pre-edit backups older than 14 days are pruned, and `pre_edit_backup.sh` now sources `/etc/profile.d/antigravity-ha.sh` so `auto_backup_before_edit: false` is honored

## 1.7.0-beta.4
- **Connected Apps Allowlist, `ha-api app` CLI & Auto-MCP Discovery** ([#8](https://github.com/BarYamin/antigravity-mobile-addon/pull/8) by @domgrimm):
  - Added a default-off per-app `allowed_apps` allowlist managed in **Settings → Connected apps** (admin-only), gating `ha-api app <list|info|logs|start|stop|restart>` (with `option_keys`-only info, capped `--tail 200` logs, and token/secret-path redaction)
  - Auto-discovers and wires MCP servers for enabled Home Assistant apps (ESPHome `/api/mcp`, `ha-mcp` private path from bounded trailing logs, and generic `/api/mcp` or `/mcp` probes on validated internal hostnames), tracking managed entries separately so manually configured MCP servers are preserved
- **Toggleable Per-User Chat Separation (`per_user_chats`)** ([#9](https://github.com/BarYamin/antigravity-mobile-addon/pull/9) by @domgrimm):
  - Added a live-applied `per_user_chats` option (default `false`, admin-only) giving each Home Assistant user their own sidebar conversation list, per-connection active chat view (independent across multiple devices on the same account), live streams, `/usage` session metrics, `/btw` side questions, and artifact viewer UI while keeping legacy unowned chats admin-only and documenting the UI-only isolation boundary

## 1.7.0-beta.3
- **Side Question (`/btw`) Support via Native ACP `session/fork`**:
  - Added `/btw <question>` to ask quick read-only side questions at any time—including mid-turn while the main agent is busy—without interrupting the running turn or adding anything to the main chat history
  - Added a mobile-first dismissible `/btw` card docked above the composer (`static/js/btw.js`) with live streaming Markdown answers, collapsible tool-call summaries, **Stop**, **Copy**, **`‹ / ›`** history cycling per conversation, bare `/btw` to reopen the last answer, and **`Esc`** to stop/dismiss
  - Auto-denies approval-requiring tool prompts inside `/btw` (`reject_once` / `cancelled`) so read-only allowed tools run seamlessly without popping competing permission modals mid-turn
  - Keeps ephemeral `/btw` forks hidden from the Conversations sidebar and cleans them up automatically, with a **"Continue as Chat →"** button to promote any completed `/btw` fork into a regular conversation

## 1.7.0-beta.2
- **Hybrid ACP `/usage` & Live Session Token Metrics**:
  - Uses `agy acp`'s native `/usage` command (~5× faster than spawning `agy usage --json`) whenever ACP is connected, advertises `usage`, and the active session is idle—without making a model call or polluting chat history
  - Added a **This Session** card at the top of the `/usage` modal showing live **Context Window** usage (`used / size` + progress bar) and cumulative **Total tokens** (including resumed and forked sessions), while refreshing the live `usage_update` context meter across connected clients
  - Automatically falls back to `agy usage --json` (enriched with cached context usage) when a turn is in flight, ACP is disconnected, or running an older `agy` CLI, and synchronizes concurrent user prompts cleanly while an internal `/usage` probe is in flight

## 1.7.0-beta.1
- **Opt-In Per-User Non-Admin Allowlist & Restrictions** ([#7](https://github.com/BarYamin/antigravity-mobile-addon/pull/7) by @domgrimm):
  - Added an HA-Configuration-only `allowed_non_admin_users` allowlist (default `[]` = admins only) matching exact HA usernames or user IDs verified authoritatively via HA Core `config/auth/list` (failing closed when unavailable)
  - Restricted allowlisted non-admin users from `/terminal` (including live revocation of active chat and terminal WebSockets), `settings_update`, `settings_action`, `restart_acp`, Google sign-in flows, and `turbo` mode (`set_mode` and `set_config`), with matching UI guards and explicit security warnings in `DOCS.md` and `translations/en.yaml`

## 1.6.1-beta.1
- **Markdown Nested List Numbering Fix**:
  - Replaced flat list state in `js/markdown.js` with an indentation-aware list stack so nested bullets inside numbered items stay inside their parent `<li>` instead of resetting numbering back to `1.`
  - Added `<ol start="N">` support so ordered lists resumed after a blank line, paragraph, or code block keep their exact numbering

## 1.6.0-beta.4
- **Conversation Loading Indicator**:
  - Switching to another conversation now immediately hides the previous chat and shows a centered spinner (*"Loading conversation…"*) plus a **`Loading`** pill on the sidebar row until `state_sync` completes
  - Temporarily disables Send mid-switch and cleanly restores the previous chat if loading fails or the WebSocket disconnects

## 1.6.0-beta.3
- **Quick Voice Language Pill & Long-Press Picker**:
  - Added a compact active-language pill (`EN`, `HE`, `ES`, …) directly below the microphone icon in the chat composer
  - Holding the mic button (~450ms on touch, or right-clicking on desktop) opens a floating language selector right above the composer — updating the expected dictation language instantly in sync with **Settings → Voice dictation** without triggering recording

## 1.6.0-beta.2
- **mTLS & Companion App Artifact Download Fix**:
  - Fetches artifact downloads inside the authenticated WebView (`credentials: "same-origin"`) and hands off a passive-MIME `blob:` download (never assigning scriptable types like `text/html` or `image/svg+xml`) so downloads succeed in the Android HA Companion App behind mTLS reverse proxies/tunnels
  - Updated `_INDEX_CSP` `connect-src` to `'self' blob: ws: wss:` (keeping `script-src 'self'` strictly unchanged) so the Companion App's WebView blob reader can save downloaded files

## 1.6.0-beta.1
- **Conversation Artifact & Scratch File Downloads**:
  - Added 1-tap **Download** buttons in `/artifact` (both per-row and in the viewer toolbar) plus a mobile **Share** button (via Web Share API when supported) for saving to Files/Photos
  - Extended `/artifact` and clickable chat `file://` badges to cover both conversation artifacts (`brain/<session_id>/`) and scratch files (`brain/<session_id>/scratch/`), including binary artifacts (`.pdf`, `.zip`, `.csv`, `.svg`, audio/video, etc.)
  - Enforced strict path/symlink containment, extension allowlist, 50 MB download cap, `Content-Type: application/octet-stream`, `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, and `Cache-Control: no-store` (inline raster image preview remains strictly raster-only)

## 1.5.0-beta.1
- **Message Timestamps**:
  - Added subtle local-time timestamps in the bottom-right corner of user and agent text bubbles (operation steps, reasoning cards, and plans remain clean without timestamps)
  - Backfills historical timestamps from `transcript.jsonl` when loading past conversations (`session/load`)
- **Settings Navigation Fix**:
  - Clicking a conversation or **New Chat** in the sidebar while viewing **Settings** (or **Terminal**) now automatically returns to the chat view

## 1.4.0
- **Selectable UI Themes & Optional Minimal Theme** ([#4](https://github.com/BarYamin/antigravity-mobile-addon/pull/4) by @domgrimm):
  - Added a scalable, CSS-token-driven `UI_THEMES` registry (`Default` and optional `Minimal`) configurable per device under **Settings → Appearance** alongside Auto/Dark/Light color schemes
  - Bundled local **IBM Plex Sans** and **IBM Plex Mono** `.woff2` fonts (zero external CDN requests) for the optional `Minimal` theme, keeping `Default` unchanged unless selected
- **Opt-In Browser Voice Dictation (STT)**:
  - Added strictly opt-in voice dictation (**Settings → Voice dictation**, off by default, per-device `localStorage`) using the browser's built-in `SpeechRecognition` API (works locally on supported devices; hidden automatically on unsupported browsers/WebViews)
  - Never auto-sends prompts — transcribed speech populates the prompt box so you can review, edit, and tap Send manually
  - Includes a compact live **Listening…** bar above the composer with a manual **Pause** button, 4-second silence auto-stop, expected language pill (e.g. `EN-US`), and a per-device language selector (`Browser default` + common locales)
- **Codebase Modularization & Asset Cache-Busting**:
  - Split the frontend into focused, zero-build-step modules: `static/js/{themes,markdown,voice,artifacts,settings}.js` + slimmed `app.js`, and `static/css/{themes,settings}.css` + `style.css`
  - Extracted conversation artifact handling from `acp_client.py` into `app/artifacts.py`
  - Upgraded `server.py` cache-busting to hash all `.js`/`.css` assets recursively under `static/` and append `?v=<hash>` to every asset tag automatically, with CI `node --check` covering all JS modules

## 1.3.0
- **Dedicated Settings Screen & Default-Off Permission Presets** ([#3](https://github.com/BarYamin/antigravity-mobile-addon/pull/3) by @domgrimm):
  - Added a full in-app **Settings** view (`/settings` or drawer footer) managing `agy` defaults (`model`, `runningLightSpeed`, `allowNonWorkspaceAccess`, `additionalDirectories`, `trustedWorkspaces`, `permissions.allow`), session controls (*Use this model for new chats*), integrations (MCP servers, plugins, bundled harness), add-on options, remote control, conversation compaction/cleanup, and account/quota status
  - Added default-off **Quick presets** for common Home Assistant workflows (workspace read/write, read-only HA queries, device control/reloads, strictly read-only shell inspection, and HA MCP tools)
  - Kept `allow_turbo_mode`, `enable_terminal_tab`, and `stdio` MCP registration strictly gated by Home Assistant App Configuration, with `0o600` atomic file writes
- **Conversation Artifacts Viewer (`/artifact`)**:
  - Added zero-token `/artifact` (and `/artifact <filename>`) command to browse and preview Markdown, text, and raster image artifacts produced in the active conversation (`brain/<session_id>/`), including `.metadata.json` summaries and `Needs feedback` pills
  - Tapping a chat `file://` badge that points to a conversation artifact now opens it directly in the viewer
  - Enforced strict regex validation, symlink/path-traversal rejection, 256 KB text cap, and raster-only inline serving (no SVG) via `./api/artifact-file`
- **Comprehensive Security Hardening**:
  - Shell-escaped (`printf '%q'`) and locked `/etc/profile.d/antigravity-ha.sh` to `0600` in `00-setup-antigravity.sh`; enforced atomic `0o600` writes for `settings.json`, `mcp_config.json`, and `session_meta.json`
  - Added Ingress peer-IP middleware in `server.py` (restricting port `7681` to Home Assistant Ingress `172.30.32.2` and loopback when running inside HA), `X-Content-Type-Options: nosniff`, strict `Content-Security-Policy`, and non-dict JSON WebSocket guards
  - Removed `eval` from `ha-api`, moved `SUPERVISOR_TOKEN` out of `curl` process arguments (`-K <(...)`) in `ha-api` and `session_start.sh`, and validated dotted entity/service identifiers
  - Hardened `pre_edit_backup.sh` with `realpath -m` canonicalization, `0700` `/data/backups`, and exclusions for secrets/auth files
  - Added `https?://` scheme validation in `ttyd` `link-fix.js`, `_SESSION_ID_RE` validation on `load_session`, single-line OAuth code sanitization & 64 KB output buffer cap in `login_manager.py`, and pinned `YQ_VERSION`, `yamllint`, and `requests` in `Dockerfile`

## 1.2.3
- **Fixed iOS HA Ingress safe-area gap** ([#1](https://github.com/BarYamin/antigravity-mobile-addon/pull/1) by @domgrimm): Eliminated the redundant ~59px top and bottom safe-area padding inside Home Assistant's Ingress iframe while preserving full notch/home-indicator insets in Kiosk Mode and standalone windows
- **Fixed default model/effort & mode sync** ([#2](https://github.com/BarYamin/antigravity-mobile-addon/pull/2) by @domgrimm):
  - `session/new` now reads and applies the configured default `model` and `thought_level` from `~/.gemini/antigravity-cli/settings.json`
  - Kept `configOptions[id="mode"]` synchronized with `set_mode()` and `mode_update` so the UI Mode pill and selector no longer stick on `Default`

## 1.2.2
- **Adaptive desktop, tablet & mobile layouts (100% per-client, zero cross-contamination)**:
  - Replaced hardcoded `820px` max-width caps with a responsive `--content-max-width` scaling cleanly from full-width mobile up to `1240px`–`1600px` on macOS/desktop and wide monitors
  - Added a single-row desktop topbar (`>= 960px`) with wider model/mode pills (`260px`) and wider desktop modals (`680px`)
  - Made the desktop sidebar collapsible via the **☰** button (persisted strictly in that browser's `localStorage`, so simultaneous mobile and desktop sessions scale independently)
  - Anchored `/` slash popover and `↓ Latest` pill to `.main-view` so they stay centered over the chat column regardless of desktop sidebar state
- **Mobile queue placeholder fix**: Shortened the in-flight placeholder to `"Queue follow-up…"` and added single-line ellipsis on `.prompt-input::placeholder` (`min-width: 0`) so it never wraps or clips on narrow phone screens

## 1.2.1
- Fixed deleted conversations occasionally remaining as ghost entries in the conversation list that failed with `"conversation ... not found"` on retry:
  - Treats `"not found"` from `agy conversations clean` as idempotent during deletion
  - Automatically cleans up orphan `brain/` directories, `annotations/`, and `conversation_summaries.db` rows when the conversation `.db` file is already gone
  - Persists a `{"deleted": true}` tombstone in `/data/session_meta.json` whenever ACP still returns a cached/protobuf ghost ID so it disappears immediately and stays hidden across restarts

## 1.2.0
- Added automatic **Home Assistant MCP Server** wiring (`enable_ha_mcp: true` by default): on startup, probes Home Assistant's built-in *Model Context Protocol Server* integration (`http://supervisor/core/api/mcp`) and automatically registers/refreshes it in `/data/.gemini/config/mcp_config.json` (`0600`) using Supervisor authentication — with zero manual long-lived tokens, preserving all other MCP servers, and cleanly skipping if HA's MCP Server integration isn't enabled
- Added belt-and-suspenders `Bearer` token redaction to CLI info commands (`/mcp`, `/usage`, `/plugins`, `/changelog`)

## 1.1.0
- **First general public release!**
- Enabled prebuilt multi-architecture Docker images via GitHub Container Registry (`ghcr.io/baryamin/antigravity-mobile-{arch}` for `amd64` and `aarch64`) for fast installation and updates without local Docker builds
- Added automated GitHub Actions CI test suite (Python unit tests, packaging & shell validation, and Node.js JS syntax checks) and multi-arch GHCR build pipeline
- Added GitHub issue templates and expanded public documentation (`README.md`, `DOCS.md`, mobile UI screenshots, and upfront Security & Permissions guidance)

## 1.0.16
- Added dedicated live background-activity indicators inside the chat whenever the agent spawns a background `run_command` task (`⚙️`), a `schedule` timer (`⏱️` with live countdown), or a subagent (`🤖`), updating the typing pill dynamically (e.g. `Waiting on timer…`, `Waiting on subagent…`) and clearing automatically when killed or when the turn completes

## 1.0.15
- Added **mid-turn follow-up queueing**: you can now type and queue messages (with optional images) while the agent is processing; queued prompts show in a compact strip above the composer with a `×` cancel button and auto-send as soon as the current turn completes
- Fixed **`Needs input`** badge staying stuck after answering `ask_question` due to trailing `tool_call_update` completion events

## 1.0.14
- Made **`⚡ Turbo`** mode strictly opt-in via a new **`allow_turbo_mode`** toggle in Home Assistant App Configuration (`false` by default)
- When `allow_turbo_mode: true` is enabled, **`⚡ Turbo`** appears alongside **`Default`**, **`Accept edits`**, and **`Plan`** in the Mode dropdown and can be toggled live (automatically restarting ACP and keeping your active conversation loaded)

## 1.0.13
- Collapsed **Session Controls** and **Tools & Settings** in the slide-out drawer by default to give much more vertical space to the Conversations list (with a live mode/context summary on the collapsed header and auto-expand when tapping top-bar pills or running `/model` / `/mode`)

## 1.0.12
- Added **Pin / Unpin** and **Rename** for conversations via a compact **`⋮`** action menu on each conversation row (with inline rename input — no browser popups)
- Pinned conversations show a `📌` indicator and stay sorted at the top of the drawer; pins and custom titles persist in `/data/session_meta.json` and auto-clean on delete

## 1.0.11
- Tracked `ask_question` prompts in `waitingSessionIds` so conversations waiting for your answer display the amber pulsing **`● Needs input`** badge (and amber **☰** dot) until answered
- Added tappable quick-reply option buttons in chat for unanswered `ask_question` prompts

## 1.0.10
- Added **`● Needs approval`** (amber pulsing) badge in the conversation drawer and amber dot on the **☰** button whenever a background conversation is waiting on a permission prompt
- Added **`● Ready`** (green) badge in the conversation drawer and green dot on the **☰** button when a background conversation finishes its reply while you are viewing another chat (auto-clears on open)

## 1.0.9
- Added per-session live state caching in `ACPClient` so switching away from and **back to** a running conversation no longer calls `session/load` on ACP (preventing `agy acp`'s `ForceStopCascadeTree` cancellation) and preserves all background progress in real time
- Added pulsing **`● Working`** badge on actively processing conversations in the drawer and a pulsing dot on the top-left **☰** button when another conversation is running in the background

## 1.0.8
- Updated `icon.png` and `logo.png` to feature the Google Antigravity rainbow arch logo paired with a sleek mobile device
- Fixed switching conversations (or starting a new chat) cancelling an actively running conversation — background sessions now keep running uninterrupted and display a pulsing indicator dot in the conversation drawer

## 1.0.7
- Added Home Assistant App Store branding (`icon.png` and `logo.png`)
- Added complete publication documentation (`README.md`, `DOCS.md`, `CHANGELOG.md`, `LICENSE`)
- Added repository `url` metadata in `config.yaml` and packaging tests for branding/docs

## 1.0.6
- Added built-in client slash commands: `/usage` (live quota modal via `agy usage --json`), `/model`, `/mode`, `/conversations`, `/new`, `/clear`, `/mcp`, `/plugins`, `/changelog`, `/terminal`, `/restart`, and `/help`
- Removed the 12-item cap on the `/` slash command popover so all ACP skills and HA shortcuts are browseable
- Added full keyboard navigation (`↑`/`↓`, `Enter`, `Tab`, `Esc`) for slash menus, modals, and the drawer
- Added automatic content-hash (`?v=<hash>`) cache-busting and `Cache-Control: no-cache` headers for static frontend assets

## 1.0.5
- Intercepted `update_steps` tool calls (live and on session reload) and rendered them as an in-place **Steps** checklist card per turn with progress count and progress bar

## 1.0.4
- Grouped multi-step tool operations across interspersed reasoning thoughts into a single collapsible `.tool-group` box
- Added **`⚡ Turbo`** visual indicator in the top header pill and Mode dropdown when `--dangerously-skip-permissions` is active

## 1.0.3
- Fixed WebSocket disconnects (`ConnectionResetError`) when loading large (50–100+ MB) migrated CLI conversations by truncating oversized tool outputs, capping initial `state_sync` frames safely under HA Ingress's 4 MiB limit, and adding on-demand **"Load earlier messages"** pagination
- Rendered `[label](file:///path)` Markdown links as tap-to-copy styled file badges, protected inline code spans from link/emphasis mangling, and added `<hr>` support
- Disabled nested `sbox` terminal sandboxing inside the HA Docker container (`enableTerminalSandbox: false`) to prevent Unix socket resets under HA OS AppArmor/seccomp
- Added **`turbo`** execution mode (`agy acp --dangerously-skip-permissions`) for zero-prompt container execution

## 1.0.2
- Added native conversation deletion (`agy conversations clean --yes <id>`) in the slide-out drawer with mobile-friendly inline 2-tap confirmation

## 1.0.1
- Added native in-app Google OAuth sign-in modal so first-time authentication works directly from the mobile chat UI without needing the terminal

## 1.0.0
- Initial release of Antigravity Mobile for Home Assistant (ACP WebSocket bridge, mobile-first Ingress UI, toggleable `ttyd` Terminal fallback, and Home Assistant smart-home harness)
