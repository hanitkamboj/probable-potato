"""Audio + artwork + metadata downloader.

Downloads FULL songs (never previews) via spotDL or yt-dlp, then fetches the
artwork and metadata. All downloads run in parallel so every core/connection is
kept busy, and progress is tracked live for the admin dashboard.

Pipeline (as requested): *first* all audio is downloaded, *then* artwork +
metadata are resolved, *then* scenes are baked by the streamer.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import playlist as pl
from .config import DIRS, load_settings
from .utils import human_bytes, log, parallel_map, safe_name, sanitize_text

_stop = threading.Event()


class DownloadManager:
    """Owns the download queue + live progress counters."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.done = 0
        self.total = 0
        self.failed = 0
        self.running = 0
        self.finished = False
        self.current: list[str] = []
        self.errors: list[str] = []
        self.started_at = time.time()

    def snapshot(self):
        with self.lock:
            pct = (self.done + self.failed) / self.total * 100 if self.total else 0
            return {
                "done": self.done,
                "total": self.total,
                "failed": self.failed,
                "running": self.running,
                "finished": self.finished,
                "pct": round(pct, 1),
                "current": list(self.current),
                "errors": list(self.errors),
                "elapsed": round(time.time() - self.started_at, 1),
            }


MANAGER = DownloadManager()


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
def _bin(name: str) -> str | None:
    return shutil.which(name)


def _find_newest(directory: Path, *globs: str) -> str | None:
    best, best_t = None, 0.0
    for g in globs:
        for p in Path(directory).glob(g):
            try:
                t = p.stat().st_mtime
            except Exception:
                continue
            if t > best_t:
                best, best_t = p, t
    return str(best) if best else None


def _resolve_source(entry: dict) -> str:
    """Return the exact query spotdl/yt-dlp should be handed."""
    s = (entry.get("source") or "").strip()
    if s:
        return s
    title = entry.get("title") or ""
    artist = entry.get("artist") or ""
    if artist:
        return f"{artist} - {title}".strip(" -")
    return title


def _is_youtube_url(s: str) -> bool:
    return ("youtube.com" in s or "youtu.be" in s) and "list=" not in s


# --------------------------------------------------------------------------
# Per-song download
# --------------------------------------------------------------------------
def download_one(entry: dict) -> dict:
    """Download one song's full audio, artwork and metadata. Returns updates."""
    key = (entry.get("title"), entry.get("artist"), entry.get("source"))
    if _stop.is_set():
        return {"status": "pending"}
    settings = load_settings()
    dl = settings["downloads"]
    src = _resolve_source(entry)
    audio_dir = DIRS["audio"]
    art_dir = DIRS["art"]
    audio_dir.mkdir(parents=True, exist_ok=True)
    art_dir.mkdir(parents=True, exist_ok=True)

    stem = safe_name(f"{entry.get('artist') or 'artist'}_{entry.get('title') or src}")
    audio_path = audio_dir / f"{stem}.{dl['audio_format'] or 'mp3'}"

    with MANAGER.lock:
        MANAGER.running += 1
        MANAGER.current.append(entry.get("title") or src)
    pl.update_row_status(entry.get("title"), entry.get("artist"),
                         entry.get("source"), {"status": "downloading"})

    try:
        if dl.get("source") == "ytdlp" or (_is_youtube_url(src) and _bin("yt-dlp")):
            _dl_ytdlp(src, audio_path, settings)
        else:
            _dl_spotdl(src, audio_dir, art_dir, audio_path, settings)

        if not audio_path.exists():
            # fallback: attempt via the other engine
            log.warning("spotdl/yt-dlp produced no file for %s; trying other", src)
            if dl.get("source") == "ytdlp" or not _bin("spotdl"):
                _dl_spotdl(src, audio_dir, art_dir, audio_path, settings)
            else:
                _dl_ytdlp(src, audio_path, settings)

        if not audio_path.exists():
            raise RuntimeError("no audio file produced")

        art = _resolve_artwork(audio_path, art_dir, entry, stem)
        meta = _resolve_metadata(audio_path, entry)

        updates = {
            "audio_file": str(audio_path),
            "artwork_file": str(art),
            "status": "ready",
            "title": meta.get("title") or entry.get("title") or "",
            "artist": meta.get("artist") or entry.get("artist") or "",
        }
        return updates
    except Exception as e:  # noqa: BLE001
        log.error("download failed for %s: %s", src, e)
        with MANAGER.lock:
            MANAGER.failed += 1
            MANAGER.errors.append(f"{src}: {e}")
        return {"status": "failed", "error": str(e)}
    finally:
        with MANAGER.lock:
            MANAGER.running -= 1
            MANAGER.done += 1
            if entry.get("title") in MANAGER.current:
                MANAGER.current.remove(entry.get("title"))


