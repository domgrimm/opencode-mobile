import { Plugin } from "@opencode/plugin"
import * as fs from "node:fs"
import * as path from "node:path"
import { spawnSync } from "node:child_process"

// Environment is read per call so hook behaviour follows the service env and hot reloads.
const env = (key: string, fallback = ""): string => (process.env[key] ?? fallback).trim()
const haRoot = (): string => env("HA_ROOT") || "/homeassistant"
const backupRoot = (): string => env("HA_BACKUP_ROOT") || "/data/backups"
const retentionDays = (): number => {
  const n = Number.parseInt(env("HA_BACKUP_RETENTION_DAYS", "14"), 10)
  return Number.isFinite(n) && n > 0 ? n : 14
}
const autoBackup = (): boolean => env("HA_AUTO_BACKUP", "true") !== "false"
const EDIT_TOOLS = new Set(["edit", "write", "patch", "apply_patch"])

const errMsg = (e: unknown): string => (e instanceof Error ? e.message : String(e))
const pad = (n: number): string => String(n).padStart(2, "0")

function realRoot(root: string): string {
  try {
    return fs.realpathSync(root)
  } catch {
    return path.resolve(root)
  }
}

// Canonicalize relative paths, `..`, and symlinks. Returns null on nonsense.
function resolveReal(raw: string): string | null {
  let p = raw.trim()
  if (!p || p.includes("\0")) return null
  if (p.startsWith("file://")) {
    try {
      p = decodeURIComponent(new URL(p).pathname)
    } catch {
      return null
    }
  }
  if (!path.isAbsolute(p)) p = path.resolve(process.cwd(), p)
  p = path.resolve(p)
  try {
    return fs.realpathSync(p)
  } catch {
    // File may not exist yet: resolve the nearest existing ancestor through symlinks.
    let dir = path.dirname(p)
    const tail = [path.basename(p)]
    for (;;) {
      try {
        return path.join(fs.realpathSync(dir), ...tail.reverse())
      } catch {
        const parent = path.dirname(dir)
        if (parent === dir) return p
        tail.push(path.basename(dir))
        dir = parent
      }
    }
  }
}

function isInside(root: string, p: string): boolean {
  return p === root || p.startsWith(root + path.sep)
}

// Only paths that stay under the Home Assistant config root are backed up or validated.
function resolveInHa(raw: string): string | null {
  const real = resolveReal(raw)
  if (!real) return null
  return isInside(realRoot(haRoot()), real) ? real : null
}

function storageRel(p: string): string | null {
  const root = realRoot(haRoot())
  const storage = path.join(root, ".storage")
  if (p === storage) return ""
  if (p.startsWith(storage + path.sep)) return p.slice(storage.length + 1)
  const m = p.match(/(?:^|\/)\.storage\/(.*)$/)
  return m ? m[1] : null
}

// Never copy credentials, Core registries or the add-on's own token/config files.
function isNeverBackedUp(p: string): boolean {
  const base = path.basename(p)
  if (base === "secrets.yaml" || base === "secrets.yml") return true
  if (base === "opencode_password" || base === "options.json" || base === "antigravity-oauth-token") return true
  if (base === "auth.json" || base === "opencode.json" || base === "opencode.jsonc") return true
  if (p.includes("/.config/opencode/") || p.endsWith("/.config/opencode")) return true
  if (p.includes("/.local/share/opencode/") || p.endsWith("/.local/share/opencode")) return true
  const rel = storageRel(p)
  if (rel !== null && (rel.startsWith("auth") || rel.startsWith("core."))) return true
  return false
}

function isCoreRegistry(p: string): boolean {
  const rel = storageRel(p)
  return rel !== null && rel.startsWith("core.")
}

function isYaml(p: string): boolean {
  return /\.ya?ml$/i.test(p)
}
function isJson(p: string): boolean {
  return /\.json$/i.test(p)
}

