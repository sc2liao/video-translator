"""Subtitle cues: build them from speech segments, wrap lines, write/read SRT and write ASS.

Whisper segments are often sentence fragments. build_cues() joins fragments into whole
sentences (so they translate well) and splits overly long segments, keeping each cue to at
most two subtitle lines and about 6 seconds.
"""
import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .languages import detect_script, is_cjk


@dataclass
class Cue:
    start: float
    end: float
    src: str
    tgt: str = ""
    sid: int = -1  # sentence id: cues split from one sentence share it (joined again in .txt/.docx)


SENT_END = tuple("。．.!?！？…")
CLOSERS = set("、。，．,.!?！？；;：:）)]」』】〕〉》’”…ーぁぃぅぇぉっゃゅょァィゥェォッャュョ%")
OPENERS = set("（([「『【〔〈《‘“")
BREAK_AFTER = set("、。，．,.!?！？；;：:」』）)")
_SENT_SPLIT = re.compile(r"(?<=[。．！？!?…])\s*|(?<=\.)\s+")
_CLAUSE_SPLIT = re.compile(r"(?<=[、，,；;：:])\s*")
_TOKEN = re.compile(r"\s+|[A-Za-z0-9][A-Za-z0-9_.\-'’/%:+#&@]*|.", re.S)


