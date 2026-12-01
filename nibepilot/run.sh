#!/usr/bin/env sh
set -e

export NIBEPILOT_DATA_DIR="${NIBEPILOT_DATA_DIR:-/data}"
export NIBEPILOT_PORT="${NIBEPILOT_PORT:-8099}"

if [ -f "/data/options.json" ] && [ -z "${NIBEPILOT_LOG_LEVEL:-}" ]; then
  NIBEPILOT_LOG_LEVEL="$(python3 -c 'import json; print(json.load(open("/data/options.json")).get("log_level", "info"))' 2>/dev/null || echo "info")"
  export NIBEPILOT_LOG_LEVEL
fi

mkdir -p "${NIBEPILOT_DATA_DIR}"

echo "[NibePilot] Starting NibePilot on port ${NIBEPILOT_PORT} (data: ${NIBEPILOT_DATA_DIR}, log_level: ${NIBEPILOT_LOG_LEVEL:-info})..."
exec python3 -m backend.main
