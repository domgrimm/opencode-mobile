# OpenCode Mobile for Home Assistant — Build Plan

A mobile-first chat app for **OpenCode** inside Home Assistant Ingress, built by swapping the
engine of `~/dev/antigravity-mobile-addon` (26k lines) from `agy acp` to `opencode serve`.
Most of the reference carries over; the new work is one engine adapter and a small plugin.

Researched against the OpenCode V2 docs and OpenAPI spec on 2026-12-19.

## Status (2026-12-19)

Phases 0 to 3 are built, committed and installed on a real Home Assistant box.

- **Done:** the engine adapter, bridge, harness plugin, front end, packaging and the contract test.
- **Verified:** all unit tests pass (`python -m unittest discover -s tests`). The stack (stub model, OpenCode 2.6.4, bridge, chat UI, Desktop page) ran end to end in a headless browser with no page errors. On the real box (Home Assistant OS 18.4, local build) the add-on builds, starts and chats with OpenCode's free models (user report).
- **iOS fix:** the Desktop UI now opens inside the app page instead of a new tab. The Home Assistant iOS app hands new tabs to Safari, which is not signed in to Home Assistant. "Open sign-in" keeps opening in the device browser on purpose: after a provider sign-in, the browser is sent to an address on the phone itself that only a browser's address bar can show, so the code must be copied back and pasted.
- **Phase 4 shipped:** branding replaced with the official OpenCode mark and wordmark (256×256 icon, 512×512 logo, `mdi:console`); a token-gated `POST /api/ha-event` webhook lets a Home Assistant automation push an event into a chat as a prompt (`event_token` option); a nightly health report (`opencode run --format json`, delivered to `notify_service` via a daily s6 timer); admin scheduled prompts (cron or interval, run on OpenCode's automations API, results land in a linked chat session, managed from Settings); admin custom OpenAI-compatible providers (name, base URL, API key, model IDs — e.g. Ollama/LM Studio/vLLM — written to `providers` in the config, models appear in the picker); zero-token Home Assistant diagnostics (admin-only, read-only "Check configuration" / "Show recent errors" / "List unavailable entities" via the existing `ha-api` helper); admin Home Assistant backups (list full backups via the Supervisor API and create one on demand — restore stays in the Home Assistant UI); an admin Home status panel (unavailable entities, low-battery devices, recent errors, manual refresh); admin per-chat rules (override edits/shell allow-ask-deny for a single chat via `PATCH /api/session/{id}`). **Rename & UI:** the add-on is now "OpenCode HA" (`name`/`panel_title`, a distinct `mdi:message-processing` sidebar icon), and the Settings screen was redesigned (0.1.0-beta.12) into a home screen of 14 task-named pages in four groups (OpenCode, Home Assistant, On this device, System) with summaries and search, add/edit forms in bottom sheets (dialogs on wide screens), and a sidebar on desktop.
- **Not verified:** the Desktop UI and sign-in in the Home Assistant iOS app itself, sign-in with a real provider, notifications, the `/api/ha-event` call from a real HA automation, the nightly report on a real provider, scheduled prompts against a live OpenCode server, and the plugin's backup code beyond the one manual check.
- **Known gap:** the adapter is about 5,300 lines, larger than planned.
- **Testing rule:** any local OpenCode test server must run with an isolated home folder. OpenCode reads `auth.json` from its data folder even when the config and database are pointed elsewhere.

---

## 0. Decisions taken (change these first if you disagree)

| Decision | Choice | Why |
| --- | --- | --- |
| Repo and naming | New repo in this directory. Add-on dir `opencode-mobile/`, slug `opencode_mobile`, image `ghcr.io/domgrimm/opencode-mobile-{arch}` | Mirrors the reference naming |
| Starting point | Fork-and-swap from the reference (`main` branch) | About 17k of its 26k lines carry over unchanged or lightly edited |
| Engine | One `opencode serve` process on `127.0.0.1:4096`; the bridge talks to it over HTTP and SSE | Richest surface, and one process owns every session |
| UI | Keep the reference UI and freeze its WebSocket protocol | The UI never talks to the engine directly, so it survives the swap |
| Terminal | Keep `ttyd` | Already proven inside the Ingress WebView |
| HA harness | Replace `hooks.json` shell hooks with one TypeScript server plugin | OpenCode V2 has no shell-hook config |

## 1. Why the HTTP API and not `opencode acp`

The reference speaks ACP over stdio, and OpenCode also offers `opencode acp`, so a near-verbatim
port was considered. It loses on three points:

1. **One process.** `opencode acp` opens no network port. The terminal, undo, queue, forms,
   provider sign-in and usage features exist only on the HTTP API, so ACP would need a second
   process, and two processes writing one session database cannot control each other's running
   sessions.
2. **Everything streams.** The HTTP event stream (`GET /api/event`, 110 event types) covers all
   sessions continuously, including ones running in the background and subagents. ACP only
   reports a subagent while a prompt is in flight.
3. **Survives disconnects.** Pending approvals and questions are server state that can be listed
   again after a phone wakes or reconnects.

What OpenCode gives the add-on compared with the reference:

| Reference (`agy`) | OpenCode V2 | Effect on the add-on |
| --- | --- | --- |
| One stdio client | `opencode serve`: 217 HTTP operations, an event stream, Basic auth, its own web UI | Bridge becomes an HTTP client |
| Queue built in the bridge | Native queue: a prompt is sent as `steer` or `queue` | Queue UI maps directly |
| `/btw` runs a forked session with approvals auto-denied | `POST /api/session/{id}/generate` returns text from the session context without changing history or running tools | Simpler, and read-only by design |
| `ask_question` tool | Forms API (list, reply, cancel) | Quick replies map to form events |
| Mode switch over ACP | Mode is the session's agent; approvals are permission rules | Modes become agents in config |
| Google sign-in modal | Integrations API: API key, OAuth, command sign-in | One "Connect provider" flow for every provider |
| `agy usage` output parsed as Markdown | Usage events, context usage, session statistics, usage limits | No parsing |
| Artifacts in `brain/<session>/` | No equivalent | Replaced by "session files" from the session diff |
| `hooks.json` shell hooks | Plugin hooks: before/after tool, permission review, before shell | Harness becomes a plugin |

## 2. Architecture

```
 HA Companion App / browser
        │  HA Ingress (HA user is already authenticated)
        ▼
 bridge — aiohttp on :7681 (opencode-mobile/app)
   ├─ Ingress auth, user allowlist, per-user scoping       server.py        kept
   ├─ /ws  UI protocol: 28 commands in, 40 events out       kept, names unchanged
   ├─ oc_client.py: HTTP + event stream → UI events         new, replaces acp_client.py
   ├─ settings, connected apps, notifier                   kept, re-pointed at OpenCode
   └─ /terminal → ttyd on 127.0.0.1:7682                    kept
        │  http://127.0.0.1:4096 with Basic auth
        ▼
 opencode serve — s6 service "opencode"
   ├─ sessions, credentials, config (stored under /data)
   ├─ built-in tools (read, edit, shell…), skills, commands, agents, permission rules
   ├─ ha-harness plugin: backups, validation, guardrails, HA tools and commands
   └─ MCP → Home Assistant /api/mcp
        ▼
 /homeassistant (rw) · /share · /backup · /addon_config · Supervisor API (ha CLI, ha-api)
```

- **Nothing new is exposed.** `opencode serve` binds to loopback only. Ingress is still the only
  way in, authenticated by Home Assistant.
- **Server password.** Generated once at first start, kept in `/data/opencode_password`
  (mode 0600), and added by the bridge to every upstream request.
- **Crash isolation.** s6 restarts `opencode serve` if it dies; the bridge reconnects the event
  stream and re-reads pending state.

## 3. Repository layout

| Reference path | New path | Action |
| --- | --- | --- |
| `antigravity-mobile/` | `opencode-mobile/` | Rename |
| `app/acp_client.py` (3.5k lines) | `app/oc_client.py` | Rewrite as the engine adapter, same public methods and output shapes |
| `app/server.py` (1.3k) | `app/server.py` | Keep; swap the client import and the sign-in commands |
| `app/login_manager.py` | `app/providers.py` | Replace: provider sign-in instead of Google OAuth |
| `app/artifacts.py` | `app/session_files.py` | Replace: changed files from the diff, read from disk |
| `app/settings_manager.py`, `app_integrations.py`, `notifier.py` | Same | Keep; write OpenCode config instead of `agy` config |
| `app/static/` (10.7k) | Same | Keep; edits listed in section 6.11 |
| `harness/hooks/*`, `hooks.json` | `harness/ha-harness/index.ts` | Replace with one plugin, copied to `<config dir>/plugins/ha-harness/` |
| `harness/skills/*`, rules | `harness/skills/*`, `harness/instructions.md` | Keep; copied to `<config dir>/ha/`, which is `/data/.config/opencode/ha/` |
| `rootfs/etc/services.d/{web,ttyd}` | Same, plus `opencode/run` | Keep; add one service |
| `rootfs/etc/cont-init.d/00-setup-*.sh` | `00-setup-opencode.sh` | Adapt; add config generation |
| `tests/`, `.github/` | Same | Port; add adapter tests |

## 4. The bridge

### 4.1 The UI contract is frozen

The front end sends 28 command types and handles 40 event types (for example `prompt`,
`permission_response`, `state_sync`, `assistant_chunk`, `tool_call`). None of these names
change, so `server.py`'s WebSocket dispatcher and the whole front end carry over.
Two command names keep their old wording to avoid touching the UI: `restart_acp` now reloads
OpenCode, and `set_mode` now switches agent.

### 4.2 Event stream → UI events

| OpenCode event | UI event |
| --- | --- |
| `session.text.started/delta/ended` | `assistant_chunk` |
| `session.reasoning.*` | `thought_chunk` |
| `session.tool.called`, `.progress`, `.success`, `.failed` | `tool_call` with status, output and progress |
| `session.execution.started` | `turn_start` |
| `session.execution.succeeded`, `.failed`, `.interrupted` | `turn_end`, `turn_error` |
| `session.idle` | `status` (Ready) and the "turn finished" notification |
| `permission.asked`, `permission.replied` | `permission_request`, `permission_resolved` |
| `form.created`, `.replied`, `.cancelled` | The existing quick-reply card |
| `session.inbox.enqueued`, `.cancelled`, `.delivered` | `prompt_queued`, `queue_update` |
| `session.usage.updated` | `usage_update` and the context pill |
| `session.retry.scheduled` | Retry pill |
| `session.compaction.*` | Compaction card |
| `session.created`, `.renamed`, `.deleted`, `.forked` | `sessions_list` refresh |
| `model.updated`, `agent.updated`, `command.updated`, `skill.updated` | `config_update`, `commands_update` |
| Child sessions' execution events | Subagent pills |

After a reconnect the bridge re-reads state instead of trusting the stream: pending approvals
(`GET /api/session/{id}/permission`), pending questions (`GET /api/session/{id}/form`), the
queue (`GET /api/session/{id}/inbox`) and running sessions (`GET /api/session/active`).

### 4.3 UI commands → API

| UI command | OpenCode call |
| --- | --- |
| `new_session` | `POST /api/session` |
| `load_session`, `load_older_history` | `GET /api/session/{id}/message` with cursor pagination |
| `list_sessions` | `GET /api/session` (`search`, `archived`, cursor) |
| `rename_session`, `pin_session` | `PATCH /api/session/{id}` (`title`, `metadata`) |
| `delete_session` | `DELETE /api/session/{id}` |
| `fork_session` | `POST /api/session/{id}/fork` |
| `prompt` | `POST /api/session/{id}/prompt`; `delivery: "queue"` while a turn is running |
| `remove_queued_prompt` | `DELETE /api/session/{id}/inbox/{inboxID}` |
| `cancel` | `POST /api/session/{id}/interrupt` |
| `set_mode` | `POST /api/session/{id}/agent` |
| `set_config` (model, effort) | `POST /api/session/{id}/model` |
| `permission_response` | `POST /api/session/{id}/permission/{requestID}/reply` with `once`, `always` or `reject` |
| `btw_ask` | `POST /api/session/{id}/generate` |
| `set_visible` | Handled in the bridge, as today; a session is notified about only when nobody is viewing it |
| `restart_acp` | `POST /api/location/reload` |

Rules for the adapter:

- Keep the reference's field truncation (8 KB) and windowed first frame. HA Ingress drops
  WebSocket frames above about 4 MiB.
- Keep `session_meta.json` logic but store the chat owner and pin in the session's own
  `metadata`, so the data is deleted with the session.
- Group calls to experimental endpoints (`/api/experimental/...`) in one clearly named block of
  `oc_client.py`; they can change without notice.

## 5. Configuration the add-on generates

The init script merges add-on-owned keys into `/data/.config/opencode/opencode.json` and never
touches keys the user edited. Changes apply live; OpenCode watches its config.

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "update": "disable",                    // the add-on controls updates
  "default_agent": "ha-safe",             // from the execution_mode option
  "instructions": ["/data/.config/opencode/ha/instructions.md"],   // absolute: relative paths
  "skills": ["/data/.config/opencode/ha/skills"],                   // resolve against the working dir
  "permissions": [                        // ask before anything that changes the home
    { "action": "shell", "resource": "*", "effect": "ask" },
    { "action": "edit",  "resource": "*", "effect": "ask" }
  ],
  "policies": [                           // hard guardrails: "Always allow" cannot override these
    { "action": "tool.use", "resource": "edit:.storage/*", "effect": "deny" }
  ],
  "agents": {
    "ha-safe":        { "description": "Default: ask before commands and edits" },
    "ha-accept-edits": { "description": "Accept edits, ask before commands",
                         "permissions": [{ "action": "edit", "resource": "*", "effect": "allow" }] },
    "ha-full-auto":   { "description": "Auto: no prompts",
                         "permissions": [{ "action": "shell", "resource": "*", "effect": "allow" },
                                          { "action": "edit",  "resource": "*", "effect": "allow" }] }
  },
  "mcp": { "servers": { "home-assistant": {
    "type": "remote", "url": "http://supervisor/core/api/mcp", "oauth": false,
    "headers": { "Authorization": "Bearer {env:SUPERVISOR_TOKEN}" } } } },
  "experimental": { "location_idle_timeout": false }
}
```

- **OpenCode's default is permissive.** Out of the box it allows every action and only asks
  before reading `.env` files. The generated `permissions` block is what makes the add-on safe,
  so it must never be removable from the Settings screen.
- **Modes map to agents.** "Default", "Accept edits" and "Auto" are the three agents above; "Plan"
  is OpenCode's built-in `plan` agent. `ha-full-auto` is only generated when the add-on option
  allows it.
- **HA's built-in MCP server mainly exposes Assist actions.** Editing YAML goes through
  OpenCode's file tools on `/homeassistant` and the `ha` CLI.
- **Paths in `instructions` and `skills` must be absolute.** Spike 4 showed relative paths
  resolve against the working directory, not the config file.
- **Memory:** about 140 MB idle and 260 MB after the first prompt (measured in spike 1).

## 6. Features

**Kept** carries over from the reference. **Port** is a reference feature re-pointed at OpenCode.
**Wire** means OpenCode already provides it and the UI only needs connecting. **New** is not in
the reference.

### 6.1 Chat and streaming

| Feature | Type | How |
| --- | --- | --- |
| Live text and reasoning, tool cards, grouped operations | Port | Event mapping in 4.2 |
| Markdown, tables, code copy buttons, file badges, timestamps | Kept | Front end unchanged |
| Approvals: Allow once, Always allow, Reject with a reason | Port | Permission events and reply |
| Approval cards survive phone sleep and reconnects | Port | Pending approvals re-read from the server |
| Queue a follow-up while the agent is busy | Port | Native queue |
| `/btw` side question mid-turn | Port | Session generate call |
| Tappable quick replies for agent questions | Port | Form events |
| Steps and plan card | Port | `todowrite` tool, behind `experimental.todo` |
| Retry, first-token and step indicators | Wire | Retry and step events |
| Compaction card | Wire | Compaction events |
| Subagent pills | Port | Child sessions |
| Slash menu: commands, skills, client actions | Port | `GET /api/command`, `GET /api/skill`, `POST /api/session/{id}/command` |
| Photo, PDF, audio and file attachments | Port | `files` on the prompt (inline data or a `file://` URI) |
| Browser voice dictation | Kept | `voice.js` unchanged |

