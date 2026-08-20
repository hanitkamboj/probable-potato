"""Shared helpers: logging, parallel execution, formatting, filename safety."""
from __future__ import annotations

import concurrent.futures
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime

from .config import DIRS

# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------
_configured = False
_lock = threading.Lock()


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    global _configured
    logger = logging.getLogger("streamai")
    with _lock:
        if not _configured:
            logger.setLevel(level)
            fmt = logging.Formatter(
                "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
            )
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
            try:
                logf = DIRS["logs"] / "streamai.log"
                fh = logging.FileHandler(str(logf))
                fh.setFormatter(fmt)
                logger.addHandler(fh)
            except Exception:
                pass
            _configured = True
    return logger


log = setup_logging()


def log_buffer() -> str:
    """Return the tail of the log file (for the admin dashboard)."""
    try:
        p = DIRS["logs"] / "streamai.log"
        if p.exists():
            lines = p.read_text().splitlines()[-400:]
            return "\n".join(lines)
    except Exception:
        pass
    return ""


# --------------------------------------------------------------------------
# Parallel execution — give max work to every core.
# --------------------------------------------------------------------------
def parallel_map(fn, items, workers=None, ordered=True):
    """Run ``fn(item)`` for each item across a thread pool.

    ``workers=None`` -> one thread per CPU (respecting a sane cap).
    """
    if workers is None:
        try:
            workers = max(1, min(24, os.cpu_count() or 4))
        except Exception:
            workers = 4
    results = [None] * len(items)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn, it): i for i, it in enumerate(items)}
        for fut in concurrent.futures.as_completed(futs):
            i = futs[fut]
            it = items[i]
            try:
                results[i] = fut.result()
            except Exception as e:  # noqa: BLE001
                log.error("parallel task failed for %r: %s", it, e)
                results[i] = None
    if not ordered:
        return [r for r in results if r is not None]
    return results


def cpu_count():
    try:
        return os.cpu_count() or 4
    except Exception:
        return 4


# --------------------------------------------------------------------------
# Formatting / misc
# --------------------------------------------------------------------------
def human_bytes(n: float) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def human_time(secs: float) -> str:
    secs = int(secs or 0)
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def safe_name(name: str, fallback: str = "song") -> str:
    name = re.sub(r"[^\w\-. ]+", "_", name or "").strip()
    name = re.sub(r"\s+", " ", name)
    name = name.replace(" ", "_")
    return (name or fallback)[:120]


def sanitize_text(s: str, maxlen: int = 40) -> str:
    """Escape text for ffmpeg drawtext filter expressions."""
    s = (s or "").strip()
    if len(s) > maxlen:
        s = s[: maxlen - 1].rstrip() + "…"
    # ffmpeg drawtext escaping for ' , : \
    return s.replace("\\", "\\\\").replace("'", "").replace(",", ",")


def now_epoch():
    return time.time()
