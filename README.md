# Video Translator

Translates between **Japanese, English and Traditional Chinese** (all directions):

- **Videos and audio**: speech is turned into text, translated, and saved as subtitles
  (`.ass` + `.srt`), or burned into a new `.mp4`. Optional two-language subtitles.
- **Subtitle files** (`.srt`) and **text files** (`.txt`).
- Also saves the transcript and translation as `.txt` and Word (`.docx`).

Everything runs on your own PC (Ollama + Whisper); nothing is sent online.
See [AGENT_BRIEF.md](AGENT_BRIEF.md) for goals, design decisions and status.

## Quick start

```
git clone https://github.com/sc2liao/video-translator.git
cd video-translator
setup.bat
```

Then open **Video Translator** from the desktop, add a video, choose the target language
and press **Start**.

## How it works

```
video/audio --ffmpeg--> 16 kHz audio --Whisper--> timed text (source language)
   --> join fragments into sentences --> translate in batches (Ollama, local LLM + glossary)
   --> split long sentences into subtitles --> review table (optional)
   --> .ass / .srt / .txt / .docx  (+ burn into a new .mp4 with ffmpeg)
```

## Requirements

- Windows 10 or 11 with `winget` (setup uses it to install Python, Ollama and ffmpeg).
  The Python code itself also runs on macOS/Linux if you install those three yourself.
- 8 GB RAM minimum, 16 GB recommended. An NVIDIA GPU makes translation much faster.
- About 10 GB of free disk space (models: 1.5-19 GB depending on the PC).
- Internet during setup (downloads); none afterwards.

## Setup on a new PC (Windows)

1. Copy or clone this folder.
2. Double-click **`setup.bat`**.
3. Start the app with the **Video Translator** shortcut on the desktop (or `VideoTranslator.bat`).

Setup checks the PC's hardware, chooses models that suit it, and installs whatever is
missing. Each step is skipped when already done, so it is safe to run again.

| Step | What | How |
|---|---|---|
| 0 | Detect RAM / CPU / GPU, choose models | saved in `settings.json` |
| 1 | Ollama (runs the translation model) | winget `Ollama.Ollama` |
| 2 | ffmpeg (audio/video) | winget `Gyan.FFmpeg` |
| 3 | Python packages | `.venv` + `requirements.txt` (Python itself via winget if missing) |
| 4 | Translation model | `ollama pull <model>` |
| 5 | Speech model (Whisper) | downloaded from Hugging Face |
| 6 | Desktop shortcut | "Video Translator" |

Options (from a terminal in this folder): `setup.bat --check` (report only),
`setup.bat --recommend` (reset model choices to the recommendation),
`setup.bat --models qwen3:8b,qwen3:4b` (download these; the first becomes the default),
`setup.bat --skip-models`, `setup.bat --no-shortcut`.

A `.venv` folder copied from another PC does not work there; setup notices and rebuilds it.
Offline PC: copy `%USERPROFILE%\.ollama\models` and `%USERPROFILE%\.cache\huggingface` from a PC
that has the models.

### Which models are chosen

| This PC | Translation model | Speech model |
|---|---|---|
| NVIDIA GPU with 22 GB+ | qwen3:30b | large-v3-turbo on the GPU * |
| NVIDIA GPU with 11 GB+ | qwen3:14b | large-v3-turbo on the GPU * |
| NVIDIA GPU with 6 GB+ | qwen3:8b | large-v3-turbo on the GPU * |
| CPU only, 30 GB+ RAM | qwen3:30b (mixture-of-experts: fast on a CPU) | medium (8+ cores) or small |
| CPU only, 12 GB+ RAM | qwen3:8b | medium (8+ cores, 16 GB) or small |
| CPU only, 7 GB+ RAM | qwen3:4b | small |
| less | qwen3:1.7b | base |

