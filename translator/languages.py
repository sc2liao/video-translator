"""Supported languages and a quick script-based language guess."""
import re

LANG_NAMES = {
    "ja": "Japanese",
    "en": "English",
    "zh-TW": "Traditional Chinese (Taiwan)",
}
LANG_LABELS = {
    "auto": "Auto-detect",
    "ja": "Japanese (日本語)",
    "en": "English",
    "zh-TW": "Chinese, Traditional (繁體中文)",
}
TARGETS = ["ja", "en", "zh-TW"]
SOURCES = ["auto"] + TARGETS

_TO_WHISPER = {"ja": "ja", "en": "en", "zh-TW": "zh"}
_FROM_WHISPER = {"ja": "ja", "en": "en", "zh": "zh-TW", "yue": "zh-TW"}

KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN = re.compile(r"[A-Za-z]")


def to_whisper(lang):
    """Our code -> Whisper code ('zh-TW' -> 'zh'); None for auto/unknown."""
    return _TO_WHISPER.get(lang)


def from_whisper(code):
    """Whisper code -> our code ('zh' -> 'zh-TW'); None if not supported."""
    return _FROM_WHISPER.get(code)


def is_cjk(lang):
    return lang in ("ja", "zh-TW")


def detect_script(text):
    """Guess one line's language from its characters.

    Returns 'ja' (has kana), 'zh-TW' (mostly Chinese characters), 'en' (Latin letters),
    'auto' (letters of another script) or None (no letters at all: numbers, symbols).
    Kanji-only Japanese is reported as 'zh-TW'; good enough for choosing a prompt.
    """
    if KANA.search(text):
        return "ja"
    han = len(HAN.findall(text))
    latin = len(LATIN.findall(text))
    if han and han * 3 >= latin:
        return "zh-TW"
    if latin:
        return "en"
    if any(c.isalpha() for c in text):
        return "auto"
    return None
