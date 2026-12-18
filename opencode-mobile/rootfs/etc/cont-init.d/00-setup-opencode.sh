#!/usr/bin/with-contenv bashio
# ==============================================================================
# Home Assistant Add-on: OpenCode Mobile
# Configures persistent /data storage, installs the HA harness + plugin,
# generates OpenCode's config, probes HA MCP, and writes the shared env file.
# ==============================================================================

bashio::log.info "Initializing OpenCode Mobile for Home Assistant..."

OPTIONS_FILE="/data/options.json"

opt_raw() {
    if [ -r "${OPTIONS_FILE}" ] && command -v jq >/dev/null 2>&1; then
        jq -r --arg k "$1" '
            if type == "object" and (.[$k] != null) and ((.[$k] | type) != "array") and ((.[$k] | type) != "object")
            then .[$k] | tostring else "" end
        ' "${OPTIONS_FILE}" 2>/dev/null || true
    fi
}

opt_str() {
    local value
    value=$(opt_raw "$1")
    if [ -z "${value}" ] || [ "${value}" = "null" ]; then
        printf '%s' "$2"
    else
        printf '%s' "${value}"
    fi
}

opt_bool() {
    local value
    value=$(opt_raw "$1")
    case "${value,,}" in
        true|1|yes|on) printf 'true' ;;
        false|0|no|off) printf 'false' ;;
        *) printf '%s' "${2:-false}" ;;
    esac
}

opt_json_array() {
    if [ -r "${OPTIONS_FILE}" ] && command -v jq >/dev/null 2>&1; then
        jq -c --arg k "$1" '
            if type == "object" and (.[$k] | type) == "array" then [.[$k][] | strings] else [] end
        ' "${OPTIONS_FILE}" 2>/dev/null || echo "[]"
    else
        echo "[]"
    fi
}

AUTO_UPDATE=$(opt_bool opencode_auto_update true)
WORK_DIR_VAL=$(opt_str working_directory "/homeassistant")
EXEC_MODE_VAL=$(opt_str execution_mode "default")
ALLOW_FULL_AUTO=$(opt_bool allow_full_auto false)
ENABLE_SAFETY_HOOKS=$(opt_bool enable_safety_hooks true)
AUTO_BACKUP_VAL=$(opt_bool auto_backup_before_edit true)
BACKUP_RETENTION_DAYS=$(opt_str backup_retention_days "14")
if [[ ! "${BACKUP_RETENTION_DAYS}" =~ ^[0-9]+$ ]] || [ "${BACKUP_RETENTION_DAYS}" -lt 1 ]; then
    BACKUP_RETENTION_DAYS=14
fi
HA_MCP_RAW=$(opt_raw ha_mcp)
if [ -n "${HA_MCP_RAW}" ] && [ "${HA_MCP_RAW}" != "null" ]; then
    ENABLE_HA_MCP=$(opt_bool ha_mcp true)
else
    ENABLE_HA_MCP=$(opt_bool enable_ha_mcp true)
fi
HA_POST_EDIT_HACHECK=$(opt_bool ha_post_edit_hacheck false)
TERMINAL_TAB_VAL=$(opt_bool enable_terminal_tab true)
PER_USER_CHATS_VAL=$(opt_bool per_user_chats false)
ALLOWED_NON_ADMIN_JSON=$(opt_json_array allowed_non_admin_users)
ALLOWED_APPS_JSON=$(opt_json_array allowed_apps)

# 1. Persistent storage on /data and symlinks from /root into /data
mkdir -p \
    /data/.config/opencode/ha/skills \
    /data/.config/opencode/plugins \
    /data/.local/share/opencode \
    /data/.cache/opencode \
    /data/.local/state/opencode \
    /data/.local/bin \
    /data/backups
chmod 700 /data/backups

link_persistent() {
    local target="$1" data_dir="$2"
    mkdir -p "${data_dir}" "$(dirname "${target}")"
    if [ ! -L "${target}" ]; then
        if [ -d "${target}" ]; then
            cp -an "${target}"/. "${data_dir}"/ 2>/dev/null || true
            rm -rf "${target}"
        fi
        ln -s "${data_dir}" "${target}"
    fi
}

link_persistent /root/.config/opencode /data/.config/opencode
link_persistent /root/.local/share/opencode /data/.local/share/opencode
link_persistent /root/.cache/opencode /data/.cache/opencode
link_persistent /root/.local/state/opencode /data/.local/state/opencode

