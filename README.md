# video-translator

Translate Japanese / English / Traditional Chinese between each other, from a text file
or from the speech in a video (subtitles as .ass or burned into a new mp4).
Runs locally with Ollama; nothing is sent online.

See [AGENT_BRIEF.md](AGENT_BRIEF.md) for goals, decisions and milestones.

## Setup on a new PC (Windows)

1. Copy or clone this folder.
2. Double-click **`setup.bat`**.

It installs whatever is missing and skips what is already there, so it is safe to run again:

| Step | What | How |
|---|---|---|
| 0 | Python 3.10+ | winget `Python.Python.3.12` (done by setup.bat) |
| 1 | Ollama (local AI runtime) | winget `Ollama.Ollama` |
| 2 | ffmpeg | winget `Gyan.FFmpeg` |
| 3 | Python packages | `.venv` + `requirements.txt` |
| 4 | AI model | `ollama pull qwen3:8b` (~5.2 GB) |

Options (run from a terminal in this folder):

```
setup.bat --check                         report what is missing, install nothing
setup.bat --models qwen2.5:7b,qwen3:8b    download several models
setup.bat --skip-models                   skip the model download
```

Offline PC: copy `%USERPROFILE%\.ollama\models` from a PC that has the model.

Hardware: 16 GB RAM is enough for 7B/8B models. An NVIDIA GPU makes everything
much faster; without one it runs on the CPU (about 7 s per line on an i7-1185G7).

## Usage (for now: text only)

```
.venv\Scripts\python translate_text.py sample.txt --tgt en
.venv\Scripts\python translate_text.py sample.txt --tgt zh-TW
.venv\Scripts\python translate_text.py sample.txt --tgt ja --model qwen2.5:7b,qwen3:8b
```

Output goes to `<input>.<tgt>.txt`.

## Third-party licenses

Personal side project; notes kept in case that changes.

| Component | License | Note |
|---|---|---|
| faster-whisper | MIT | |
| PyAV (pulled in by faster-whisper) | BSD-3-Clause | wheels bundle FFmpeg libraries (LGPL) |
| python-docx | MIT | |
| opencc-python-reimplemented | Apache-2.0 | |
| Ollama | MIT | installed separately, not bundled |
| Qwen3 8B model (default), Qwen2.5 7B | Apache-2.0 | check each model's license before other use |
| ffmpeg (Gyan build) | GPL | installed separately; fine for personal use, check before distributing |
| PySide6 (planned GUI) | LGPL-3.0 | |
