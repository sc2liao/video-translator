"""Run a job end to end: a text file, a subtitle file (.srt) or a video -> translated outputs.

Videos run in two steps so the GUI can show a review/edit table in between:
    prepared = pipeline.prepare(job)     # speech-to-text + translation
    outputs  = pipeline.finish(prepared) # write .ass/.srt/.txt/.docx, burn-in
Text files run in one step: pipeline.run_text(job).
"""
import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from . import export, video
from .common import ROOT, fmt_time
from .glossary import Glossary
from .languages import LANG_NAMES, is_cjk
from .llm import ModelMissing, Ollama
from .subtitles import (_join, build_cues, fix_timing, guess_lang, read_srt, sentences, split_long,
                        write_ass, write_srt)
from .translate import Translator

CACHE_DIR = ROOT / "cache"
MEDIA_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".ts", ".mts",
             ".mpg", ".mpeg", ".3gp", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
SUBTITLE_EXT = {".srt"}


@dataclass
class Job:
    path: Path
    tgt: str
    src: str = "auto"
    burn: bool = False
    bilingual: bool = False
    txt: bool = True
    docx: bool = False
    out_dir: Optional[Path] = None

    @property
    def kind(self):
        ext = self.path.suffix.lower()
        return "media" if ext in MEDIA_EXT else "subtitles" if ext in SUBTITLE_EXT else "text"


@dataclass
class Prepared:
    job: Job
    cues: list
    src_lang: Optional[str]
    info: dict