### 6.2 Sessions

| Feature | Type | How |
| --- | --- | --- |
| Drawer with search, pin, rename, delete, fork | Port | `GET /api/session` (server-side search and paging) |
| Background sessions with Needs input / Working / Ready badges | Port | `GET /api/session/active` plus execution events |
| Load earlier messages | Port | Message cursor paging |
| Session files (replaces artifacts) | Port | `GET /api/session/{id}/diff` lists changed files; the bridge reads them from disk |
| Changed-files card per turn | New | Same diff call |
| Undo a turn | New | Revert stage, commit, clear (needs OpenCode snapshots, on by default) |
| Archive, export and import sessions | Wire | `archived` flag; export with `sanitize`, import |

### 6.3 Models, agents and permissions

| Feature | Type | How |
| --- | --- | --- |
| Model picker with effort levels | Port | `GET /api/model`, `POST /api/session/{id}/model` |
| Mode pill: Default, Accept edits, Plan, Auto | Port | Agents in section 5 |
| Switch agent (build, plan, custom) | Wire | `POST /api/session/{id}/agent` |
| Permission presets in Settings, off by default | Port | Writes permission rules |
| Review and remove saved "Always allow" rules | New | `GET` and `DELETE /api/permission/saved` |
| Guardrails that approvals cannot bypass | Port | `policies` in config |