function toolTargets(input: unknown): string[] {
  if (!input || typeof input !== "object") return []
  const obj = input as Record<string, unknown>
  const found: string[] = []
  for (const key of ["filePath", "file_path", "path", "targetFile", "target_file", "filename", "file"]) {
    const v = obj[key]
    if (typeof v === "string" && v.trim()) found.push(v)
  }
  const patchText =
    typeof obj.patchText === "string" ? obj.patchText : typeof obj.patch === "string" ? obj.patch : ""
  if (patchText) {
    const root = realRoot(haRoot())
    for (const m of patchText.matchAll(/^\*\*\* (?:Add|Update|Delete) File: (.+)$/gm)) found.push(m[1].trim())
    for (const m of patchText.matchAll(/^\+\+\+ b\/(.+)$/gm)) found.push(path.join(root, m[1].trim()))
  }
  return [...new Set(found.filter(Boolean))]
}

function pruneBackups(root: string): void {
  const cutoff = Date.now() - retentionDays() * 86_400_000
  const walk = (dir: string): void => {
    let entries: any[]
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true })
    } catch {
      return
    }
    for (const ent of entries) {
      const full = path.join(dir, ent.name)
      if (ent.isDirectory()) {
        walk(full)
      } else if (ent.isFile() && ent.name.endsWith(".bak")) {
        try {
          if (fs.statSync(full).mtimeMs < cutoff) fs.unlinkSync(full)
        } catch {
          // ignore individual prune failures
        }
      }
    }
  }
  walk(root)
}

