# 🎬 StreamAI — Live YouTube Streaming Studio (Kaggle + Colab)

Run a **live** music stream on YouTube from a **Kaggle** or **Google Colab**
notebook — with spotDL, a logic-driven live video engine, a public admin
dashboard, and an OpenRouter-powered AI agent that can act on your behalf.

> **Note:** this repo (`probable-potato`) is the workspace where the tool is
> being built. The actual streaming code lives in the `streamai/` package. On
> Kaggle/Colab you run `kaggle_notebook.ipynb` / `colab_notebook.ipynb`.

---

## ✨ What it does

| Feature | How |
|---|---|
| 🎵 **Full-song audio** | Downloads the **entire** track via **spotDL / yt-dlp** — never previews/clips. |
| 🖼️ **Artwork + metadata** | Fetched automatically after audio, all in **parallel** (uses every core). |
| 📺 **Live video by logic, not rendering** | One still "scene" JPG per song (blurred-200% moving background + centred artwork + song/artist text). ffmpeg turns them into a **real-time** feed with Ken-Burns motion and **fade in/out** on every song switch — pushed live to YouTube. No long video is ever pre-rendered. |
| 🚀 **Maxes out hardware** | Parallel download workers + scene baking across cores; **auto GPU→CPU encoder fallback** (h264_nvenc on a T4, libx264 otherwise); `-threads 0` for ffmpeg. |
| 🌐 **Public admin dashboard** | Paste your **stream key**, watch **download stats (X / Y)**, edit settings, **upload a playlist CSV**, control the stream — from anywhere via a share link. |
| 🤖 **AI agent** | `openrouter/free` brain with **agentic tool-calling**: edit files, run shell, manage the playlist/CSV, and control the stream — plus a file-**workspace side panel** and live chat. |

---

## 🚀 Quick start (Kaggle or Colab)

1. Open `kaggle_notebook.ipynb` (Kaggle) or `colab_notebook.ipynb` (Colab).
2. **Cell 1** — clones the repo + installs deps (`setup()`).
3. **Cell 2** — launches the admin dashboard (`run()`). Wait ~30 s, then open the
   printed **public share URL** (Gradio link).
4. In the dashboard:
   - **Stream** tab → paste your **YouTube stream key** → Save.
   - **Playlist** tab → **upload a CSV** (columns: `title,artist,source`) or add
     a Spotify/YouTube URL.
   - **⬇ Download all** → it downloads **all full songs in parallel** with a
     live **X / Y** progress meter.
   - **🎨 Bake scenes** → compose the video stills.
   - **Stream** tab → **Start** → your YouTube Live goes live. 🎉

**One-shot (no dashboard):** run `quick_pipeline()` to download → bake → start
in one call (set your stream key first via the dashboard or `settings.json`).

---

## 🔑 Getting a YouTube stream key

1. Go to **YouTube Studio → Create → Go live**.
2. Choose **Stream**, select **Custom** (or Default) → copy the **Stream key**.
3. Keep the default RTMP URL (`rtmp://a.rtmp.youtube.com/live2`) in Settings.
4. Paste the key into the dashboard → **Start**.

---

## 🤖 The AI agent

In the **AI Agent** tab you can chat with an OpenRouter agent (`openrouter/free`).
It can **perform tasks on your behalf**:

- **Files** — read / write / list / run shell in its **workspace** (side panel).
- **Stream** — start, stop, restart, report status.
- **Playlist / CSV** — add, remove, upload a whole CSV, trigger downloads, bake scenes.
- **Settings** — change resolution, FPS, song duration, fade, parallel workers, stream key.

Example prompts:
> "Download everything and start the stream."
> "Replace the playlist with this CSV: …"
> "List my workspace and show me the latest log."

The API key is read from `OPENROUTER_API_KEY` (env) **or** pasted once in the
dashboard's **AI Agent** tab (stored in `settings.json`). Default model:
`openrouter/free`.

