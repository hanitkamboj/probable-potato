"""Live video engine.

The stream is produced by *logic*, not by pre-rendering video:

1. One still "scene" JPG is composed per song (blurred 200% moving background,
   centred artwork, song/artist text).
2. ffmpeg turns those stills into a continuous **real-time** live feed with:
   * a gentle Ken-Burns zoom so the background visibly moves,
   * a fade-in/fade-out on every song switch,
   * an RTMP push to YouTube.

Because each scene loops for a fixed ``seg_duration_s``, fades are triggered on
the stream timeline with ``mod(t, seg)`` — no video file is ever rendered, and
the whole graph is throttled to real-time with ``-re``.

NVENC is used on the T4 GPU when available (libx264 is the CPU fallback), and
``-threads 0`` lets ffmpeg use every core.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .config import DIRS, load_settings
from .utils import human_bytes, log

_state = {
    "running": False,
    "playing": 0,
    "playlist_size": 0,
    "started_at": None,
    "last_error": "",
    "cmd": "",
    "encoder": "auto",
}
_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_monitor: threading.Thread | None = None
_shutdown = threading.Event()


def status() -> dict:
    with _lock:
        return dict(_state)


def _set(**kw):
    with _lock:
        _state.update(kw)


def _has_encoder(name: str) -> bool:
    try:
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True
        ).stdout
        return f" {name} " in out or name in out
    except Exception:
        return False


def _gpu_available() -> bool:
    """Detect a usable NVIDIA GPU (for NVENC) — absent on CPU-only machines."""
    try:
        import subprocess as sp
        if shutil.which("nvidia-smi"):
            p = sp.run(["nvidia-smi", "-L"], capture_output=True, text=True)
            if p.returncode == 0 and p.stdout.strip():
                return True
    except Exception:
        pass
    return False


def pick_encoder(settings) -> tuple[str, str]:
    """Choose the best video encoder with automatic GPU->CPU fallback.

    Returns ``(encoder_name, label)``. Uses h264_nvenc when a GPU is present
    and the encoder exists, otherwise falls back to libx264 (CPU, uses every
    core via ``-threads 0``).
    """
    if settings["stream"].get("use_gpu_encoder", True) and _gpu_available() and _has_encoder("h264_nvenc"):
        return "h264_nvenc", "h264_nvenc (GPU)"
    if _has_encoder("libx264"):
        return "libx264", "libx264 (CPU)"
    return "libx264", "libx264 (CPU)"


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _build_graph(scenes, settings) -> str:
    seg = float(settings["stream"]["seg_duration_s"])
    fade = float(settings["stream"]["fade_s"])
    w, h = (int(x) for x in settings["stream"]["video_resolution"].lower().split("x"))
    fps = int(settings["stream"]["fps"])
    zm = float(settings["stream"]["zoom"])
    n = len(scenes)

    concat_in = "".join(f"[{i}:v]" for i in range(n))
    # Ken-Burns zoom (grows over each segment then resets) + centered crop,
    # then per-segment fade out + fade in using mod(t, seg) on the timeline.
    graph = (
        f"{concat_in}concat=n={n}:v=1:a=0[all];"
        r"[all]scale=iw*(1+{zm}*mod(t\,{seg})/{seg}):ih*(1+{zm}*mod(t\,{seg})/{seg}):eval=frame,"
        r"crop=w={w}:h={h}:x=(iw-{w})/2:y=(ih-{h})/2,"
        r"fade=t=out:st=0:d={fade}:enable='gte(mod(t\,{seg})\,{seg}-{fade})',"
        r"fade=t=in:st=0:d={fade}:enable='lte(mod(t\,{seg})\,{fade})',"
        f"format=yuv420p,fps={fps}[out]"
    ).format(w=w, h=h, seg=seg, fade=fade, zm=zm, fps=fps)
    return graph


def _build_cmd(scenes, settings) -> list[str]:
    seg = float(settings["stream"]["seg_duration_s"])
    fps = int(settings["stream"]["fps"])
    vb = int(settings["stream"]["video_bitrate_k"])
    ab = int(settings["stream"]["audio_bitrate_k"])
    url = settings["stream"]["youtube_stream_url"].rstrip("/")
    key = settings["stream"]["stream_key"].strip()

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y", "-threads", "0"]
    # still-input per scene, looped for seg seconds, read at real-time
    for sc in scenes:
        cmd += ["-re", "-loop", "1", "-t", f"{seg}", "-i", sc]
    # silent stereo audio so YouTube always has an audio track
    cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    cmd += ["-filter_complex", _build_graph(scenes, settings)]
    cmd += ["-map", "[out]", "-map", f"{len(scenes)}:a"]
    enc, enc_label = pick_encoder(settings)
    log.info("encoder selected: %s", enc_label)
    cmd += ["-c:v", enc]
    if enc == "h264_nvenc":
        cmd += ["-preset", "p4", "-tune", "hq", "-rc", "vbr"]
    else:
        cmd += ["-preset", "veryfast", "-tune", "zerolatency"]
    cmd += [
        "-b:v", f"{vb}k", "-maxrate", f"{int(vb * 1.2)}k",
        "-bufsize", f"{int(vb * 2)}k",
        "-r", f"{fps}", "-g", f"{fps * 2}", "-keyint_min", f"{fps * 2}",
        "-sc_threshold", "0",
        "-c:a", "aac", "-b:a", f"{ab}k", "-ar", "44100",
        "-f", "flv", f"{url}/{key}",
    ]
    return cmd, enc_label


def _run_stream(cmd: list[str]):
    global _proc
    _set(cmd=" ".join(cmd))
    log.info("starting ffmpeg live stream")
    try:
        _proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except FileNotFoundError:
        _set(running=False, last_error="ffmpeg not installed")
        log.error("ffmpeg not installed")
        return
    # drain output into the log (non-blocking-ish via thread)
    def _drain():
        if _proc is None:
            return
        for line in _proc.stdout:
            line = line.strip()
            if line:
                log.info("[ffmpeg] %s", line)
    t = threading.Thread(target=_drain, daemon=True)
    t.start()
    _proc.wait()
    code = _proc.returncode
    with _lock:
        _state["playing"] = 0
        _state["running"] = False
        if code != 0:
            _state["last_error"] = f"ffmpeg exited {code}"
    log.info("ffmpeg exited with code %s", code)


def _monitor_loop(scenes, settings):
    while not _shutdown.is_set():
        # (re)build if scenes/playlist changed or previous run ended
        if not _state["running"]:
            with _lock:
                _state["running"] = True
                _state["started_at"] = time.time()
                _state["last_error"] = ""
            try:
                cmd, enc_label = _build_cmd(scenes, settings)
                _set(encoder=enc_label, playlist_size=len(scenes), playing=len(scenes))
                _run_stream(cmd)
            except Exception as e:  # noqa: BLE001
                _set(running=False, last_error=str(e))
                log.error("streamer error: %s", e)
            # sleep briefly then loop to restart (playlist loops / reconnect)
            _shutdown.wait(2)
        else:
            _shutdown.wait(1)


def start(scenes: list[str]) -> dict:
    """Start (or restart) the live stream with the given scene file list."""
    global _monitor
    _shutdown.clear()
    if not scenes:
        _set(running=False, last_error="no ready scenes yet")
        return status()
    settings = load_settings()
    if not settings["stream"]["stream_key"]:
        _set(running=False, last_error="stream key not set — paste it in the admin")
        return status()
    stop(wait=True)
    _monitor = threading.Thread(
        target=_monitor_loop, args=(list(scenes), settings), daemon=True
    )
    _monitor.start()
    return status()


def stop(wait: bool = True):
    global _proc
    _shutdown.set()
    if _proc and _proc.poll() is None:
        log.info("stopping ffmpeg")
        try:
            _proc.terminate()
            _proc.wait(timeout=8)
        except Exception:
            try:
                _proc.kill()
            except Exception:
                pass
    _proc = None
    _set(running=False, playing=0)
    if wait:
        time.sleep(0.5)


def restart(scenes: list[str] | None = None) -> dict:
    if scenes is None:
        scenes = _ready_scenes()
    return start(scenes)


def _ready_scenes():
    from . import playlist as pl
    return [r["scene_file"] for r in pl.ready_scenes()]
