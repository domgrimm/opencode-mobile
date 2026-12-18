# Phase 0 — Spike results (2026-12-19)

Tested against OpenCode **v2.6.4** (`opencode serve`), on Linux x86_64, using a local OpenAI-compatible stub provider (`/tmp/opencode/stub.mjs`) and the HA base image `ghcr.io/home-assistant/amd64-base-debian:bookworm` (glibc 2.36).

## Summary table

| # | Question | Answer (yes / no / partial / inconclusive) | Consequence for the plan |
| --- | --- | --- | --- |
| 1 | Does OpenCode run in the HA base image, and how much memory does an idle server use? | **Yes.** Binary starts and answers in the HA image (glibc 2.36). Idle RSS ≈ **140 MB** right after boot; after one small prompt ≈ **260 MB** (peak ≈ 312 MB; 431 MB observed in a DEBUG/`--print-logs` run). | Keep `ghcr.io/home-assistant/amd64-base-debian:bookworm`; no base-image change. Budget ~300–450 MB per server in docs/hardening; measure longer runs and aarch64 in Phase 5. |
| 2 | Capture real event payloads for text, reasoning, tool, approval, question + API shapes and freeze as fixtures? | **Yes.** Captured text+reasoning, tool call (success), permission ask/reply + shell tool, question form, and pending-permission reconnect state. | Fixtures ready for adapter tests. Note wire format: SSE has only `data: <JSON>` frames, event name is JSON `.type` (no `event:` line). `session.idle` was **not** observed; treat `session.execution.succeeded/failed/interrupted` as turn end. |
| 3 | Does OpenCode's own web UI work behind a path prefix like Ingress uses? | **Yes.** Under `/api/hassio_ingress/testtoken123/` in headless Chromium the full UI loaded; 71 requests, **0 escaped the prefix**, 0 failures. Assets are relative; API base is derived from the page URL. | Keep 6.12 "Desktop tab" viable. Needs a proxy in the bridge that strips the prefix, adds Basic auth upstream, passes SSE streaming and WebSocket upgrades, and serves the app with a trailing slash. |
| 4a | Does a local TypeScript plugin load with NO `node_modules` / npm install, and do its hooks fire? | **Yes.** `<config dir>/plugins/demo/index.ts` importing `@opencode/plugin` loaded with no package.json/node_modules; `execute.before`, `execute.after`, `permission.evaluate` fired; `ctx.session.context` and `ctx.generate.text` worked. | Keep the harness as one TypeScript plugin; plugin fallback rule not needed. Configure `plugins`/auto-discovery under the config dir. |
| 4b | Do `instructions`/`skills` entries resolve relative to the config file's directory? | **No.** They resolved relative to the **server working directory / location directory** (observed `/tmp/opencode/ha/...`), not the config dir. | **Fix plan §5 / §7.3:** write **absolute paths** (e.g. `/data/.config/opencode/ha/instructions.md`, `/data/.config/opencode/ha/skills`) or run `opencode serve` with cwd = config dir / copy under cwd. Relative `"ha/..."` will not find files next to `opencode.json` when cwd is `/homeassistant`. |
| 5a | Does a side question (`generate`) work while a turn is running, without adding history? | **Yes.** While a slow turn was running (`/api/session/active` = running), `POST /api/session/{id}/generate` returned `{"data":{"text","tokens","cost"}}` in **0.11 s**. No message was added to history; its tokens **were** added to session totals (53/10 = main 42/7 + side 11/3). | Keep `/btw` on `POST /api/session/{id}/generate`; no fork-based fallback needed. |
| 5b | What attachment forms are accepted and at what size do they fail? | **Accepted:** prompt `files[]` uses `PromptInput.FileAttachment` with `uri` (`data:...;base64,...` inline or `file://...` server file). **Not accepted** as input: the stored `data`/`mime`/`source` shape. Limit: **20,971,520 bytes (20 MiB)** decoded → HTTP 400. 1/5/15/≈21 MB valid PNG accepted; 22 MB rejected. | Send inline `data:` URIs for browser picked files or `file://` for server files; enforce 20 MiB client/server-side in prompt handling; handle 400 `InvalidRequestError` (`field:"files"`). |

---

## 1. Base image + memory

