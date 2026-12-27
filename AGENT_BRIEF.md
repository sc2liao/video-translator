# Video Translator - Agent Brief

## Goal
Build a program that translates between Japanese, English and Chinese (cross translation:
JA<->EN<->ZH, all directions). Two input modes, chosen by the user in the GUI:
- VIDEO mode: an mp4 (or other ffmpeg-readable video) whose speech is JA/EN/ZH.
- TEXT mode: a UTF-8 text file, translated directly (no speech-to-text step).

User options (GUI, mirrored as CLI flags):
- Input type: video or text file.
- Source language: auto-detect (default), ja, en, zh-TW.
- Target language: ja, en, zh-TW.
  (Simplified Chinese / zh-CN is NOT needed for now; do not expose it in the GUI.)
- Video subtitle output (video mode only):
  - soft subtitle file only (.ass, optionally .srt) - fast, no re-encode, editable later
  - burned into a new mp4 - full video re-encode, slow, permanent. Always writes a NEW
    file (e.g. <name>.<tgt>.mp4); the original video is never modified or overwritten.
  (optionally: soft track muxed into .mkv, stream copy, keeps .ass styling)
- Text outputs: translation as .txt and .docx (video mode also exports the transcript).

Owner: a Windows Qt/C++ developer, comfortable with Python. Personal side project.

## Decisions already made
- Translation engine: LOCAL LLM via Ollama (free, offline, private). Default model qwen2.5:7b
  (Qwen2.5/Qwen3 are good at JA/EN/ZH). Check the license of any model before using it
  commercially (NLLB weights are non-commercial; avoid unless this stays personal).
- Language: Python for the core. Optional Qt (PySide6) GUI at the end.
- Chinese is Traditional only (zh-TW, Taiwan usage); zh-CN is out of scope for now.
  Whisper often outputs Simplified even for Taiwanese speech; convert the transcript to
  Traditional with OpenCC (s2twp) or let the LLM output Traditional.
- Start from TEXT translation to validate quality BEFORE touching video.
- Avoid chaining JA->EN->ZH through English; translate each pair directly.
- A Claude API backend may be added later if local quality is too low: only the chat()
  function in translate_text.py needs swapping.

## Files in this folder
- translate_text.py : text->text translator using Ollama REST API (stdlib only).
  Sends numbered lines ("3|text"), expects same numbers back, retries a line alone if
  the batch answer is malformed. Supports --model a,b to compare models side by side.
  First run 2026-12-27 with qwen2.5:7b on CPU (i7-1185G7, no NVIDIA GPU), ~7 s/line:
  -> EN: good, all lines, terms correct. -> zh-TW: good, real Traditional, a few
  Mainland terms (設備管理員, 識別, 信號). -> JA: POOR: Chinese words leak in (否则, 再见,
  whole lines left in Chinese), 探針卡 mistranslated, one hallucinated line. A stricter
  prompt helped only a little.
  2026-12-28 qwen2.5:7b vs qwen3:8b ("think": false), 6 directions, one source language
  per file: qwen3:8b is better and is now the DEFAULT model (setup.py pulls it).
  - ->JA: qwen3 has no Chinese leaks and gets プローブカード right; qwen2.5 still leaks
    (否则, whole Chinese line). qwen3 still made one meaning error (lost "otherwise").
  - ->zh-TW: qwen3 uses Taiwan terms (裝置管理員, 訊號) but wrote 駕駛程式 for "driver".
  - ->EN: both good.
  - Speed: qwen3 ~1.5-2x slower than qwen2.5 on this CPU.
  Conclusion: a glossary option is needed for terms; keep a review/edit step.
- sample.txt : 14 test lines (5 JA, 4 EN, 5 zh-TW) with technical terms
  (driver install, error code 0x80070005, Qt signals/slots, probe card calibration).
- reference_en.txt : reference English translation of sample.txt, written by Claude,
  to judge local-model output against.

## Milestones
1. [CURRENT] Run translate_text.py against local Ollama and judge quality vs reference_en.txt.
   Commands (PowerShell, in this folder):
     ollama list
     ollama pull qwen2.5:7b
     python translate_text.py sample.txt --tgt en
     python translate_text.py sample.txt --tgt zh-TW
     python translate_text.py sample.txt --tgt ja
     python translate_text.py sample.txt --tgt en --model qwen2.5:7b,qwen3:8b
   Check: all 14 lines returned (no [TRANSLATION FAILED]); zh-TW output really Traditional;
   technical terms correct; natural subtitle-length sentences. Tune the SYSTEM prompt,
   add a glossary option, or try a bigger model if quality is poor.
2. Speech-to-text: faster-whisper (auto language detect, segment timestamps) -> .srt in the
   source language. Extract audio with ffmpeg first.
3. Join: translate the segments (whole sentences, then re-split by timestamps), write a
   translated .srt, burn in with ffmpeg `subtitles` filter, export .txt and .docx
   (python-docx).
4. Bilingual subtitles (original + translation on two lines).
5. Usability: batch mode, glossary file for names/terms, review/edit step before burn-in,
   optional PySide6 GUI.
6. Optional: OCR (e.g. PaddleOCR) to translate text already present in video frames.

## Gotchas
- CJK burn-in needs a font with glyphs (Noto Sans CJK, Microsoft JhengHei), else boxes.
- No spaces in CJK: write own line-breaking (~16-20 chars per line for subtitles).
- Translate whole sentences, not fragments, then map back to timestamps.
- NVIDIA GPU makes Whisper ~5-10x faster; CPU works with small/medium models.
- ffmpeg GPL builds are fine for personal use; check before distributing.
- Qwen3 may emit <think>...</think>; the script already strips it.
- Dependencies: if this is ever used in commercial product code, check third-party
  licenses first. As a personal side project this does not apply, but keep license notes.