### 6.4 Providers and sign-in

| Feature | Type | How |
| --- | --- | --- |
| Connect a provider: API key | Port | `POST /api/integration/{id}/connect/key` |
| Connect a provider: OAuth by pasting the callback URL | Port | OAuth start, status, complete |
| Provider list and account status | Wire | `GET /api/provider`, `GET /api/credential` |
| Local models on the LAN (Ollama, LM Studio, vLLM) | New | Base URL field in Settings |
| Sign in from the Terminal tab | Kept | `opencode auth login` |

### 6.5 Terminal

| Feature | Type | How |
| --- | --- | --- |
| `ttyd` Terminal tab, admins only | Kept | No change |
| Terminal built on OpenCode's own terminal API | Optional | Phase 4, only if `ttyd` proves limiting |

### 6.6 Home Assistant harness

| Feature | Type | How |
| --- | --- | --- |
| HA skills and rules (automations, dashboards, devices, diagnostics, helpers, notifications) | Port | Copied into the config dir; same `SKILL.md` format |
| YAML backup before an edit, pruned after 14 days | Port | Plugin hook `ctx.tool.hook("execute.before")` |
| YAML validation after an edit, errors returned to the model | Port | Plugin hook `ctx.tool.hook("execute.after")` |
| Protect `.storage` registries and `secrets.yaml` | Port | Config policies plus the `permission.evaluate` hook |
| Auto-wire the Home Assistant MCP server | Port | Generated `mcp.servers` entry |
| Connected apps allowlist and MCP discovery | Port | Writes `mcp.servers` entries |
| `ha` CLI, `ha-api`, `yq`, `jq`, `ripgrep`, `yamllint` | Kept | Dockerfile |
| Entity cache | Kept | |
| Notifications when a turn ends or waits for input | Port | `notifier.py`, triggered from the event stream |
| Agent tools for HA REST calls and Supervisor (apps, logs, backups) | New | Plugin `ctx.tool.transform` registration |
| `/ha-status`, `/ha-validate`, `/ha-reload`, `/ha-backup` | New | Plugin `ctx.command.transform` registration |

