#!/usr/bin/env bash
# HunterXJob v2 Daemon Management Script (macOS launchd)
#
# Usage:
#   ./scripts/daemon.sh install         # Install launchd service for v2
#   ./scripts/daemon.sh start           # Start the v2 scheduler daemon
#   ./scripts/daemon.sh stop            # Stop the daemon
#   ./scripts/daemon.sh restart         # Restart the daemon
#   ./scripts/daemon.sh status          # Check daemon status
#   ./scripts/daemon.sh logs            # Tail v2 scheduler logs
#   ./scripts/daemon.sh backup          # Run v2 database backup
#   ./scripts/daemon.sh emergency-stop  # Kill all HunterXJob v2 processes immediately

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
V2_DIR="${PROJECT_DIR}/v2"
VENV_PYTHON="${V2_DIR}/.venv/bin/python"
HUNTERX_BIN="${V2_DIR}/hunterx"
PLIST_NAME="com.hunterxjob.scheduler"
PLIST_SRC="${PROJECT_DIR}/deploy/launchd/hunterxjob.plist"
PLIST_PATH="${HOME}/Library/LaunchAgents/${PLIST_NAME}.plist"
LOG_DIR="${V2_DIR}/logs"
DB_PATH="${V2_DIR}/data/hunterxjob-v2.db"
BACKUP_DIR="${V2_DIR}/data/backups"

log_info()    { echo "[INFO] $*"; }
log_success() { echo "[OK] $*"; }
log_warn()    { echo "[WARN] $*"; }
log_error()   { echo "[ERROR] $*" >&2; }

ensure_dirs() {
    mkdir -p "${LOG_DIR}" "${BACKUP_DIR}" "${HOME}/Library/LaunchAgents"
}

check_v2_env() {
    if [[ ! -x "${VENV_PYTHON}" ]]; then
        log_error "v2 virtualenv not found at ${VENV_PYTHON}"
        exit 1
    fi
}

install_daemon() {
    check_v2_env
    ensure_dirs
    if [[ -f "${PLIST_SRC}" ]]; then
        sed "s|/Users/tyf12/Downloads/HunterXJob|${PROJECT_DIR}|g" "${PLIST_SRC}" > "${PLIST_PATH}"
    else
        cat > "${PLIST_PATH}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${PLIST_NAME}</string>
    <key>ProgramArguments</key>
    <array>
        <string>${HUNTERX_BIN}</string>
        <string>cycle</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${V2_DIR}</string>
    <key>RunAtLoad</key>
    <false/>
    <key>StartInterval</key>
    <integer>1800</integer>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/scheduler.out.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/scheduler.err.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
    <key>ThrottleInterval</key>
    <integer>30</integer>
</dict>
</plist>
EOF
    fi
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    launchctl load "${PLIST_PATH}"
    log_success "Installed ${PLIST_NAME} -> ${PLIST_PATH}"
}

uninstall_daemon() {
    launchctl stop "${PLIST_NAME}" 2>/dev/null || true
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    rm -f "${PLIST_PATH}"
    log_success "Uninstalled ${PLIST_NAME}"
}

start_daemon() {
    check_v2_env
    ensure_dirs
    if [[ ! -f "${PLIST_PATH}" ]]; then
        install_daemon
    fi
    launchctl start "${PLIST_NAME}"
    log_success "Started ${PLIST_NAME} (v2)"
}

stop_daemon() {
    launchctl stop "${PLIST_NAME}" 2>/dev/null || true
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    log_success "Stopped ${PLIST_NAME}"
}

status_daemon() {
    if launchctl list | grep -q "${PLIST_NAME}"; then
        log_success "${PLIST_NAME} is LOADED"
        launchctl list | grep "${PLIST_NAME}"
    else
        log_warn "${PLIST_NAME} is NOT LOADED"
    fi
}

logs_daemon() {
    ensure_dirs
    touch "${LOG_DIR}/scheduler.out.log" "${LOG_DIR}/scheduler.err.log"
    tail -f "${LOG_DIR}/scheduler.out.log" "${LOG_DIR}/scheduler.err.log"
}

backup_database() {
    check_v2_env
    ensure_dirs
    (cd "${V2_DIR}" && "${VENV_PYTHON}" -m app.cli backup --dir "${BACKUP_DIR}")
}

emergency_stop() {
    log_warn "EMERGENCY STOP - Stopping launchd and killing HunterXJob v2 processes..."
    launchctl stop "${PLIST_NAME}" 2>/dev/null || true
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    pkill -f "app.cli autonomous-run" 2>/dev/null || true
    pkill -f "app.cli cycle" 2>/dev/null || true
    log_success "Emergency stop complete."
}

case "${1:-help}" in
    install)        install_daemon ;;
    uninstall)      uninstall_daemon ;;
    start)          start_daemon ;;
    stop)           stop_daemon ;;
    restart)        stop_daemon; sleep 1; start_daemon ;;
    status)         status_daemon ;;
    logs)           logs_daemon ;;
    backup)         backup_database ;;
    emergency-stop) emergency_stop ;;
    *)
        echo "Usage: $0 {install|uninstall|start|stop|restart|status|logs|backup|emergency-stop}"
        echo "  v2 dir: ${V2_DIR}"
        echo "  db:     ${DB_PATH}"
        exit 1
        ;;
esac