\* Whisper on an NVIDIA GPU needs the CUDA 12 cuBLAS and cuDNN 9 DLLs (not installed by
setup; from NVIDIA's CUDA/cuDNN installers). Without them speech recognition uses the CPU,
and the translation model still uses the GPU through Ollama.

### Changing models later

- **App:** *Settings...* lists the downloaded translation models, with *Download...* to get
  another one, and lets you pick the speech model, its accuracy, the glossary and the video
  encoder. *Use recommended* goes back to the recommendation.
- **Command line, one run only:** `--model qwen3:4b`, `--whisper-model medium`.
- **Permanently:** edit `settings.json`, or `setup.bat --models <name>`.

## Using the app

1. Choose **Video / audio / .srt** or **Text file**, then add files (or drag them into the window;
   several files are processed one after another).
2. Choose the languages. *Auto-detect* works for the source.
3. Choose the output: a subtitle file only (fast), or burned into a new `.mp4` (the original is
   never changed). Optional: two languages, review before saving, `.txt`, Word.
4. **Start**. With *Review* on, a table opens after translation: fix any line, change times,
   or select lines and press *Translate again*. *Save* writes the files.

Output files go next to the input (or to the chosen folder), e.g. for `talk.mp4` → Chinese:
`talk.zh-TW.ass`, `talk.zh-TW.srt`, `talk.ja.srt` (transcript), `talk.zh-TW.txt`, `talk.ja.txt`,
`talk.zh-TW.docx`, and with burn-in `talk.zh-TW.mp4`.

## Command line

```
.venv\Scripts\python vt.py text  notes.txt --tgt en --docx
.venv\Scripts\python vt.py video talk.mp4 --tgt zh-TW --burn --bilingual --docx
.venv\Scripts\python vt.py video talk.ja.srt --tgt en         translate a subtitle file
.venv\Scripts\python vt.py burn  talk.mp4 talk.zh-TW.ass     burn subtitles you edited
.venv\Scripts\python vt.py models                            downloaded / current / recommended
.venv\Scripts\python vt.py hwinfo                            hardware, recommendation, encoders
```

`vt.py video --help` lists all options (`--src`, `--model`, `--whisper-model`, `--beam`,
`--encoder`, `--glossary`, `--out-dir`, ...).

## Glossary

[glossary.tsv](glossary.tsv) fixes how names and technical terms are translated
(e.g. probe card = プローブカード = 探針卡). One term per line, columns `en | ja | zh-TW`.
Only the terms that appear in the text are sent to the model, so a long glossary costs nothing.

## Speed (measured on an i7-1185G7 laptop, 16 GB RAM, no NVIDIA GPU)

| Step | Speed | 10-minute video |
|---|---|---|
| Speech-to-text, Whisper small, CPU | 2.7-3.6x real time | ~3-4 min |
| Translation, qwen3:8b, CPU | ~5 tokens/s, ~4-7 s per subtitle | ~8-12 min |
| Burn-in 1080p, Intel Quick Sync | ~2x real time (CPU libx264: 0.7x) | ~5 min |

What makes it faster: an NVIDIA GPU (translation several times faster), a smaller model in
Settings, beam size 1 (about 25% faster speech-to-text), and the subtitle-file output instead
of burn-in. Transcripts are saved in `cache/`, so translating the same video into a second
language skips speech-to-text.

## Troubleshooting

| Problem | What to do |
|---|---|
| "Cannot reach Ollama" | Start the Ollama app (tray icon), or run `setup.bat` again. |
| "The translation model ... is not downloaded" | The app offers to download it; or *Settings... > Download...*. |
| "ffmpeg was not found" | Run `setup.bat`; if it was just installed, open a new window. |
| Translation is very slow | Choose a smaller model in Settings (e.g. `qwen3:4b`), or use a PC with an NVIDIA GPU. |
| Wrong or inconsistent terms | Add them to `glossary.tsv`; use the review table's *Translate again*. |
| Squares instead of characters in burned subtitles | Install a CJK font and set it in `settings.json` (`fonts`). |
| `setup.bat` blocked by PowerShell policy | Not needed: setup uses only `.bat` and Python, no `.ps1` scripts. |
| Something else | See `logs\gui.log`. |

## Developer notes

- Code: [translator/](translator/) (pipeline, transcribe, translate, subtitles, video, export,
  hardware, settings), [gui.py](gui.py), [vt.py](vt.py), [setup.py](setup.py).
- Tests: `.venv\Scripts\python -m unittest discover -s tests` (no models needed).
  `tests\make_test_video.py` makes short speech videos with the Windows voices.
- Logs of the app: `logs\gui.log`.

## Third-party licenses

Personal side project; notes kept in case that changes.

| Component | License | Note |
|---|---|---|
| faster-whisper | MIT | |
| CTranslate2 (pulled in by faster-whisper) | MIT | |
| PyAV (pulled in by faster-whisper) | BSD-3-Clause | wheels bundle FFmpeg libraries (LGPL) |
| python-docx | MIT | |
| opencc-python-reimplemented | Apache-2.0 | |
| PySide6-Essentials 6.12 | LGPL-3.0 | used as an unmodified pip package (dynamic linking) |
| Whisper models (OpenAI weights, faster-whisper conversions) | MIT | downloaded at setup |
| Qwen3 / Qwen2.5 models | Apache-2.0 | check each model's license before other use |
| Ollama | MIT | installed separately, not bundled |
| ffmpeg (Gyan full build) | GPL | installed separately; fine for personal use, check before distributing |
| NVIDIA cuBLAS / cuDNN (optional) | NVIDIA license | only if you install them for GPU speech recognition |