### 6.7 Automation

| Feature | Type | How |
| --- | --- | --- |
| Scheduled prompts (daily log summary, weekly health check) | New | Automations API (experimental) and a Settings screen |
| Home Assistant events sent to OpenCode as agent input | New | Bridge endpoint with a token; `POST /api/session/{id}/synthetic` |
| Nightly health report delivered to a notify service | New | `opencode run --format json` from the add-on's own timer |

### 6.8 Access control

| Feature | Type | How |
| --- | --- | --- |
| Ingress only; admins by default; optional non-admin allowlist | Kept | `server.py` middleware |
| Admin-only settings, terminal, restart, full-auto | Kept | |
| Separate chats per Home Assistant user | Port | Owner stored in session metadata |
| Access revoked live when the allowlist changes | Kept | |

### 6.9 Settings screen

| Feature | Type | How |
| --- | --- | --- |
| Add-on options | Kept | Options file through Supervisor |
| OpenCode settings: model, agent, compaction, snapshots, output limits | Port | Edits the generated config |
| MCP servers, plugins, skills, commands | Port | `GET /api/mcp`, `/api/plugin`, `/api/skill`, `/api/command` |
| Session cleanup and compaction | Port | |
| Connected apps | Kept | |

### 6.10 Usage and diagnostics