- Image glibc: `ldd (Debian GLIBC 2.36-9+deb12u14) 2.36`; OpenCode reports `v2.6.4`; `GET /api/info` with Basic auth returned 200.
- `opencode debug paths` inside the container (HOME=/root):
  ```
  home       /root
  data       /root/.local/share/opencode
  cache      /root/.cache/opencode
  config     /root/.config/opencode
  state      /root/.local/state/opencode
  tmp        /tmp/opencode
  bin        /root/.cache/opencode/bin
  log        /root/.local/share/opencode/log
  repos      /root/.local/share/opencode/repos
  db         /root/.local/share/opencode/opencode.db
  ```
  The DB is SQLite (`opencode.db` + WAL/SHM), schema bootstrap ran 78 migrations at first start. `OPENCODE_CONFIG_DIR` exists and overrides the config directory; `OPENCODE_DB` overrides the DB path.
- Memory (inside container, `/proc/<pid>/status` VmRSS):
  | State | VmRSS | VmHWM |
  | --- | --- | --- |
  | Idle right after start (first run) | 143 MB (142,996 kB) | 147 MB |
  | Idle post-boot (restart) | 140 MB (140,148 kB) | 145 MB |
  | After one tiny prompt (clean run) | 260 MB (265,864 kB) | 312 MB |
  | Same after prompt with `--print-logs` + DEBUG | 431 MB (430,516 kB) | 481 MB |
  | Host server after many spike sessions | ~350 MB | — |
  Memory stayed high after wait (no quick drop). The ~120 MB jump on the first prompt is the main memory note.
- Startup network: with `OPENCODE_LOG_LEVEL=DEBUG`, the log shows `location services booted`, then a ~1.1 s gap before `Skipped models.dev APIs...` and `provider.updated` / `model.updated` events. That is consistent with the models.dev catalog sync; no telemetry or update-check log lines were seen. Planned config `"update": "disable"` and the binary's `OPENCODE_DISABLE_MODELS_FETCH` env var are the levers. The server also started and listened with `--network none` (no hard network dependency at startup).

## 2. Event fixtures + API shapes

### Wire format
`GET /api/event` returns `Content-Type: text/event-stream`; frames are `data: <JSON>\n\n` and heartbeats `: heartbeat\n\n`. There is **no `event:` line**; the event name is `.type` inside the JSON. Every event has `id`, `created`, `type`, `data`; some also have `location`, `metadata`, `durable {aggregateID,seq,version}`. Basic auth works on `/api/event`.

### Fixtures written to `opencode-mobile/tests/fixtures/sse/`
One sanitized event JSON per line (absolute workspace paths replaced with `/workspace`, `/data/opencode/shell`, `/bin/bash` → `bash`; no tokens/passwords):

| File | Lines | Events captured |
| --- | --- | --- |
| `text.jsonl` | 18 | inbox enqueued/delivered, execution started/succeeded, instructions.updated, step started/first-token/streamed/ended, reasoning started/delta/ended, text started/delta/ended, usage.updated |
| `tool_call.jsonl` | 22 | same turn lifecycle + `session.tool.input.started/ended`, `session.tool.called`, `session.tool.success` (built-in `read`) |
| `permission_ask.jsonl` | 28 | same + `permission.asked`, `permission.replied` (once), `shell.created`, `session.tool.progress`, `shell.exited`, `session.tool.success`, `experimental.job.updated` |
| `question_form.jsonl` | 24 | same + `form.created`, `form.replied` (question tool), `session.tool.success` |
| `reconnect_state.json` | — | JSON responses for a pending-permission session: `GET /api/session/{id}/permission`, `/form`, `/inbox`, and `GET /api/session/active` |

Raw captures are in `/tmp/opencode/fixtures/raw-*.jsonl`, including extra reject flow and generate probe.