if [ ! -L /root/.local/bin ]; then
    if [ -d /root/.local/bin ]; then
        cp -rn /root/.local/bin/* /data/.local/bin/ 2>/dev/null || true
        rm -rf /root/.local/bin
    fi
    ln -s /data/.local/bin /root/.local/bin
fi

# 2. Server password generated once into /data/opencode_password (0600)
PASSWORD_FILE="/data/opencode_password"
if [ ! -s "${PASSWORD_FILE}" ]; then
    PASSWORD_TMP=$(mktemp /data/.opencode_password.XXXXXX)
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 24 2>/dev/null | tr -d '\r\n' > "${PASSWORD_TMP}" || true
    fi
    if [ ! -s "${PASSWORD_TMP}" ]; then
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${PASSWORD_TMP}"
    fi
    chmod 600 "${PASSWORD_TMP}"
    mv -f "${PASSWORD_TMP}" "${PASSWORD_FILE}"
fi
chmod 600 "${PASSWORD_FILE}"
OC_PASSWORD=$(tr -d '\r\n' < "${PASSWORD_FILE}")

# 3. Install harness content and the ha-harness plugin into the OpenCode config dir
HARNESS_SRC=""
for candidate in /opt/opencode-mobile/harness /opt/ha-opencode-harness /opt/opencode-harness; do
    if [ -f "${candidate}/ha/instructions.md" ] && [ -d "${candidate}/ha/skills" ]; then
        HARNESS_SRC="${candidate}"
        break
    fi
done

if [ -n "${HARNESS_SRC}" ]; then
    cp -f "${HARNESS_SRC}/ha/instructions.md" /data/.config/opencode/ha/instructions.md
    mkdir -p /data/.config/opencode/ha/skills
    cp -rf "${HARNESS_SRC}/ha/skills/." /data/.config/opencode/ha/skills/
    chmod +x /data/.config/opencode/ha/skills/ha-diagnostics/scripts/*.sh 2>/dev/null || true
else
    bashio::log.warning "Harness content not found under /opt/opencode-mobile/harness; keeping existing skills/instructions."
fi

PLUGIN_DIR="/data/.config/opencode/plugins/ha-harness"
if [ "${ENABLE_SAFETY_HOOKS}" = "true" ] && [ -n "${HARNESS_SRC}" ] && [ -f "${HARNESS_SRC}/ha-harness/index.ts" ]; then
    mkdir -p "${PLUGIN_DIR}"
    cp -f "${HARNESS_SRC}/ha-harness/index.ts" "${PLUGIN_DIR}/index.ts"
    bashio::log.info "Home Assistant safety & validation plugin enabled."
else
    rm -rf "${PLUGIN_DIR}"
    if [ "${ENABLE_SAFETY_HOOKS}" = "true" ]; then
        bashio::log.warning "ha-harness plugin source not found; safety hooks disabled."
    else
        bashio::log.info "Home Assistant safety hooks disabled."
    fi
fi

# 3b. Keep /config pointing at /homeassistant and fix /config workdir fallback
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

# 4. Generate / merge OpenCode's config from add-on options
if [ -f /opt/opencode-mobile/oc_config.py ]; then
    if OC_STATUS=$(python3 /opt/opencode-mobile/oc_config.py "${OPTIONS_FILE}" /data/.config/opencode/opencode.json 2>&1); then
        bashio::log.info "${OC_STATUS}"
    else
        bashio::log.warning "OpenCode config generation failed: ${OC_STATUS}"
    fi
else
    bashio::log.warning "oc_config.py not found at /opt/opencode-mobile/oc_config.py; keeping existing config."
fi

# 5. Probe Home Assistant's built-in MCP server; skip cleanly when not enabled
MCP_STATUS=$(ENABLE_HA_MCP="${ENABLE_HA_MCP}" SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN:-}" python3 - <<'PY' || echo "error"
import json
import os
import urllib.error
import urllib.request

enabled = os.environ.get("ENABLE_HA_MCP", "true").lower() == "true"
token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
if not enabled:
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
        "clientInfo": {"name": "opencode-mobile-probe", "version": "1.0.0"},
    },
}).encode("utf-8")
req = urllib.request.Request(
    "http://supervisor/core/api/mcp",
    data=payload,
    headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    },
    method="POST",
)
status = 0
try:
    with urllib.request.urlopen(req, timeout=4) as resp:
        status = getattr(resp, "status", 200)
except urllib.error.HTTPError as exc:
    status = exc.code
except Exception:
    status = 0

if status == 200:
    print("wired")
elif status in (401, 403, 404):
    print(f"not_enabled:{status}")
else:
    print(f"unreachable:{status}")
PY
)
case "${MCP_STATUS}" in
    wired)
        bashio::log.info "Home Assistant MCP server auto-wired (http://supervisor/core/api/mcp)."
        ;;
    disabled)
        bashio::log.info "Home Assistant MCP auto-wiring disabled."
        ;;
    no_token)
        bashio::log.warning "No SUPERVISOR_TOKEN; skipping Home Assistant MCP auto-wiring."
        ;;
    not_enabled:*)
        bashio::log.info "Home Assistant MCP Server integration not detected at /api/mcp (${MCP_STATUS#not_enabled:}); skipping auto-wiring. Enable the built-in 'Model Context Protocol Server' integration in HA to use it."
        python3 - <<'PY' 2>/dev/null || true
import sys
sys.path.insert(0, "/opt/opencode-mobile")
try:
    import oc_config
    cfg = oc_config.load_config()
    mcp = cfg.get("mcp")
    servers = mcp.get("servers") if isinstance(mcp, dict) else None
    if isinstance(servers, dict) and "home-assistant" in servers:
        servers.pop("home-assistant", None)
        oc_config.save_config(cfg)
except Exception as exc:
    print(f"warning: could not update MCP entry: {exc}", file=sys.stderr)
PY
        ;;
    *)
        bashio::log.info "Home Assistant MCP server probe skipped (${MCP_STATUS}); restart after HA Core is ready if using MCP."
        ;;
esac

# 5b. Sync MCP servers for enabled Connected Apps (opt-in via allowed_apps)
if [ -f /opt/opencode-mobile/app_integrations.py ]; then
    APP_MCP_OUT=$(python3 /opt/opencode-mobile/app_integrations.py --sync 2>/dev/null || true)
    if [ -n "${APP_MCP_OUT}" ]; then
        while IFS= read -r line; do
            [ -n "${line}" ] && bashio::log.info "Connected app MCP: ${line}"
        done <<< "${APP_MCP_OUT}"
    fi
fi

# 6. Shared environment file for the opencode/web/ttyd services
(
    umask 077
    {
        echo 'export PATH="/root/.local/bin:/usr/local/bin:${PATH}"'
        printf 'export OPENCODE_PASSWORD=%q\n' "${OC_PASSWORD}"
        printf 'export OC_PASSWORD=%q\n' "${OC_PASSWORD}"
        printf 'export SUPERVISOR_TOKEN=%q\n' "${SUPERVISOR_TOKEN:-}"
        printf 'export HASSIO_TOKEN=%q\n' "${SUPERVISOR_TOKEN:-}"
        printf 'export OC_WORK_DIR=%q\n' "${WORK_DIR_VAL}"
        printf 'export HA_AUTO_BACKUP=%q\n' "${AUTO_BACKUP_VAL}"
        printf 'export HA_BACKUP_RETENTION_DAYS=%q\n' "${BACKUP_RETENTION_DAYS}"
        printf 'export HA_BACKUP_ROOT=%q\n' "/data/backups"
        printf 'export HA_POST_EDIT_HACHECK=%q\n' "${HA_POST_EDIT_HACHECK}"
        printf 'export ENABLE_HA_MCP=%q\n' "${ENABLE_HA_MCP}"
        printf 'export OC_ENABLE_TERMINAL=%q\n' "${TERMINAL_TAB_VAL}"
        printf 'export OC_PER_USER_CHATS=%q\n' "${PER_USER_CHATS_VAL}"
        printf 'export OC_ALLOWED_NON_ADMIN_USERS=%q\n' "${ALLOWED_NON_ADMIN_JSON}"
        printf 'export OC_ALLOWED_APPS=%q\n' "${ALLOWED_APPS_JSON}"
    } > /etc/profile.d/opencode-ha.sh.tmp
    chmod 600 /etc/profile.d/opencode-ha.sh.tmp
    mv -f /etc/profile.d/opencode-ha.sh.tmp /etc/profile.d/opencode-ha.sh
)

# 7. Warm the entity cache and keep it refreshed in the background
HA_CACHE_FILE="/tmp/ha_entity_cache.tsv"
if [ -n "${SUPERVISOR_TOKEN:-}" ]; then
    curl -fsSL -m 4 -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" http://supervisor/core/api/states 2>/dev/null \
        | jq -r '.[] | "\(.entity_id)\t\(.state)\t\(.attributes.friendly_name // "")"' > "${HA_CACHE_FILE}.tmp" 2>/dev/null \
        && mv -f "${HA_CACHE_FILE}.tmp" "${HA_CACHE_FILE}" 2>/dev/null || rm -f "${HA_CACHE_FILE}.tmp" 2>/dev/null || true
    (
        while sleep 120; do
            curl -fsSL -m 4 -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" http://supervisor/core/api/states 2>/dev/null \
                | jq -r '.[] | "\(.entity_id)\t\(.state)\t\(.attributes.friendly_name // "")"' > "${HA_CACHE_FILE}.tmp" 2>/dev/null \
                && mv -f "${HA_CACHE_FILE}.tmp" "${HA_CACHE_FILE}" 2>/dev/null || true
        done
    ) </dev/null >/dev/null 2>&1 &
fi

# 8. Check for an OpenCode update in the background (non-fatal)
if [ "${AUTO_UPDATE}" = "true" ] && command -v opencode >/dev/null 2>&1; then
    bashio::log.info "Checking for OpenCode updates in background..."
    (timeout 60 opencode upgrade || true) </dev/null >/dev/null 2>&1 &
fi

bashio::log.info "OpenCode Mobile initialization complete."