| Feature | Type | How |
| --- | --- | --- |
| Context pill (`ctx N%`) | Port | Context usage endpoint and usage events |
| Tokens and cost per session; activity over 7 days | Wire | Session statistics |
| OpenCode plan allowance | Wire | Usage limits endpoint |
| `/status`, `/mcp`, `/plugins`, `/help` sheets | Port | REST calls replace command-line parsing |
| "Update available" pill | New | `installation.update-available` event |

### 6.11 Front-end edits

1. Branding and empty-state text.
2. Google sign-in modal → Connect provider modal.
3. Artifacts panel → Session files.
4. Usage modal → tokens, cost, context, statistics.
5. Mode labels come from agents.
6. New cards: changed files with Undo, compaction, retry.

### 6.12 Optional, gated by spikes

| Feature | Condition |
| --- | --- |
| OpenCode's own web UI as a "Desktop" tab | Spike 3 shows it works under the Ingress path prefix |
| Session media gallery | `session_asset` flag; experimental endpoint |
| Read replies aloud, or server-side transcription | Provider offers speech or transcription models |

## 7. Packaging

### 7.1 `config.yaml`

Based on the reference's manifest, with these option changes:

| Option | Default | Change |
| --- | --- | --- |
| `opencode_auto_update` | `true` | Replaces `agy_auto_update` |
| `execution_mode` | `default` | Values `default`, `accept-edits`, `plan`, `auto` |
| `allow_full_auto` | `false` | Replaces `allow_turbo_mode`; gates the Auto mode |
| `enable_safety_hooks`, `auto_backup_before_edit` | `true` | Unchanged; they now toggle the plugin features |
| `backup_retention_days` | `14` | New |
| `gemini_api_key` | — | Dropped; provider keys are entered in the app or from the Terminal tab |
| `event_token` | empty | New; when set, allows Home Assistant to send events to OpenCode |

