#!/usr/bin/env python3
"""Set up video-translator on a new PC. Normally started by setup.bat (double-click).

Each step is skipped when already done, so it is safe to run again:
  0. Detect the hardware and choose models that suit this PC (saved in settings.json)
  1. Ollama   (local AI runtime; Windows: winget Ollama.Ollama)
  2. ffmpeg   (video/audio tool; Windows: winget Gyan.FFmpeg)
  3. .venv with the Python packages from requirements.txt
  4. Translation model(s) in Ollama
  5. Speech model (Whisper)
  6. Desktop shortcut "Video Translator"

Options:
  --models qwen3:8b,qwen3:4b   translation models to download (the first becomes the default)
  --recommend                  reset the model choices to the recommendation for this PC
  --skip-models                download no models
  --no-shortcut                do not create the desktop shortcut
  --check                      only report what is missing; install nothing

Standard library only, so it runs on a bare Python install.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from translator import hardware  # noqa: E402  (standard library only)
from translator.settings import Settings  # noqa: E402
from translator import install_state  # noqa: E402

VENV = ROOT / ".venv"
IS_WIN = os.name == "nt"
VENV_PY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")
VENV_PYW = VENV / ("Scripts/pythonw.exe" if IS_WIN else "bin/python")
OLLAMA_URL = "http://localhost:11434"
EXTRA_DIRS = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"]
SHORTCUT_NAME = "Video Translator.lnk"

missing = []


def step(msg):
    print(f"\n=== {msg}", flush=True)


def ok(msg):
    print(f"  OK   {msg}", flush=True)


def todo(msg, item):
    print(f"  TODO {msg}", flush=True)
    missing.append(item)


def refresh_path():
    """Re-read PATH from the registry so tools installed just now are found."""
    if not IS_WIN:
        return
    import winreg
    parts = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, r"Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    parts += [str(d) for d in EXTRA_DIRS if d.is_dir()]
    os.environ["PATH"] = os.pathsep.join(parts + [os.environ.get("PATH", "")])


def find(tool):
    exe = shutil.which(tool)
    if not exe:
        refresh_path()
        exe = shutil.which(tool)
    return exe


def winget_install(pkg_id, name, check):
    if check:
        todo(f"{name} is missing (would install winget package {pkg_id})", name)
        return False
    if not IS_WIN or not shutil.which("winget"):
        sys.exit(f"{name} is missing. Install it manually, then run setup again.")
    print(f"  Installing {name} ...", flush=True)
    r = subprocess.run(["winget", "install", "--id", pkg_id, "-e", "--silent",
                        "--accept-package-agreements", "--accept-source-agreements"])
    if r.returncode != 0:
        sys.exit(f"winget failed to install {name} (exit {r.returncode}).")
    install_state.note_program(pkg_id, True)
    refresh_path()
    return True


def need_program(tool, pkg_id, name, check):
    """True if the tool is available (installing it with winget if needed)."""
    if find(tool):
        if not check:
            install_state.note_program(pkg_id, False)  # was already here: uninstall keeps it
        return True
    return winget_install(pkg_id, name, check)


def first_line(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = (r.stdout or r.stderr).strip()
    return out.splitlines()[0] if out else ""


def ollama_models():
    """Names of downloaded models, or None if Ollama is not running."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r)["models"]]
    except OSError:
        return None


def venv_works():
    if not VENV_PY.exists():
        return False
    try:  # a .venv copied from another PC points to a Python that is not here
        return subprocess.run([str(VENV_PY), "-c", "import sys"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def desktop_dir():
    if not IS_WIN:
        return Path.home() / "Desktop"
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Environment]::GetFolderPath('Desktop')"], capture_output=True, text=True)
    return Path(r.stdout.strip() or Path.home() / "Desktop")


def create_shortcut():
    def q(p):  # PowerShell single-quoted string
        return "'" + str(p).replace("'", "''") + "'"
    lnk = desktop_dir() / SHORTCUT_NAME
    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)}); "
              f"$s.TargetPath = {q(VENV_PYW)}; $s.Arguments = {q(chr(34) + str(ROOT / 'gui.py') + chr(34))}; "
              f"$s.WorkingDirectory = {q(ROOT)}; $s.IconLocation = {q(ROOT / 'assets' / 'app.ico')}; "
              "$s.Description = 'Translate videos and text (JA/EN/ZH)'; $s.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True)
    return lnk if r.returncode == 0 else None


