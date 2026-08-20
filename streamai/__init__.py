"""
streamai — Live YouTube streaming studio that runs on **Kaggle** and **Google Colab**.

Features
--------
* Full-song audio downloading via spotDL / yt-dlp (never previews)
* Artwork + metadata fetch, all in parallel (uses every core)
* A live video engine driven by *logic*, not pre-rendered video:
  still "scene" images are composed once (blurred 200% moving background,
  centred artwork, song/artist text) and ffmpeg turns them into a real-time
  live feed with crossfade in/out on every switch + Ken-Burns motion.
* Public admin dashboard (Gradio share link / ngrok / Cloudflare) to paste a
  stream key, watch stats, upload a CSV playlist, control the stream, chat
  with an AI agent and use its file workspace.
* An OpenRouter-powered AI agent ("openrouter/free") that can do agentic work:
  edit files, run shell, manage the playlist/CSV, control the stream, etc.
"""

__version__ = "1.0.0"
