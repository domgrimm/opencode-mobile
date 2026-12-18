# OpenCode Mobile for Home Assistant

A **mobile-first native chat Web UI** for **OpenCode** running directly inside **Home Assistant Ingress** (Companion App & browser), powered by the **`opencode serve` HTTP API** with an optional Terminal tab.

## Highlights
- **Mobile-first native UI** designed for the Home Assistant iOS/Android Companion App & desktop browsers
- **Prebuilt multi-arch GHCR images (`amd64` & `aarch64`)** for fast installation and updates on x86-64, Raspberry Pi, and Home Assistant Green/Yellow
- **Safe defaults & Ingress-only security**: interactive approvals by default (`allow_full_auto: false`), loopback-only `opencode serve`, zero exposed host ports, and generated permission rules and guardrails
- **Provider sign-in** from the built-in Terminal tab (`opencode auth login`), persisted under `/data`
- **Built-in Home Assistant harness**: the `ha`, `ha-api`, `yq`, `jq`, `yamllint`, and `ripgrep` tools plus HA skills; MCP wiring, YAML backups, validation, and guardrails are planned

This add-on is an experimental conversion from Antigravity Mobile. The Phase 1 walking skeleton is the current milestone; features from later phases are marked *planned* in `DOCS.md`.

See the **Documentation** tab after installing for setup instructions, configuration options, and known limitations.
