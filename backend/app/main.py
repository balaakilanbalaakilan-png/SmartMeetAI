"""Flask application factory for SmartMeet AI Backend."""

from __future__ import annotations

import logging
from flask import Flask, g, jsonify
from flask_cors import CORS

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


def create_app(settings_override: dict | None = None) -> Flask:
    settings: Settings = load_settings(settings_override)
    init_db(settings.database_path, settings)

    app = Flask(__name__)
    app.config["SECRET_KEY"] = settings.secret_key
    app.config["SMARTMEET_SETTINGS"] = settings

    CORS(
        app,
        origins=list(settings.allowed_origins),
        supports_credentials=True,
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    )

    def get_db():
        if "db_conn" not in g:
            g.db_conn = open_connection(settings.database_path)
        return g.db_conn

    app.extensions["get_db"] = get_db

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db_conn", None)
        if conn is not None:
            conn.close()

    @app.after_request
    def apply_security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if resp.mimetype == "application/json":
            resp.headers["Cache-Control"] = "no-store"
        return resp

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

    if settings.scheduler_enabled:
        scheduler = BackgroundScheduler(settings.database_path, settings)
        scheduler.start()
        app.extensions["scheduler"] = scheduler

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(host="0.0.0.0", port=5000, debug=False)
