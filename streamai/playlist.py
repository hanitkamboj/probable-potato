"""CSV playlist management.

The playlist is a simple CSV the admin can upload / edit. Each row is one song
to put in the live stream. The downloader fills in audio + artwork + a baked
"scene" image; the streamer plays scenes in playlist order.

Uploaded CSV is flexible — it may contain a Spotify/YouTube ``url`` column, or
``title`` / ``artist`` columns. Anything else is parsed heuristically.
"""
from __future__ import annotations

import csv
import json
import threading
from pathlib import Path

from .config import DIRS, load_settings
from .utils import log, safe_name

PLAYLIST_FILE = DIRS["root"] / "playlist.csv"
STATE_FILE = DIRS["root"] / "playlist_state.json"

COLUMNS = ["title", "artist", "source", "audio_file", "artwork_file", "status"]

_lock = threading.Lock()


def empty_playlist():
    return []


def _normalise(rows) -> list[dict]:
    out = []
    for r in rows:
        if not r:
            continue
        if isinstance(r, str):
            r = {"source": r.strip()}
        r = dict(r)
        if not any(v for k, v in r.items() if k != "status"):
            continue
        title = (r.get("title") or "").strip()
        artist = (r.get("artist") or "").strip()
        source = (r.get("source") or r.get("url") or r.get("id") or "").strip()
        # Heuristic: a single column of text -> treat as title/artist when two parts.
        if not title and not source:
            continue
        out.append(
            {
                "title": title,
                "artist": artist,
                "source": source,
                "audio_file": r.get("audio_file", "") or "",
                "artwork_file": r.get("artwork_file", "") or "",
                "status": r.get("status", "") or "pending",
            }
        )
    return out


def load_playlist() -> list[dict]:
    with _lock:
        if not PLAYLIST_FILE.exists():
            return []
        try:
            with open(PLAYLIST_FILE, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            pl = _normalise(rows)
            _merge_state(pl)
            return pl
        except Exception as e:  # noqa: BLE001
            log.error("failed to load playlist: %s", e)
            return []


def _merge_state(pl: list[dict]):
    """Merge persisted download progress (audio/art status) into loaded rows."""
    if not STATE_FILE.exists():
        return
    try:
        state = json.loads(STATE_FILE.read_text())
    except Exception:
        return
    for row in pl:
        key = _row_key(row)
        st = state.get(key)
        if st:
            row.update(st)


def _row_key(row: dict) -> str:
    return f"{row['title']}|{row['artist']}|{row['source']}".strip()


def save_playlist(rows: list[dict]) -> list[dict]:
    pl = _normalise(rows)
    with _lock:
        with open(PLAYLIST_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            w.writeheader()
            for r in pl:
                w.writerow({c: r.get(c, "") for c in COLUMNS})
        _save_state(pl)
    log.info("saved %d songs to playlist", len(pl))
    return pl


def _save_state(pl: list[dict]):
    state = {}
    for r in pl:
        state[_row_key(r)] = {
            "audio_file": r.get("audio_file", ""),
            "artwork_file": r.get("artwork_file", ""),
            "status": r.get("status", ""),
        }
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


def update_row_status(title, artist, source, patch: dict):
    pl = load_playlist()
    for r in pl:
        if r["title"] == title and r["artist"] == artist and r["source"] == source:
            r.update(patch)
            break
    save_playlist(pl)


def add_songs(items: list) -> dict:
    """Append songs (dicts or raw url strings) to the playlist."""
    pl = load_playlist()
    existing = {(_r["title"], _r["artist"], _r["source"]) for _r in pl}
    added = 0
    for it in items:
        d = dict(it) if isinstance(it, dict) else {"source": str(it)}
        title = (d.get("title") or "").strip()
        artist = (d.get("artist") or "").strip()
        source = (d.get("source") or d.get("url") or "").strip()
        if (title, artist, source) in existing:
            continue
        pl.append(
            {
                "title": title,
                "artist": artist,
                "source": source,
                "audio_file": "",
                "artwork_file": "",
                "status": "pending",
            }
        )
        existing.add((title, artist, source))
        added += 1
    if added:
        save_playlist(pl)
    return {"added": added, "total": len(pl)}


def remove_songs(indices: list[int]) -> dict:
    pl = load_playlist()
    keep = [r for i, r in enumerate(pl) if i not in indices]
    removed = len(pl) - len(keep)
    save_playlist(keep)
    return {"removed": removed, "total": len(keep)}


def clear_playlist():
    save_playlist([])
    return {"removed": -1, "total": 0}


def pending_songs():
    return [r for r in load_playlist() if not r.get("audio_file")]


def downloaded_songs():
    """Songs that have audio + artwork files on disk (ready to bake)."""
    out = []
    for r in load_playlist():
        audio = Path(r.get("audio_file", ""))
        art = Path(r.get("artwork_file", ""))
        if audio.exists() and art.exists():
            out.append(r)
    return out


def ready_scenes():
    """Songs that are fully downloaded + have a baked scene (playable)."""
    out = []
    for r in load_playlist():
        audio = Path(r.get("audio_file", ""))
        art = Path(r.get("artwork_file", ""))
        scene = DIRS["scenes"] / (safe_name(f"{r['title']}_{r['artist']}") + ".jpg")
        if audio.exists() and art.exists() and scene.exists():
            out.append({**r, "scene_file": str(scene)})
    return out
