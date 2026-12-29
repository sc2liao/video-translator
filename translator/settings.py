"""User settings, stored in settings.json in the project folder.

On a new PC (no settings.json, or one written on another computer) the model choices are
set from the hardware recommendation. After that, choices the user makes in the GUI's
Settings window (or by editing settings.json) are kept.
"""
import json
import socket
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import hardware
from .common import ROOT

SETTINGS_FILE = ROOT / "settings.json"
DEFAULT_FONTS = {"ja": "Yu Gothic UI", "en": "Segoe UI", "zh-TW": "Microsoft JhengHei"}
HARDWARE_KEYS = ("llm_model", "whisper_model", "whisper_device", "whisper_beam_size", "cpu_threads")


@dataclass
class Settings:
    llm_model: str = "qwen3:8b"
    ollama_host: str = "http://localhost:11434"
    llm_keep_alive: str = "10m"      # how long Ollama keeps the model in memory after use
    batch_size: int = 10             # lines per translation request
    whisper_model: str = "small"
    whisper_device: str = "auto"     # auto | cpu | cuda
    whisper_beam_size: int = 5       # 1 = fastest, 5 = most accurate
    cpu_threads: int = 0             # 0 = library default
    glossary: str = "glossary.tsv"
    video_encoder: str = "auto"      # auto | h264_nvenc | h264_qsv | h264_amf | libx264
    fonts: dict = field(default_factory=lambda: dict(DEFAULT_FONTS))
    ui: dict = field(default_factory=dict)          # last choices in the main window
    machine: str = ""
    recommended: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path=None, autosave=True):
        path = Path(path or SETTINGS_FILE)
        s, data = cls(), {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        known = {f.name for f in fields(cls)}
        for key, value in data.items():
            if key in known:
                setattr(s, key, value)
        s.fonts = {**DEFAULT_FONTS, **(s.fonts or {})}
        if not data or s.machine != socket.gethostname():
            s.apply_recommendation()
            if autosave:
                try:
                    s.save(path)
                except OSError:
                    pass
        return s

    def apply_recommendation(self, rec=None):
        rec = rec or hardware.recommend()
        for key in HARDWARE_KEYS:
            setattr(self, key, rec[key])
        self.recommended = rec
        self.machine = socket.gethostname()

    def save(self, path=None):
        Path(path or SETTINGS_FILE).write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")

    def glossary_path(self):
        if not self.glossary:
            return None
        p = Path(self.glossary)
        if not p.is_absolute():
            p = ROOT / p
        return p if p.exists() else None
