#!/usr/bin/with-contenv bashio

# Set bashio log level first — bashio defaults to DEBUG, so all subsequent
# bashio::config calls would emit verbose API debug lines without this.
LOG_LEVEL=$(bashio::config 'log_level' || echo 'info')
bashio::log.level "${LOG_LEVEL}"

bashio::log.info "Starting ZSDIS Diportal Client v$(bashio::addon.version)..."

# Export environment variables for Python
export LOG_LEVEL="${LOG_LEVEL}"
export SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN}"
export CONFIG_PATH="/data/options.json"

cd /app && exec python3 /app/main.py
