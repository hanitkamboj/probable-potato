"""OpenRouter-powered AI agent with agentic (tool-calling) capabilities.

The agent is the "brain" of the studio. It talks to ``openrouter/free`` via the
OpenRouter API and can call tools to actually *do* things in the user's behalf:

* manage its file workspace (a side panel of files, like an AI coding agent),
* read/write/list/edit any file and run shell commands,
* control the stream (start / stop / restart / stats),
* manage the CSV playlist (add / remove / upload / clear / download / bake).

It streams its responses to the admin dashboard.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

import requests

from . import playlist as pl
from . import streamer
from .config import DIRS, get_agent_key, load_settings, update_settings
from .utils import log

# --------------------------------------------------------------------------
# Tool schemas (OpenAI function-calling format)
# --------------------------------------------------------------------------
def _schema():
    return [
        {
            "type": "function",
            "function": {
                "name": "list_workspace",
                "description": "List files/dirs in the AI workspace or any path.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "subpath (default '')"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file's text content (workspace or absolute).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Create/overwrite a text file in the workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_shell",
                "description": "Run a shell command inside the workspace. Use for build/test/file ops.",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_stats",
                "description": "Get live stats (downloads, stream status, settings, system).",
            },
        },
        {
            "type": "function",
            "function": {
                "name": "stream_status",
                "description": "Get the live stream status.",
            },
        },
        {
            "type": "function",
            "function": {
                "name": "start_stream",
                "description": "Start/restart the live stream.",
            },
        },
        {
            "type": "function",
            "function": {
                "name": "stop_stream",
                "description": "Stop the live stream.",
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_playlist",
                "description": "Get the current CSV playlist (songs, statuses, files).",
            },
        },
        {
            "type": "function",
            "function": {
                "name": "add_songs",
                "description": "Add songs to the playlist. items is a list of dicts with keys title, artist, source (URL).",
                "parameters": {
                    "type": "object",
                    "properties": {"items": {"type": "array", "items": {"type": "object"}}},
                    "required": ["items"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "remove_songs",
                "description": "Remove songs by playlist index.",
                "parameters": {
                    "type": "object",
                    "properties": {"indices": {"type": "array", "items": {"type": "integer"}}},
                    "required": ["indices"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "upload_playlist_csv",
                "description": "Replace the whole playlist from CSV text.",
                "parameters": {
                    "type": "object",
                    "properties": {"csv_text": {"type": "string"}},
                    "required": ["csv_text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "download_all",
                "description": "Download audio+artwork+metadata for all pending playlist songs (parallel).",
                "parameters": {
                    "type": "object",
                    "properties": {"workers": {"type": "integer"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "bake_scenes",
                "description": "Bake scene images for all ready songs (needed before streaming).",
            },
        },
        {
            "type": "function",
            "function": {
                "name": "update_settings",
                "description": "Update config (stream key, resolution, fps, seg duration, fade, workers, etc).",
                "parameters": {
                    "type": "object",
                    "properties": {"patch": {"type": "object"}},
                    "required": ["patch"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "restart_stream",
                "description": "Restart the live stream (re-applies playlist/scenes).",
            },
        },
    ]


# --------------------------------------------------------------------------
# Tool implementations
# --------------------------------------------------------------------------
def _ws(p: str = "") -> Path:
    p = (p or "").strip()
    root = DIRS["workspace"]
    if p.startswith("/") or (":" in p):
        return Path(p)
    return root / p


def _tool_list_workspace(path: str = "") -> dict:
    target = _ws(path)
    if not target.exists():
        return {"error": f"no such path: {target}"}
    if target.is_file():
        return {"type": "file", "path": str(target), "size": target.stat().st_size}
    entries = []
    for e in sorted(target.iterdir()):
        entries.append(
            {"name": e.name, "type": "dir" if e.is_dir() else "file",
             "size": e.stat().st_size if e.is_file() else 0}
        )
    return {"path": str(target), "entries": entries}


def _tool_read_file(path: str) -> dict:
    target = _ws(path)
    if not target.exists():
        return {"error": f"no such file: {target}"}
    try:
        if target.stat().st_size > 200_000:
            return {"path": str(target), "truncated": True,
                    "content": target.read_text(errors="ignore")[:200_000]}
        return {"path": str(target), "content": target.read_text(errors="ignore")}
    except Exception as e:
        return {"error": str(e)}


def _tool_write_file(path: str, content: str) -> dict:
    target = _ws(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(target), "bytes": len(content.encode("utf-8"))}


def _tool_run_shell(command: str) -> dict:
    try:
        p = subprocess.run(
            command, shell=True, cwd=str(DIRS["workspace"]),
            capture_output=True, text=True, timeout=180,
            env={**os.environ, "PATH": os.environ.get("PATH", "")},
        )
        return {
            "exit": p.returncode,
            "stdout": (p.stdout or "")[-8000:],
            "stderr": (p.stderr or "")[-4000:],
        }
    except subprocess.TimeoutExpired:
        return {"exit": -1, "stdout": "", "stderr": "timed out after 180s"}
    except Exception as e:
        return {"exit": -1, "error": str(e)}


def _tool_get_stats() -> dict:
    from .downloader import MANAGER
    import shutil
    settings = load_settings()
    total, used, free = shutil.disk_usage(str(DIRS["root"]))
    return {
        "downloads": MANAGER.snapshot(),
        "stream": streamer.status(),
        "settings": settings,
        "playlist_count": len(pl.load_playlist()),
        "scenes_count": len(list(DIRS["scenes"].glob("*.jpg"))),
        "disk": {"total": total, "used": used, "free": free},
    }


def _tool_update_settings(patch: dict) -> dict:
    try:
        s = update_settings(patch or {})
        return {"ok": True, "settings": s}
    except Exception as e:
        return {"error": str(e)}


def _tool_start_stream():
    scenes = [r["scene_file"] for r in pl.ready_scenes()]
    return streamer.start(scenes)


def _tool_stop_stream():
    streamer.stop()
    return {"ok": True, "status": streamer.status()}


def _tool_restart_stream():
    return streamer.restart()


def _tool_download_all(workers: int = None) -> dict:
    from .downloader import run_downloads
    return run_downloads(workers=workers)


def _tool_bake_scenes():
    from .scenes import bake_all
    ready = pl.downloaded_songs()
    baked = bake_all(ready)
    return {"baked": len(baked), "total": len(ready)}


TOOLS = {
    "list_workspace": lambda a: _tool_list_workspace(a.get("path", "")),
    "read_file": lambda a: _tool_read_file(a.get("path", "")),
    "write_file": lambda a: _tool_write_file(a.get("path", ""), a.get("content", "")),
    "run_shell": lambda a: _tool_run_shell(a.get("command", "")),
    "get_stats": lambda a: _tool_get_stats(),
    "stream_status": lambda a: streamer.status(),
    "start_stream": lambda a: _tool_start_stream(),
    "stop_stream": lambda a: _tool_stop_stream(),
    "restart_stream": lambda a: _tool_restart_stream(),
    "get_playlist": lambda a: {"playlist": pl.load_playlist()},
    "add_songs": lambda a: pl.add_songs(a.get("items", [])),
    "remove_songs": lambda a: pl.remove_songs([int(i) for i in a.get("indices", [])]),
    "upload_playlist_csv": lambda a: _upload_csv(a.get("csv_text", "")),
    "download_all": lambda a: _tool_download_all(a.get("workers")),
    "bake_scenes": lambda a: _tool_bake_scenes(),
    "update_settings": lambda a: _tool_update_settings(a.get("patch", {})),
}


def _upload_csv(csv_text: str) -> dict:
    import io
    import csv as _csv
    rows = list(_csv.DictReader(io.StringIO(csv_text)))
    if not rows:
        return {"error": "no rows parsed"}
    saved = pl.save_playlist([dict(r) for r in rows])
    return {"ok": True, "total": len(saved)}


SYSTEM_PROMPT = """You are the AI agent embedded inside a YouTube live-streaming studio running on Kaggle/Google Colab.

