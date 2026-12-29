"""Translate lines of text with a local LLM, in numbered batches.

Each request sends up to batch_size lines as '1|text', '2|text', ... and expects the same
numbers back. Neighbouring lines in a batch give the model context. Safety nets:
  - lines missing from the answer are retried as a group, then one by one;
  - an answer that is not in the target language (e.g. Chinese left in Japanese output)
    is retried once with an explicit instruction;
  - Simplified characters in Traditional Chinese output are converted with OpenCC.
"""
import re
import time

from .chinese import to_traditional
from .common import check_cancel, eta
from .languages import HAN, KANA, LANG_NAMES, detect_script

TGT_NOTES = {
    "zh-TW": " Use Traditional Chinese characters and Taiwan terminology "
             "(e.g. 軟體, 程式, 檔案, 訊號, 裝置, 執行緒, 影片).",
    "ja": " Write natural Japanese (kanji and kana). Never answer in Chinese.",
    "en": "",
}

SYSTEM = (
    "You are a professional subtitle translator. Translate each line from {src} to {tgt}.\n"
    "Rules:\n"
    "- Input lines look like '3|text'. Answer with the same numbers, one line each: '3|translation'.\n"
    "- Exactly one output line per input line. Never merge, split, skip or add lines.\n"
    "- Translate the meaning naturally and concisely, suitable for subtitles. Keep names, "
    "numbers, codes and technical terms accurate.\n"
    "- Keep the logic of each sentence exactly: conditions, negations and connectors such as "
    "otherwise, but, because, unless, so.\n"
    "- Write every output line entirely in {tgt}.{note} Do not leave words in another "
    "language, except names, code and technical identifiers.\n"
    "- Output ONLY the numbered lines. No explanations, notes or quotes."
)

PLAIN = (
    "You are a professional translator. Translate the user's text from {src} to {tgt}.{note}\n"
    "Keep the logic exactly (conditions, negations, connectors such as otherwise, but, because).\n"
    "Output only the translation, on one line, with no explanations or quotes."
)

# Simplified Chinese characters that Japanese never uses: seeing one in Japanese output
# means Chinese leaked into the answer.
SIMPLIFIED_NOT_JA = set(
    "这们么吗呢还说则见讲视频认识时间问题为请让给过动开关门东车长发现实经济际进运选连边"
    "对应该头设备错误码线电脑网页软语读样")

MAX_BATCH_CHARS = 1500


def parse_numbered(text):
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\d+)\s*[|｜]\s*(.*)$", line)
        if m:
            out[int(m.group(1))] = m.group(2).strip()
    return out


def leaks(text, tgt, src):
    """True if text is visibly not (only) in the target language."""
    if tgt == "en":
        return bool(KANA.search(text) or HAN.search(text))
    if tgt == "zh-TW":
        return bool(KANA.search(text))
    if tgt == "ja":
        if any(c in SIMPLIFIED_NOT_JA for c in text):
            return True
        return src != "ja" and not KANA.search(text) and len(HAN.findall(text)) >= 4
    return False


def _lang(code):
    return LANG_NAMES.get(code, "the source language (detect it)")


