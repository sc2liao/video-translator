"""ffmpeg helpers: find ffmpeg, read video info, pick a hardware encoder, burn in subtitles.

Burn-in re-encodes every frame, so the encoder matters most. Hardware encoders are tried
first (NVIDIA NVENC, Intel Quick Sync, AMD AMF), then the libx264 software encoder with a
fast preset. Audio is copied unchanged when the MP4 container allows it.
"""
import glob
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .common import NOWIN, Cancelled, eta, fmt_time

ENCODER_ARGS = {
    "h264_nvenc": ["-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0"],
    "h264_qsv": ["-preset", "veryfast", "-global_quality", "22"],
    "h264_amf": ["-quality", "speed", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22"],
    "libx264": ["-preset", "veryfast", "-crf", "21"],
}
ENCODER_NAMES = {
    "h264_nvenc": "NVIDIA GPU (NVENC)",
    "h264_qsv": "Intel Quick Sync",
    "h264_amf": "AMD GPU (AMF)",
    "libx264": "CPU (libx264)",
}
COPY_AUDIO = {"aac", "mp3", "ac3", "eac3"}
_working = None


def _find(tool):
    exe = shutil.which(tool)
    if exe:
        return exe
    local = os.environ.get("LOCALAPPDATA")
    if local:  # installed by winget in this session, PATH not refreshed yet
        cands = [os.path.join(local, "Microsoft", "WinGet", "Links", f"{tool}.exe")]
        cands += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*",
                                        "*", "bin", f"{tool}.exe"))
        for c in cands:
            if os.path.isfile(c):
                return c
    raise RuntimeError(f"{tool} was not found. Run setup.bat to install ffmpeg.")


def ffmpeg():
    return _find("ffmpeg")


def ffprobe():
    return _find("ffprobe")


def probe(path):
    """{'width', 'height', 'duration', 'video_codec', 'audio_codec'}; width 0 = no video."""
    r = subprocess.run([ffprobe(), "-v", "error", "-print_format", "json", "-show_streams",
                        "-show_format", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    if r.returncode != 0:
        raise RuntimeError(f"Cannot read {Path(path).name}: {r.stderr.strip()[:300]}")
    d = json.loads(r.stdout or "{}")
    info = {"width": 0, "height": 0, "video_codec": None, "audio_codec": None,
            "duration": float(d.get("format", {}).get("duration") or 0)}
    for s in d.get("streams", []):
        kind = s.get("codec_type")
        if kind == "video" and not info["video_codec"] and not s.get("disposition", {}).get("attached_pic"):
            w, h = s.get("width", 0), s.get("height", 0)
            rot = 0
            for sd in s.get("side_data_list") or []:
                if "rotation" in sd:
                    rot = int(float(sd["rotation"]))
            rot = rot or int(s.get("tags", {}).get("rotate", 0) or 0)
            if abs(rot) % 180 == 90:  # phone videos: ffmpeg rotates them while decoding
                w, h = h, w
            info.update(width=w, height=h, video_codec=s.get("codec_name"))
        elif kind == "audio" and not info["audio_codec"]:
            info["audio_codec"] = s.get("codec_name")
    return info


def _encoder_works(enc):
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
           "color=c=black:s=256x256:d=0.2", "-frames:v", "3", "-c:v", enc, "-f", "null", "-"]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=30, creationflags=NOWIN).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def working_encoders():
    """All encoders that work on this PC, best first (tested once per run; for display)."""
    global _working
    if _working is None:
        _working = [e for e in ENCODER_ARGS if _encoder_works(e)]
    return list(_working)


def _best_hw_encoder():
    """First working hardware encoder, remembered in cache/encoders.json per ffmpeg build."""
    from .common import ROOT
    exe = ffmpeg()
    key = f"{exe}|{os.path.getmtime(exe)}"
    cache = ROOT / "cache" / "encoders.json"
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved.get("key") == key:
            return saved.get("hw")
    except (OSError, ValueError):
        pass
    hw = next((e for e in ENCODER_ARGS if e != "libx264" and _encoder_works(e)), None)
    try:
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps({"key": key, "hw": hw}), encoding="utf-8")
    except OSError:
        pass
    return hw


def pick_encoders(preferred="auto"):
    """Encoders to try, in order; libx264 is always the final fallback."""
    if preferred in ENCODER_ARGS:
        first = preferred
    else:
        first = _best_hw_encoder() or "libx264"
    return [first] if first == "libx264" else [first, "libx264"]


def _run(cmd, cwd, duration, progress, cancel):
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace", creationflags=NOWIN)
    err, started = [], time.time()
    reader = threading.Thread(target=lambda: err.extend(p.stderr), daemon=True)
    reader.start()
    try:
        for line in p.stdout:
            if cancel is not None and cancel.is_set():
                p.kill()
                p.wait()
                raise Cancelled()
            if progress and duration and line.startswith("out_time_us="):
                value = line.split("=", 1)[1].strip()
                if value.isdigit():
                    t = int(value) / 1e6
                    frac = min(t / duration, 1.0)
                    progress(frac, f"Burning subtitles {fmt_time(t)} / {fmt_time(duration)}{eta(started, frac)}")
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    reader.join(timeout=5)
    return p.returncode, "".join(err[-20:])


def burn(video, subs, out, encoder="auto", info=None, progress=None, cancel=None, log=print):
    """Write a new video with the subtitles drawn in. Returns the encoder used."""
    info = info or probe(video)
    video, out = Path(video).resolve(), Path(out).resolve()  # ffmpeg runs in a temp folder
    if video == out:
        raise ValueError("The output video must be a new file.")
    audio = info.get("audio_codec")
    audio_args = (["-c:a", "copy"] if audio in COPY_AUDIO else ["-c:a", "aac", "-b:a", "192k"]) if audio else []
    with tempfile.TemporaryDirectory() as tmp:
        # ffmpeg's filter syntax makes Windows paths painful; use a plain name in a temp folder.
        local = Path(tmp) / ("subs" + Path(subs).suffix.lower())
        shutil.copyfile(subs, local)
        last_err = ""
        for enc in pick_encoders(encoder):
            pix = "nv12" if enc.endswith("_qsv") else "yuv420p"
            cmd = [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
                   "-i", str(video), "-map", "0:v:0", "-map", "0:a?",
                   "-vf", f"subtitles={local.name},format={pix}",
                   "-c:v", enc, *ENCODER_ARGS[enc], *audio_args, "-movflags", "+faststart", str(out)]
            log(f"Burning subtitles with {ENCODER_NAMES.get(enc, enc)} ...")
            t0 = time.time()
            try:
                rc, last_err = _run(cmd, tmp, info.get("duration"), progress, cancel)
            except Cancelled:
                out.unlink(missing_ok=True)
                raise
            if rc == 0:
                dt = time.time() - t0
                log(f"Burned {fmt_time(info.get('duration'))} of video in {dt:.1f}s "
                    f"({info.get('duration', 0) / max(dt, 0.1):.1f}x real time).")
                return enc
            log(f"  {enc} failed, trying the next encoder")
            out.unlink(missing_ok=True)
    raise RuntimeError(f"ffmpeg could not burn the subtitles:\n{last_err.strip()}")
