"""Make short test videos with speech, using the Windows text-to-speech voices.

Writes tests/media/test_ja.mp4, test_en.mp4 and test_zh.mp4 (1280x720, 25 fps) from the
lines of sample.txt. Needs Windows with the Japanese / English / Chinese (Taiwan) voices.
Run:  .venv\\Scripts\\python tests\\make_test_video.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from translator import video  # noqa: E402

VOICES = {  # language: (voice, culture, line numbers in sample.txt)
    "ja": ("Microsoft Haruka Desktop", "ja-JP", range(0, 5)),
    "en": ("Microsoft Zira Desktop", "en-US", range(5, 9)),
    "zh": ("Microsoft Hanhan Desktop", "zh-TW", range(9, 14)),
}

SPEAK = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('{voice}')
$pb = New-Object System.Speech.Synthesis.PromptBuilder([Globalization.CultureInfo]'{culture}')
foreach ($line in [IO.File]::ReadAllLines('{text}', [Text.Encoding]::UTF8)) {{
  $pb.AppendText($line); $pb.AppendBreak([TimeSpan]::FromMilliseconds(600))
}}
$s.SetOutputToWaveFile('{wav}')
$s.Speak($pb)
$s.Dispose()
"""


def main():
    lines = (ROOT / "sample.txt").read_text(encoding="utf-8").splitlines()
    out_dir = ROOT / "tests" / "media"
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for lang, (voice, culture, rows) in VOICES.items():
            text = Path(tmp) / f"{lang}.txt"
            wav = Path(tmp) / f"{lang}.wav"
            text.write_text("\n".join(lines[i] for i in rows), encoding="utf-8")
            script = SPEAK.format(voice=voice, culture=culture, text=text, wav=wav)
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True)
            mp4 = out_dir / f"test_{lang}.mp4"
            subprocess.run([video.ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
                            "-f", "lavfi", "-i", "color=c=0x1e3a5f:s=1280x720:r=25", "-i", str(wav),
                            "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "128k", str(mp4)], check=True)
            print(f"wrote {mp4} ({video.probe(mp4)['duration']:.1f}s)")


if __name__ == "__main__":
    main()
