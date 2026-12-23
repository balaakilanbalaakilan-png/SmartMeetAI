"""Flask application factory for SmartMeet AI Backend."""

from __future__ import annotations

import logging
import os
import time

from flask import Flask, g, jsonify, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Settings, load_settings
from .db import init_db, open_connection
from .routes_admin import admin_bp
from .routes_appointments import appointments_bp
from .routes_auth import auth_bp
from .routes_webhooks import webhooks_bp
from .scheduler import BackgroundScheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("smartmeet.app")


def create_app(settings_override: dict | None = None) -> Flask:
    settings: Settings = load_settings(settings_override)
    if settings.flask_env == "production" and not os.getenv("SECRET_KEY"):
        logger.warning("SECRET_KEY env var is not set; using ephemeral key (set SECRET_KEY in production).")

    logger.info(
        "app_init pid=%d env=%s db_path=%s scheduler_enabled=%s",
        os.getpid(),
        settings.flask_env,
        settings.database_path,
        settings.scheduler_enabled,
    )
    init_db(settings.database_path, settings)

    app = Flask(__name__)
    # Respect X-Forwarded-Proto/Host/For behind Render, Railway, Cloud Run, or Nginx
    # so Twilio webhook signature validation reconstructs the public HTTPS URL accurately.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config["SECRET_KEY"] = settings.secret_key
    app.config["SMARTMEET_SETTINGS"] = settings

    CORS(
        app,
        origins=list(settings.allowed_origins),
        supports_credentials=True,
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    )

    scheduler: BackgroundScheduler | None = None
    if settings.scheduler_enabled:
        # Defer starting the background thread until inside a live worker process
        # (post_fork / first request) so pre-fork servers like Gunicorn --preload
        # never inherit locked sqlite3/logging mutexes from the master process.
        scheduler = BackgroundScheduler(settings.database_path, settings)
        app.extensions["scheduler"] = scheduler

    def get_db():
        if "db_conn" not in g:
            t0 = time.monotonic()
            logger.info("db_open_start pid=%d path=%s", os.getpid(), settings.database_path)
            g.db_conn = open_connection(settings.database_path)
            logger.info("db_open_ok pid=%d ms=%.1f", os.getpid(), (time.monotonic() - t0) * 1000)
        return g.db_conn

    app.extensions["get_db"] = get_db

    @app.before_request
    def log_request_start():
        g._req_start = time.monotonic()
        logger.info("req_start pid=%d method=%s path=%s", os.getpid(), request.method, request.path)
        if scheduler is not None and request.path != "/api/health":
            scheduler.ensure_started()

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db_conn", None)
        if conn is not None:
            conn.close()

    @app.after_request
    def apply_security_headers(resp):
        elapsed_ms = (time.monotonic() - getattr(g, "_req_start", time.monotonic())) * 1000
        logger.info(
            "req_end pid=%d method=%s path=%s status=%d ms=%.1f",
            os.getpid(),
            request.method,
            request.path,
            resp.status_code,
            elapsed_ms,
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if resp.mimetype == "application/json":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(404)
    def handle_404(_err):
        return jsonify({"error": "Endpoint not found."}), 404

    @app.errorhandler(405)
    def handle_405(_err):
        return jsonify({"error": "HTTP method not allowed."}), 405

    @app.errorhandler(500)
    def handle_500(err):
        logger.exception("unhandled_server_error err=%s", type(err).__name__)
        return jsonify({"error": "Internal server error."}), 500

    @app.get("/api/health")
    def health():
        return jsonify(
            {
                "status": "ok",
                "service": "smartmeet-ai-backend",
                "database": "sqlite",
                "providers": {
                    k: {"configured": v["configured"], "provider": v["provider"]}
                    for k, v in settings.provider_status_summary().items()
                },
            }
        )

    app.register_blueprint(auth_bp)
    app.register_blueprint(appointments_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(webhooks_bp)

    return app


if __name__ == "__main__":
    application = create_app()
    sched = application.extensions.get("scheduler")
    if sched is not None:
        sched.ensure_started()
    port = int(os.getenv("PORT", "5000"))
    application.run(host="0.0.0.0", port=port, debug=False)
