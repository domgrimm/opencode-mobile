# Antigravity Mobile for Home Assistant

A **mobile-first native chat Web UI** for Google Antigravity (`agy`) running directly inside **Home Assistant Ingress** (Companion App & browser), powered by the **Agent Client Protocol (`agy acp`)** with a built-in Home Assistant smart-home harness and an optional fallback Terminal tab.

## Highlights
- **Mobile-first native UI** designed for the Home Assistant iOS/Android Companion App & desktop browsers
- **Prebuilt multi-arch GHCR images (`amd64` & `aarch64`)** for fast installation and updates on x86-64, Raspberry Pi, and Home Assistant Green/Yellow
- **Safe defaults & Ingress-only security**: interactive approvals by default (`allow_turbo_mode: false`), zero exposed host ports, automatic pre-edit YAML backups, and secrets/internal-DB guardrails
- **One-tap Google OAuth sign-in** (or `GEMINI_API_KEY`) persisted in `/data`
- **Live streaming** with Markdown, tables, copyable code blocks, `file://` path badges, inline file diffs, collapsible reasoning, grouped multi-step operations, live **Steps** checklist cards, and background-activity pills
- **Non-blocking multi-session drawer** — search, **Pin**, **Rename**, switch chats without cancelling active runs (`Working` / `Needs input` / `Ready` badges), queue follow-ups mid-turn, paginate large threads, and delete conversations
- **Slash command menus** including native **`/usage`** quota tracking, `/model`, `/mode`, `/mcp`, `/plugins`, and Home Assistant shortcuts
- **Built-in Home Assistant harness** (auto-wired HA MCP Server `/api/mcp`, `ha`, `ha-api`, automatic YAML backups, and safety guardrails)

See the **Documentation** tab after installing for setup instructions, configuration options, and known limitations.