Unchanged: `ingress: true`, port 7681, `panel_admin: false`, `homeassistant_api`, `hassio_api`
with role `manager`, the same folder mappings, and the options `working_directory`,
`enable_ha_mcp`, `enable_terminal_tab`, `allowed_non_admin_users`, `allowed_apps`,
`per_user_chats` and `notify_service`.

### 7.2 Dockerfile

- Same base image and tool list as the reference.
- OpenCode is a standalone binary with no runtime dependencies. Download
  `https://opencode.ai/update/api/latest/cli/opencode/opencode-linux-{x64|arm64}.tar.gz` into
  `/usr/local/bin`.
- Architectures: `amd64` and `aarch64`. OpenCode needs SSE4.2 on x64 and has no armv7 or i386 build.

### 7.3 Start-up

1. Create `/data` folders and symlink the OpenCode config, data and cache dirs onto `/data`.
2. Merge the generated config (section 5).
3. Copy skills, instructions and the plugin into the config dir.
4. Probe Home Assistant's MCP endpoint and record the result.
5. Optionally check for an OpenCode update in the background.
6. Write the shared environment file for the services.

### 7.4 Services

`opencode` (`opencode serve --hostname 127.0.0.1 --port 4096`, working directory
`/homeassistant`), `web` (the bridge) and `ttyd`.

## 8. Delivery phases

Estimates are working days for one developer.

### Phase 0 — Spikes (1–2 days)

**Done.** All five checks passed against OpenCode v2.6.4; results and the exact API shapes are
in `SPIKES.md`. Three details differ from the assumptions above and are now the rule:

- Turn end is `session.execution.succeeded`, `.failed` or `.interrupted`. `session.idle` is not
  emitted.
- Attachments are sent as `data:` or `file://` URIs, at most 20 MiB each.
- OpenCode's own web UI works behind the Ingress prefix, so the Desktop tab is a normal
  Phase 4 feature.

Each ends in a yes/no that is recorded in this file.

| # | Question | If no |
| --- | --- | --- |
| 1 | Does the OpenCode binary run in the Home Assistant Debian base image, and how much memory does an idle server use? | Stop; pick another base image |
| 2 | Capture real event payloads for one prompt (text, reasoning, tool, approval, question) and freeze them as test fixtures | — |
| 3 | Does OpenCode's own web UI work behind a path prefix like Ingress uses? | Drop 6.12 "Desktop tab" |
| 4 | Does a local TypeScript plugin load with no npm install, and do its hooks fire? | Move backups and validation into the bridge as a scheduled job |
| 5 | Does a side question (`generate`) work while a turn is running, and what attachment sizes are accepted? | Fall back to the reference's fork-based `/btw` |

### Phase 1 — Walking skeleton (3–5 days)

Repo scaffold, Dockerfile, three services, generated config, and an adapter that covers text,
reasoning, tool cards, approvals, turn start and end, plus session list, new, load, delete and
send. Provider sign-in from the Terminal tab.

**Done when:** on a real Home Assistant install, a phone can chat with an agent that reads
`/homeassistant`, approve an edit, and see the result; a second phone sees the same session.

### Phase 2 — Parity with the reference (6–10 days)

Everything marked Port or Kept in section 6: queue, `/btw`, quick replies, fork, pin, rename,
search, per-user chats, access control, settings screen, notifications, terminal, connected
apps, HA MCP, harness plugin (backups, validation, guardrails), model and effort restrictions for non-admin
users, translated tests, multi-arch images, beta channel.

