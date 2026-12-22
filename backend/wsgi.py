"""Production WSGI entry point for Gunicorn."""

from app.main import create_app

app = create_app()