### Event payloads: fields that matter to the UI
| Event | Captured? | UI-relevant fields in `data` |
| --- | --- | --- |
| `session.text.started` | yes | `sessionID`, `assistantMessageID`, `ordinal` |
| `session.text.delta` | yes | `sessionID`, `assistantMessageID`, `ordinal`, `delta` (append) |
| `session.text.ended` | yes | same + full `text` |
| `session.reasoning.started/delta/ended` | yes | `sessionID`, `assistantMessageID`, `ordinal`, `delta` / `text`, `native.reasoningField` |
| `session.tool.input.started` / `.ended` | yes | `id` (call id), `name`, `text` (raw JSON arguments; `.delta` was not emitted for short args) |
| `session.tool.called` | yes | `sessionID`, `assistantMessageID`, `id`, parsed `input`, `executed` (was `false` in captures) |
| `session.tool.progress` | yes (shell) | `id`, `metadata` (e.g. `{shellID}`) |
| `session.tool.success` | yes | `id`, `content: [{type:"text", text}]`, `metadata` (`status`, `exit`, `truncated`, `answers` for question), `executed` |
| `session.tool.failed` | yes (reject probe in `/tmp`, + invalid-args read) | `id`, `error: {type, message}` (e.g. `permission.rejected`) |
| `session.execution.started` | yes | `sessionID` (turn start) |
| `session.execution.succeeded` | yes | `sessionID` (turn end; no `session.idle` event was emitted) |
| `session.execution.failed` / `.interrupted` | **no** | schema: `sessionID` |
| `session.idle` | **not observed** | schema exists (`sessionID`), but never emitted during/20 s after a completed turn in these runs |
| `session.step.started` | yes | `sessionID`, `assistantMessageID`, `agent`, `model {id,providerID,variant}`, `started` |
| `session.step.first-token` | yes | `sessionID`, `assistantMessageID` (TTFT indicator) |
| `session.step.streamed` | yes | `sessionID`, `assistantMessageID` |
| `session.step.ended` | yes | `assistantMessageID`, `finish`, `rawFinish`, `tokens {input,output,reasoning,cache{read,write}}`, `cost` |
| `session.step.failed` | **no** | — |
| `session.usage.updated` | yes | `sessionID`, `cost`, `tokens {input,output,reasoning,cache{read,write}}` (also emitted mid-turn) |
| `permission.asked` | yes | `id`, `sessionID`, `action`, `resources[]`, `save[]`, `source {type:"tool", messageID, id}`, optional `message` |
| `permission.replied` | yes | `sessionID`, `requestID`, `reply` (`"once"|"always"|"reject"`) |
| `form.created` | yes | `form {id, sessionID, title, metadata {kind:"question", tool:{messageID,id}}, fields[{key,title,description,type,options[{value,label,description}],custom}]}` |
| `form.replied` | yes | `id`, `sessionID`, `answer {key: value}` |
| `form.cancelled` | **no** | — |
| `session.inbox.enqueued` | yes | `inboxID`, `sessionID`, `item {type, payload{text,files?}, delivery}` |
| `session.inbox.delivered` | yes | `sessionID`, `inboxID` |
| `session.inbox.cancelled` | **no** | — |
| `session.retry.scheduled` | **no** | schema: `sessionID`, `assistantMessageID`, `attempt`, `at`, `error` |
| `session.compaction.started/.delta/.ended/.failed` | **no** | — |
| `session.created` / `.renamed` / `.deleted` / `.forked` | **no** | occurred via API (PATCH rename worked, 204) but not captured in a fixture run |
| `model.updated`, `agent.updated`, `command.updated`, `skill.updated` | **no** (observed in server log at startup with `data:{}`) | `event.data` object; treated as config-refresh signals |
| `shell.created` / `shell.exited` / `experimental.job.updated` | yes (shell permission flow) | `info {id,status,command,cwd,shell,file,metadata{sessionID,callID},time}`, `exit`, `status` |