function backupFile(file: string): void {
  const root = backupRoot()
  try {
    if (!fs.statSync(file).isFile()) return
    const now = new Date()
    const day = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
    const stamp = `${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
    const dir = path.join(root, day)
    const oldMask = process.umask(0o077)
    try {
      fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
      try {
        fs.chmodSync(root, 0o700)
      } catch {}
      try {
        fs.chmodSync(dir, 0o700)
      } catch {}
      const safeName = file.replace(/^\/+/, "").replace(/\//g, "_")
      const dest = path.join(dir, `${stamp}_${safeName}.bak`)
      fs.copyFileSync(file, dest)
      fs.chmodSync(dest, 0o600)
    } finally {
      process.umask(oldMask)
    }
    pruneBackups(root)
  } catch (e) {
    console.error(`[ha-harness] backup failed for ${file}: ${errMsg(e)}`)
  }
}

const YAML_PY =
  'import sys, yaml\n' +
  'class _HALoader(yaml.SafeLoader): pass\n' +
  '_HALoader.add_multi_constructor("!", lambda loader, suffix, node: None)\n' +
  'try:\n' +
  '    with open(sys.argv[1], encoding="utf-8") as fh:\n' +
  '        yaml.load(fh, Loader=_HALoader)\n' +
  'except Exception as exc:\n' +
  '    print(f"{type(exc).__name__}: {exc}")\n' +
  '    sys.exit(1)\n'

function runQuiet(cmd: string, args: string[], timeout = 5000): { missing: boolean; status: number | null; output: string } {
  const res = spawnSync(cmd, args, { encoding: "utf8", timeout })
  if (res.error) return { missing: (res.error as any).code === "ENOENT", status: null, output: res.error.message }
  const output = `${res.stdout || ""}${res.stderr || ""}`.trim()
  return { missing: false, status: res.status, output }
}

function validateYaml(file: string): string | null {
  const lint = runQuiet("yamllint", ["-d", "relaxed", "-f", "parsable", file])
  if (!lint.missing) {
    if (lint.status === 0) return null
    return (lint.output || "yamllint reported errors").slice(0, 2000)
  }
  const py = runQuiet("python3", ["-c", YAML_PY, file])
  if (py.missing) {
    console.error("[ha-harness] yamllint and python3 unavailable; skipping YAML validation")
    return null
  }
  return py.status === 0 ? null : (py.output || "Python YAML parse failed").slice(0, 2000)
}

function validateJson(file: string): string | null {
  const jq = runQuiet("jq", ["empty", file])
  if (!jq.missing) {
    return jq.status === 0 ? null : (jq.output || "jq reported invalid JSON").slice(0, 2000)
  }
  const py = runQuiet("python3", [
    "-c",
    'import json, sys\nwith open(sys.argv[1], encoding="utf-8") as fh:\n    json.load(fh)',
    file,
  ])
  if (py.missing) {
    console.error("[ha-harness] jq and python3 unavailable; skipping JSON validation")
    return null
  }
  return py.status === 0 ? null : (py.output || "Python JSON parse failed").slice(0, 2000)
}

function validateFile(file: string): string | null {
  if (isYaml(file)) return validateYaml(file)
  if (isJson(file)) return validateJson(file)
  return null
}

// Escalate an allow decision to ask, never lowering anything and never touching deny.
function escalate(event: any, message: string): void {
  if (event.effect === "deny") return
  if (event.effect === "allow") {
    event.effect = "ask"
    event.message = message
  } else if (event.effect === "ask" && !event.message) {
    event.message = message
  }
}

function expandShortcut(text: string): string {
  const trimmed = text.trim()
  if (!trimmed || trimmed.includes("\n")) return text

  const natural = trimmed.match(/^(turn\s+(?:on|off))\s+([a-z0-9_]+\.[a-z0-9_]+)$/i)
  if (natural) {
    const action = natural[1].toLowerCase()
    const entity = natural[2]
    const service = `${entity.split(".")[0]}.${action === "turn on" ? "turn_on" : "turn_off"}`
    return `Turn ${action === "turn on" ? "on" : "off"} \`${entity}\` in Home Assistant now: run \`ha-api quick-call ${service} ${entity}\` (or call the service through \`ha_api\`), then report the result in one short line.`
  }

  const m = trimmed.match(/^\/([a-z][a-z0-9_-]*)(?:\s+([\s\S]*))?$/i)
  if (!m) return text
  let cmd = m[1].toLowerCase()
  let args = (m[2] || "").trim()
  if (cmd === "ha") {
    const parts = args.match(/^([a-z][a-z0-9_-]*)(?:\s+([\s\S]*))?$/i)
    if (!parts) return text
    cmd = parts[1].toLowerCase()
    args = (parts[2] || "").trim()
  }

  if (cmd === "toggle") {
    if (!/^[a-z0-9_]+\.[a-z0-9_]+$/i.test(args)) return text
    return `Toggle \`${args}\` in Home Assistant now: run \`ha-api toggle ${args}\`, then report the result in one short line.`
  }
  if (cmd === "reload") {
    const target = (args || "all").toLowerCase()
    if (!/^(automations|scripts|scenes|groups|themes|helpers|all)$/.test(target)) return text
    return `Reload Home Assistant \`${target}\` configuration now: run \`ha-api reload ${target}\` and report the result briefly.`
  }
  if (cmd === "status") {
    if (args && !/^[a-z0-9_.]+$/i.test(args)) return text
    return `Show current Home Assistant entity states${args ? ` matching \`${args}\`` : ""}: run \`ha-api states --compact${args ? ` ${args}` : ""}\` and summarize the most relevant entities compactly.`
  }
  if (cmd === "debug") {
    if (!/^[a-z0-9_]+$/i.test(args)) return text
    return `Find recent Home Assistant errors for \`${args}\`: run \`ha-api logs --tail 40\`, filter for \`${args}\`, then explain the likely cause and suggest a fix.`
  }
  return text
}

