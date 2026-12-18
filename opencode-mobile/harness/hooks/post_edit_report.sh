#!/usr/bin/env bash
# ==============================================================================
# post_edit_report.sh — Antigravity PreInvocation Hook
# Injects queued post-edit validation failures into the next model step so the
# agent sees broken YAML/JSON and can fix it.
# ==============================================================================

cat >/dev/null || true

STATE_FILE="${HA_POST_EDIT_STATE:-/tmp/agy-post-edit-checks.jsonl}"
if [ ! -s "${STATE_FILE}" ]; then
    echo '{"terminationBehavior": ""}'
    exit 0
fi

CLAIMED="${STATE_FILE}.$$"
if ! mv -f "${STATE_FILE}" "${CLAIMED}" 2>/dev/null; then
    echo '{"terminationBehavior": ""}'
    exit 0
fi

MESSAGES=$(jq -r '"File \(.path) failed validation:\n\(.error)"' "${CLAIMED}" 2>/dev/null | head -c 6000 || true)
rm -f "${CLAIMED}"

if [ -z "${MESSAGES}" ]; then
    echo '{"terminationBehavior": ""}'
    exit 0
fi

MSG="Post-edit validation found problems in files you just edited. Fix them before finishing:
${MESSAGES}"

jq -n --arg msg "${MSG}" '{
  injectSteps: [
    {
      systemMessage: {
        systemMessage: $msg
      }
    }
  ],
  terminationBehavior: ""
}'
