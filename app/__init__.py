import hashlib
import hmac
import logging
import os

from flask import Flask, Response, redirect, request, session

from . import config
from .db import close_conn


def create_app():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    app = Flask(__name__)
    # Stable across serverless instances so the login cookie stays valid (derived from APP_PASSWORD if no SECRET_KEY).
    app.secret_key = (os.environ.get("SECRET_KEY")
                      or (hashlib.sha256(("vox-session:" + config.APP_PASSWORD).encode()).hexdigest()
                          if config.APP_PASSWORD else os.urandom(24)))
    app.teardown_appcontext(close_conn)

    # Spec v3 8.1: no login for now (a proper login comes later). CRON_SECRET still guards /api/jobs and /api/webhooks.
    @app.before_request
    def _no_gate():
        if request.path == "/login":
            return redirect("/")
        if not request.path.startswith("/static/"):
            try:  # v3 schema additions, once per instance
                from .queue import migrate
                migrate()
            except Exception:  # never block a page on migration; /admin/health shows errors
                logging.getLogger(__name__).exception("migrate failed")
        return None

    from .views import bp
    app.register_blueprint(bp)
    from .api import api
    app.register_blueprint(api)
    return app
