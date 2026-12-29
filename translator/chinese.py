"""Simplified -> Traditional (Taiwan) conversion that leaves Traditional text alone.

OpenCC's s2twp converts Simplified text well, but run on text that is already Traditional
it can damage it (e.g. 干擾 -> 幹擾). So a line is converted only when it looks Simplified:
converting it to Simplified changes nothing, and converting it to Traditional changes something.
"""
_converters = {}


def _cc(name):
    if name not in _converters:
        from opencc import OpenCC  # opencc-python-reimplemented
        _converters[name] = OpenCC(name)
    return _converters[name]


def looks_simplified(text):
    return _cc("t2s").convert(text) == text and _cc("s2t").convert(text) != text


def to_traditional(text):
    """Return text in Traditional Chinese with Taiwan wording if it is Simplified."""
    if not text:
        return text
    try:
        if looks_simplified(text):
            return _cc("s2twp").convert(text)
    except ImportError:
        pass
    return text
