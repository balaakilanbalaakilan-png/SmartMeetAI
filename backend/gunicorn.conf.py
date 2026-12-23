"""Production Gunicorn configuration for SmartMeet AI Backend."""

import os

bind = f"0.0.0.0:{os.getenv('PORT', '5000')}"
worker_class = "gthread"
workers = 1
threads = 4
timeout = 60
graceful_timeout = 30
# Never preload before fork when running SQLite + background scheduler threads.
preload_app = False
accesslog = "-"
errorlog = "-"
capture_output = True


def post_fork(server, worker):
    server.log.info("worker_booted pid=%d", worker.pid)
