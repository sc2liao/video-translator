"""Small helpers shared by all modules."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Hide the console window of child processes (ffmpeg, ollama) when running from the GUI.
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(Exception):
    """Raised when the user cancels a running job."""


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def eta(started, frac):
    """' (about 3 min left)' from the start time and the fraction done; '' when unknown."""
    import time
    if not frac or frac <= 0.02 or frac >= 1:
        return ""
    left = (time.time() - started) * (1 - frac) / frac
    return f" (about {max(1, round(left / 60))} min left)" if left >= 60 else f" (about {int(left)} s left)"


def fmt_time(sec):
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"
