#!/usr/bin/env python3
"""Video Translator command line. Run with the project's Python:

  .venv\\Scripts\\python vt.py text  notes.txt --tgt en
  .venv\\Scripts\\python vt.py video talk.mp4 --tgt zh-TW --burn --bilingual --docx
  .venv\\Scripts\\python vt.py video talk.ja.srt --tgt en          (translate a subtitle file)
  .venv\\Scripts\\python vt.py burn  talk.mp4 talk.zh-TW.ass      (after editing the subtitles)
  .venv\\Scripts\\python vt.py models                             (installed / recommended models)
  .venv\\Scripts\\python vt.py hwinfo                             (hardware and recommendations)

Defaults come from settings.json (written by setup, changed in the GUI's Settings window);
options given here apply to this run only.
"""
import argparse
import sys
import threading
import time
from pathlib import Path

from translator import hardware, video
from translator.common import Cancelled
from translator.languages import SOURCES, TARGETS
from translator.llm import Ollama, OllamaError
from translator.pipeline import Job, Pipeline
from translator.settings import Settings


class Console:
    """Log lines plus a one-line progress display."""

    def __init__(self):
        self.tty = sys.stderr.isatty()
        self.last_pct, self.last_t, self.shown = -1, 0.0, False

    def log(self, msg):
        if self.shown:
            sys.stderr.write("\r" + " " * 79 + "\r")
            self.shown = False
        print(msg, flush=True)

    def progress(self, frac, msg):
        pct = int(frac * 100)
        now = time.time()
        if self.tty:
            if pct != self.last_pct or now - self.last_t > 0.5:
                sys.stderr.write(f"\r[{pct:3d}%] {msg[:70]:<70}")
                sys.stderr.flush()
                self.shown = True
                self.last_pct, self.last_t = pct, now
        elif pct // 10 != self.last_pct // 10:
            print(f"[{pct:3d}%] {msg}", file=sys.stderr, flush=True)
            self.last_pct = pct


def apply_overrides(s, a):
    for opt, key in (("model", "llm_model"), ("batch", "batch_size"), ("whisper_model", "whisper_model"),
                     ("beam", "whisper_beam_size"), ("device", "whisper_device"),
                     ("encoder", "video_encoder"), ("glossary", "glossary")):
        value = getattr(a, opt, None)
        if value is not None:
            setattr(s, key, "" if value == "none" else value)


def run_jobs(a, s, con):
    pipe = Pipeline(s, log=con.log, progress=con.progress, cancel=threading.Event())
    failed = 0
    for f in a.files:
        path = Path(f)
        if not path.exists():
            con.log(f"Not found: {path}")
            failed += 1
            continue
        job = Job(path=path, tgt=a.tgt, src=a.src, burn=getattr(a, "burn", False),
                  bilingual=getattr(a, "bilingual", False), txt=not getattr(a, "no_txt", False),
                  docx=a.docx, out_dir=Path(a.out_dir) if a.out_dir else None)
        con.log(f"=== {path.name}")
        t0 = time.time()
        try:
            if job.kind == "text":
                outputs = pipe.run_text(job)
            else:
                outputs = pipe.finish(pipe.prepare(job))
        except (OllamaError, RuntimeError, ValueError, OSError) as e:
            con.log(f"Error: {e}")
            failed += 1
            continue
        con.log(f"Done in {time.time() - t0:.0f}s:")
        for p in outputs:
            con.log(f"  {p}")
    return 1 if failed else 0


def cmd_models(s):
    client = Ollama(s.ollama_host)
    print(f"Current translation model: {s.llm_model}   (speech model: Whisper {s.whisper_model})")
    rec = s.recommended or hardware.recommend()
    print(f"Recommended for this PC:   {rec['llm_model']}   (speech model: Whisper {rec['whisper_model']})")
    try:
        models = client.list_models()
        print("Downloaded translation models:")
        for m in models:
            print(f"  {m['name']:<24} {m['size_gb']:.1f} GB")
    except OllamaError as e:
        print(e)
    print("Change it in the GUI (Settings), or for one run: vt.py ... --model qwen3:4b")
    return 0


def cmd_hwinfo():
    rec = hardware.recommend()
    print("This PC:", hardware.describe(rec["hw"]))
    for r in rec["reasons"]:
        print(" -", r)
    try:
        encs = video.working_encoders()
        print("Video encoders that work here:", ", ".join(video.ENCODER_NAMES[e] for e in encs))
    except RuntimeError as e:
        print(e)
    return 0


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("files", nargs="+", help="input files")
    common.add_argument("--tgt", required=True, choices=TARGETS, help="target language")
    common.add_argument("--src", default="auto", choices=SOURCES, help="source language (default: auto)")
    common.add_argument("--model", help="translation model, e.g. qwen3:8b")
    common.add_argument("--batch", type=int, help="lines per translation request")
    common.add_argument("--glossary", help="glossary file, or 'none'")
    common.add_argument("--docx", action="store_true", help="also write a Word document")
    common.add_argument("--out-dir", help="output folder (default: next to the input)")

    ap = argparse.ArgumentParser(prog="vt", description="Translate videos, subtitles and text "
                                 "between Japanese, English and Traditional Chinese.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("text", parents=[common], help="translate text files")
    v = sub.add_parser("video", parents=[common], help="videos/audio (speech) or .srt subtitle files")
    v.add_argument("--burn", action="store_true", help="also burn the subtitles into a new .mp4")
    v.add_argument("--bilingual", action="store_true", help="show original and translation")
    v.add_argument("--no-txt", action="store_true", help="do not write .txt files")
    v.add_argument("--whisper-model", help="speech model: tiny, base, small, medium, large-v3-turbo, large-v3")
    v.add_argument("--beam", type=int, help="speech beam size: 1 fastest ... 5 most accurate")
    v.add_argument("--device", choices=["auto", "cpu", "cuda"], help="speech recognition device")
    v.add_argument("--encoder", choices=["auto", *video.ENCODER_ARGS], help="video encoder for --burn")
    b = sub.add_parser("burn", help="burn an existing .ass/.srt file into a new video")
    b.add_argument("video")
    b.add_argument("subs")
    b.add_argument("--out", help="output video (default: <video>.subtitled.mp4)")
    b.add_argument("--encoder", choices=["auto", *video.ENCODER_ARGS])
    sub.add_parser("models", help="show downloaded, current and recommended models")
    sub.add_parser("hwinfo", help="show hardware, recommendations and working video encoders")
    a = ap.parse_args()

    s = Settings.load()
    apply_overrides(s, a)
    con = Console()
    try:
        if a.cmd in ("text", "video"):
            return run_jobs(a, s, con)
        if a.cmd == "burn":
            out = Pipeline(s, log=con.log, progress=con.progress).burn_file(a.video, a.subs, a.out)
            con.log(f"Wrote {out}")
            return 0
        if a.cmd == "models":
            return cmd_models(s)
        return cmd_hwinfo()
    except (Cancelled, KeyboardInterrupt):
        con.log("Cancelled.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