def main():
    ap = argparse.ArgumentParser(description="Set up video-translator")
    ap.add_argument("--models", help="translation models to download, comma-separated")
    ap.add_argument("--recommend", action="store_true", help="reset model choices to the recommendation")
    ap.add_argument("--skip-models", action="store_true")
    ap.add_argument("--no-shortcut", action="store_true")
    ap.add_argument("--check", action="store_true", help="report only, install nothing")
    a = ap.parse_args()

    step(f"Python {sys.version.split()[0]} ({sys.executable})")
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer is required.")
    ok("Python version is fine")
    if os.environ.get("VT_PYTHON_INSTALLED") == "1" and not a.check:
        install_state.note_program("Python.Python.3.12", True)  # setup.bat installed it

    # ------------------------------------------------------------ 0. hardware
    step("0/6 This PC")
    rec = hardware.recommend()
    print("  " + hardware.describe(rec["hw"]))
    for r in rec["reasons"]:
        print("  - " + r)
    settings = Settings.load(autosave=not a.check)
    if a.recommend:
        settings.apply_recommendation(rec)
    models = [m.strip() for m in (a.models or "").split(",") if m.strip()]
    if models:
        settings.llm_model = models[0]
    if settings.llm_model != rec["llm_model"] or settings.whisper_model != rec["whisper_model"]:
        print(f"  Your choice is kept: translation model {settings.llm_model}, speech model "
              f"{settings.whisper_model} (use --recommend to switch to the recommendation)")
    if not a.check:
        settings.save()
    ok(f"settings.json: translation model {settings.llm_model}, speech model {settings.whisper_model} "
       f"({settings.whisper_device})")

    # ------------------------------------------------------------ 1. Ollama
    step("1/6 Ollama (local AI runtime)")
    if need_program("ollama", "Ollama.Ollama", "Ollama", a.check):
        if find("ollama"):
            ok(first_line(["ollama", "--version"]))

    # ------------------------------------------------------------ 2. ffmpeg
    step("2/6 ffmpeg (video/audio tool)")
    if need_program("ffmpeg", "Gyan.FFmpeg", "ffmpeg", a.check):
        if find("ffmpeg"):
            ok(first_line(["ffmpeg", "-hide_banner", "-version"]))
        else:
            print("  ffmpeg installed; it will be found after a restart of this window.")

    # ------------------------------------------------------------ 3. packages
    step("3/6 Python packages (.venv)")
    if a.check:
        if venv_works():
            ok(".venv exists (packages not re-checked with --check)")
        else:
            todo(".venv not created yet", ".venv")
    else:
        if VENV.exists() and not venv_works():
            print("  .venv is broken (copied from another PC?); creating it again ...", flush=True)
            shutil.rmtree(VENV)
        if not VENV_PY.exists():
            print("  Creating .venv ...", flush=True)
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        pip = [str(VENV_PY), "-m", "pip", "--disable-pip-version-check", "install", "-q"]
        subprocess.run(pip + ["--upgrade", "pip"], check=True)
        print("  Installing packages from requirements.txt ...", flush=True)
        if subprocess.run(pip + ["-r", str(ROOT / "requirements.txt")]).returncode != 0:
            sys.exit("pip install failed (see messages above).")
        ok("packages installed")

    # ------------------------------------------------------------ 4. translation models
    step("4/6 Translation model(s)")
    wanted = models or [settings.llm_model]
    if a.skip_models:
        print("  skipped (--skip-models)")
    elif find("ollama"):
        have = ollama_models()
        if have is None and not a.check:
            print("  Starting Ollama ...", flush=True)
            flags = subprocess.CREATE_NO_WINDOW if IS_WIN else 0
            subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags)
            for _ in range(30):
                time.sleep(1)
                have = ollama_models()
                if have is not None:
                    break
        if have is None:
            if a.check:
                todo("Ollama is not running, cannot list models", "Ollama running")
            else:
                sys.exit("Ollama did not start. Open the Ollama app, then run setup again.")
        else:
            for m in wanted:
                full = m if ":" in m else f"{m}:latest"
                if full in have:
                    ok(f"{m} already downloaded")
                elif a.check:
                    todo(f"model {m} not downloaded", m)
                else:
                    print(f"  Downloading {m} (several GB, this can take a while) ...", flush=True)
                    if subprocess.run(["ollama", "pull", m]).returncode != 0:
                        sys.exit(f"ollama pull {m} failed")
                    install_state.note_model(m)
                    ok(f"{m} downloaded")

    # ------------------------------------------------------------ 5. speech model
    step(f"5/6 Speech model (Whisper {settings.whisper_model})")
    if a.skip_models:
        print("  skipped (--skip-models)")
    elif not VENV_PY.exists():
        todo("needs the Python packages first", "speech model")
    else:
        env = dict(os.environ, HF_HUB_DISABLE_SYMLINKS_WARNING="1", PYTHONIOENCODING="utf-8")
        probe = (f"from faster_whisper import download_model; "
                 f"download_model({settings.whisper_model!r}, local_files_only=True)")
        have = subprocess.run([str(VENV_PY), "-c", probe], capture_output=True, env=env).returncode == 0
        if have:
            ok("already downloaded")
        elif a.check:
            todo(f"speech model {settings.whisper_model} not downloaded", "speech model")
        else:
            print("  Downloading (0.1 - 3 GB depending on the model) ...", flush=True)
            get = f"from faster_whisper import download_model; download_model({settings.whisper_model!r})"
            if subprocess.run([str(VENV_PY), "-c", get], env=env).returncode != 0:
                sys.exit("Speech model download failed (is huggingface.co reachable?).")
            ok("downloaded")

    # ------------------------------------------------------------ 6. shortcut
    step("6/6 Desktop shortcut")
    if not IS_WIN or a.no_shortcut:
        print("  skipped")
    elif a.check:
        lnk = desktop_dir() / SHORTCUT_NAME
        ok(f"{lnk} exists") if lnk.exists() else todo("no desktop shortcut yet", "shortcut")
    else:
        lnk = create_shortcut()
        if lnk:
            install_state.note_shortcut(lnk)
        ok(f"{lnk}") if lnk else print("  Could not create the shortcut; use VideoTranslator.bat instead.")

    if a.check:
        print(f"\nMissing: {', '.join(missing)}. Run setup.bat to install." if missing
              else "\nEverything is installed.")
    else:
        print("\nSetup complete. Start the app with the 'Video Translator' shortcut on the desktop "
              "or VideoTranslator.bat.\nCommand line: .venv\\Scripts\\python vt.py --help")


if __name__ == "__main__":
    main()