### REST shapes observed
- `GET /api/session`: `{"data":[Session.Info...],"cursor":{"previous":"<opaque>","next":"<opaque>"}}`. Query: `limit` (default 50), `order`, `search`, `parentID` (incl `null`), `archived`, `directory`, `project`, `subpath`, `cursor`. `Session.Info` observed: `id`, `projectID`, `model {id,providerID,variant}` (when set), `cost`, `tokens {input,output,reasoning,cache{read,write}}`, optional `outcome`, `time {created,updated,busy,idle}`, `title`, optional `metadata`, `location {directory}`; schema also has `parentID`, `fork`, `agent`, `permissions`, `revert`, `subpath`.
- `POST /api/session`: body accepts `{id?, title?, parentID?, model: Model.Ref {id,providerID}, location?, metadata?, permissions?, agent?}`. Returns `{"data": Session.Info}` (single object, not list). Passing a string for `model` is rejected 400 (`Expected Model.Ref | null at ["model"]`).
- `GET /api/session/{id}`: `{"data": Session.Info}` (same shape; includes `metadata` only when set). `PATCH /api/session/{id}` with `title`/`metadata` returns **204 No Content**.
- `GET /api/session/{id}/message`: `{"data":[...],"cursor":{"previous":...,"next":...}}`, default newest-first (`order=desc`); query `limit`, `order`, `cursor`, `type` filter. Assistant parts are inline in `content` (`reasoning`, `text`, `tool` blocks with `state.status/input/content/metadata/time`); user messages have top-level `text`; turn-end record has `type:"idle", outcome:"succeeded"`. No extra per-message call is needed for parts; `GET /api/session/{id}/message/{messageID}` returns `{"data": Session.Message}` for one. Cursor is opaque base64url; pass `cursor` back for next/older page.
- `GET /api/agent`: `{"location":{"directory":"..."},"data":[Agent.Info...]}`; fields `id`, `name`, `request{settings,headers,body}`, `description`, `mode`, `hidden`, `permissions[Permission.Rule]`.
- `GET /api/model`: `{"location":{...},"data":[Model.Info...]}`; fields `id`, `modelID`, `providerID`, `type`, `family`, `name`, `compatibility`, `package`, `settings`, `capabilities`, `variants`, `time`, `cost`, `status`, `enabled`, `limit`.
- `GET /api/command`: `{"location":{...},"data":[{"name","description"}]}` (builtins `init`, `review`, `goal`, `automation`; plugin commands appear too).
- `GET /api/skill`: `{"location":{...},"data":[Skill.Info...]}` (`id`, `name`, `description`, `path`, `content`; large built-in OpenCode/Report skills plus loaded local skills).
- `GET /api/config`: a JSON **array** of config entries: `[{"type":"document","path":"/abs/opencode.json","info":{...}},{"type":"directory","path":"/abs/config-dir"}]`.
- `GET /api/permission/request`: `{"location":{...},"data":[Permission.Info...]}`; empty `data:[]` when none; item shape same as `permission.asked.data` (`id`, `sessionID`, `action`, `resources`, `save`, `source`, optional `metadata`, `message`).
- `GET /api/integration`: `{"location":{...},"data":[Integration.Info...]}` (342 entries); each `{id,name,methods:[{type:"key"}|{type:"env",names:[...]}],connections:[]}`.
- `GET /api/provider`: `{"location":{...},"data":[Provider.Info...]}`; fields `id`, `name`, `activation` (`auto|enabled|disabled`), `package`, `settings`, optional `integrationID`, `compatibility`, `headers`, `body`; a custom openai-compatible provider showed `activation:"enabled"`.
- Session sub-resources: `GET /api/session/{id}/permission` → `{"data":[Permission.Info...]}`; `GET /api/session/{id}/form` → `{"data":[Form.Info...]}`; `GET /api/session/{id}/inbox` → `{"data":[...]}` (empty array `[]` in capture); `GET /api/session/active` → `{"data":{"<sessionID>":{"type":"running"}}}` (no `location` wrapper). `POST .../permission/{requestID}/reply` with `{"decision":"once"|"always"|"reject","message"?}` → **204**; `POST .../form/{formID}/reply` with `{"answer":{"q0":"Red"}}` → **204**.
- `POST /api/session/{id}/prompt`: `{"text", "files"?: PromptInput.FileAttachment[], "delivery"?: "steer"|"queue", ...}` → 200 `{"data":{"id","sessionID","time":{"created"},"type":"user","payload":{"text","files"?},"delivery":"steer"|"queue"}}`.
- `POST /api/session/{id}/generate`: body `{prompt, files?}` → 200 `{"data":{"text":"…","tokens":{"input":11,"output":3,"reasoning":0,"cache":{"read":0,"write":0}},"cost":0}}`.

## 3. Official web UI behind path prefix

