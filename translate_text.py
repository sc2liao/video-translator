#!/usr/bin/env python3
"""Translate a text file between Japanese / English / Chinese with a local LLM (Ollama).

No third-party packages needed (standard library only).

Examples:
  python translate_text.py sample.txt --tgt en
  python translate_text.py sample.txt --src ja --tgt zh-TW --model qwen2.5:7b
  python translate_text.py sample.txt --tgt en --model qwen2.5:7b,qwen3:8b   # compare models
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request

LANG_NAMES = {
    "ja": "Japanese",
    "en": "English",
    "zh-TW": "Traditional Chinese (Taiwan usage)",
    "zh-CN": "Simplified Chinese",
    "auto": "the source language (auto-detect)",
}

SYSTEM = (
    "You are a professional subtitle translator. Translate from {src} to {tgt}.\n"
    "Rules:\n"
    "- The input is numbered lines like '3|text'. Output the SAME numbers, one line each, "
    "in the form '3|translation'.\n"
    "- Keep exactly one output line per input line. Never merge, split, skip or add lines.\n"
    "- Translate meaning naturally and concisely (suitable for subtitles). Keep names, "
    "numbers and technical terms accurate.\n"
    "- Write every output line entirely in {tgt}. Do not leave any word in another "
    "language, except names, code and technical identifiers.\n"
    "- If an input line is already in {tgt}, copy it unchanged.\n"
    "- Output ONLY the numbered lines. No explanations, notes or quotes."
)


def chat(host, model, system, user, timeout=300):
    body = json.dumps({
        "model": model,
        "stream": False,
        "think": False,  # qwen3 etc.: skip long reasoning (very slow on CPU)
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(f"{host}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = json.load(r)["message"]["content"]
    # Some models (e.g. qwen3) emit <think>...</think>; drop it.
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def parse_numbered(text):
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\d+)\s*[|｜]\s*(.*)$", line)
        if m:
            out[int(m.group(1))] = m.group(2).strip()
    return out


def translate_lines(lines, host, model, src, tgt, batch=10):
    system = SYSTEM.format(src=LANG_NAMES[src], tgt=LANG_NAMES[tgt])
    result = [""] * len(lines)
    for start in range(0, len(lines), batch):
        idx = [i for i in range(start, min(start + batch, len(lines))) if lines[i].strip()]
        if not idx:
            continue
        prompt = "\n".join(f"{n + 1}|{lines[n]}" for n in idx)
        got = parse_numbered(chat(host, model, system, prompt))
        for n in idx:
            if (n + 1) in got:
                result[n] = got[n + 1]
            else:  # batch answer was malformed -> retry this line alone
                single = parse_numbered(chat(host, model, system, f"{n + 1}|{lines[n]}"))
                result[n] = single.get(n + 1, "[TRANSLATION FAILED]")
        print(f"  [{model}] {min(start + batch, len(lines))}/{len(lines)} lines", file=sys.stderr)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="UTF-8 text file, one subtitle/sentence per line")
    ap.add_argument("--src", default="auto", choices=["auto", "ja", "en", "zh-TW", "zh-CN"])
    ap.add_argument("--tgt", required=True, choices=["ja", "en", "zh-TW", "zh-CN"])
    ap.add_argument("--model", default="qwen3:8b",
                    help="Ollama model name; comma-separate several to compare")
    ap.add_argument("--host", default="http://localhost:11434")
    ap.add_argument("--batch", type=int, default=10, help="lines per request")
    ap.add_argument("--out", help="output file (default: <input>.<tgt>.txt)")
    a = ap.parse_args()

    with open(a.input, encoding="utf-8") as f:
        lines = f.read().splitlines()

    models = [m.strip() for m in a.model.split(",") if m.strip()]
    try:
        results = {m: translate_lines(lines, a.host, m, a.src, a.tgt, a.batch) for m in models}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        sys.exit(f"Ollama returned HTTP {e.code}: {detail}\n"
                 f"(If the model is missing, run: ollama pull <model>)")
    except urllib.error.URLError as e:
        sys.exit(f"Cannot reach Ollama at {a.host}: {e.reason}\n"
                 f"(Start the Ollama app, or run: ollama serve)")

    out_path = a.out or f"{a.input}.{a.tgt}.txt"
    with open(out_path, "w", encoding="utf-8") as f:
        for i, src_line in enumerate(lines):
            if len(models) == 1:
                f.write(results[models[0]][i] + "\n")
            else:  # comparison layout
                f.write(f"[{i + 1}] {src_line}\n")
                for m in models:
                    f.write(f"    {m}: {results[m][i]}\n")
                f.write("\n")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
