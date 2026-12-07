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

    def _ok(pw):
        return bool(pw) and hmac.compare_digest(pw.encode(), config.APP_PASSWORD.encode())

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = ""
        if request.method == "POST":
            if _ok(request.form.get("password", "")):
                session["auth"] = True
                session.permanent = True
                nxt = request.args.get("next") or "/"
                return redirect(nxt if nxt.startswith("/") else "/")
            error = "<p style='color:#d64545'>Wrong password.</p>"
        return (f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>Sign in</title>"
                f"<body style='font-family:system-ui;max-width:360px;margin:15vh auto;padding:0 20px'>"
                f"<h2>VoxEureka Monitor</h2>{error}<form method=post>"
                f"<input type=password name=password placeholder=Password autofocus "
                f"style='width:100%;padding:10px;font-size:16px;border:1px solid #ccc;border-radius:8px'>"
                f"<button style='margin-top:10px;padding:10px 16px;background:#1c69d4;color:#fff;border:0;"
                f"border-radius:8px;font-size:15px'>Sign in</button></form></body>")

    @app.before_request
    def require_login():
        # Optional password for the whole app; cron routes use CRON_SECRET instead.
        if (not config.APP_PASSWORD or request.path.startswith("/api/cron/") or request.path in ("/healthz", "/login")
                or request.path.startswith("/static/")):
            return None
        if session.get("auth"):
            return None
        auth = request.authorization
        if auth and _ok(auth.password or ""):
            return None
        if request.method == "GET" and not request.path.endswith(".json"):
            return redirect("/login?next=" + request.full_path.rstrip("?"))
        return Response("Login required", 401)

    from .views import bp
    app.register_blueprint(bp)
    return app
