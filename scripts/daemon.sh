#!/bin/bash
# HunterXJob Daemon Management Script
# 
# Usage:
#   ./daemon.sh install    # Install launchd service
#   ./daemon.sh start      # Start the daemon
#   ./daemon.sh stop       # Stop the daemon
#   ./daemon.sh restart    # Restart the daemon
#   ./daemon.sh status     # Check daemon status
#   ./daemon.sh logs       # View daemon logs
#   ./daemon.sh backup     # Run manual database backup

set -euo pipefail

# Configuration
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="${PROJECT_DIR}/backend"
VENV_DIR="${BACKEND_DIR}/.venv"
PLIST_NAME="com.hunterxjob.daemon"
PLIST_PATH="${HOME}/Library/LaunchAgents/${PLIST_NAME}.plist"
LOG_DIR="${PROJECT_DIR}/logs"
PID_FILE="${LOG_DIR}/hunterxjob.pid"
DB_PATH="${BACKEND_DIR}/data/hunterxjob.db"
BACKUP_DIR="${BACKEND_DIR}/data/backups"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

log_info() {
    echo -e "${BLUE}[INFO]${NC} $*"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $*"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $*"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $*"
}

ensure_dirs() {
    mkdir -p "${LOG_DIR}"
    mkdir -p "${BACKUP_DIR}"
}

create_plist() {
    cat > "${PLIST_PATH}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${PLIST_NAME}</string>
    <key>ProgramArguments</key>
    <array>
        <string>${VENV_DIR}/bin/python</string>
        <string>-m</string>
        <string>app.daemon</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${BACKEND_DIR}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
        <key>Crashed</key>
        <true/>
    </dict>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/daemon.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/daemon_error.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin</string>
        <key>PYTHONPATH</key>
        <string>${BACKEND_DIR}</string>
    </dict>
    <key>ThrottleInterval</key>
    <integer>30</integer>
    <key>ProcessType</key>
    <string>Background</string>
    <key>Nice</key>
    <integer>10</integer>
</dict>
</plist>
EOF
    log_info "Created launchd plist at ${PLIST_PATH}"
}

install_daemon() {
    log_info "Installing HunterXJob daemon..."
    ensure_dirs
    create_plist
    launchctl load "${PLIST_PATH}" 2>/dev/null || true
    log_success "Daemon installed. Use 'daemon.sh start' to start it."
}

uninstall_daemon() {
    log_info "Uninstalling HunterXJob daemon..."
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    rm -f "${PLIST_PATH}"
    log_success "Daemon uninstalled."
}

start_daemon() {
    log_info "Starting HunterXJob daemon..."
    ensure_dirs
    if [[ ! -f "${PLIST_PATH}" ]]; then
        create_plist
    fi
    launchctl load "${PLIST_PATH}" 2>/dev/null || true
    launchctl start "${PLIST_NAME}"
    sleep 2
    if check_daemon_running; then
        log_success "Daemon started successfully."
    else
        log_error "Daemon failed to start. Check logs: ${LOG_DIR}/daemon_error.log"
        exit 1
    fi
}

stop_daemon() {
    log_info "Stopping HunterXJob daemon..."
    launchctl stop "${PLIST_NAME}" 2>/dev/null || true
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    log_success "Daemon stopped."
}

restart_daemon() {
    log_info "Restarting HunterXJob daemon..."
    stop_daemon
    sleep 2
    start_daemon
}

check_daemon_running() {
    launchctl list | grep -q "${PLIST_NAME}"
}

status_daemon() {
    if check_daemon_running; then
        log_success "Daemon is RUNNING"
        # Show process info
        local pid
        pid=$(launchctl list | grep "${PLIST_NAME}" | awk '{print $1}')
        if [[ -n "${pid}" && "${pid}" != "-" ]]; then
            echo "  PID: ${pid}"
            echo "  Logs: ${LOG_DIR}/daemon.log"
        fi
    else
        log_warn "Daemon is NOT RUNNING"
    fi
}

logs_daemon() {
    if [[ -f "${LOG_DIR}/daemon.log" ]]; then
        tail -f "${LOG_DIR}/daemon.log"
    else
        log_warn "Log file not found: ${LOG_DIR}/daemon.log"
    fi
}

backup_database() {
    log_info "Backing up database..."
    ensure_dirs
    local timestamp
    timestamp=$(date +"%Y%m%d_%H%M%S")
    local backup_file="${BACKUP_DIR}/hunterxjob_${timestamp}.db"
    
    if [[ -f "${DB_PATH}" ]]; then
        cp "${DB_PATH}" "${backup_file}"
        # Compress
        gzip "${backup_file}"
        log_success "Database backed up to ${backup_file}.gz"
        
        # Keep only last 30 backups
        find "${BACKUP_DIR}" -name "hunterxjob_*.db.gz" -mtime +30 -delete
    else
        log_error "Database not found at ${DB_PATH}"
        exit 1
    fi
}

emergency_stop() {
    log_warn "EMERGENCY STOP - Killing all HunterXJob processes..."
    # Kill the launchd job
    launchctl stop "${PLIST_NAME}" 2>/dev/null || true
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    # Kill any remaining python processes for hunterxjob
    pkill -f "app.daemon" 2>/dev/null || true
    pkill -f "hunterxjob" 2>/dev/null || true
    log_success "Emergency stop complete."
}

show_help() {
    cat <<EOF
HunterXJob Daemon Management

Usage: ./daemon.sh <command>

Commands:
  install       Install launchd service (run once)
  uninstall     Remove launchd service
  start         Start the daemon
  stop          Stop the daemon
  restart       Restart the daemon
  status        Check daemon status
  logs          View daemon logs (follow)
  backup        Run manual database backup
  emergency-stop  Kill all HunterXJob processes immediately

Examples:
  ./daemon.sh install && ./daemon.sh start
  ./daemon.sh status
  ./daemon.sh logs
  ./daemon.sh emergency-stop

Configuration:
  Project dir: ${PROJECT_DIR}
  Backend dir: ${BACKEND_DIR}
  Virtual env: ${VENV_DIR}
  Database:    ${DB_PATH}
  Logs:        ${LOG_DIR}
  Backups:     ${BACKUP_DIR}
  Plist:       ${PLIST_PATH}
EOF
}

# Main
case "${1:-}" in
    install)
        install_daemon
        ;;
    uninstall)
        uninstall_daemon
        ;;
    start)
        start_daemon
        ;;
    stop)
        stop_daemon
        ;;
    restart)
        restart_daemon
        ;;
    status)
        status_daemon
        ;;
    logs)
        logs_daemon
        ;;
    backup)
        backup_database
        ;;
    emergency-stop)
        emergency_stop
        ;;
    *)
        show_help
        exit 1
        ;;
esac