class Pipeline:
    def __init__(self, settings, log=print, progress=None, cancel=None):
        self.s = settings
        self.log = log
        self.on_progress = progress
        self.cancel = cancel
        self.client = Ollama(settings.ollama_host, keep_alive=settings.llm_keep_alive)
        self.glossary = None
        self._glossary_key = None
        self._transcriber = None
        self._transcriber_key = None

    # ------------------------------------------------------------------ helpers
    def _progress(self, a, b):
        def cb(frac, msg=""):
            if self.on_progress:
                self.on_progress(a + (b - a) * max(0.0, min(1.0, frac or 0.0)), msg)
        return cb

    def _load_glossary(self):
        path = self.s.glossary_path()
        key = (str(path), path.stat().st_mtime) if path else None
        if key != self._glossary_key:
            self.glossary = Glossary.load(path) if path else None
            self._glossary_key = key
            if self.glossary:
                self.log(f"Glossary: {path.name} ({len(self.glossary.rows)} terms)")

    def translator(self):
        self._load_glossary()
        return Translator(self.client, self.s.llm_model, self.glossary, self.s.batch_size, self.log)

    def check_llm(self):
        self.client.ensure_running()
        if not self.client.has_model(self.s.llm_model):
            raise ModelMissing(self.s.llm_model)

    def _preload(self):
        try:
            self.client.preload(self.s.llm_model)
        except Exception:
            pass  # only an optimisation; translation reports real errors

    def retranslate(self, texts, src, tgt):
        """Translate a few lines again (used by the GUI review table)."""
        self.check_llm()
        return self.translator().translate(texts, tgt, src or "auto", cancel=self.cancel)

    # ------------------------------------------------------------------ text files
    def run_text(self, job):
        lines = export.read_text_file(job.path)
        self.log(f"{job.path.name}: {len(lines)} lines -> {LANG_NAMES[job.tgt]}")
        self.check_llm()
        out = self.translator().translate(lines, job.tgt, job.src,
                                          progress=self._progress(0, 0.97), cancel=self.cancel)
        out_dir = Path(job.out_dir or job.path.parent)
        out_dir.mkdir(parents=True, exist_ok=True)
        txt = out_dir / f"{job.path.stem}.{job.tgt}.txt"
        if txt.resolve() == job.path.resolve():
            txt = out_dir / f"{job.path.stem}.{job.tgt}.translated.txt"
        export.write_txt(txt, out)
        outputs = [txt]
        if job.docx:
            p = txt.with_suffix(".docx")
            src_col = LANG_NAMES.get(job.src, "Original")
            export.write_docx(p, job.path.name, [f"Original ({src_col})" if job.src in LANG_NAMES else "Original",
                                                 f"Translation ({LANG_NAMES[job.tgt]})"],
                              list(zip(lines, out)), col_langs=[job.src, job.tgt],
                              info_lines=self._info_lines(job))
            outputs.append(p)
        self._progress(0, 1)(1, "Done")
        return outputs

    # ------------------------------------------------------------------ videos / subtitles
    def prepare(self, job):
        """Speech-to-text (or read .srt) and translation. Returns Prepared for review/finish."""
        translate_needed = job.src != job.tgt
        if job.kind == "subtitles":
            cues = read_srt(job.path)
            if not cues:
                raise RuntimeError(f"No subtitles found in {job.path.name}.")
            lang = job.src if job.src != "auto" else guess_lang(cues, "src")
            info, t_end = {}, 0.0
        else:
            info = video.probe(job.path)
            if translate_needed:
                self.check_llm()  # fail early, before a long transcription
                hw = (self.s.recommended or {}).get("hw", {})
                if hw.get("nvidia") or hw.get("apple_silicon") or hw.get("cores", 0) >= 8:
                    # load the translation model while Whisper runs; on a small CPU-only PC
                    # this slows transcription more than it saves, so it is skipped there
                    threading.Thread(target=self._preload, daemon=True).start()
            t_end = 0.35 if job.burn else 0.45
            if not translate_needed:
                t_end = 0.7 if job.burn else 0.95
            segs, lang = self._transcribe(job, self._progress(0, t_end))
            if not segs:
                raise RuntimeError("No speech was found in the audio.")
            cues = build_cues(segs, lang or "en")

        if lang == job.tgt:
            for c in cues:
                c.tgt = c.src
        else:
            if job.kind == "subtitles":
                self.check_llm()
            cjk = is_cjk(lang)
            texts = []
            for c in cues:
                joined = ""
                for part in c.src.split("\n"):
                    joined = _join(joined, part.strip(), cjk)
                texts.append(joined)
            self.log(f"Translating {len(cues)} subtitles: "
                     f"{LANG_NAMES.get(lang, 'unknown language')} -> {LANG_NAMES[job.tgt]}")
            p_end = 0.95 if job.kind == "subtitles" else (0.7 if job.burn else 0.95)
            out = self.translator().translate(texts, job.tgt, lang or "auto",
                                              progress=self._progress(t_end, p_end), cancel=self.cancel)
            for c, t in zip(cues, out):
                c.tgt = t
        if job.kind != "subtitles":
            cues = split_long(cues, job.tgt, lang)
            fix_timing(cues, job.tgt)
        return Prepared(job, cues, lang, info)

    def finish(self, prep):
        """Write subtitle/text/Word files and, if asked, burn the subtitles into a new video."""
        job, cues, info = prep.job, prep.cues, prep.info
        out_dir = Path(job.out_dir or job.path.parent)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem, tgt = job.path.stem, job.tgt
        src = prep.src_lang or "src"
        translated = src != tgt
        bilingual = job.bilingual and translated
        start = 0.7 if job.burn else 0.95
        self._progress(start, 1)(0, "Writing files")

        ass = out_dir / f"{stem}.{tgt}.ass"
        write_ass(ass, cues, tgt, src, bilingual, info.get("width") or 1920,
                  info.get("height") or 1080, self.s.fonts)
        srt = out_dir / f"{stem}.{tgt}.srt"
        if srt.resolve() == job.path.resolve():
            srt = out_dir / f"{stem}.{tgt}.translated.srt"
        write_srt(srt, cues, tgt, src_lang=src if bilingual else None)
        outputs = [ass, srt]
        if translated and job.kind == "media":
            p = out_dir / f"{stem}.{src}.srt"
            write_srt(p, cues, src, field="src")
            outputs.append(p)
        sents = sentences(cues, src, tgt)  # whole sentences for the text outputs
        if job.txt:
            p = out_dir / f"{stem}.{tgt}.txt"
            export.write_txt(p, [t for _, _, t in sents])
            outputs.append(p)
            if translated and job.kind == "media":
                p = out_dir / f"{stem}.{src}.txt"
                export.write_txt(p, [s for _, s, _ in sents])
                outputs.append(p)
        if job.docx:
            p = out_dir / f"{stem}.{tgt}.docx"
            if translated:
                headers = ["Time", f"Original ({LANG_NAMES.get(src, src)})", f"Translation ({LANG_NAMES[tgt]})"]
                rows = [(fmt_time(start), s, t) for start, s, t in sents]
                widths, langs = [1.6, 7.7, 7.7], [None, src, tgt]
            else:
                headers = ["Time", f"Transcript ({LANG_NAMES[tgt]})"]
                rows = [(fmt_time(start), t) for start, _, t in sents]
                widths, langs = [1.6, 15.4], [None, tgt]
            export.write_docx(p, job.path.name, headers, rows, col_langs=langs,
                              info_lines=self._info_lines(job, src), col_widths_cm=widths)
            outputs.append(p)

        if job.burn:
            if not info.get("width"):
                self.log("This file has no video picture, so nothing to burn the subtitles into.")
            else:
                out = out_dir / f"{stem}.{tgt}.mp4"
                video.burn(job.path, ass, out, self.s.video_encoder, info,
                           progress=self._progress(start, 1), cancel=self.cancel, log=self.log)
                outputs.append(out)
        self._progress(0, 1)(1, "Done")
        return outputs

    # ------------------------------------------------------------------ internals
    def _info_lines(self, job, src=None):
        src = src or job.src
        return [f"Source: {job.path.name}",
                f"Languages: {LANG_NAMES.get(src, 'auto-detect')} -> {LANG_NAMES[job.tgt]}",
                f"Translation model: {self.s.llm_model}" + (
                    f" · Speech model: Whisper {self.s.whisper_model}" if job.kind == "media" else ""),
                f"Created: {datetime.now():%Y-%m-%d %H:%M}"]

    def _get_transcriber(self):
        key = (self.s.whisper_model, self.s.whisper_device, self.s.cpu_threads)
        if self._transcriber is None or self._transcriber_key != key:
            from .transcribe import Transcriber
            self.log(f"Loading speech model '{self.s.whisper_model}' "
                     "(the first use downloads it, which can take a few minutes) ...")
            self._transcriber = Transcriber(*key, log=self.log)
            self._transcriber_key = key
        return self._transcriber

    def _transcribe(self, job, progress):
        """Speech segments, from the cache when this file was transcribed before."""
        st = job.path.stat()
        key = hashlib.sha1(f"{job.path.resolve()}|{st.st_size}|{st.st_mtime_ns}|"
                           f"{self.s.whisper_model}|{job.src}".encode("utf-8")).hexdigest()[:20]
        cache = CACHE_DIR / f"{key}.json"
        if cache.exists():
            try:
                d = json.loads(cache.read_text(encoding="utf-8"))
                self.log(f"Using the saved transcript (speech model {self.s.whisper_model}).")
                progress(1, "Transcript loaded")
                return [tuple(s) for s in d["segments"]], d["language"]
            except (OSError, ValueError, KeyError):
                pass
        tr = self._get_transcriber()
        self.log(f"Transcribing with Whisper {self.s.whisper_model} on the {tr.device.upper()} ...")
        t0 = time.time()
        segs, lang, dur = tr.transcribe(job.path, None if job.src == "auto" else job.src,
                                        beam_size=self.s.whisper_beam_size, progress=progress,
                                        cancel=self.cancel)
        dt = time.time() - t0
        self.log(f"Transcribed {fmt_time(dur)} of audio in {fmt_time(dt)} "
                 f"({dur / max(dt, 0.1):.1f}x real time), {len(segs)} segments.")
        CACHE_DIR.mkdir(exist_ok=True)
        cache.write_text(json.dumps({"language": lang, "duration": dur, "segments": segs},
                                    ensure_ascii=False), encoding="utf-8")
        return segs, lang

    def burn_file(self, video_path, subs_path, out_path=None):
        """Burn an existing (possibly hand-edited) .ass or .srt into a new video."""
        video_path, subs_path = Path(video_path), Path(subs_path)
        info = video.probe(video_path)
        out = Path(out_path) if out_path else video_path.with_name(
            f"{video_path.stem}.subtitled.mp4")
        if subs_path.suffix.lower() == ".srt":  # style it like our own subtitles
            cues = read_srt(subs_path)
            ass = CACHE_DIR / f"{subs_path.stem}.burn.ass"
            CACHE_DIR.mkdir(exist_ok=True)
            write_ass(ass, cues, guess_lang(cues), width_px=info.get("width"),
                      height_px=info.get("height"), fonts=self.s.fonts)
            subs_path = ass
        video.burn(video_path, subs_path, out, self.s.video_encoder, info,
                   progress=self._progress(0, 1), cancel=self.cancel, log=self.log)
        return out
