"""Instagram story capture for media-list accounts (spec 6.3) and the storage adapter (spec 3.5).

Story media URLs expire, so each file is downloaded at ingest and put into storage:
Google Drive when GOOGLE_* credentials are set, otherwise Vercel Blob. Files are deleted after 90 days, or as soon
as the story's item is gone (the AI filter deleted it as irrelevant)."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import httpx
from flask import abort, redirect, render_template, Response
from psycopg.types.json import Jsonb  # noqa: F401

from . import config, spend
from .db import q, q1, x

log = logging.getLogger(__name__)
MYT = timezone(timedelta(hours=8))

SCHEMA = """
CREATE TABLE IF NOT EXISTS story_files (
  id SERIAL PRIMARY KEY,
  item_id BIGINT,
  url_hash TEXT,
  backend TEXT NOT NULL,           -- drive | blob
  ref TEXT NOT NULL,               -- Drive file id or Blob URL
  path TEXT,
  mime TEXT,
  bytes INT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS story_files_item ON story_files (item_id);
"""


def migrate():
    x(SCHEMA)


def env(k):
    return os.environ.get(k) or getattr(config, k, None)


# ------------------------------------------------------------------ storage adapter

def backend():
    if env("GOOGLE_OAUTH_REFRESH_TOKEN") and env("GOOGLE_OAUTH_CLIENT_ID") and env("GOOGLE_DRIVE_FOLDER_ID"):
        return "drive"
    if env("GOOGLE_SERVICE_ACCOUNT_JSON") and env("GOOGLE_SHARED_DRIVE_ID"):
        return "drive"
    if env("BLOB_READ_WRITE_TOKEN"):
        return "blob"
    return None


def _drive_token():
    if env("GOOGLE_OAUTH_REFRESH_TOKEN"):
        r = httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": env("GOOGLE_OAUTH_CLIENT_ID"), "client_secret": env("GOOGLE_OAUTH_CLIENT_SECRET"),
            "refresh_token": env("GOOGLE_OAUTH_REFRESH_TOKEN"), "grant_type": "refresh_token"}, timeout=20)
        r.raise_for_status()
        return r.json()["access_token"], env("GOOGLE_DRIVE_FOLDER_ID")
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_info(
        json.loads(env("GOOGLE_SERVICE_ACCOUNT_JSON")), scopes=["https://www.googleapis.com/auth/drive"])
    creds.refresh(Request())
    return creds.token, env("GOOGLE_SHARED_DRIVE_ID")


def _drive_folder(tok, parent, name):
    h = {"Authorization": f"Bearer {tok}"}
    qy = (f"name = '{name.replace(chr(39), '')}' and '{parent}' in parents and "
          "mimeType = 'application/vnd.google-apps.folder' and trashed = false")
    r = httpx.get("https://www.googleapis.com/drive/v3/files", headers=h, timeout=20, params={
        "q": qy, "fields": "files(id)", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
    files = r.json().get("files", [])
    if files:
        return files[0]["id"]
    r = httpx.post("https://www.googleapis.com/drive/v3/files", headers=h, params={"supportsAllDrives": "true"},
                   json={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent]}, timeout=20)
    r.raise_for_status()
    return r.json()["id"]


def put(path, data: bytes, mime):
    """Store bytes at a logical path. Returns (backend, ref)."""
    b = backend()
    if b == "blob":
        r = httpx.put(f"https://blob.vercel-storage.com/{path}", content=data, timeout=40, headers={
            "Authorization": f"Bearer {env('BLOB_READ_WRITE_TOKEN')}", "x-api-version": "7",
            "x-content-type": mime, "x-add-random-suffix": "0", "x-allow-overwrite": "1"})
        r.raise_for_status()
        return "blob", r.json()["url"]
    if b == "drive":
        tok, root = _drive_token()
        parent = root
        for part in path.split("/")[:-1]:
            parent = _drive_folder(tok, parent, part)
        meta = {"name": path.split("/")[-1], "parents": [parent]}
        boundary = "echo" + os.urandom(6).hex()
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
                f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--".encode()
        r = httpx.post("https://www.googleapis.com/upload/drive/v3/files", content=body, timeout=60,
                       params={"uploadType": "multipart", "supportsAllDrives": "true", "fields": "id"},
                       headers={"Authorization": f"Bearer {tok}", "Content-Type": f"multipart/related; boundary={boundary}"})
        r.raise_for_status()
        return "drive", r.json()["id"]
    raise RuntimeError("no storage configured (set BLOB_READ_WRITE_TOKEN or Google Drive credentials)")


def delete(backend_, ref):
    if backend_ == "blob":
        httpx.post("https://blob.vercel-storage.com/delete", json={"urls": [ref]}, timeout=20, headers={
            "Authorization": f"Bearer {env('BLOB_READ_WRITE_TOKEN')}", "x-api-version": "7"}).raise_for_status()
    elif backend_ == "drive":
        tok, _ = _drive_token()
        httpx.delete(f"https://www.googleapis.com/drive/v3/files/{ref}", params={"supportsAllDrives": "true"},
                     headers={"Authorization": f"Bearer {tok}"}, timeout=20)


# ------------------------------------------------------------------ capture + save

def capture(outlet_names=None):
    """Start one stories run for the verified Instagram handles on the media list."""
    from .apify import CORE_OUTLETS, configured, handles_for, start_run
    if not configured():
        return {"skipped": "APIFY_TOKEN not set"}
    if not backend():
        return {"skipped": "no storage configured"}
    names = outlet_names or (CORE_OUTLETS if config.TEST_MODE else None)
    hs = handles_for("instagram", names)
    if not hs:
        return {"skipped": "no verified Instagram handles"}
    return start_run("instagram", "stories", hs, limit=10, tag="stories")


def _client_folder(item_id):
    r = q1("""SELECT a.name FROM matches m JOIN accounts a ON a.id=m.account_id WHERE m.item_id=%s LIMIT 1""", (item_id,))
    return re.sub(r"[^\w .-]", "", r["name"]) if r else "Unassigned"


def save_file(item_id, media_url):
    """Download the story media now (URLs expire) and put it in storage. Runs Claude vision on images."""
    migrate()
    it = q1("SELECT id, url_hash, outlet_or_author, published_at, body FROM items WHERE id=%s", (item_id,))
    if not it or not media_url:
        return None
    r = httpx.get(media_url, timeout=40, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    mime = r.headers.get("content-type", "application/octet-stream").split(";")[0]
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "video/mp4": "mp4"}.get(mime, "bin")
    day = (it["published_at"] or datetime.now(timezone.utc)).astimezone(MYT).strftime("%Y-%m-%d")
    outlet = re.sub(r"[^\w .-]", "", it["outlet_or_author"] or "unknown")
    path = f"{_client_folder(item_id)}/Stories/{day}/{outlet}/story-{item_id}.{ext}"
    b, ref = put(path, r.content, mime)
    x("INSERT INTO story_files (item_id, url_hash, backend, ref, path, mime, bytes) VALUES (%s,%s,%s,%s,%s,%s,%s)",
      (item_id, it["url_hash"], b, ref, path, mime, len(r.content)))
    x("UPDATE items SET storage_url=%s WHERE id=%s", (f"/stories/file/{item_id}", item_id))
    if mime.startswith("image/") and config.ANTHROPIC_API_KEY and len(r.content) < 4_500_000:
        try:
            text = read_image_text(r.content, mime)
            if text:
                x("UPDATE items SET body=COALESCE(body,'') || %s WHERE id=%s", ("\n[Text on image] " + text, item_id))
        except Exception as e:
            log.warning("vision failed: %s", e)
    return path


def read_image_text(data, mime):
    from .ai import _client
    spend.guard("anthropic", 0.01)
    resp = _client().messages.create(
        model=config.FILTER_MODEL, max_tokens=400,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}},
            {"type": "text", "text": "Transcribe any text visible on this Instagram story, verbatim, then name any brands "
                                     "or products shown in one short line. Reply with nothing if there is no text."}]}])
    spend.record("anthropic", 1, spend.anthropic_cost(config.FILTER_MODEL, resp.usage), "story vision")
    return "".join(b.text for b in resp.content if b.type == "text").strip()[:2000]


def purge():
    """Delete files whose story item was removed (irrelevant) or that are older than 90 days."""
    migrate()
    n = 0
    for f in q("""SELECT f.* FROM story_files f LEFT JOIN items i ON i.id=f.item_id
                  WHERE f.deleted_at IS NULL AND (i.id IS NULL OR f.created_at < now() - interval '90 days') LIMIT 50"""):
        try:
            delete(f["backend"], f["ref"])
            x("UPDATE story_files SET deleted_at=now() WHERE id=%s", (f["id"],))
            n += 1
        except Exception as e:
            log.warning("story delete failed: %s", e)
    return {"deleted": n}


# ------------------------------------------------------------------ views

def serve(item_id):
    migrate()
    f = q1("SELECT * FROM story_files WHERE item_id=%s AND deleted_at IS NULL ORDER BY id DESC LIMIT 1", (item_id,))
    if not f:
        abort(404)
    if f["backend"] == "blob":
        return redirect(f["ref"])
    tok, _ = _drive_token()
    r = httpx.get(f"https://www.googleapis.com/drive/v3/files/{f['ref']}", params={"alt": "media", "supportsAllDrives": "true"},
                  headers={"Authorization": f"Bearer {tok}"}, timeout=40)
    return Response(r.content, mimetype=f["mime"] or "application/octet-stream",
                    headers={"Cache-Control": "private, max-age=3600"})


def page():
    migrate()
    rows = q("""SELECT i.id, i.title, i.outlet_or_author, i.published_at, i.metrics, i.storage_url, f.mime, f.path,
                       (SELECT string_agg(DISTINCT a.name, ', ') FROM matches m JOIN accounts a ON a.id=m.account_id
                        WHERE m.item_id=i.id) AS clients,
                       (SELECT v.verdict FROM ai_verdicts v WHERE v.item_id=i.id LIMIT 1) AS verdict
                FROM items i LEFT JOIN LATERAL (SELECT * FROM story_files sf WHERE sf.item_id=i.id AND sf.deleted_at IS NULL
                                                 ORDER BY id DESC LIMIT 1) f ON TRUE
                WHERE i.source_type='story' ORDER BY i.published_at DESC LIMIT 200""")
    groups = {}
    for r in rows:
        day = (r["published_at"] or datetime.now(timezone.utc)).astimezone(MYT).strftime("%-d %b %Y")
        groups.setdefault((day, r["outlet_or_author"]), []).append(r)
    runs = q("""SELECT status, items_found, items_new, started_at, actor FROM apify_runs WHERE purpose='stories'
                ORDER BY started_at DESC LIMIT 5""") if q1("SELECT to_regclass('apify_runs') AS t")["t"] else []
    return render_template("stories.html", groups=groups, storage=backend(), runs=runs)