> Set it in the notebook first: `%env OPENROUTER_API_KEY=sk-or-v1-...`
> (or add it as a Kaggle/Colab secret), otherwise paste it in the dashboard.

---

## 🔒 Security & Privacy

- The public admin URL is **password-protected** (default password `streamai`).
  **Change it** in the dashboard Settings or `settings.json` → `admin.password`.
- Your **stream key** and the **OpenRouter key** live in your notebook /
  `settings.json` — treat the share link as a credential.
- ⚠️ **Rotate the OpenRouter API key.** The key you shared in this conversation
  appeared in plain text, and although nothing is committed to the repo, treat
  it as compromised. Generate a fresh key on openrouter.ai and set it via env or
  the dashboard.
- Prefer serving over an authenticated tunnel (the Gradio share link already
  uses a random public URL).

---

## ⚙️ Configuration

Everything is editable from the dashboard, and persisted to `settings.json` in
the workspace root (`/kaggle/working`, `/content`, or `~/streamai` locally).
Key options:

| Setting | Default | Notes |
|---|---|---|
| `stream.youtube_stream_url` | `rtmp://a.rtmp.youtube.com/live2` | RTMP ingest |
| `stream.stream_key` | *(empty)* | your YouTube key |
| `stream.video_resolution` | `1280x720` | 720p by default |
| `stream.fps` | `30` | frame rate |
| `stream.video_bitrate_k` | `3000` | kbps |
| `stream.seg_duration_s` | `45` | seconds per song |
| `stream.fade_s` | `0.8` | fade in/out on switches |
| `stream.use_gpu_encoder` | `true` | use h264_nvenc if a GPU is present, **auto-fall back to libx264 (CPU)** otherwise |
| `scene.blur` | `200` | background blur % (artwork stretched) |
| `downloads.workers` | `6` | parallel downloads |
| `downloads.source` | `spotdl` | `spotdl` or `ytdlp` |
| `admin.password` | `streamai` | dashboard password |
| `agent.model` | `openrouter/free` | AI model |

---

## 📁 Layout

```
streamai/
├── __init__.py        # package metadata
├── config.py          # settings + env detection (kaggle/colab/local)
├── utils.py           # logging, parallel exec (uses all cores), helpers
├── playlist.py        # CSV playlist management + state
├── downloader.py      # parallel full-song audio + artwork + metadata
├── scenes.py          # baked scene images (blur 200% bg, artwork, text)
├── streamer.py        # ffmpeg live engine (logic-driven, fades, Ken-Burns)
├── ai_agent.py        # OpenRouter agent with agentic tools + workspace
├── admin_server.py    # public Flask admin dashboard + SSE chat
├── main.py            # entry point (setup / run / quick_pipeline)
└── templates/admin.html  # dashboard UI
kaggle_notebook.ipynb  # ready-to-run Kaggle notebook
colab_notebook.ipynb   # ready-to-run Colab notebook
requirements.txt
run_local.py           # run on your own machine for testing
```

---

## 💻 Running locally (for testing)

```bash
pip install -r requirements.txt
# put an ffmpeg binary on your PATH (or let imageio-ffmpeg handle it)
python run_local.py
```
Then open `http://localhost:7860`. (Use `run(share=True)` or an ngrok/cloudflare
tunnel to get a public URL for real streaming.)

---

## 🔮 Possible improvements / "allllll things"

- **Preview player** inside the dashboard (HLS/RTMP preview of your own feed).
- Chat overlay / on-screen viewer comments (YouTube Live API).
- Queue reordering, hot-swap song while live.
- Automatic "Now Playing" card updates via YouTube Live Streaming API.
- Playlist seeding from a Spotify playlist URL.
- Discord/Telegram bot for remote control + stats.
- Audio-only mix of the current song pushed to the RTMP (already switchable
  via `stream.enable_audio_track`).

---

Built for the fun of it. MIT-style — use at your own risk; streaming music may
require rights to the tracks you play.
