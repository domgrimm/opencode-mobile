# OpenCode HA for Home Assistant

A **mobile-first AI coding & smart-home agent** for **OpenCode** running directly inside **Home Assistant Ingress** (Companion App & browser), powered by the **`opencode serve` HTTP API** with an optional Terminal tab.

## Highlights
- **Mobile-first native UI** designed for the Home Assistant iOS/Android Companion App & desktop browsers
- **Prebuilt multi-arch GHCR images (`amd64` & `aarch64`)** for fast installation and updates on x86-64, Raspberry Pi, and Home Assistant Green/Yellow
- **Safe defaults & Ingress-only security**: interactive approvals by default (`allow_full_auto: false`), loopback-only `opencode serve`, zero exposed host ports, and generated permission rules and guardrails
- **Provider sign-in** from the app (API key or OAuth) or the built-in Terminal tab (`opencode auth login`), persisted under `/data`
- **Built-in Home Assistant harness**: the `ha`, `ha-api`, `yq`, `jq`, `yamllint`, and `ripgrep` tools plus HA skills, MCP wiring, YAML backups, validation, and guardrails
- **Smart-home & automation features**: scheduled prompts, a Home Assistant events webhook, a nightly health report, a home status panel, zero-token diagnostics, backups, custom OpenAI-compatible providers, and per-chat rules

See the **Documentation** tab after installing for setup instructions, configuration options, and known limitations.
