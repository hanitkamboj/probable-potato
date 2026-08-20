"""Public admin dashboard (Flask).

Lets the user (from anywhere via the share URL):
* paste the YouTube stream key,
* watch live stats (downloads X / Y, stream status, disk, CPU),
* edit settings (resolution, fps, song duration, fade, workers...),
* upload a CSV playlist (or add songs / remove songs),
* start / stop / restart the live stream,
* chat with the OpenRouter AI agent and watch its file-workspace side panel.

Protected by a simple password (a bearer token). Hosts both the JSON API used
by the browser and an SSE endpoint for the streaming AI chat.
"""
from __future__ import annotations

import json
import threading
import queue
from pathlib import Path

from flask import Flask, Response, jsonify, request

from . import playlist as pl
from . import streamer
from .config import DIRS, load_settings, update_settings
from .utils import cpu_count, human_bytes, log, log_buffer

AGENT = None  # set in main.py


def create_app() -> Flask:
    app = Flask(__name__)

    def authorized() -> bool:
        pwd = load_settings()["admin"].get("password", "streamai")
        tok = request.headers.get("Authorization", "")
        if tok.startswith("Bearer "):
            tok = tok[7:]
        # also allow via query param for simple embeds
        if not tok:
            tok = request.args.get("token", "")
        return tok == pwd

    def guard():
        if not authorized():
            return jsonify({"error": "unauthorized"}), 401
        return None

    @app.route("/")
    def index():
        # Serve the dashboard page as plain HTML (no Jinja — the file contains
        # JS template literals that Jinja would mangle). API endpoints are auth'd.
        html = (Path(__file__).parent / "templates" / "admin.html").read_text(
            encoding="utf-8"
        )
        return Response(html, mimetype="text/html")

    @app.route("/api/health")
    def health():
        return jsonify({"ok": True, "env": load_settings()["env"]})

    @app.route("/api/stats")
    def stats():
        g = guard()
        if g:
            return g
        from .downloader import MANAGER
        st = {
            "env": load_settings()["env"],
            "cpu": cpu_count(),
            "downloads": MANAGER.snapshot(),
            "stream": streamer.status(),
            "settings": load_settings(),
            "playlist_count": len(pl.load_playlist()),
            "scenes_count": len(list(DIRS["scenes"].glob("*.jpg"))),
            "audio_count": len(list(DIRS["audio"].iterdir())) if DIRS["audio"].exists() else 0,
            "workspace_files": AGENT.workspace_tree() if AGENT else [],
        }
        try:
            import os
            st["load"] = os.getloadavg()
        except Exception:
            pass
        return jsonify(st)

    @app.route("/api/playlist")
    def api_playlist():
        g = guard()
        if g:
            return g
        return jsonify({"playlist": pl.load_playlist()})

    @app.route("/api/log")
    def api_log():
        return jsonify({"log": log_buffer()})

    @app.route("/api/set_key", methods=["POST"])
    def set_key():
        g = guard()
        if g:
            return g
        data = request.get_json(force=True)
        update_settings({"stream": {"stream_key": str(data.get("stream_key", ""))}})
        return jsonify({"ok": True})

    @app.route("/api/settings", methods=["POST"])
    def set_settings():
        g = guard()
        if g:
            return g
        data = request.get_json(force=True)
        update_settings(data)
        return jsonify({"ok": True, "settings": load_settings()})

    @app.route("/api/upload_csv", methods=["POST"])
    def upload_csv():
        g = guard()
        if g:
            return g
        data = request.get_json(force=True)
        csv_text = data.get("csv", "")
        result = _upload_csv(csv_text)
        return jsonify(result)

    @app.route("/api/add_songs", methods=["POST"])
    def add_songs():
        g = guard()
        if g:
            return g
        data = request.get_json(force=True)
        return jsonify(pl.add_songs(data.get("items", [])))

    @app.route("/api/remove_songs", methods=["POST"])
    def remove_songs():
        g = guard()
        if g:
            return g
        data = request.get_json(force=True)
        return jsonify(pl.remove_songs([int(i) for i in data.get("indices", [])]))

    @app.route("/api/clear", methods=["POST"])
    def clear():
        g = guard()
        if g:
            return g
        return jsonify(pl.clear_playlist())

    @app.route("/api/download", methods=["POST"])
    def download():
        g = guard()
        if g:
            return g
        from .downloader import run_downloads
        data = request.get_json(force=True) or {}
        # run in background thread; stats pollable
        def _run():
            try:
                run_downloads(workers=data.get("workers"))
            except Exception as e:  # noqa: BLE001
                log.error("download error: %s", e)
        threading.Thread(target=_run, daemon=True).start()
        return jsonify({"started": True})

    @app.route("/api/bake", methods=["POST"])
    def bake():
        g = guard()
        if g:
            return g
        from .scenes import bake_all
        ready = pl.downloaded_songs()
        def _run():
            bake_all(ready)
        threading.Thread(target=_run, daemon=True).start()
        return jsonify({"started": True, "total": len(ready)})

    @app.route("/api/stream/start", methods=["POST"])
    def stream_start():
        g = guard()
        if g:
            return g
        return jsonify(streamer.start([r["scene_file"] for r in pl.ready_scenes()]))

    @app.route("/api/stream/stop", methods=["POST"])
    def stream_stop():
        g = guard()
        if g:
            return g
        streamer.stop()
        return jsonify({"ok": True})

    @app.route("/api/stream/restart", methods=["POST"])
    def stream_restart():
        g = guard()
        if g:
            return g
        return jsonify(streamer.restart())

    # ---------------- AI chat (SSE) ----------------
    @app.route("/api/chat", methods=["GET", "POST"])
    def chat():
        g = guard()
        if g:
            return g
        if request.method == "POST":
            data = request.get_json(force=True)
            user_text = data.get("message", "")
            q = queue.Queue()

            def _stream():
                for evt in AGENT.chat(user_text):
                    q.put(evt)
                q.put(None)

            threading.Thread(target=_stream, daemon=True).start()

            def gen():
                yield ": connected\n\n"
                while True:
                    evt = q.get()
                    if evt is None:
                        break
                    yield f"data: {json.dumps(evt, default=str)}\n\n"

            return Response(gen(), mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache",
                                     "X-Accel-Buffering": "no"})
        return jsonify({"workspace": AGENT.workspace_tree() if AGENT else []})

    @app.route("/api/ai/reset", methods=["POST"])
    def ai_reset():
        g = guard()
        if g:
            return g
        AGENT.reset()
        return jsonify({"ok": True})

    @app.route("/api/ai/key", methods=["POST", "GET"])
    def ai_key():
        g = guard()
        if g:
            return g
        if request.method == "POST":
            data = request.get_json(force=True)
            key = str(data.get("api_key", "")).strip()
            update_settings({"agent": {"api_key": key}})
            return jsonify({"ok": True, "set": bool(key)})
        s = load_settings()
        return jsonify({"set": bool(s.get("agent", {}).get("api_key"))})

    @app.route("/api/ai/workspace")
    def ai_workspace():
        g = guard()
        if g:
            return g
        from .ai_agent import _tool_list_workspace
        return jsonify(_tool_list_workspace(request.args.get("path", "")))

    @app.route("/api/ai/read")
    def ai_read():
        g = guard()
        if g:
            return g
        from .ai_agent import _tool_read_file
        return jsonify(_tool_read_file(request.args.get("path", "")))

    @app.route("/api/ai/write", methods=["POST"])
    def ai_write():
        g = guard()
        if g:
            return g
        from .ai_agent import _tool_write_file
        data = request.get_json(force=True)
        return jsonify(_tool_write_file(data.get("path", ""), data.get("content", "")))

    return app


def _upload_csv(csv_text: str) -> dict:
    import csv as _csv
    import io
    rows = list(_csv.DictReader(io.StringIO(csv_text)))
    if not rows:
        return {"error": "no rows parsed"}
    saved = pl.save_playlist([dict(r) for r in rows])
    return {"ok": True, "total": len(saved)}