async function registerTools(ctx: any): Promise<void> {
  if (!env("SUPERVISOR_TOKEN")) return

  await ctx.tool.transform((editor: any) => {
    editor.add({
      name: "ha_api",
      description:
        "Call the Home Assistant Core REST API through the Supervisor. GET is allowed on any /api/... path; POST only on /api/services/<domain>/<service> and /api/states/<entity_id>.",
      input: {
        type: "object",
        properties: {
          method: { type: "string", enum: ["GET", "POST"], description: "HTTP method" },
          path: { type: "string", description: "API path starting with /api/, e.g. /api/states" },
          body: { type: "object", description: "JSON body for POST calls", additionalProperties: true },
        },
        required: ["method", "path"],
        additionalProperties: false,
      },
      options: { codemode: false },
      execute: async (input: any, context: any) => {
        const token = env("SUPERVISOR_TOKEN")
        if (!token) return { content: "Error: SUPERVISOR_TOKEN is not configured." }
        const method = String(input?.method || "GET").toUpperCase()
        const apiPath = String(input?.path || "").trim()
        if (method !== "GET" && method !== "POST") return { content: "Error: only GET and POST are supported." }
        if (
          !apiPath.startsWith("/api/") ||
          apiPath.includes("..") ||
          apiPath.includes("\\") ||
          !/^\/api\/[A-Za-z0-9_./?=&%-]+$/.test(apiPath)
        ) {
          return { content: "Error: path must start with /api/ and contain no '..' or unsafe characters." }
        }
        if (method === "POST") {
          const okService = /^\/api\/services\/[A-Za-z0-9_]+\/[A-Za-z0-9_]+$/.test(apiPath)
          const okState = /^\/api\/states\/[A-Za-z0-9_]+\.[A-Za-z0-9_]+$/.test(apiPath)
          if (!okService && !okState) {
            return {
              content:
                "Error: POST is only allowed on /api/services/<domain>/<service> and /api/states/<entity_id>.",
            }
          }
        }
        const resource = `${method} ${apiPath}`
        await ctx.permission.assert({
          sessionID: context.sessionID,
          agent: context.agent,
          source: { type: "tool", messageID: context.messageID, id: context.id },
          action: "ha_api",
          resources: [resource],
          save: [resource],
        })
        const headers: Record<string, string> = {
          Authorization: `Bearer ${token}`,
          Accept: "application/json",
        }
        const init: any = { method, headers, signal: context?.signal }
        if (method === "POST") {
          headers["Content-Type"] = "application/json"
          init.body = typeof input?.body === "string" ? input.body : JSON.stringify(input?.body ?? {})
        }
        try {
          const resp = await fetch(`http://supervisor/core${apiPath}`, init)
          const text = await resp.text()
          const body = text.length > 12000 ? `${text.slice(0, 12000)}\n...(truncated)` : text
          if (!resp.ok) return { content: `HTTP ${resp.status}: ${body || "(empty)"}` }
          return { content: body || "(empty response)" }
        } catch (e) {
          return { content: `Error: Home Assistant API request failed: ${errMsg(e)}` }
        }
      },
    })

    editor.add({
      name: "ha_supervisor",
      description:
        "Inspect or control Home Assistant add-ons (list, info, logs, restart) and list backups through the Supervisor API.",
      input: {
        type: "object",
        properties: {
          action: { type: "string", enum: ["list", "info", "logs", "restart", "backups"] },
          addon: { type: "string", description: "Add-on slug for info/logs/restart" },
          lines: { type: "number", description: "Log lines to return (default 100, max 200)" },
        },
        required: ["action"],
        additionalProperties: false,
      },
      options: { codemode: false },
      execute: async (input: any, context: any) => {
        const token = env("SUPERVISOR_TOKEN")
        if (!token) return { content: "Error: SUPERVISOR_TOKEN is not configured." }
        const action = String(input?.action || "").toLowerCase()
        const addon = String(input?.addon || "").trim().toLowerCase()
        if (!["list", "info", "logs", "restart", "backups"].includes(action)) {
          return { content: "Error: action must be list, info, logs, restart or backups." }
        }
        if (["info", "logs", "restart"].includes(action)) {
          if (
            !/^[a-z0-9][a-z0-9_-]{0,127}$/.test(addon) ||
            addon === "self" ||
            addon === "opencode_mobile" ||
            addon === "antigravity_mobile" ||
            addon.endsWith("_opencode_mobile") ||
            addon.endsWith("_antigravity_mobile")
          ) {
            return { content: "Error: a valid add-on slug is required (and not this add-on)." }
          }
        }
        const resource = addon ? `${action} ${addon}` : action
        await ctx.permission.assert({
          sessionID: context.sessionID,
          agent: context.agent,
          source: { type: "tool", messageID: context.messageID, id: context.id },
          action: "ha_supervisor",
          resources: [resource],
          save: [resource],
        })
        const headers = { Authorization: `Bearer ${token}`, Accept: "application/json" }
        let url = "http://supervisor/addons"
        let method = "GET"
        if (action === "info") url = `http://supervisor/addons/${addon}/info`
        else if (action === "logs") url = `http://supervisor/addons/${addon}/logs`
        else if (action === "restart") {
          url = `http://supervisor/addons/${addon}/restart`
          method = "POST"
        } else if (action === "backups") url = "http://supervisor/backups"
        try {
          const resp = await fetch(url, { method, headers, signal: context?.signal })
          const text = await resp.text()
          if (!resp.ok) return { content: `HTTP ${resp.status}: ${text.slice(0, 4000)}` }
          if (action === "logs") {
            const want = Math.min(Math.max(Number(input?.lines) || 100, 1), 200)
            const redacted = text
              .replace(/(bearer\s+)[A-Za-z0-9._~+/=-]+/gi, "$1[REDACTED]")
              .replace(/\/private_[A-Za-z0-9_-]{8,}/g, "/private_[REDACTED]")
            const lines = redacted.split("\n")
            return { content: lines.slice(-want).join("\n").slice(0, 12000) }
          }
          return { content: text.length > 12000 ? `${text.slice(0, 12000)}\n...(truncated)` : text || "(empty response)" }
        } catch (e) {
          return { content: `Error: Supervisor API request failed: ${errMsg(e)}` }
        }
      },
    })
  })
}

