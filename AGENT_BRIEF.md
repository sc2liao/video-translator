# Video Translator - Agent Brief

## Goal
Build a program that translates between Japanese, English and Chinese (cross translation:
JA<->EN<->ZH, all directions). Two input modes, chosen by the user in the GUI:
- VIDEO mode: an mp4 (or other ffmpeg-readable video/audio) whose speech is JA/EN/ZH.
  Also accepts an existing .srt subtitle file (translated directly, timing kept).
- TEXT mode: a text file, translated directly (no speech-to-text step).

User options (GUI, mirrored as CLI flags):
- Input type: video or text file.
- Source language: auto-detect (default), ja, en, zh-TW.
- Target language: ja, en, zh-TW.
  (Simplified Chinese / zh-CN is NOT needed for now; do not expose it in the GUI.)
- Video subtitle output (video mode only):
  - soft subtitle file only (.ass + .srt) - fast, no re-encode, editable later
  - burned into a new mp4 - full video re-encode, slower, permanent. Always writes a NEW
    file (<name>.<tgt>.mp4); the original video is never modified or overwritten.
  - optional bilingual subtitles (original small/yellow above the translation)
  - optional review/edit table before anything is written
- Text outputs: translation as .txt and .docx (video mode also exports the transcript).
- Models are chosen per PC from its hardware at setup, and can be changed later in the
  GUI Settings window (with model download), per run on the CLI, or in settings.json.

Owner: a Windows Qt/C++ developer, comfortable with Python. Personal side project.

## Status (2026-12-29)
Milestones 1-5 are done and tested end to end on the owner's laptop (i7-1185G7, 4 cores,
16 GB RAM, Intel Iris Xe, no NVIDIA GPU). Milestone 6 (OCR) is not started.
Possible next steps: OCR (6); a "soft subtitle track in .mkv" output; a Claude API
backend for higher quality (only Ollama.chat() would need an alternative); per-term
glossary enforcement checks; speech model download progress in the GUI.

## Decisions already made
- Translation engine: LOCAL LLM via Ollama (free, offline, private). Default model is
  chosen from the hardware (qwen3:8b on 16 GB CPU-only PCs). Check the license of any
  model before using it commercially (NLLB weights are non-commercial; avoid).
- Language: Python for the core; PySide6 GUI (gui.py); CLI (vt.py).
- Chinese is Traditional only (zh-TW, Taiwan usage). OpenCC s2twp is applied ONLY to lines
  that look Simplified (t2s(x)==x and s2t(x)!=x): running it on Traditional text damages it
  (干擾 -> 幹擾). Whisper gets a Traditional initial prompt, and its ASCII commas after CJK
  characters are made full-width.
- Avoid chaining JA->EN->ZH through English; translate each pair directly.
- Translate whole sentences: Whisper fragments are joined into sentences before
  translation; sentences too long for 2 subtitle lines are split AFTER translation
  (subtitles.split_long), time shared by translation length. .txt/.docx use whole sentences
  again (Cue.sid groups the parts).
- Translation safety nets: numbered batches ('3|text'); missing lines retried as a group,
  then one by one with a plain prompt; answers not in the target language (e.g. Chinese
  characters such as 否则 in Japanese, kana in Chinese, CJK in English) retried once; a prompt
  rule to keep connectors/negations exact ("otherwise" was translated as "thereby" without it).
- Glossary (glossary.tsv, columns en | ja | zh-TW): only terms that occur in a batch are put
  in the system prompt, at the end so Ollama can reuse the cached prompt start.
- Audio is decoded with ffmpeg, not faster-whisper's decode_audio: faster-whisper 1.2.1 passes
  an argument that PyAV 19 removed.
- Hardware tiers (translator/hardware.py): NVIDIA VRAM >=22 GB qwen3:30b, >=11 qwen3:14b,
  >=6 qwen3:8b; CPU only RAM >=30 GB qwen3:30b (MoE: fast on CPU), >=12 qwen3:8b, >=7
  qwen3:4b, else qwen3:1.7b. Whisper large-v3-turbo on CUDA only if cuBLAS 12 + cuDNN 9 DLLs
  are found (otherwise CTranslate2 can crash hard on Windows); CPU: medium (8+ cores, 16 GB),
  small (4+ cores), base.
- settings.json is per PC (hostname stored); on another PC the hardware recommendation is
  applied again. setup.py keeps the user's choices on the same PC unless --recommend.
