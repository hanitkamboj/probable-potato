"""Bake one still "scene" per song.

The live stream is driven by *logic* — we compose one JPG per song here
(blurred-200% moving background + centred artwork + song/artist text) and let
ffmpeg animate it in real time with a Ken-Burns pan/zoom and fade in/out on
every switch. No long video is ever pre-rendered, so it stays live and light.

These stills are produced in parallel (one per core) and reused by the loop.
"""
from __future__ import annotations

import io
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import DIRS, load_settings
from .utils import log, parallel_map, safe_name

_font_cache = {}


def _font(px: int):
    if px in _font_cache:
        return _font_cache[px]
    for name in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "Arial.ttf"):
        try:
            f = ImageFont.truetype(name, px)
            _font_cache[px] = f
            return f
        except Exception:
            continue
    _font_cache[px] = ImageFont.load_default()
    return _font_cache[px]


def _cover(img: Image.Image, target: tuple[int, int]) -> Image.Image:
    """Scale+center-crop to cover the target box."""
    return _resize_cover(img, target)


def _resize_cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    tw, th = size
    iw, ih = img.size
    scale = max(tw / iw, th / ih)
    nw, nh = int(iw * scale + 0.5), int(ih * scale + 0.5)
    img = img.resize((nw, nh), Image.LANCZOS)
    x = (nw - tw) // 2
    y = (nh - th) // 2
    return img.crop((x, y, x + tw, y + th))


def _rounded(img: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([0, 0, *img.size], radius=radius, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def _draw_shadow(base: Image.Image, box, radius: int):
    """Draw a soft drop-shadow behind the artwork box."""
    try:
        shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        x0, y0, x1, y1 = box
        pad = 24
        sd.rounded_rectangle(
            [x0 - pad, y0 - pad, x1 + pad, y1 + pad],
            radius=radius + pad, fill=(0, 0, 0, 160),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(22))
        base.alpha_composite(shadow)
    except Exception:
        pass


def make_placeholder_art(path: Path, label: str = "Loading..."):
    """A gradient placeholder used when artwork is missing (download fallback)."""
    w, h = 512, 512
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        c = (20 + int(235 * y / h), int(60 + 120 * y / h), 120 + int(80 * y / h))
        d.line([(0, y), (w, y)], fill=c)
    d.text((w // 2, h // 2), str(label)[:24], fill="white",
           anchor="mm", font=_font(40))
    img.save(path, "JPEG", quality=90)


def bake_one(entry: dict) -> str | None:
    """Compose + save the scene for one song. Returns the scene path."""
    try:
        settings = load_settings()
        sc = settings["scene"]
        res = tuple(int(x) for x in settings["stream"]["video_resolution"].lower().split("x"))
        fade_margin = 24  # room for the Ken-Burns pan without showing edges
        bg_w = int(res[0] * sc["bg_scale"]) + 2 * fade_margin
        bg_h = int(res[1] * sc["bg_scale"]) + 2 * fade_margin

        art_path = Path(entry.get("artwork_file") or "")
        if not art_path.exists():
            art = Image.new("RGB", (512, 512), (30, 30, 60))
        else:
            art = Image.open(art_path).convert("RGB")

        # --- background: artwork, stretched to cover, blurred 200% -----------
        bg = _cover(art, (bg_w, bg_h))
        blur_r = max(30, int(res[0] * sc["blur"] / 1000))
        bg = bg.filter(ImageFilter.GaussianBlur(blur_r))

        frame = bg.convert("RGBA")

        # --- centred artwork ---------------------------------------------------
        art_h = int(res[1] * sc["art_size"])
        art_w = int(art_h * art.width / art.height)
        art_cover = _cover(art, (art_w, art_h))
        art_cover = _rounded(art_cover, int(sc["art_round"]))
        ax = (bg_w - art_w) // 2
        ay = (bg_h - art_h) // 2
        _draw_shadow(frame, (ax, ay, ax + art_w, ay + art_h), int(sc["art_round"]))
        frame.alpha_composite(art_cover, (ax, ay))

        # --- text ---------------------------------------------------------------
        if sc["show_text"]:
            frame = _draw_text(frame, entry, sc, res)

        img = frame.convert("RGB")
        out = DIRS["scenes"] / (safe_name(f"{entry['title']}_{entry['artist']}") + ".jpg")
        img.save(out, "JPEG", quality=92)
        return str(out)
    except Exception as e:  # noqa: BLE001
        log.error("scene bake failed for %r: %s", entry.get("title"), e)
        return None


def _draw_text(frame, entry, sc, res) -> Image.Image:
    d = ImageDraw.Draw(frame)
    title = str(entry.get("title") or "").strip() or "LIVE"
    artist = str(entry.get("artist") or "").strip() or "Unknown Artist"
    # truncate to fit width
    max_w = int(res[0] * 0.9)
    tf = _font(int(sc["text_font_px"]))
    while d.textlength(title, font=tf) > max_w and len(title) > 3:
        title = title[:-1]
    af = _font(int(sc["artist_font_px"]))
    while d.textlength(artist, font=af) > max_w and len(artist) > 3:
        artist = artist[:-1]

    cx = res[0] // 2
    title_y = res[1] - 92
    artist_y = res[1] - 44
    # text shadow
    for dx, dy in ((-2, -2), (2, 2)):
        d.text((cx + dx, title_y + dy), title, font=tf, fill=(0, 0, 0, 220), anchor="mm")
        d.text((cx + dx, artist_y + dy), artist, font=af, fill=(0, 0, 0, 220), anchor="mm")
    d.text((cx, title_y), title, font=tf, fill=(255, 255, 255), anchor="mm")
    d.text((cx, artist_y), artist, font=af, fill=(225, 225, 235), anchor="mm")
    return frame


def bake_all(entries, workers: int | None = None) -> list[str]:
    """Bake scenes for all entries in parallel."""
    log.info("baking %d scenes (parallel)", len(entries))
    results = parallel_map(bake_one, entries, workers=workers)
    done = [r for r in results if r]
    log.info("baked %d/%d scenes", len(done), len(entries))
    return done
