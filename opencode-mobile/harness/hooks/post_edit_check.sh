#!/usr/bin/env bash
# ==============================================================================
# post_edit_check.sh — Antigravity PostToolUse Hook
# Validates edited Home Assistant YAML/JSON files and queues failures for
# post_edit_report.sh, which shows them to the agent on its next step.
# PostToolUse must always print `{}` and exit 0: a failing hook replaces the
# tool result with a hook error.
# ==============================================================================

PAYLOAD=$(cat 2>/dev/null || true)
TARGET_PATH=$(printf '%s' "${PAYLOAD}" | jq -r '.toolCall.args.Path // .toolCall.args.TargetFile // empty' 2>/dev/null || true)

if [ -z "${TARGET_PATH}" ]; then
    echo '{}'
    exit 0
fi

RESOLVED_PATH=$(realpath -m "${TARGET_PATH}" 2>/dev/null || echo "${TARGET_PATH}")
STATE_FILE="${HA_POST_EDIT_STATE:-/tmp/agy-post-edit-checks.jsonl}"

if [ -f "${RESOLVED_PATH}" ]; then
    ERROR=""
    case "${RESOLVED_PATH}" in
        *.yaml|*.yml)
            ERROR=$(python3 - "${RESOLVED_PATH}" <<'PY' 2>&1
import sys
import yaml

class _HALoader(yaml.SafeLoader):
    pass

# Home Assistant YAML uses custom tags (!secret, !include, !env_var, ...) that are valid
_HALoader.add_multi_constructor("!", lambda loader, suffix, node: None)

try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        yaml.load(fh, Loader=_HALoader)
except Exception as exc:
    print(f"{type(exc).__name__}: {exc}")
PY
)
            ;;
        *.json)
            ERROR=$(jq empty "${RESOLVED_PATH}" 2>&1 || true)
            ;;
    esac
    if [ -n "${ERROR}" ]; then
        jq -cn --arg path "${RESOLVED_PATH}" --arg error "${ERROR}" \
            '{path: $path, error: $error}' >> "${STATE_FILE}" 2>/dev/null || true
    fi
fi

echo '{}'
exit 0