async function registerCommands(ctx: any): Promise<void> {
  const defs = [
    {
      name: "ha-status",
      description: "Home Assistant status snapshot (entities, unavailable devices, recent errors)",
      prompt:
        "Give a concise Home Assistant status snapshot for a phone screen: Core version, entity count and unavailable/unknown entities, and any recent errors. Use `ha-api states --compact`, `ha-api logs --tail 30 --level error`, or the `ha_api` tool. Keep it short.",
    },
    {
      name: "ha-errors",
      description: "Inspect recent Home Assistant error logs and explain fixes",
      prompt:
        "Inspect recent Home Assistant errors: run `ha-api logs --tail 50 --level error` (or `ha_api` GET /api/error_log), group the most important errors, explain the likely cause, and suggest concrete fixes. Do not dump raw unfiltered logs.",
    },
    {
      name: "ha-validate",
      description: "Validate the Home Assistant configuration",
      prompt:
        "Validate the Home Assistant configuration now: run `ha-api check` and, if needed, `ha core check` (or `ha_api` POST /api/config/core/check_config). Fix YAML/JSON syntax or configuration errors you find and report the result.",
    },
    {
      name: "ha-reload",
      description: "Hot-reload Home Assistant configuration without restarting Core",
      prompt:
        "Reload Home Assistant configuration without restarting Core: run `ha-api reload all` (or the requested target: automations, scripts, scenes, groups, themes, helpers, all) and report the result briefly.",
    },
    {
      name: "ha-backup",
      description: "Create a full Home Assistant backup",
      prompt:
        'Create a Home Assistant backup now: run `ha backups new --name "opencode-mobile-<timestamp>"` through the shell (confirm the name with the user if they gave one). Report the backup slug/name and result.',
    },
  ]
  await ctx.command.transform((editor: any) => {
    for (const def of defs) {
      editor.add({
        name: def.name,
        description: def.description,
        execute: async ({ sessionID, prompt, delivery }: any) => {
          const args = String(prompt?.text ?? "").trim()
          const text = args ? `${def.prompt}\n\nRequested target: ${args}` : def.prompt
          await ctx.session.prompt({ ...prompt, sessionID, text, delivery })
        },
      })
    }
  })
}

