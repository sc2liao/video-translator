"""Glossary of fixed term translations (glossary.tsv).

File format: a header line naming the language columns, then one term per line.
Columns are separated by TAB or '|'. Lines starting with '#' are comments. Empty cell = no entry.

    en            | ja               | zh-TW
    probe card    | プローブカード      | 探針卡

Only the terms that occur in the text being translated are sent to the model, so a long
glossary does not slow translation down.
"""
import re
from pathlib import Path

from .languages import LANG_NAMES


def _split(line):
    return line.split("\t") if "\t" in line else line.split("|")


def _contains(text, term):
    if term.isascii():
        # Whole words, any case, allowing a plural ending ("driver" matches "Drivers").
        pattern = r"(?<![A-Za-z])" + re.escape(term) + r"(?:s|es)?(?![A-Za-z])"
        return re.search(pattern, text, re.IGNORECASE) is not None
    return term in text


class Glossary:
    def __init__(self, rows=None):
        self.rows = rows or []

    @classmethod
    def load(cls, path):
        rows, cols = [], None
        for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line:
                continue
            if cols is None:
                cells = [c.strip() for c in _split(line.lstrip("#").strip())]
                if len(cells) >= 2 and all(c in LANG_NAMES for c in cells):
                    cols = cells
                continue
            if line.startswith("#"):
                continue
            cells = [c.strip() for c in _split(line)]
            row = {lang: cells[i] for i, lang in enumerate(cols) if i < len(cells) and cells[i]}
            if len(row) >= 2:
                rows.append(row)
        if cols is None:
            raise ValueError(f"{path}: no header line with language codes (en, ja, zh-TW)")
        return cls(rows)

    def terms_for(self, text, src, tgt):
        """(source term, fixed translation) pairs for terms that occur in text."""
        pairs = []
        for row in self.rows:
            target = row.get(tgt)
            if not target:
                continue
            if src in LANG_NAMES:
                candidates = [row[src]] if src in row and src != tgt else []
            else:  # source language unknown: look for the term in any other language
                candidates = [v for k, v in row.items() if k != tgt]
            for term in candidates:
                if _contains(text, term):
                    pairs.append((term, target))
                    break
        return pairs
