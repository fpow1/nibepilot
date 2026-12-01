#!/usr/bin/env sh
set -e

# Load Home Assistant s6-overlay environment variables (SUPERVISOR_TOKEN, TZ, etc.)
for envdir in /run/s6/container_environment /var/run/s6/container_environment; do
  if [ -d "${envdir}" ]; then
    for var in SUPERVISOR_TOKEN HASSIO_TOKEN TZ; do
      if [ -f "${envdir}/${var}" ] && [ -z "$(eval echo \"\${${var}:-}\")" ]; then
        val="$(cat "${envdir}/${var}" 2>/dev/null || true)"
        if [ -n "${val}" ]; then
          export "${var}=${val}"
        fi
      fi
    done
  fi
done

export NIBEPILOT_DATA_DIR="${NIBEPILOT_DATA_DIR:-/data}"
export NIBEPILOT_PORT="${NIBEPILOT_PORT:-8099}"

if [ -f "/data/options.json" ] && [ -z "${NIBEPILOT_LOG_LEVEL:-}" ]; then
  NIBEPILOT_LOG_LEVEL="$(python3 -c 'import json; print(json.load(open("/data/options.json")).get("log_level", "info"))' 2>/dev/null || echo "info")"
  export NIBEPILOT_LOG_LEVEL
fi

mkdir -p "${NIBEPILOT_DATA_DIR}"

if [ -n "${SUPERVISOR_TOKEN:-}" ] || [ -n "${HASSIO_TOKEN:-}" ]; then
  echo "[NibePilot] Starting NibePilot on port ${NIBEPILOT_PORT} (HA Supervisor API detected, data: ${NIBEPILOT_DATA_DIR})..."
else
  echo "[NibePilot] Starting NibePilot on port ${NIBEPILOT_PORT} (Demo simulator mode - no SUPERVISOR_TOKEN, data: ${NIBEPILOT_DATA_DIR})..."
fi
exec python3 -m backend.main
