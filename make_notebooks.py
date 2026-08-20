"""Generate kaggle_notebook.ipynb and colab_notebook.ipynb from shared cells."""
import json

GIT_REPO = "https://github.com/hanitkamboj/probable-potato.git"
GIT_BRANCH = "arena/01a01d8c-probable-potato"

intro_md = """# 🎬 StreamAI — Live YouTube Studio

Runs live music streams straight from this notebook (works on **Kaggle** and **Google Colab**).

**How it works:** it downloads the *full* songs of your playlist via **spotDL / yt-dlp**
(never previews), fetches artwork + metadata in parallel, then a **logic-driven** live
engine (ffmpeg) renders a real-time feed — blurred-200% moving background, centred
artwork, song/artist text, Ken-Burns motion, and fade in/out on every song switch —
and pushes it to your YouTube stream key.

A **public admin dashboard** lets you paste your stream key, upload a playlist CSV,
watch download stats (X / Y), control the stream, and chat with an **OpenRouter-powered
AI agent** (`openrouter/free`) that can do agentic tasks (edit files, run shell, manage
the playlist/CSV, control the stream) with its own file-workspace side panel.

> ⚠️ **Security:** your stream key and the AI API key live in the notebook. Share the
> public admin link only with people you trust (it's password-protected, default `streamai`).
> **Rotate the OpenRouter key** — it was shared in plain text. See `README.md`.
"""

setup_code = """# 1) Install / update the studio code
import subprocess, sys, os

def sh(c, **kw):
    print("$", c); subprocess.run(c, shell=True, check=False, **kw)

os.makedirs("streamai-repo", exist_ok=True)
sh("git clone -b @@BRANCH@@ @@REPO@@ streamai-repo 2>/dev/null || (cd streamai-repo && git pull)")
sys.path.insert(0, os.path.join(os.getcwd(), "streamai-repo"))

# Optional: set your OpenRouter key here (get one at openrouter.ai).
# If you leave it empty, paste it once in the dashboard's AI Agent tab instead.
os.environ.setdefault("OPENROUTER_API_KEY", "")

from streamai.main import setup
setup()   # installs spotdl, yt-dlp, gradio, pillow, flask, requests
print("setup done")""".replace("@@REPO@@", GIT_REPO).replace("@@BRANCH@@", GIT_BRANCH)

run_admin_code = """# 2) Launch the public admin dashboard
#   • Run this, wait ~30s, then open the printed PUBLIC URL (Gradio share link).
#   • Paste your YouTube stream key → upload playlist CSV → Download → Bake → Start.
from streamai.main import run
run(port=7860, share=True)   # share=True = public Gradio link (works on Kaggle/Colab)
"""

alt_tunnel_code = """# 2b) (optional) If you can't use the Gradio share link, use ngrok instead.
from streamai.main import start_admin_server, _tunnels
start_admin_server(7860)
_tunnels(7860)
import time
time.sleep(999999)"""

pipeline_code = """# 3) One-shot pipeline (no dashboard needed):
#     downloads ALL pending songs (parallel) -> bakes scenes -> starts the stream.
#     First paste your stream key by editing settings.json or run the dashboard once.
from streamai.main import quick_pipeline
quick_pipeline()"""

def cell(src, kind="code"):
    return {"cell_type": kind, "metadata": {},
            "source": src.splitlines(True) if kind == "code" else src,
            "execution_count": None if kind == "code" else None,
            "outputs": [] if kind == "code" else []}

code_cells = [setup_code, run_admin_code, alt_tunnel_code, pipeline_code]
cells = [cell(intro_md, "markdown")] + [cell(c) for c in code_cells]

nb = {
    "nbformat": 4, "nbformat_minor": 5,
    "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                 "language_info": {"name": "python", "version": "3.10"}},
    "cells": cells,
}

# Kaggle version (no markdown source issue) & Colab identical content.
json.dump(nb, open("kaggle_notebook.ipynb", "w"), indent=1)
json.dump(nb, open("colab_notebook.ipynb", "w"), indent=1)
print("wrote notebooks")
