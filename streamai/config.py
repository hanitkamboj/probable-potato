"""Central configuration, environment detection and persisted settings.

Works identically on Kaggle, Google Colab and local machines. Everything the
admin dashboard / agent can tweak is stored in a JSON settings file so changes
survive restarts of the notebook.
"""
from __future__ import annotations

import json
import os
import platform
from pathlib import Path

# --------------------------------------------------------------------------
# Secrets
# --------------------------------------------------------------------------
# The OpenRouter free API key used as the AI agent's "brain".
# *Never* hard-code live secrets. We read from the environment first. If unset,
# the admin dashboard's AI tab has a field to paste the key (persisted to
# settings.json). Committing a live key triggers GitHub secret scanning and is a
# security risk, so the default is empty. Set OPENROUTER_API_KEY in the notebook
# env, or paste it once in the dashboard.
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
# How strongly the agent should self-direct vs. follow the user.
AGENT_TEMPERATURE = float(os.environ.get("AGENT_TEMPERATURE", "0.4"))

# --------------------------------------------------------------------------
# Environment detection (Kaggle / Colab / local)
# --------------------------------------------------------------------------
def detect_env() -> str:
    """Return one of ``"kaggle"``, ``"colab"`` or ``"local"``."""
    if os.path.isdir("/kaggle/working") or os.environ.get("KAGGLE_KERNEL_RUN_TYPE"):
        return "kaggle"
    if "COLAB_GPU" in os.environ or os.path.isdir("/content"):
        return "colab"
    return "local"


def get_workspace_root() -> Path:
    """Path where all songs / artwork / scenes / agent files live."""
    env = detect_env()
    if env == "kaggle":
        root = Path("/kaggle/working")
    elif env == "colab":
        root = Path("/content")
    else:
        root = Path(os.environ.get("STREAMAI_ROOT", str(Path.home() / "streamai")))
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_dirs() -> dict:
    """Create and return the important directory layout."""
    root = get_workspace_root()
    d = {
        "root": root,
        "audio": root / "audio",
        "art": root / "artwork",
        "scenes": root / "scenes",
        "downloads": root / "downloads",
        "workspace": root / "ai_workspace",  # AI agent's file side-panel
        "logs": root / "logs",
        "cache": root / "cache",
    }
    for v in d.values():
        v.mkdir(parents=True, exist_ok=True)
    return d


DIRS = get_dirs()
SETTINGS_FILE = DIRS["root"] / "settings.json"

# --------------------------------------------------------------------------
# Defaults
# --------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "env": detect_env(),
    "stream": {
        "youtube_stream_url": "rtmp://a.rtmp.youtube.com/live2",
        "stream_key": "",
        "video_resolution": "1280x720",
        "fps": 30,
        "video_bitrate_k": 3000,
        "audio_bitrate_k": 128,
        "seg_duration_s": 45,          # seconds each song plays before switching
        "fade_s": 0.8,                 # fade in/out duration on song switches
        "zoom": 0.045,                 # Ken-Burns motion strength (per scene)
        "loop": True,                  # loop the playlist forever
        "use_gpu_encoder": True,       # try h264_nvenc on T4 GPU, fallback libx264
        "enable_audio_track": False,   # pass a music mix to the RTMP (optional)
    },
    "scene": {
        "blur": 200,                   # background is artwork blurred 200%
        "bg_scale": 1.18,              # stretch beyond screen so motion has room
        "art_size": 0.82,              # artwork occupies ~82% of frame height
        "art_round": 28,               # rounded-corner radius on artwork
        "show_text": True,
        "text_font_px": 44,            # song-name font height
        "artist_font_px": 30,
    },
    "downloads": {
        "workers": 6,                  # parallel download workers (uses all cores)
        "source": "spotdl",            # "spotdl" | "ytdlp"
        "audio_format": "mp3",
        "quality": "best",
    },
    "admin": {
        "password": "streamai",        # protect the public admin panel
        "ai_side_panel": True,         # show the agent's file workspace panel
    },
    "agent": {
        "model": OPENROUTER_MODEL,
        "api_key": OPENROUTER_API_KEY,
        "temperature": AGENT_TEMPERATURE,
        "max_iterations": 30,          # max agentic tool-call steps per turn
    },
}

_settings: dict | None = None


def load_settings() -> dict:
    global _settings
    if _settings is not None:
        return _settings
    if SETTINGS_FILE.exists():
        try:
            stored = json.loads(SETTINGS_FILE.read_text())
            _deep_merge(DEFAULT_SETTINGS, stored)
            _settings = DEFAULT_SETTINGS
            _settings["env"] = detect_env()
            return _settings
        except Exception:
            pass
    _settings = json.loads(json.dumps(DEFAULT_SETTINGS))
    _settings["env"] = detect_env()
    save_settings()
    return _settings


def save_settings():
    global _settings
    if _settings is None:
        load_settings()
    SETTINGS_FILE.write_text(json.dumps(_settings, indent=2, default=str))
    return _settings


def update_settings(patch: dict) -> dict:
    """Recursively merge ``patch`` into the current settings and save."""
    _deep_merge(_settings, patch)
    save_settings()
    return _settings


def _deep_merge(base: dict, patch: dict):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


def get_agent_key():
    s = load_settings()
    return s.get("agent", {}).get("api_key") or OPENROUTER_API_KEY
