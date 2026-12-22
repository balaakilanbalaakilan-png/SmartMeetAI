"""Standalone durable reminder scheduler worker for cron / systemd / cloud worker deployments."""

from __future__ import annotations

import argparse
import logging
import time

from .config import load_settings
from .db import init_db
from .scheduler import cleanup_old_records, process_due_reminders

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("smartmeet.worker")


def main() -> None:
    parser = argparse.ArgumentParser(description="SmartMeet AI reminder scheduler worker")
    parser.add_argument("--once", action="store_true", help="Process due reminders once and exit")
    parser.add_argument("--cleanup", action="store_true", help="Run retention cleanup after tick")
    args = parser.parse_args()

    settings = load_settings()
    init_db(settings.database_path, settings)

    if args.once:
        res = process_due_reminders(settings.database_path, settings, worker_id="cli-once")
        logger.info("processed_jobs=%d", len(res))
        if args.cleanup:
            logger.info("cleanup=%s", cleanup_old_records(settings.database_path, settings.retention_days))
        return

    interval = max(5, settings.scheduler_interval_seconds)
    logger.info("Starting continuous SmartMeet reminder worker (interval=%ds)", interval)
    ticks = 0
    while True:
        try:
            res = process_due_reminders(settings.database_path, settings, worker_id="standalone-worker")
            if res:
                logger.info("processed_jobs=%d", len(res))
            ticks += 1
            if ticks % max(1, 3600 // interval) == 0:
                cleanup_old_records(settings.database_path, settings.retention_days)
        except Exception:
            logger.exception("worker_tick_failed")
        time.sleep(interval)


if __name__ == "__main__":
    main()