def _dl_spotdl(src, audio_dir: Path, art_dir: Path, audio_path: Path, settings):
    if not _bin("spotdl"):
        raise RuntimeError("spotdl not installed")
    dl = settings["downloads"]
    cmd = [
        "spotdl", "download", src,
        "--output", f"{audio_dir}/{{artist}}_{{title}}.{{output-ext}}",
        "--format", dl.get("audio_format") or "mp3",
        "--bitrate", dl.get("quality") or "best",
        "--write-cover", "--output-cover", str(art_dir),
        "--save-metadata", "--overwrite", "skip",
        "--no-cache",
    ]
    _run(cmd)


def _dl_ytdlp(src, audio_path: Path, settings):
    if not _bin("yt-dlp"):
        raise RuntimeError("yt-dlp not installed")
    dl = settings["downloads"]
    # Use the full single-video audio (opus/m4a) — never a preview/clip.
    cmd = [
        "yt-dlp", "-f", "bestaudio/best", "--extract-audio",
        "--audio-format", dl.get("audio_format") or "mp3",
        "--audio-quality", "0",
        "--output", str(audio_path),
        "--no-playlist", "--continue", "--no-overwrites",
        "--write-thumbnail", "--convert-thumbnails", "jpg",
        src,
    ]
    _run(cmd)


def _run(cmd):
    log.info("cmd: %s", " ".join(cmd))
    p = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=1800,
    )
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "")[-1500:]
        raise RuntimeError(f"exit {p.returncode}: {err}")
    return p


def _resolve_artwork(audio_path, art_dir, entry, stem) -> str:
    """Find the cover image, copying it into the artwork dir if needed."""
    candidates = []
    if art_dir.exists():
        candidates += list(art_dir.glob(f"{stem}*.jpg"))
        candidates += list(art_dir.glob(f"{stem}*.png"))
        candidates += list(art_dir.glob("*.cover.jpg"))
        candidates += list(art_dir.glob("*.jpg"))
    thumb = audio_path.with_suffix(".jpg")
    if thumb.exists():
        candidates.append(thumb)
    for c in sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True):
        if c.suffix.lower() in (".jpg", ".jpeg", ".png"):
            dest = art_dir / f"{stem}.jpg"
            if c.resolve() != dest.resolve():
                shutil.copyfile(c, dest)
            return str(dest)
    # last resort: keep a placeholder
    ph = art_dir / f"{stem}.jpg"
    if not ph.exists():
        from .scenes import make_placeholder_art
        make_placeholder_art(ph, entry.get("title") or stem)
    return str(ph)


def _resolve_metadata(audio_path, entry) -> dict:
    meta_json = audio_path.with_suffix(".meta.json")
    if meta_json.exists():
        try:
            m = json.loads(meta_json.read_text())
            return {
                "title": m.get("title") or entry.get("title") or "",
                "artist": m.get("artist") or entry.get("artist") or "",
            }
        except Exception:
            pass
    return {"title": entry.get("title"), "artist": entry.get("artist")}


# --------------------------------------------------------------------------
# Queue runner
# --------------------------------------------------------------------------
def run_downloads(workers: int | None = None) -> dict:
    """Download every pending song in the playlist (in parallel)."""
    global _stop
    _stop.clear()
    pending = pl.pending_songs()
    MANAGER.reset()
    MANAGER.total = len(pending)
    log.info("starting download of %d songs in parallel", len(pending))

    def _one(entry):
        updates = download_one(entry)
        if updates.get("status") == "ready":
            pl.update_row_status(
                entry.get("title"), entry.get("artist"), entry.get("source"), updates
            )
        return updates

    parallel_map(_one, pending, workers=workers)
    MANAGER.finished = True
    with MANAGER.lock:
        snap = MANAGER.snapshot()
    log.info("downloads finished: %s", snap)
    return snap