export default Plugin.define({
  id: "ha-harness",
  async setup(ctx) {
    try {
      await ctx.tool.hook("execute.before", (event: any) => {
        try {
          const tool = String(event?.tool || "")
          if (!EDIT_TOOLS.has(tool)) return
          for (const raw of toolTargets(event?.input)) {
            const file = resolveInHa(raw)
            if (!file || isNeverBackedUp(file)) continue
            if (!isYaml(file) && !isJson(file)) continue
            if (autoBackup()) backupFile(file)
          }
        } catch (e) {
          console.error(`[ha-harness] execute.before failed: ${errMsg(e)}`)
        }
      })
    } catch (e) {
      console.error(`[ha-harness] could not register execute.before: ${errMsg(e)}`)
    }

    try {
      await ctx.tool.hook("execute.after", (event: any) => {
        try {
          const tool = String(event?.tool || "")
          if (!EDIT_TOOLS.has(tool)) return
          if (event?.status === "error") {
            console.error(`[ha-harness] ${tool} failed: ${event?.error?.message ?? "unknown error"}`)
            return
          }
          if (event?.status !== "completed") return
          const errors: string[] = []
          let sawHaYaml = false
          for (const raw of toolTargets(event?.input)) {
            const file = resolveInHa(raw)
            if (!file || (!isYaml(file) && !isJson(file))) continue
            if (!fs.existsSync(file)) continue
            if (isYaml(file)) sawHaYaml = true
            const problem = validateFile(file)
            if (problem) errors.push(`${file}: ${problem}`)
          }
          if (env("HA_POST_EDIT_HACHECK", "false") === "true" && sawHaYaml) {
            const check = runQuiet("ha", ["core", "check"], 30000)
            if (!check.missing && check.status !== 0) {
              errors.push(`ha core check failed: ${(check.output || "validation failed").slice(0, 2000)}`)
            }
          }
          if (!errors.length) return
          const message = `Post-edit validation found problems in files you just edited. Fix them before finishing:\n${errors.join("\n")}`
          const result = event.result && typeof event.result === "object" ? event.result : {}
          const prev = (result as any).content
          const content = Array.isArray(prev)
            ? [...prev, { type: "text", text: message }]
            : typeof prev === "string" && prev
              ? [
                  { type: "text", text: prev },
                  { type: "text", text: message },
                ]
              : [{ type: "text", text: message }]
          event.result = { ...result, content, metadata: { ...((result as any).metadata ?? {}), ha_validation_failed: true } }
        } catch (e) {
          console.error(`[ha-harness] execute.after failed: ${errMsg(e)}`)
        }
      })
    } catch (e) {
      console.error(`[ha-harness] could not register execute.after: ${errMsg(e)}`)
    }

    try {
      await ctx.permission.hook("evaluate", (event: any) => {
        try {
          if (!event || event.effect === "deny") return
          const action = String(event.action || "")
          const resources: string[] = Array.isArray(event.resources) ? event.resources.map(String) : []
          for (const res of resources) {
            if (!res || res === "*" || res.includes("://")) continue
            const real = resolveReal(res)
            if (!real) continue
            if (action === "read") {
              if (path.basename(real) === "secrets.yaml" || path.basename(real) === "secrets.yml") {
                escalate(event, `Confirm before reading secrets.yaml (${real}).`)
                return
              }
              if (storageRel(real) !== null) {
                escalate(event, `Confirm before reading Home Assistant internal storage (${real}).`)
                return
              }
            }
            if ((action === "edit" || action === "write") && isCoreRegistry(real)) {
              escalate(
                event,
                `Modifying internal Home Assistant registry (${real}) while Core is running can corrupt state. Please confirm.`,
              )
              return
            }
          }
        } catch (e) {
          console.error(`[ha-harness] permission evaluate failed: ${errMsg(e)}`)
        }
      })
    } catch (e) {
      console.error(`[ha-harness] could not register permission.evaluate: ${errMsg(e)}`)
    }

    try {
      await registerTools(ctx)
    } catch (e) {
      console.error(`[ha-harness] could not register HA tools: ${errMsg(e)}`)
    }

    try {
      await registerCommands(ctx)
    } catch (e) {
      console.error(`[ha-harness] could not register HA commands: ${errMsg(e)}`)
    }

    try {
      await ctx.session.hook("prompt", (event: any) => {
        try {
          const text = String(event?.prompt?.text ?? "")
          const expanded = expandShortcut(text)
          if (expanded !== text) event.prompt.text = expanded
        } catch (e) {
          console.error(`[ha-harness] prompt hook failed: ${errMsg(e)}`)
        }
      })
    } catch (e) {
      console.error(`[ha-harness] could not register session.prompt hook: ${errMsg(e)}`)
    }
  },
})
