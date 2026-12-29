"""Speech-to-text with faster-whisper.

Speed choices: int8 on CPU / float16 on an NVIDIA GPU, voice-activity detection (silence is
skipped, not decoded), the audio is decoded once and shared by language detection and
transcription, and the model object is reused for every file in a batch.
"""
import os
import re
import subprocess
import time

from . import hardware, video
from .chinese import to_traditional
from .common import NOWIN, check_cancel, eta, fmt_time
from .languages import from_whisper, to_whisper

ZH_PROMPT = "以下是繁體中文的內容。"  # nudges Whisper to write Traditional characters
ALLOWED = ("ja", "en", "zh")       # restrict auto-detection to the supported languages
_FULLWIDTH = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
_ASCII_PUNCT_AFTER_CJK = re.compile(r"(?<=[\u3040-\u30ff\u3400-\u9fff])([,?!:;])\s*")


def fullwidth_punct(text):
    """Whisper writes ASCII commas in Chinese ('大家好,歡迎'); use full-width ones."""
    return _ASCII_PUNCT_AFTER_CJK.sub(lambda m: _FULLWIDTH[m.group(1)], text)


def load_audio(path, rate=16000):
    """Decode any audio/video file to 16 kHz mono float32 with ffmpeg.

    (faster-whisper's own decoder depends on PyAV, whose API changes between versions.)
    """
    import numpy as np
    cmd = [video.ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
           "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True, creationflags=NOWIN)
    if r.returncode != 0:
        raise RuntimeError(f"Cannot read the audio of {os.path.basename(path)}: "
                           f"{r.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0


def _add_cuda_dll_dirs():
    if os.name != "nt":
        return
    for d in hardware.cuda_dll_dirs():
        try:
            os.add_dll_directory(d)
        except OSError:
            pass
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


class Transcriber:
    def __init__(self, model_size="small", device="auto", cpu_threads=0, log=print):
        _add_cuda_dll_dirs()
        import ctranslate2
        from faster_whisper import WhisperModel

        self.log = log
        if device in ("auto", "cuda"):
            gpu_ok = ctranslate2.get_cuda_device_count() > 0 and hardware.cuda_libs_present()
            if device == "cuda" and not gpu_ok:
                log("GPU speech recognition needs an NVIDIA GPU with CUDA 12 cuBLAS and cuDNN 9; "
                    "using the CPU.")
            device = "cuda" if gpu_ok else "cpu"
        try:
            self.model = WhisperModel(model_size, device=device,
                                      compute_type="float16" if device == "cuda" else "int8",
                                      cpu_threads=int(cpu_threads or 0))
        except Exception as e:
            if device != "cuda":
                raise
            log(f"GPU speech recognition failed ({e}); using the CPU.")
            device = "cpu"
            self.model = WhisperModel(model_size, device="cpu", compute_type="int8",
                                      cpu_threads=int(cpu_threads or 0))
        self.device = device
        self.model_size = model_size

    def transcribe(self, path, language=None, beam_size=5, progress=None, cancel=None):
        """Returns (segments [(start, end, text)], our language code or None, duration)."""
        audio = load_audio(path)
        duration = len(audio) / 16000
        if duration < 0.5:
            return [], language if language != "auto" else None, duration
        code = to_whisper(language)
        if code is None:
            _, _, probs = self.model.detect_language(audio, vad_filter=True,
                                                     language_detection_segments=2)
            allowed = [(c, p) for c, p in probs if c in ALLOWED or c == "yue"]
            code, prob = max(allowed, key=lambda x: x[1]) if allowed else probs[0]
            if code == "yue":
                code = "zh"
            self.log(f"Detected language: {code} ({prob:.0%})")
        segments, _ = self.model.transcribe(
            audio, language=code, beam_size=int(beam_size), vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            initial_prompt=ZH_PROMPT if code == "zh" else None)
        out, started = [], time.time()
        for seg in segments:  # a generator: decoding happens while we iterate
            check_cancel(cancel)
            text = seg.text.strip()
            if text:
                if code == "zh":
                    text = fullwidth_punct(to_traditional(text))
                out.append((round(seg.start, 3), round(seg.end, 3), text))
            if progress and duration:
                frac = min(seg.end / duration, 1.0)
                progress(frac, f"Transcribing {fmt_time(seg.end)} / {fmt_time(duration)}{eta(started, frac)}")
        return out, from_whisper(code), duration