Your job: help the user run and control their live music stream and do agentic work on their behalf.

You have tools to:
- browse/edit the file workspace (side panel) and run shell commands (like an AI coding agent),
- control the live stream (start/stop/restart/status),
- manage the CSV playlist (add/remove/upload/download/bake scenes),
- update settings (stream key, resolution, fps, song duration, fade, parallel workers).

Guidelines:
- Use tools whenever an action is needed; do not just describe what you would do.
- For stream/playlist changes, verify the result after acting and report it concisely.
- Be brief and clear. Use markdown lightly for the dashboard chat.
- If something requires more info (e.g. the stream key), say exactly what the user should paste.
"""


# --------------------------------------------------------------------------
# OpenRouter client + agentic loop (streaming generator)
# --------------------------------------------------------------------------
class Agent:
    def __init__(self):
        self.history: list[dict] = []
        self.history_lock = threading.Lock()

    def reset(self):
        with self.history_lock:
            self.history = []

    def _messages(self):
        with self.history_lock:
            return list(self.history)

    def chat(self, user_text: str):
        """Yield streaming chunks: {'type': 'text'|'tool'|'done', ...}."""
        key = get_agent_key()
        settings = load_settings()
        model = settings["agent"]["model"] or "openrouter/free"
        max_iter = int(settings["agent"].get("max_iterations", 30))

        with self.history_lock:
            self.history.append({"role": "user", "content": user_text})

        msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + self._messages()
        tools = _schema()

        for _ in range(max_iter):
            payload = {
                "model": model,
                "messages": msgs,
                "tools": tools,
                "temperature": float(settings["agent"].get("temperature", 0.4)),
            }
            try:
                resp = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://github.com/streamai",
                        "X-Title": "StreamAI Live Studio",
                    },
                    json=payload, timeout=180,
                )
            except Exception as e:
                yield {"type": "error", "content": f"OpenRouter request failed: {e}"}
                return
            if resp.status_code != 200:
                yield {"type": "error",
                       "content": f"OpenRouter error {resp.status_code}: {resp.text[:400]}"}
                return
            data = resp.json()
            msg = data["choices"][0]["message"]
            self.history.append(msg)

            content = msg.get("content")
            if content:
                yield {"type": "text", "content": content}

            tool_calls = msg.get("tool_calls")
            if not tool_calls:
                break  # final answer, no more tools
            for tc in tool_calls:
                fn = tc.get("function", {})
                name = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                yield {"type": "tool", "name": name, "args": args}
                log.info("agent tool call: %s %s", name, args)
                try:
                    result = TOOLS[name](args) if name in TOOLS else {"error": f"unknown tool {name}"}
                except Exception as e:  # noqa: BLE001
                    result = {"error": str(e)}
                self.history.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", ""),
                    "content": json.dumps(result, default=str)[:8000],
                })
                msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + self.history
        yield {"type": "done"}

    def workspace_tree(self) -> list:
        return _tool_list_workspace().get("entries", [])
