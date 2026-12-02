"""HunterXJob Autonomous Daemon.

Runs the job search, automation, and email cycles continuously.
Designed to run as a launchd-managed background process on macOS.

Features:
- Persistent job & application queues surviving sleep/reboots
- Configurable polling intervals per source
- Per-platform rate limiting
- Crash recovery with automatic restart (via launchd KeepAlive)
- Daily database backup
- Emergency kill switch via signal handling
- Continues deterministic operations even if AI model unavailable
"""
from __future__ import annotations

import signal
import sys
import time
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# Ensure backend is on path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app import db as db_module
from app.config import get_settings
from app.services.scheduler import (
    job_search_cycle,
    automation_cycle,
    email_check_cycle,
    report_generation_cycle,
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("hunterxjob.daemon")

# Global state
_shutdown_event = threading.Event()
_cycle_lock = threading.Lock()
_last_backup_date: datetime | None = None
_last_cycle_times: dict[str, datetime] = {}


class DaemonConfig:
    """Daemon configuration loaded from settings."""

    def __init__(self):
        settings = get_settings()
        self.job_search_interval = timedelta(minutes=settings.JOB_SEARCH_INTERVAL_MINUTES)
        self.automation_interval = timedelta(minutes=settings.AUTOMATION_INTERVAL_MINUTES)
        self.email_check_interval = timedelta(minutes=settings.EMAIL_CHECK_INTERVAL_MINUTES)
        self.report_interval = timedelta(minutes=settings.REPORT_INTERVAL_MINUTES)
        self.backup_interval = timedelta(days=1)
        self.max_consecutive_failures = 5
        self.failure_backoff = timedelta(minutes=5)


def run_cycle_safely(cycle_name: str, cycle_func, interval: timedelta) -> bool:
    """Run a cycle function with error handling and timing.

    Returns True if cycle ran, False if skipped (not yet time).
    """
    global _last_cycle_times

    now = datetime.utcnow()
    last_run = _last_cycle_times.get(cycle_name)

    if last_run and (now - last_run) < interval:
        return False  # Not time yet

    with _cycle_lock:
        # Double-check after acquiring lock
        last_run = _last_cycle_times.get(cycle_name)
        if last_run and (now - last_run) < interval:
            return False

        logger.info(f"Running {cycle_name}...")
        try:
            result = cycle_func()
            _last_cycle_times[cycle_name] = datetime.utcnow()
            logger.info(f"{cycle_name} completed: {result}")
            return True
        except Exception as e:
            logger.exception(f"{cycle_name} failed: {e}")
            _last_cycle_times[cycle_name] = datetime.utcnow()  # Still update to avoid hammering
            return False


def run_daily_backup() -> bool:
    """Run daily database backup if not already done today."""
    global _last_backup_date

    now = datetime.utcnow()
    today = now.date()

    if _last_backup_date == today:
        return False

    logger.info("Running daily database backup...")
    try:
        settings = get_settings()
        db_path = Path(settings.DATABASE_PATH)
        backup_dir = db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)

        timestamp = now.strftime("%Y%m%d_%H%M%S")
        backup_file = backup_dir / f"hunterxjob_{timestamp}.db"

        import shutil
        shutil.copy2(db_path, backup_file)

        # Compress
        import gzip
        with open(backup_file, "rb") as f_in:
            with gzip.open(f"{backup_file}.gz", "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
        backup_file.unlink()  # Remove uncompressed

        # Clean old backups (keep 30 days)
        cutoff = now - timedelta(days=30)
        for old_backup in backup_dir.glob("hunterxjob_*.db.gz"):
            try:
                # Parse timestamp from filename
                ts_str = old_backup.stem.replace("hunterxjob_", "").replace(".db", "")
                backup_time = datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
                if backup_time < cutoff:
                    old_backup.unlink()
            except Exception:
                pass  # Ignore parse errors

        _last_backup_date = today
        logger.info(f"Daily backup completed: {backup_file}.gz")
        return True
    except Exception as e:
        logger.exception(f"Daily backup failed: {e}")
        return False


def signal_handler(signum: int, frame: Any) -> None:
    """Handle shutdown signals gracefully."""
    logger.info(f"Received signal {signum}, initiating shutdown...")
    _shutdown_event.set()


def main() -> int:
    """Main daemon entry point."""
    logger.info("=" * 60)
    logger.info("HunterXJob Daemon starting")
    logger.info("=" * 60)

    # Register signal handlers
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    # Load configuration
    config = DaemonConfig()
    logger.info(f"Job search interval: {config.job_search_interval}")
    logger.info(f"Automation interval: {config.automation_interval}")
    logger.info(f"Email check interval: {config.email_check_interval}")
    logger.info(f"Report interval: {config.report_interval}")

    # Verify database connection
    try:
        db = db_module.SessionLocal()
        db.execute("SELECT 1")
        db.close()
        logger.info("Database connection verified")
    except Exception as e:
        logger.error(f"Database connection failed: {e}")
        return 1

    # Main loop
    consecutive_failures = 0

    while not _shutdown_event.is_set():
        try:
            any_cycle_ran = False

            # Run cycles
            if run_cycle_safely("job_search", job_search_cycle, config.job_search_interval):
                any_cycle_ran = True

            if run_cycle_safely("automation", automation_cycle, config.automation_interval):
                any_cycle_ran = True

            if run_cycle_safely("email_check", email_check_cycle, config.email_check_interval):
                any_cycle_ran = True

            if run_cycle_safely("report", report_generation_cycle, config.report_interval):
                any_cycle_ran = True

            # Daily backup
            run_daily_backup()

            # Reset failure counter on success
            if any_cycle_ran:
                consecutive_failures = 0

            # Sleep until next check (short interval for responsiveness)
            # Use 30 second base interval
            _shutdown_event.wait(timeout=30)

        except Exception as e:
            consecutive_failures += 1
            logger.exception(f"Daemon loop error (failure {consecutive_failures}): {e}")

            if consecutive_failures >= config.max_consecutive_failures:
                logger.error(f"Too many consecutive failures ({consecutive_failures}), backing off for {config.failure_backoff}")
                _shutdown_event.wait(timeout=config.failure_backoff.total_seconds())
                consecutive_failures = 0  # Reset after backoff
            else:
                _shutdown_event.wait(timeout=config.failure_backoff.total_seconds())

    logger.info("HunterXJob Daemon shutting down gracefully")
    return 0


if __name__ == "__main__":
    sys.exit(main())