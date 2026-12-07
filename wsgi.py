"""WSGI entrypoint (Vercel Python runtime and local gunicorn/flask)."""
from app import create_app

app = create_app()