**Done when:** every behavior in the reference README that applies to OpenCode works, a
non-admin user cannot use any model or effort the admin has not allowed, and the ported test
suite passes.

### Phase 3 — OpenCode features (5–8 days)

Everything marked Wire or New outside 6.7 and 6.12: model and effort picker, agents, saved
approvals, changed files with Undo, session files, context pill, tokens and cost, slash
commands with skills, compaction and retry cards, archive and export.

**Done when:** a bad automation edit made in chat can be undone from the chat with one tap.

### Phase 4 — Power features (about a week, open-ended)

Connect provider modal, local model settings, scheduled prompts, Home Assistant events into
OpenCode, nightly health report, HA tools and slash commands. Then the optional items in 6.12.

### Phase 5 — Hardening and stable release (2–3 days)

Security review of the bridge and the event endpoint, memory check on an `aarch64` box, frame
size under load, README, DOCS, CHANGELOG, translations, icon and logo, release.

## 9. Tests

| Area | Approach |
| --- | --- |
| Adapter mapping | Feed the Phase 0 fixtures into `oc_client.py` and assert the UI events that come out |
| Reconnect | Drop the stream mid-turn; pending approvals, forms and queue are restored |
| Access control, per-user chats, notifications, settings | Port the reference tests; `test_acp_client.py` is replaced by adapter tests |
| Model and effort restrictions | A restricted user is refused any model, effort or agent outside their list; unassigned users get the default model only; admins are unrestricted |
| Generated config | Each `execution_mode` produces the expected agent and permission rules; guardrails are always present |
| Packaging | Same checks as the reference: manifest, option/translation parity, shell syntax, JS syntax |
| Contract | In CI, start a real `opencode serve` with the pinned version and an in-memory database against a stub OpenAI-compatible endpoint, then run one prompt end to end |

The contract test is the guard against OpenCode changing its API between releases.

## 10. Risks

| Risk | Handling |
| --- | --- |
| Experimental endpoints change without notice | Listed in one block in the adapter; contract test in CI; pin the OpenCode version in the Dockerfile |
| Permissive default permissions | Generated `permissions` and `policies`; tests assert they exist |
| Event payload shapes differ from the documented types | Phase 0 spike 2 freezes real fixtures before the adapter is written |
| Memory on small boxes | Measure in spike 1; `location_idle_timeout` is the lever |
| All users share one provider account and one workspace | Same as the reference; state it in the README |
| Home Assistant's MCP server exposes less than users expect | Skills and the `ha` CLI cover configuration work; document the split |

## 11. Local development

- Bridge alone: run `server.py` with `SUPERVISOR_TOKEN` unset (the reference already supports
  standalone runs) and point it at a local `opencode serve` through environment variables.
- Full add-on: build the image with the reference's local-build workflow and run it with the
  Home Assistant add-on flags.
- Docker 29, Node 24 and Python 3 are available on this machine; `aiohttp` and `PyYAML` need
  installing for the unit tests.

### 11.1 Model and effort restrictions for non-admin users

Scheduled for Phase 2. This is decided; the rest of section 12 is still candidates.

An admin decides which models and effort levels each non-admin user may use. OpenCode cannot
express this itself: its provider restrictions apply to everyone, and the server has no
per-user concept.

| Aspect | Rule |
| --- | --- |
| Where it is defined | Admin-only section of the Settings screen, one list per non-admin user, stored under `/data` |
| Entry format | Model plus one effort level, for example `provider/model#high` |
| User with no entries | Only the add-on's default model and effort |
| Enforcement | The bridge rejects any model or agent change outside the user's list, on new chats and existing ones |
| Picker | A restricted user's model and agent pickers show only their entries |
| Admins | Unrestricted, and the only users who can see or edit the lists |
| Invalid entry | An entry for a model that no longer exists is skipped and flagged to the admin |
| Existing chat | A chat on a model that is no longer allowed keeps it until the user's next message, when it is switched to an allowed entry |

The bridge can enforce this because it is the only way into OpenCode: the server listens on
loopback, so no other client can reach it.

Tests: a restricted user cannot switch to a model or effort outside the list, by the picker
command or by any other command; an unassigned user gets the default model only; an admin is
never restricted; an invalid entry is skipped without breaking the list.

## 12. Additional features (candidates)

None of these are in phases 1 to 5, apart from the feature in 12.1. "Basis" names the OpenCode endpoint or setting each one rests on.

### 12.1 Providers and models

