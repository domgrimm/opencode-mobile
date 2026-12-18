# OpenCode contract test

Runs `opencode serve` against a local OpenAI-compatible stub provider and checks the
HTTP/SSE shapes the bridge relies on. It needs no real API key, no Python packages and no
npm packages.

## Requirements

- Python 3.11+
- Node.js 20+
- An OpenCode binary (the test does nothing when `OPENCODE_BIN` is unset)

## Run locally

Download the Linux x64 binary (or use any OpenCode binary you already have):

```bash
mkdir -p /tmp/opencode/contract
curl -fsSL https://opencode.ai/update/api/latest/cli/opencode/opencode-linux-x64.tar.gz \
  | tar -xz -C /tmp/opencode/contract
```

Run from the repository root:

```bash
OPENCODE_BIN=/tmp/opencode/contract/opencode python3 tests/contract/contract_test.py
```

The runner starts the stub and `opencode serve` on free localhost ports, uses a scratch
config directory, an in-memory database and a random test password, then stops both
processes on exit. It prints `SKIP` and exits 0 when `OPENCODE_BIN` is unset, and exits 1
when a contract check fails (server log tails are printed on failure).

The stub (`stub_provider.mjs`) serves `GET /v1/models` and streams
`POST /v1/chat/completions`. It picks its behavior from the last user message:

- `READ <path>`: call the `read` tool on that path
- `SHELL <command>`: call the `shell` tool with that command
- `SLOW`: stream a slow reply for interrupt/queue tests
- anything else: a plain text reply
