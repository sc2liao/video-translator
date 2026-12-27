#!/usr/bin/env python3
"""Set up video-translator on a new PC. Normally started by setup.bat (double-click).

Each step is skipped when already done, so it is safe to run again:
  1. Ollama   (local AI runtime; Windows: winget Ollama.Ollama)
  2. ffmpeg   (video/audio tool; Windows: winget Gyan.FFmpeg)
  3. .venv with the Python packages from requirements.txt
  4. Ollama model(s), default qwen2.5:7b

Options:
  --models qwen2.5:7b,qwen3:8b   models to download (comma-separated)
  --skip-models                  do not download models
  --check                        only report what is missing; install nothing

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
VENV = ROOT / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
OLLAMA_URL = "http://localhost:11434"
IS_WIN = os.name == "nt"

# Where winget puts tools whose PATH change is not visible to this process yet.
EXTRA_DIRS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama",
]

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
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE,
                       r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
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
    refresh_path()
    return True


def first_line(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    return (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr) else ""


def ollama_models():
    """Names of downloaded models, or None if Ollama is not running."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r)["models"]]
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser(description="Set up video-translator")
    ap.add_argument("--models", default="qwen2.5:7b")
    ap.add_argument("--skip-models", action="store_true")
    ap.add_argument("--check", action="store_true", help="report only, install nothing")
    a = ap.parse_args()

    step(f"Python {sys.version.split()[0]} ({sys.executable})")
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer is required.")
    ok("Python version is fine")

    step("1/4 Ollama (local AI runtime)")
    if find("ollama") or winget_install("Ollama.Ollama", "Ollama", a.check):
        if find("ollama"):
            ok(first_line(["ollama", "--version"]))

    step("2/4 ffmpeg (video/audio tool)")
    if find("ffmpeg") or winget_install("Gyan.FFmpeg", "ffmpeg", a.check):
        if find("ffmpeg"):
            ok(first_line(["ffmpeg", "-hide_banner", "-version"]))
        else:
            print("  ffmpeg installed; open a new window for it to be on PATH.")

    step("3/4 Python packages (.venv)")
    if a.check:
        if VENV_PY.exists():
            ok(".venv exists (packages not re-checked with --check)")
        else:
            todo(".venv not created yet", ".venv")
    else:
        if not VENV_PY.exists():
            print("  Creating .venv ...", flush=True)
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        pip = [str(VENV_PY), "-m", "pip", "--disable-pip-version-check", "install", "-q"]
        subprocess.run(pip + ["--upgrade", "pip"], check=True)
        print("  Installing packages from requirements.txt ...", flush=True)
        if subprocess.run(pip + ["-r", str(ROOT / "requirements.txt")]).returncode != 0:
            sys.exit("pip install failed (see messages above).")
        ok("packages installed")

    step("4/4 AI model(s)")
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
            for m in [x.strip() for x in a.models.split(",") if x.strip()]:
                full = m if ":" in m else f"{m}:latest"
                if full in have:
                    ok(f"{m} already downloaded")
                elif a.check:
                    todo(f"model {m} not downloaded", m)
                else:
                    print(f"  Downloading {m} (several GB, this can take a while) ...", flush=True)
                    if subprocess.run(["ollama", "pull", m]).returncode != 0:
                        sys.exit(f"ollama pull {m} failed")
                    ok(f"{m} downloaded")

    if a.check:
        if missing:
            print(f"\nMissing: {', '.join(missing)}. Run setup.bat to install.")
        else:
            print("\nEverything is installed.")
    else:
        run = r".venv\Scripts\python" if IS_WIN else ".venv/bin/python"
        print(f"\nSetup complete. Try:\n  {run} translate_text.py sample.txt --tgt en")


if __name__ == "__main__":
    main()
