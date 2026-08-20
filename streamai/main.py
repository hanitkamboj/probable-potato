"""Entry point: installs deps, launches the admin dashboard, and controls the
whole studio. Runs identically on Kaggle, Google Colab and local machines.

Typical flow inside a notebook cell:
    from streamai.main import setup, run
    setup()          # installs spotdl/yt-dlp/gradio + our deps (Kaggle/Colab)
    run()            # starts the admin dashboard behind a public share URL
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time

from .config import DIRS, detect_env, load_settings
from .utils import cpu_count, log, setup_logging

setup_logging()

AGENT = None


def _pip(*pkgs):
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "--no-input", *pkgs],
        check=False,
    )


def setup(force: bool = False):
    """Install the tools this studio needs (safe no-op if already present)."""
    env = detect_env()
    log.info("environment: %s", env)
    missing = []
    if not shutil.which("spotdl"):
        missing.append("spotdl")
    if not shutil.which("yt-dlp"):
        missing.append("yt-dlp")
    if not shutil.which("ffmpeg"):
        missing.append("ffmpeg")

    # ffmpeg auto-provisioning: on Kaggle the default static ffmpeg binary ships
    # under a versioned name, so we expose it on PATH as "ffmpeg". Colab has
    # ffmpeg built-in. Works anywhere as a fallback.
    if "ffmpeg" in missing:
        _pip("imageio-ffmpeg")
        try:
            import imageio_ffmpeg
            real = imageio_ffmpeg.get_ffmpeg_exe()
            bindir = os.path.dirname(real)
            # create an "ffmpeg" symlink if the binary has another name
            if not os.path.exists(os.path.join(bindir, "ffmpeg")):
                try:
                    os.symlink(real, os.path.join(bindir, "ffmpeg"))
                except OSError:
                    pass
            os.environ["PATH"] = bindir + os.pathsep + os.environ["PATH"]
        except Exception as e:
            log.warning("ffmpeg auto-config failed: %s", e)

    if missing:
        log.info("installing: %s", ", ".join(missing))
        _pip(*[m for m in missing if m != "ffmpeg"], "yt-dlp", "spotdl")
        # ensure pip deps
    _pip("pillow", "requests", "flask", "gradio", "yt-dlp", "spotdl")
    log.info("setup complete. cores available: %d", cpu_count())


def start_admin_server(port: int = 7860):
    """Start the Flask admin server on 0.0.0.0:port in the background."""
    from .admin_server import create_app
    from .ai_agent import Agent

    global AGENT
    AGENT = AGENT or Agent()

    app = create_app()

    def _run():
        from werkzeug.serving import make_server
        srv = make_server("0.0.0.0", port, app, threaded=True)
        log.info("admin server listening on http://0.0.0.0:%d", port)
        srv.serve_forever()

    threading.Thread(target=_run, daemon=True).start()
    return port


def _try_gradio_share(port: int) -> str | None:
    """Mount the Flask app inside Gradio and get a public share URL."""
    try:
        import gradio as gr
        from .admin_server import create_app
        app = create_app()
        with gr.Blocks() as demo:
            gr.HTML("<p style='text-align:center'>StreamAI admin is mounted here.</p>")
        demo = gr.mount_gradio_app(demo, app, path="/")
        log.info("launching Gradio share tunnel…")
        demo.launch(
            server_name="0.0.0.0",
            server_port=port,
            share=True,
            prevent_thread_lock=True,
            quiet=True,
        )
        # Gradio prints the share URL to stdout; try to capture it.
        import io
        # It is logged by gradio; we return the known pattern hint.
        return "share URL is printed above (or via notebook link)"
    except Exception as e:  # noqa: BLE001
        log.warning("gradio share unavailable: %s", e)
        return None


def _tunnels(port: int):
    """Offer ngrok / cloudflare tunnnels as public-URL alternatives."""
    def _ngrok():
        try:
            _pip("pyngrok")
            from pyngrok import ngrok
            public = ngrok.connect(port)
            log.info("PUBLIC ADMIN URL (ngrok): %s", public.public_url)
        except Exception as e:
            log.warning("ngrok failed: %s", e)

    def _cloudflared():
        try:
            subprocess.run(
                ["cloudflared", "tunnel", "--url", f"http://localhost:{port}"],
                check=False,
            )
        except Exception:
            pass

    if not shutil.which("cloudflared"):
        threading.Thread(target=_ngrok, daemon=True).start()
    else:
        threading.Thread(target=_cloudflared, daemon=True).start()


def run(port: int = 7860, share: bool = True):
    """Start everything: Flask admin + public tunnel. Blocking-safe."""
    start_admin_server(port)
    if share:
        _try_gradio_share(port)
    else:
        _tunnels(port)
    env = detect_env()
    if env in ("kaggle", "colab"):
        # Keep alive + print the notebook proxy URL.
        proxy = f"https://{os.environ.get('KAGGLE_KERNEL_NAME', env)}/proxy/{port}/"
        log.info(
            "Notebook proxy URL (your sandbox): %s  — paste your stream key in the admin.",
            proxy,
        )
    log.info(
        "streamai is running. Use the public share URL in your browser, paste your "
        "YouTube stream key, upload a playlist CSV, download, bake, then Start."
    )
    # Block forever so the notebook stays alive.
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        log.info("stopped")


def quick_pipeline():
    """One-call helper: download all pending songs, bake scenes, start stream."""
    from .downloader import run_downloads
    from .scenes import bake_all
    from . import playlist as pl
    from . import streamer

    snap = run_downloads()
    ready = pl.downloaded_songs()
    bake_all(ready)
    return streamer.start([r["scene_file"] for r in pl.ready_scenes()])
