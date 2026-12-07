import hmac
import logging
import os

from flask import Flask, Response, request

from . import config
from .db import close_conn


def create_app():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24)
    app.teardown_appcontext(close_conn)

    @app.before_request
    def basic_auth():
        # Optional password for the whole app; cron routes use CRON_SECRET instead.
        if not config.APP_PASSWORD or request.path.startswith("/api/cron/") or request.path == "/healthz":
            return None
        auth = request.authorization
        if auth and auth.password and hmac.compare_digest(auth.password.encode(), config.APP_PASSWORD.encode()):
            return None
        return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="VoxEureka Monitor"'})

    from .views import bp
    app.register_blueprint(bp)
    return app