def width(text):
    """Display width in half-width units (CJK characters count 2)."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _is_katakana(c):
    return "\u30a0" <= c <= "\u30ff" or "\u31f0" <= c <= "\u31ff"


def _is_hiragana(c):
    return "\u3041" <= c <= "\u309f"


def line_units(lang):
    """Max line width: 18 CJK characters, or 42 Latin characters."""
    return 36 if is_cjk(lang) else 42


def _join(a, b, cjk):
    if not a:
        return b
    if not cjk:
        return f"{a} {b}"
    if a[-1].isascii() and a[-1].isalnum() and b[:1].isascii() and b[:1].isalnum():
        return f"{a} {b}"
    return a + b


# ---------------------------------------------------------------------------- wrapping
def wrap(text, max_units):
    """Split text into balanced lines of at most max_units, at natural break points."""
    text = " ".join(text.split())
    if not text:
        return []
    if width(text) <= max_units:
        return [text]
    toks = _TOKEN.findall(text)
    n = len(toks)
    pre = [0]
    for t in toks:
        pre.append(pre[-1] + width(t))

    def line_w(a, b):
        w = pre[b] - pre[a]
        if toks[a].isspace():
            w -= width(toks[a])
        if b - 1 > a and toks[b - 1].isspace():
            w -= width(toks[b - 1])
        return w

    def can_break(j):  # between toks[j-1] and toks[j]
        a, b = toks[j - 1], toks[j]
        if b[0] in CLOSERS or a[-1] in OPENERS:
            return False
        if _is_katakana(a[-1]) and _is_katakana(b[0]):
            return False  # never cut a katakana word (インストー|ル)
        return a.isspace() or b.isspace() or width(a[-1]) == 2 or width(b[0]) == 2

    def penalty(j):
        """Cost of breaking at j, as a fraction of the target line width."""
        prev = toks[j - 1] if not toks[j - 1].isspace() else (toks[j - 2] if j >= 2 else "")
        if prev and prev[-1] in BREAK_AFTER:
            return 0.0  # after punctuation: the natural place
        if toks[j - 1].isspace() or toks[j].isspace():
            return 0.4  # between words
        a, b = toks[j - 1][-1], toks[j][0]
        if _is_hiragana(a) and not _is_hiragana(b):
            return 0.35  # Japanese: after a particle/ending, before a new word (説明|します is not)
        return 1.0  # inside a CJK phrase: only if the lines would be very uneven otherwise

    pos = [0] + [j for j in range(1, n) if can_break(j)] + [n]
    total = line_w(0, n)
    k0 = max(2, math.ceil(total / max_units))
    for k in range(k0, k0 + 4):
        target = total / k
        best = _best_split(pos, k, line_w, penalty, target, max_units, n)
        if best:
            return ["".join(toks[a:b]).strip() for a, b in best]
    return [text]


def _best_split(pos, k, line_w, penalty, target, max_units, n):
    inf = float("inf")
    m = len(pos)
    cost = [[inf] * m for _ in range(k + 1)]
    back = [[-1] * m for _ in range(k + 1)]
    cost[0][0] = 0.0
    for lines in range(1, k + 1):
        for i in range(1, m):
            for h in range(i):
                if cost[lines - 1][h] == inf:
                    continue
                w = line_w(pos[h], pos[i])
                if w > max_units and i != h + 1:  # only an unbreakable run may be too long
                    continue
                # unevenness + break quality: a comma break wins unless the lines get very uneven
                c = cost[lines - 1][h] + abs(w - target) + (penalty(pos[i]) * target if pos[i] < n else 0)
                if c < cost[lines][i]:
                    cost[lines][i], back[lines][i] = c, h
    if cost[k][m - 1] == inf:
        return None
    res, i = [], m - 1
    for lines in range(k, 0, -1):
        h = back[lines][i]
        res.append((pos[h], pos[i]))
        i = h
    return res[::-1]


# ---------------------------------------------------------------------------- cues
def _pieces(text, max_w):
    out = []
    for sent in filter(None, (p.strip() for p in _SENT_SPLIT.split(text))):
        if width(sent) <= max_w:
            out.append(sent)
            continue
        for clause in filter(None, (p.strip() for p in _CLAUSE_SPLIT.split(sent))):
            out.extend([clause] if width(clause) <= max_w else wrap(clause, max_w))
    return out


def _pack(pieces, max_w, cjk):
    chunks = []
    for p in pieces:
        if chunks and width(_join(chunks[-1], p, cjk)) <= max_w:
            chunks[-1] = _join(chunks[-1], p, cjk)
        else:
            chunks.append(p)
    return chunks


def _distribute(c, pairs, weights):
    """Split cue c into len(pairs) cues (src, tgt), with time shared in proportion to weights."""
    total = sum(weights) or 1
    dur, t, out = c.end - c.start, c.start, []
    for (src, tgt), w in zip(pairs, weights):
        d = dur * w / total
        out.append(Cue(round(t, 3), round(t + d, 3), src, tgt, c.sid))
        t += d
    out[-1].end = c.end
    return out


def _split_n(text, n, cjk):
    """Split text into n parts of similar width, preferring sentence and clause boundaries."""
    if n <= 1:
        return [text]
    target = width(text) / n
    pieces = [cl.strip() for sent in _SENT_SPLIT.split(text)
              for cl in _CLAUSE_SPLIT.split(sent) if cl.strip()]
    if len(pieces) < n:
        pieces = _pieces(text, max(4, math.ceil(target)))
    groups, cum = [""] * n, 0
    for p in pieces:
        w = width(p)
        k = min(n - 1, int((cum + w / 2) / target))
        groups[k] = _join(groups[k], p, cjk)
        cum += w
    if any(not g for g in groups):  # too few pieces: fall back to plain wrapping
        parts = wrap(text, math.ceil(target) + 2)
        groups = (parts + [""] * n)[:n]
        if len(parts) > n:
            groups[-1] = _join(groups[-1], "".join(parts[n:]) if cjk else " ".join(parts[n:]), cjk)
    return groups


def build_cues(segments, lang, max_dur=6.0, max_gap=0.8):
    """Speech segments [(start, end, text)] -> sentence-sized cues for translation.

    Fragments are joined into sentences. Segments holding several sentences are split
    between sentences; a single long sentence stays whole (it is split after translation,
    by split_long), because fragments translate badly.
    """
    cjk = is_cjk(lang)
    max_w = 2 * line_units(lang)
    cues = []
    for start, end, text in segments:
        text = " ".join(text.split())
        if not text:
            continue
        if cues:
            c = cues[-1]
            merged = _join(c.src, text, cjk)
            if (not c.src.endswith(SENT_END) and start - c.end <= max_gap
                    and end - c.start <= max_dur and width(merged) <= max_w):
                c.src, c.end = merged, end
                continue
        cues.append(Cue(start, end, text))
    out = []
    for c in cues:
        if width(c.src) <= max_w and c.end - c.start <= max_dur:
            out.append(c)
            continue
        sentences = [p.strip() for p in _SENT_SPLIT.split(c.src) if p.strip()]
        chunks = _pack(sentences, max_w, cjk)
        if len(chunks) <= 1:
            out.append(c)
        else:
            out.extend(_distribute(c, [(x, "") for x in chunks], [width(x) for x in chunks]))
    for i, c in enumerate(out):
        c.sid = i
    return out


def sentences(cues, src_lang, tgt_lang):
    """[(start, src, tgt)] with cues that were split from one sentence joined again."""
    out = []
    for c in cues:
        src, tgt = c.src.replace("\n", " "), c.tgt.replace("\n", " ")
        if out and c.sid >= 0 and out[-1][3] == c.sid:
            start, s, t, sid = out[-1]
            out[-1] = (start, _join(s, src, is_cjk(src_lang)), _join(t, tgt, is_cjk(tgt_lang)), sid)
        else:
            out.append((c.start, src, tgt, c.sid))
    return [(start, s, t) for start, s, t, _ in out]


def split_long(cues, tgt_lang, src_lang=None):
    """After translation: split cues whose translation needs more than two lines.

    The translation is cut at punctuation into pieces of at most two lines; the original
    text is cut into the same number of parts; time is shared by translation length.
    """
    max_t = 2 * line_units(tgt_lang)
    out = []
    for c in cues:
        if width(c.tgt) <= max_t or "\n" in c.tgt:
            out.append(c)
            continue
        chunks = _pack(_pieces(c.tgt, max_t), max_t, is_cjk(tgt_lang))
        if len(chunks) <= 1:
            out.append(c)
            continue
        srcs = _split_n(c.src, len(chunks), is_cjk(src_lang))
        out.extend(_distribute(c, list(zip(srcs, chunks)), [width(x) for x in chunks]))
    return out


def fix_timing(cues, lang, min_dur=1.0, gap=0.05):
    """Give each cue enough time to be read, without overlapping the next one."""
    rate = 12.0 if is_cjk(lang) else 17.0  # comfortable reading speed, width units per second
    cues.sort(key=lambda c: c.start)
    for i, c in enumerate(cues):
        nxt = cues[i + 1].start if i + 1 < len(cues) else None
        want = max(min_dur, width(c.tgt or c.src) / rate)
        if c.end - c.start < want:
            c.end = c.start + want if nxt is None else max(c.end, min(c.start + want, nxt - gap))
        if nxt is not None and c.end > nxt - gap:
            c.end = max(c.start + 0.2, nxt - gap)
        c.end = round(c.end, 3)


# ---------------------------------------------------------------------------- SRT
def srt_time(t):
    ms = max(0, round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def _lines(text, units):
    """Keep line breaks the user typed; otherwise wrap automatically."""
    if "\n" in text:
        return [l.strip() for l in text.split("\n") if l.strip()]
    return wrap(text, units)


def write_srt(path, cues, lang, field="tgt", src_lang=None):
    """field='tgt' or 'src'. With src_lang, writes bilingual cues (original above)."""
    with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
        for n, c in enumerate(cues, 1):
            lines = _lines(c.src, line_units(src_lang)) if src_lang else []
            lines += _lines(getattr(c, field), line_units(lang))
            f.write(f"{n}\n{srt_time(c.start)} --> {srt_time(c.end)}\n" + "\n".join(lines) + "\n\n")


_SRT_TIME = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*"
                       r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")


def read_srt(path):
    """Cues from an .srt file; the text goes to both src and tgt, line breaks kept."""
    text = Path(path).read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = _SRT_TIME.search(line)
            if not m:
                continue
            g = [int(x) if k % 4 != 3 else int(x.ljust(3, "0")) for k, x in enumerate(m.groups())]
            t0 = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
            t1 = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
            body = "\n".join(l.strip() for l in lines[i + 1:] if l.strip())
            if body:
                cues.append(Cue(t0, t1, body, body, len(cues)))
            break
    return cues


def guess_lang(cues, field="tgt"):
    votes = {}
    for c in cues[:50]:
        lang = detect_script(getattr(c, field))
        votes[lang] = votes.get(lang, 0) + 1
    return max(votes, key=votes.get) if votes else "en"


# ---------------------------------------------------------------------------- ASS
def ass_time(t):
    cs = max(0, round(t * 100))
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def _ass_text(s):
    return s.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def write_ass(path, cues, tgt_lang, src_lang=None, bilingual=False, width_px=1920, height_px=1080,
              fonts=None):
    """Styled subtitles for burn-in. Sizes follow the video size, so vertical videos work too."""
    fonts = fonts or {}
    w, h = int(width_px or 1920), int(height_px or 1080)
    main = max(16, round(min(w, h) * 0.058))
    orig = max(12, round(main * 0.72))
    outline, shadow = max(1, round(main / 21)), max(0, round(main / 42))
    margin_lr, margin_v = round(w * 0.04), round(h * 0.045)
    usable = w - 2 * margin_lr
    tgt_units = min(line_units(tgt_lang), int(usable / (main * 0.5)))
    # the original is drawn smaller, so the same width holds more characters
    src_units = min(int(line_units(src_lang) * main / orig), int(usable / (orig * 0.5)))
    tgt_font = fonts.get(tgt_lang, "Segoe UI")
    src_font = fonts.get(src_lang, tgt_font)

    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {w}\nPlayResY: {h}\nYCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Main,{tgt_font},{main},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,"
        f"{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1\n"
        f"Style: Orig,{src_font},{orig},&H00A0E6FF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,"
        f"{max(1, outline - 1)},{shadow},2,{margin_lr},{margin_lr},{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
        f.write(head)
        for c in cues:
            body = "\\N".join(_ass_text(l) for l in _lines(c.tgt, tgt_units))
            if bilingual and c.src:
                orig_text = "\\N".join(_ass_text(l) for l in _lines(c.src, src_units))
                body = "{\\rOrig}" + orig_text + "\\N{\\r}" + body
            f.write(f"Dialogue: 0,{ass_time(c.start)},{ass_time(c.end)},Main,,0,0,0,,{body}\n")
