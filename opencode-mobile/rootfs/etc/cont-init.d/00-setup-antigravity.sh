#!/usr/bin/with-contenv bashio
# ==============================================================================
# Home Assistant Add-on: Antigravity Mobile
# Configures persistent /data storage, installs/updates `agy`, and sets up
# the Home Assistant smart-home harness in ~/.gemini/config/
# ==============================================================================

bashio::log.info "Initializing Antigravity Mobile for Home Assistant..."

# 1. Persistent storage on /data
mkdir -p /data/.gemini/config
mkdir -p /data/.gemini/antigravity-cli
mkdir -p /data/.local/bin
mkdir -p /data/backups
chmod 700 /data/backups
mkdir -p /root/.local

if [ ! -L /root/.gemini ]; then
    rm -rf /root/.gemini
    ln -s /data/.gemini /root/.gemini
fi

if [ ! -L /root/.local/bin ]; then
    if [ -d /root/.local/bin ]; then
        cp -rn /root/.local/bin/* /data/.local/bin/ 2>/dev/null || true
        rm -rf /root/.local/bin
    fi
    ln -s /data/.local/bin /root/.local/bin
fi

# Disable nested `sbox` terminal sandbox inside the HA Docker container
# (HA OS AppArmor/seccomp blocks nested user namespaces and causes socket resets)
python3 - <<'PY' || true
import json
import os
from pathlib import Path

cfg_path = Path("/data/.gemini/antigravity-cli/settings.json")
data = {}
if cfg_path.exists():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        data = {}
if data.get("enableTerminalSandbox") is not False:
    data["enableTerminalSandbox"] = False
    tmp_path = cfg_path.with_suffix(".json.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2) + "\n")
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(cfg_path)
elif cfg_path.exists():
    os.chmod(cfg_path, 0o600)
PY

# 2. Install or update Antigravity CLI (`agy`) safely
install_agy_safely() {
    local installer
    installer=$(mktemp /tmp/agy-install.XXXXXX.sh)
    if curl -fsSL --connect-timeout 10 https://antigravity.google/cli/install.sh -o "${installer}" \
        && timeout 60 bash "${installer}" </dev/null >/dev/null 2>&1; then
        rm -f "${installer}"
        return 0
    fi
    rm -f "${installer}"
    return 1
}

AGY_AUTO_UPDATE=$(bashio::config 'agy_auto_update')
if [ ! -x "/root/.local/bin/agy" ] && ! command -v agy >/dev/null 2>&1; then
    bashio::log.info "Installing Google Antigravity CLI (agy)..."
    if install_agy_safely; then
        bashio::log.info "Antigravity CLI installed successfully."
    else
        bashio::log.warning "Could not download Antigravity CLI at startup. Open the Terminal tab to install manually."
    fi
elif [ "${AGY_AUTO_UPDATE}" = "true" ]; then
    bashio::log.info "Checking for Antigravity CLI updates in background..."
    (install_agy_safely || true) </dev/null >/dev/null 2>&1 &
fi

# 3. Install Home Assistant Harness into ~/.gemini/config/
mkdir -p /root/.gemini/config/rules /root/.gemini/config/skills /root/.gemini/config/hooks
cp -rf /opt/ha-agy-harness/GEMINI.md /root/.gemini/config/GEMINI.md
cp -rf /opt/ha-agy-harness/rules/* /root/.gemini/config/rules/
cp -rf /opt/ha-agy-harness/skills/* /root/.gemini/config/skills/
cp -rf /opt/ha-agy-harness/hooks/* /root/.gemini/config/hooks/
chmod +x /root/.gemini/config/hooks/*.sh

ENABLE_HOOKS=$(bashio::config 'enable_safety_hooks')
if [ "${ENABLE_HOOKS}" = "true" ]; then
    cp -f /opt/ha-agy-harness/hooks.json /root/.gemini/config/hooks.json
    bashio::log.info "Home Assistant safety & validation hooks enabled."
else
    rm -f /root/.gemini/config/hooks.json
    bashio::log.info "Home Assistant safety hooks disabled."
fi

# 3b. Auto-wire Home Assistant built-in MCP Server (/api/mcp) if enabled & available
ENABLE_HA_MCP=$(bashio::config 'enable_ha_mcp')
if [ -z "${ENABLE_HA_MCP}" ] || [ "${ENABLE_HA_MCP}" = "null" ]; then
    ENABLE_HA_MCP="true"
fi
MCP_STATUS=$(ENABLE_HA_MCP="${ENABLE_HA_MCP}" SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN:-}" python3 - <<'PY' || echo "error"
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

enabled = os.environ.get("ENABLE_HA_MCP", "true").lower() == "true"
token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
mcp_url = "http://supervisor/core/api/mcp"
cfg_path = Path("/data/.gemini/config/mcp_config.json")

data: dict = {}
if cfg_path.exists():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        data = {}

servers = data.get("mcpServers")
if not isinstance(servers, dict):
    servers = {}

def save_cfg() -> None:
    data["mcpServers"] = servers
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".json.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2) + "\n")
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(cfg_path)

if not enabled:
    if "home-assistant" in servers:
        servers.pop("home-assistant", None)
        save_cfg()
    print("disabled")
    raise SystemExit(0)

if not token:
    print("no_token")
    raise SystemExit(0)

payload = json.dumps({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "antigravity-mobile-probe", "version": "1.2.0"},
    },
}).encode("utf-8")

req = urllib.request.Request(
    mcp_url,
    data=payload,
    headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    },
    method="POST",
)

http_status = 0
try:
    with urllib.request.urlopen(req, timeout=4) as resp:
        http_status = getattr(resp, "status", 200)
except urllib.error.HTTPError as exc:
    http_status = exc.code
except Exception:
    http_status = 0

if http_status == 200:
    servers["home-assistant"] = {
        "disabled": False,
        "headers": {"Authorization": f"Bearer {token}"},
        "serverUrl": mcp_url,
    }
    save_cfg()
    print("wired")
elif http_status in (401, 403, 404):
    if "home-assistant" in servers:
        servers.pop("home-assistant", None)
        save_cfg()
    print(f"not_enabled:{http_status}")
else:
    if "home-assistant" in servers and isinstance(servers["home-assistant"], dict):
        servers["home-assistant"]["headers"] = {"Authorization": f"Bearer {token}"}
        servers["home-assistant"]["serverUrl"] = mcp_url
        save_cfg()
        print(f"refreshed_booting:{http_status}")
    else:
        print(f"unreachable:{http_status}")
PY
)
case "${MCP_STATUS}" in
    wired)
        bashio::log.info "Home Assistant MCP server auto-wired (http://supervisor/core/api/mcp)."
        ;;
    disabled)
        bashio::log.info "Home Assistant MCP auto-wiring disabled."
        ;;
    not_enabled:*)
        bashio::log.info "Home Assistant MCP Server integration not detected at /api/mcp (${MCP_STATUS#not_enabled:}); skipping auto-wiring. Enable the built-in 'Model Context Protocol Server' integration in HA to use it."
        ;;
    refreshed_booting:*)
        bashio::log.info "Refreshed Home Assistant MCP token while HA Core is starting (${MCP_STATUS#refreshed_booting:})."
        ;;
    *)
        bashio::log.info "Home Assistant MCP server probe skipped (${MCP_STATUS}); restart after HA Core is ready if using MCP."
        ;;
esac

# 3c. Auto-wire MCP servers for enabled Connected Apps (opt-in via allowed_apps)
if [ -f /opt/antigravity-mobile/app_integrations.py ]; then
    APP_MCP_OUT=$(python3 /opt/antigravity-mobile/app_integrations.py --sync 2>/dev/null || true)
    if [ -n "${APP_MCP_OUT}" ]; then
        while IFS= read -r line; do
            [ -n "${line}" ] && bashio::log.info "Connected app MCP: ${line}"
        done <<< "${APP_MCP_OUT}"
    fi
fi

# 4. Environment configuration shared by web ACP server & fallback terminal
GEMINI_API_KEY_VAL=$(bashio::config 'gemini_api_key')
AUTO_BACKUP_VAL=$(bashio::config 'auto_backup_before_edit')
EXEC_MODE_VAL=$(bashio::config 'execution_mode')
ALLOW_TURBO_VAL=$(bashio::config 'allow_turbo_mode')
WORK_DIR_VAL=$(bashio::config 'working_directory')
TERMINAL_TAB_VAL=$(bashio::config 'enable_terminal_tab')
PER_USER_CHATS_VAL=$(bashio::config 'per_user_chats')
ALLOWED_NON_ADMIN_JSON="[]"
if [ -r /data/options.json ] && command -v jq >/dev/null 2>&1; then
    ALLOWED_NON_ADMIN_JSON=$(jq -c '.allowed_non_admin_users // [] | if type == "array" then [.[] | strings] else [] end' /data/options.json 2>/dev/null || echo "[]")
fi

if [ -d "/homeassistant" ]; then
    if [ ! -e "/config" ]; then
        ln -s /homeassistant /config 2>/dev/null || true
    elif [ -d "/config" ] && [ ! -f "/config/configuration.yaml" ]; then
        rmdir /config 2>/dev/null && ln -s /homeassistant /config 2>/dev/null || true
    fi
    if [ "${WORK_DIR_VAL}" = "/config" ] && [ ! -f "/config/configuration.yaml" ]; then
        WORK_DIR_VAL="/homeassistant"
    fi
fi

(
    umask 077
    {
        echo 'export PATH="/root/.local/bin:/usr/local/bin:${PATH}"'
        printf 'export SUPERVISOR_TOKEN=%q\n' "${SUPERVISOR_TOKEN:-}"
        printf 'export HASSIO_TOKEN=%q\n' "${SUPERVISOR_TOKEN:-}"
        printf 'export HA_AUTO_BACKUP=%q\n' "${AUTO_BACKUP_VAL}"
        printf 'export AGY_DEFAULT_MODE=%q\n' "${EXEC_MODE_VAL}"
        printf 'export AGY_ALLOW_TURBO=%q\n' "${ALLOW_TURBO_VAL:-false}"
        printf 'export AGY_WORK_DIR=%q\n' "${WORK_DIR_VAL}"
        printf 'export AGY_ENABLE_TERMINAL=%q\n' "${TERMINAL_TAB_VAL}"
        printf 'export AGY_PER_USER_CHATS=%q\n' "${PER_USER_CHATS_VAL:-false}"
        printf 'export AGY_ALLOWED_NON_ADMIN_USERS=%q\n' "${ALLOWED_NON_ADMIN_JSON}"
        if [ -n "${GEMINI_API_KEY_VAL}" ] && [ "${GEMINI_API_KEY_VAL}" != "null" ]; then
            printf 'export GEMINI_API_KEY=%q\n' "${GEMINI_API_KEY_VAL}"
        fi
    } > /etc/profile.d/antigravity-ha.sh.tmp
    chmod 600 /etc/profile.d/antigravity-ha.sh.tmp
    mv -f /etc/profile.d/antigravity-ha.sh.tmp /etc/profile.d/antigravity-ha.sh
)

if [ -n "${GEMINI_API_KEY_VAL}" ] && [ "${GEMINI_API_KEY_VAL}" != "null" ]; then
    bashio::log.info "Configured GEMINI_API_KEY from add-on settings."
else
    bashio::log.info "Using interactive Google OAuth credentials stored in /data/.gemini."
fi

bashio::log.info "Antigravity Mobile initialization complete."