def _clean(text, source):
    text = (text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"' and not source.lstrip().startswith('"'):
        text = text[1:-1].strip()
    return text


class Translator:
    def __init__(self, client, model, glossary=None, batch_size=10, log=print):
        self.client = client
        self.model = model
        self.glossary = glossary
        self.batch_size = max(1, int(batch_size))
        self.log = log
        self.stats = {"requests": 0, "tokens": 0, "gen_s": 0.0, "retries": 0}

    # ------------------------------------------------------------------ public
    def translate(self, lines, tgt, src="auto", progress=None, cancel=None):
        """Translate lines to tgt. src 'auto' guesses each line's language from its script."""
        out = [""] * len(lines)
        todo = []
        for i, line in enumerate(lines):
            text = " ".join(line.split())
            if not text:
                continue
            guess = detect_script(text)
            s = guess if src == "auto" else src
            if guess is None or (src == "auto" and s == tgt):
                # no letters, or already in the target language: keep it
                out[i] = to_traditional(text) if tgt == "zh-TW" else text
                continue
            todo.append((i, s, text))

        batches = []
        for i, s, text in todo:
            last = batches[-1] if batches else None
            if (last and last[0] == s and len(last[1]) < self.batch_size
                    and sum(len(t) for _, t in last[1]) + len(text) <= MAX_BATCH_CHARS):
                last[1].append((i, text))
            else:
                batches.append((s, [(i, text)]))

        done, t_start = 0, time.time()
        for n, (s, items) in enumerate(batches, 1):
            check_cancel(cancel)
            t0 = time.time()
            for i, t in self._batch(items, s, tgt).items():
                out[i] = t
            done += len(items)
            self.log(f"  batch {n}/{len(batches)}: {len(items)} lines in {time.time() - t0:.1f}s")
            if progress:
                frac = done / len(todo)
                progress(frac, f"Translating {done}/{len(todo)} lines{eta(t_start, frac)}")
        if todo:
            st = self.stats
            speed = st["tokens"] / st["gen_s"] if st["gen_s"] else 0
            self.log(f"Translated {len(todo)} lines in {time.time() - t_start:.0f}s "
                     f"({st['requests']} requests, {speed:.1f} tokens/s, {st['retries']} retries)")
        return out

    # ------------------------------------------------------------------ internals
    def _chat(self, system, user, source_chars):
        reply, stats = self.client.chat(self.model, system, user,
                                        num_predict=200 + 3 * source_chars)
        self.stats["requests"] += 1
        self.stats["tokens"] += stats["tokens"]
        self.stats["gen_s"] += stats["gen_s"]
        return reply

    def _system(self, template, src, tgt, text, extra=""):
        system = template.format(src=_lang(src), tgt=LANG_NAMES[tgt], note=TGT_NOTES.get(tgt, ""))
        if self.glossary:
            pairs = self.glossary.terms_for(text, src, tgt)
            if pairs:  # put variable parts last so Ollama can reuse the cached prompt start
                system += "\nGlossary (always use these translations):\n" + "\n".join(
                    f"- {a} = {b}" for a, b in pairs)
        return system + extra

    def _ask_numbered(self, items, src, tgt):
        text = "\n".join(t for _, t in items)
        system = self._system(SYSTEM, src, tgt, text)
        prompt = "\n".join(f"{k}|{t}" for k, (_, t) in enumerate(items, 1))
        got = parse_numbered(self._chat(system, prompt, len(text)))
        return {i: got.get(k) for k, (i, _) in enumerate(items, 1)}

    def _ask_plain(self, text, src, tgt, extra=""):
        system = self._system(PLAIN, src, tgt, text, extra)
        reply = self._chat(system, text, len(text))
        line = next((l for l in reply.splitlines() if l.strip()), "")
        return re.sub(r"^\s*\d+\s*[|｜]\s*", "", line).strip()

    def _batch(self, items, src, tgt):
        res = self._ask_numbered(items, src, tgt) if len(items) > 1 else {}
        missing = [it for it in items if not res.get(it[0])]
        if len(missing) > 1 and len(missing) < len(items):
            self.stats["retries"] += 1
            res.update({i: t for i, t in self._ask_numbered(missing, src, tgt).items() if t})
            missing = [it for it in items if not res.get(it[0])]
        for i, text in missing:
            res[i] = self._ask_plain(text, src, tgt)

        final = {}
        for i, text in items:
            t = self._post(_clean(res.get(i), text), tgt)
            if t and leaks(t, tgt, src):
                self.stats["retries"] += 1
                self.log(f"  line {i + 1}: answer not fully in {LANG_NAMES[tgt]}, retrying")
                note = (f"\nIMPORTANT: a previous answer was not fully in {LANG_NAMES[tgt]}: {t}\n"
                        f"Write the translation entirely in {LANG_NAMES[tgt]}.")
                t2 = self._post(_clean(self._ask_plain(text, src, tgt, note), text), tgt)
                if t2 and not leaks(t2, tgt, src):
                    t = t2
            final[i] = t or f"[TRANSLATION FAILED] {text}"
        return final

    @staticmethod
    def _post(text, tgt):
        return to_traditional(text) if tgt == "zh-TW" else text