| Feature | Basis |
| --- | --- |
| Add a custom OpenAI-compatible provider: name, base URL, key, model IDs | `providers.<id>` with `package`, `settings.baseURL`, `models` |
| Point a built-in provider at a proxy or gateway | `settings.baseURL` override |
| Several accounts for one provider; label, switch and delete them | `GET`, `POST`, `PATCH`, `DELETE /api/credential`, `POST /api/credential/{id}/activate` |
| Extra headers or request settings per provider or model | `headers`, `body` in config |
| Hide providers or models the household should not use | `disabled: true` on a model; `policies` with `provider.use` |
| Fix a model's context size, price or effort levels by hand | `limit`, `cost`, `variants` on a model |
| Only the admin may change providers | Admin-only settings command |
| Restrict each non-admin user to chosen models and efforts | Decided; see the section "Model and effort restrictions for non-admin users" before this one |

### 12.2 Agent configuration from the app

| Feature | Basis |
| --- | --- |
| Rules that apply to one chat only ("always validate YAML in this chat") | Per-session instruction entries |
| Permissions that apply to one chat only | `permissions` on `PATCH /api/session/{id}` |
| Create and edit agents, slash commands and skills in Settings | Files in the config dir (`agents/`, `commands/`, `skills/`); `PUT /api/experimental/mcp/{server}` for servers |
| Manage MCP servers: add, remove, connect, disconnect, sign in with OAuth in the app | `/api/mcp` and `/api/experimental/mcp/...`; OAuth by pasted URL |
| Install and update plugins in Settings | `POST /api/plugin/check`, `POST /api/plugin/update` |
| Choose the web search provider | `GET /api/websearch/provider` |
| Reference material: Home Assistant docs or a Git repo the agent can consult | `references` in config |

### 12.3 Home Assistant

| Feature | Basis |
| --- | --- |
| Actions that run without spending model tokens: validate config, check logs, list unavailable entities | `POST /api/session/{id}/shell` or `/api/shell`; `ha` CLI |
| Browse and restore files in `/data/backups` | Bridge reads the folder; restoring is a file copy |
| Attach a camera snapshot to a message ("what is in the back yard?") | Bridge fetches the image from Home Assistant; unverified |
| Persistent notification in the Home Assistant UI while waiting for an approval | `notifier.py` pattern, different service |
| Home status panel: unavailable entities, low batteries, recent errors | Bridge reads states through the Supervisor API |
| Create a full Home Assistant snapshot before a risky change | `ha-api` backup call from the plugin |
| Chats on other folders (`/share` projects, Git repos), with a folder picker | `directory` on `POST /api/session`; `GET /api/project` |
| Git status and diff of the config folder, if it is a Git repository | `GET /api/vcs/status`, `/api/vcs/diff` |

### 12.4 Chat tools

| Feature | Basis |
| --- | --- |
| Show what the model sees: system prompt, tools, token breakdown | `GET /api/experimental/session/{id}/context/usage`, `/context/raw` |
| File browser for the workspace | `GET /api/fs/list`, `GET /api/fs/find` |
| Watch `configuration.yaml` and tell the chat when something else changed it | `POST /api/experimental/fs/watch` |
| Background commands panel with paged output and cancel | `GET /api/shell/{id}/output`, `DELETE /api/shell/{id}` |
| Change a queued message from "wait its turn" to "steer now" | `PATCH /api/session/{id}/inbox/{inboxID}` |
| Move a chat to another folder | `POST /api/session/{id}/move` |
| Back up and restore provider sign-ins | `opencode auth export` and `import` |
| Keep API keys in write-only secrets instead of files | `/api/experimental/secret` |

### 12.5 Voice and media

| Feature | Basis |
| --- | --- |
| Spoken conversation with the agent | `POST /api/experimental/voice/session` |
| Replies read aloud | `POST /api/experimental/generate/speech` |
| Server-side transcription when the browser cannot dictate | `POST /api/experimental/generate/transcription` |
| Image generation in chat | `generate_image` tool |
| Gallery of images and files from a chat | `GET /api/experimental/session/{id}/asset` (behind the `session_asset` flag) |
| Publish a report or dashboard page as HTML | `/api/experimental/artifacts` (experimental) |

### 12.6 Suggested order

If these are wanted, the most useful first are: custom providers (12.1), the zero-token HA actions,
the backups browser, per-chat rules (12.2), and the Home status panel. Voice conversation and
HTML artifacts depend on providers or flags the user may not have.