- Burn-in encoder: first working hardware encoder (NVENC, Quick Sync, AMF), cached in
  cache/encoders.json; libx264 -preset veryfast is the fallback. Subtitle path problems on
  Windows are avoided by copying the .ass to a temp folder and running ffmpeg there.
- Some managed Windows PCs enforce PowerShell AllSigned: no .ps1 scripts. setup.bat -> setup.py (stdlib
  only); the desktop shortcut is created with an inline powershell -Command.

## Measurements (owner's laptop, CPU only)
- Whisper small, int8, 4 threads: 2.7-3.6x real time (beam 5), 3.4-4.3x (beam 1); same text.
- qwen3:8b ("think": false): ~5 tokens/s generation, ~60-90 tokens/s prompt; 5-8 subtitle
  lines per request take 20-40 s (+10-15 s if the model must be loaded first).
- Burn-in 60 s of hard 1080p30: Quick Sync 2.1x real time, libx264 veryfast 0.7x.
  (A flat single-colour test clip is misleading: libx264 looked faster there.)
- Loading the translation model in the background during transcription slowed Whisper from
  2.7x to 1.3x on this 4-core CPU, so it is only done with a GPU or 8+ cores.
- Model quality (qwen3:8b vs qwen2.5:7b, 2026-12-28): qwen3 has no Chinese leaks in Japanese,
  uses Taiwan terms; remaining errors: occasional stiff phrasing (皆様、ようこそ戻りました),
  Chinese words valid in Japanese script (教学動画). Hence the review step.

## Files in this folder
- setup.bat / setup.py: one-click setup (hardware detection, Ollama, ffmpeg, .venv, models,
  desktop shortcut). VideoTranslator.bat: starts the GUI.
- uninstall.bat / uninstall.py: asks per item and removes what setup installed. Setup and model
  downloads record their installs in install-state.json (translator/install_state.py), so programs
  that were already on the PC default to "keep".
- gui.py: PySide6 app (main window, Settings, review table, model download).
- vt.py: CLI (text, video, burn, models, hwinfo).
- translator/: pipeline.py (jobs, transcript cache in cache/), transcribe.py (faster-whisper),
  translate.py (LLM batches, safety nets), llm.py (Ollama REST client), subtitles.py (cues,
  CJK line wrapping, SRT/ASS), video.py (ffmpeg, encoders, burn-in), export.py (txt/docx),
  glossary.py, chinese.py (OpenCC), languages.py, hardware.py, settings.py, common.py.
- glossary.tsv: starter glossary. assets/: app icon (make_icon.py redraws it).
- tests/test_core.py: unit tests (no models needed). tests/make_test_video.py: makes
  tests/media/test_{ja,en,zh}.mp4 with the Windows TTS voices (Haruka, Zira, Hanhan).
- sample.txt / reference_en.txt: 14 mixed-language test lines and a reference English text.

## Milestones
1. [DONE] Text translation quality with local Ollama (qwen3:8b chosen, glossary added).
2. [DONE] Speech-to-text: faster-whisper, language auto-detect limited to ja/en/zh, VAD.
3. [DONE] Sentence-level translation, translated .srt/.ass, burn-in, .txt and .docx export.
4. [DONE] Bilingual subtitles.
5. [DONE] Batch mode, glossary file, review/edit step (with "Translate again"), PySide6 GUI,
   hardware-aware setup, model change/download in Settings.
6. Optional: OCR (e.g. PaddleOCR) to translate text already present in video frames.

## Gotchas
- CJK burn-in needs a font with glyphs; fonts are set per language in settings.json
  (Yu Gothic UI, Segoe UI, Microsoft JhengHei). Qt's offscreen platform cannot see system
  fonts (glyphs render as boxes); use the normal Windows platform for screenshots.
- No spaces in CJK: own line breaking (18 CJK chars / 42 Latin chars per line), no break
  inside katakana words or ASCII words, prefer breaks after punctuation and Japanese particles.
- NVIDIA GPU makes Whisper ~5-10x faster but needs CUDA 12 cuBLAS + cuDNN 9 DLLs on Windows
  (no Windows pip wheel for cuBLAS 12 in its latest release).
- ffmpeg GPL builds are fine for personal use; check before distributing.
- Qwen3 may emit <think>...</think>; requests send "think": false and strip it anyway.
- pythonw.exe has no stdout/stderr: gui.py redirects them to logs/console.log.
- Dependencies: if this is ever used in commercial product code, check third-party
  licenses first (see README). As a personal side project this does not apply, but keep
  license notes.