- `GET /` (with or without Basic auth) returns 200 HTML shell: title `OpenCode`, cache no-cache, strict CSP. Asset references are **relative** (`boot.js?v=…`, `app.js`, `app_bg.wasm`, `fonts/…`, `snippets/…`), not root-absolute. `boot.js` computes `mountBase = new URL('./', location.href)` and uses it as the API base; it also normalizes trailing slashes. No cookies ("zero cookies" in boot.js); pairing via `GET /auth/connect/{code}` returns a token that the client stores and sends as `Authorization: Basic` (auth helper is `btoa("opencode:" + token)`). API accepts Basic auth for `/api/event` as well.
- Test proxy: `/api/hassio_ingress/testtoken123/...` → strip prefix → `http://127.0.0.1:4096/...`, injecting `Authorization: Basic …`, streaming SSE and proxying WebSocket upgrades.
- Headless Chromium (Playwright-core with cached Chromium) loaded `http://127.0.0.1:18090/api/hassio_ingress/testtoken123/`: title `OpenCode`, full UI text (`Home`, `Search sessions`, `Automations`, `New session`, `Choose agent: Build`, `Choose model: Stub Text Medium`, `Send`, project list `/tmp/opencode`), **71 requests all under the prefix**, 0 failed, 0 escaped to origin root. `/api/event` (SSE) and `/api/experimental/client-mcp` (WebSocket upgrade) both went through the prefix. Only console warnings were headless WebGL/GPU adapter messages. No browser sign-in screen appeared because the proxy injected Basic auth for every upstream request; a direct browser connection without proxy auth would need the pairing-token flow.
- Result: **yes**, the official UI works under an Ingress-style prefix.

## 4. Local plugin + relative paths

- Config dir `/tmp/opencode/config-check/opencode`, plugin at `plugins/demo/index.ts` (`import { Plugin } from "@opencode/plugin"`), **no** `node_modules`, **no** `package.json` in the config/project tree. Server log: `msg="loading plugin" id=…/plugins/demo entrypoint=file:///…/plugins/demo/index.ts`; `GET /api/plugin` lists `{id:"demo", source:{type:"local", path:…}, state:{status:"active"}}`.
- `setup(ctx)` ran: `ctx.app.version` = 2.6.4, `ctx.location.directory` = server cwd. Hooks fired:
  - `ctx.tool.hook("execute.before", ...)`: event keys `tool, info, codemode, sessionID, agent, messageID, id, input`.
  - `ctx.tool.hook("execute.after", ...)`: adds `status, result`; status `"completed"` on success.
  - `ctx.permission.hook("evaluate", ...)`: fired for both `effect:"ask"` (shell) and `effect:"allow"` (read), with `action`, `resources`, `sessionID`, mutable `effect`/`message`.
- Plugin → client API inside hooks works: `await ctx.session.context({sessionID})` returned messages (count 2); `await ctx.generate.text({model:{providerID:"stub",id:"text"}, prompt:"say hi"})` returned `{text:"…"}` (docs mark `generate.text` deprecated in favor of `ctx.experimental.generate.text`, but it works). `ctx.command.transform` added a command visible in `GET /api/command`; `ctx.tool.transform` registered a custom tool without error; editing the plugin file reloaded it (new code ran on the next tool call).
- Relative paths (same config file had `"instructions":["ha/instructions.md"]`, `"skills":["ha/skills"]`):
  - With server cwd `/tmp/opencode`, config dir `/tmp/opencode/config-check/opencode`, markers placed separately in cwd and config dir: the cwd marker `CWD_INSTRUCTION_MARKER_77` appeared in the system prompt; the config-dir marker `INSTRUCTION_MARKER_42` did **not**. `GET /api/skill` listed only the cwd skill (`spike-skill-cwd`), not the config-dir skill.
  - Server log confirms skill source loaded from `/tmp/opencode/ha/skills`.
  - Conclusion: **relative entries resolve against the server working directory / location directory (cwd), not against the config file directory** (at least with `OPENCODE_CONFIG_DIR` pointing elsewhere). Fix the plan's generated config/paths accordingly.
- Result: 4a **yes**; 4b **no**.

## 5. Side question + attachments

### 5a Side question mid-turn — yes
- Started a slow turn (`stub/slow` model, ~8 s). While `GET /api/session/active` returned `{"data":{"<sid>":{"type":"running"}}}`, called `POST /api/session/{id}/generate` with `{"prompt":"Quick side question"}`.
- Response 200 in **0.112 s**: `{"data":{"text":"Side answer: 42.","tokens":{"input":11,"output":3,"reasoning":0,"cache":{"read":0,"write":0}},"cost":0}}`.
- History: before = 2 messages (user + in-progress assistant), after generate still the same 2 (no side-question message). After turn finished = 3 messages (idle, assistant containing main turn text, user). Session totals ended at input 53/output 10 (= main 42/7 + side 11/3), so `generate`'s usage **is** aggregated into session tokens/cost although no message is stored. No SSE events were emitted for the generate call itself.

### 5b Attachments
Prompt input uses `PromptInput.FileAttachment` (`{"uri": "..."}`); the server normalizes and stores it in the user payload/events as `Prompt.FileAttachment` (`{"data": base64, "mime", "source", "name"?}`).

| Test | Result |
| --- | --- |
| `{"uri":"data:image/png;base64,<tiny 1x1>"}` | 200; normalized to `{data,mime:"image/png",source:{type:"inline"}}`; stub received `image_url` data URL |
| data URI + `source`/`name` | 200; `name` preserved |
| `{"uri":"file:///tmp/opencode/scratch.txt"}` | 200; server read file, stored base64 `data`, inferred `mime:"text/plain"`, `source:{type:"uri",uri:"file:///…"}`, `name:"scratch.txt"` |
| `{"uri":"file:///tmp/opencode/nope.txt"}` | 400 `{"_tag":"InvalidRequestError","message":"Unable to read attachment: file:///tmp/opencode/nope.txt","field":"files"}` |
| `{"data":"…","mime":"image/png","source":{"type":"inline"}}` (inbox shape) | 400 `{"_tag":"InvalidRequestError","message":"Missing key\n  at [\"files\"][0][\"uri\"]","kind":"Payload"}` |
| `data:text/plain;base64,…` | 200; stored inline base64 with `mime:"text/plain"` |
| bad image bytes (1 MB / 5 MB) | 400 `{"_tag":"InvalidRequestError","message":"Image could not be decoded: big.bin","field":"files"}` |
| valid PNG 1.05 MB / 5.24 MB / 15.73 MB / 20.97 MB | all 200 (stored/re-encoded; large images observed re-encoded as JPEG base64) |
| valid PNG 22.03 MB (request JSON 29.37 MB) | 400 `{"_tag":"InvalidRequestError","message":"Attachment exceeds the 20971520 byte limit: big.png","field":"files"}` |
| arbitrary 40 MiB JSON body to `POST /api/session` | 200 (no HTTP body-size rejection hit up to 40 MiB; exact HTTP cap not found) |

Limit is **20,971,520 bytes (20 MiB) per attachment**, checked after decoding (`field:"files"`). The request body limit is higher than 29 MB (and at least 40 MiB accepted); the 413/body cap was not located in this spike.

### Question tool → form (captured)
- Tool call `question` with `{"questions":[{"question":"Which color?","header":"Color","options":[{"label":"Red","description":"red"},{"label":"Blue","description":"blue"}]}]}` produced `form.created` with `form.fields = [{key:"q0", title:"Color", description:"Which color?", type:"string", options:[{value,label,description}...], custom:true}]`, `metadata:{kind:"question",tool:{messageID,id}}`.
- `GET /api/session/{id}/form` returns `{"data":[Form.Info...]}` (same form without answers). Replying `POST /api/session/{id}/form/{formID}/reply` with `{"answer":{"q0":"Red"}}` → 204; emits `form.replied {id,sessionID,answer}` then `session.tool.success` with the answer text.

## Open questions

- **`session.idle`**: present in the V2Event schema but never observed on `/api/event` during or up to ~20 s after turn completion in v2.6.4 (a durable `type:"idle"` **message** appears in the message list instead). Adapter should treat `session.execution.succeeded/failed/interrupted` as turn end unless idle can be triggered under other conditions.
- **Relative config paths**: docs/spec suggest config-relative; observed behavior is cwd/location-relative. Re-verify against the pinned OpenCode version and update §5/§7.3 (use absolute paths or cwd).
- **HTTP body cap**: not found up to 40 MiB; only per-attachment 20 MiB validated at application level. Recheck if large prompt text or many attachments matter.
- **Startup network**: ~1.1 s models.dev catalog fetch inferred from logs; telemetry/update-check calls were not observed. Verify whether `"update":"disable"` and/or `OPENCODE_DISABLE_MODELS_FETCH=1` fully removes startup fetches in the add-on.
- **Memory growth**: ~140 MB idle → ~260 MB after first prompt (up to ~431 MB with DEBUG/print-logs). Measure a long-lived multi-user session and aarch64 in Phase 5; tune `experimental.location_idle_timeout` if needed.
