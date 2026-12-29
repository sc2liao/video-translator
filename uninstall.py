#!/usr/bin/env python3
"""Remove video-translator and what its setup installed. Normally started by uninstall.bat.

It lists each item with its size and asks before removing it. The suggested answer is
"yes" for things only this app uses, and for programs that setup installed. It is "no" for
programs that were already on the PC before setup, or when setup's record
(install-state.json) is missing, since other software may use them.

Your own videos, text files and translations are never touched.

Options:
  --dry-run   only show what would be removed
  --yes       take the suggested answer for every item without asking
  --all       remove every item listed, including Ollama, ffmpeg and Python

Standard library only. Run it with the system Python, not the one in .venv (.venv is removed).
"""
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from setup import SHORTCUT_NAME, VENV, desktop_dir, find  # noqa: E402
from translator import install_state  # noqa: E402

IS_WIN = os.name == "nt"
EXIT_REMOVE_PYTHON = 3   # tells uninstall.bat to uninstall Python after this script ends
PROJECT_FILES = [".venv", "cache", "logs", "settings.json", install_state.STATE_FILE.name]


# ------------------------------------------------------------------ helpers
def size_of(path):
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    total = 0
    for dirpath, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def remove_path(path):
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return True

    def retry_writable(func, p, _exc):  # read-only files (e.g. in git-like caches)
        os.chmod(p, stat.S_IWRITE)
        func(p)
    try:
        if path.is_dir() and not path.is_symlink():
            key = "onexc" if sys.version_info >= (3, 12) else "onerror"
            shutil.rmtree(path, **{key: retry_writable})
        else:
            path.unlink()
        return True
    except OSError as e:
        print(f"  could not remove {path}: {e}")
        return False


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace")


def winget_has(pkg_id):
    if not IS_WIN or not shutil.which("winget"):
        return False
    r = run(["winget", "list", "--id", pkg_id, "-e", "--accept-source-agreements"])
    return r.returncode == 0 and pkg_id.lower() in r.stdout.lower()


def winget_uninstall(pkg_id, name):
    print(f"  Uninstalling {name} ...", flush=True)
    r = subprocess.run(["winget", "uninstall", "--id", pkg_id, "-e", "--silent",
                        "--accept-source-agreements"])
    if r.returncode != 0:
        print(f"  winget could not uninstall {name} (exit {r.returncode}). "
              "Remove it in Settings > Apps > Installed apps.")
        return False
    return True


def taskkill(*images):
    for image in images:
        run(["taskkill", "/F", "/IM", image])


# ------------------------------------------------------------------ what is installed
def ollama_dir():
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def ollama_models():
    """{name: size in bytes} read from Ollama's manifest files (works without the server)."""
    base = ollama_dir() / "manifests" / "registry.ollama.ai"
    models = {}
    if not base.is_dir():
        return models
    for manifest in base.glob("*/*/*"):
        if not manifest.is_file():
            continue
        namespace, repo, tag = manifest.parts[-3:]
        name = f"{repo}:{tag}" if namespace == "library" else f"{namespace}/{repo}:{tag}"
        try:
            layers = json.loads(manifest.read_text(encoding="utf-8")).get("layers", [])
            models[name] = sum(layer.get("size", 0) for layer in layers)
        except (OSError, ValueError):
            models[name] = 0
    return models


def whisper_dirs():
    """faster-whisper speech models in the Hugging Face download cache."""
    hub = os.environ.get("HF_HUB_CACHE")
    if not hub:
        hf_home = os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface"
        hub = Path(hf_home) / "hub"
    hub = Path(hub)
    return hub, sorted(hub.glob("models--*--faster-whisper-*")) if hub.is_dir() else []


def app_running():
    """True if the app (a Python from .venv) is still running."""
    if not IS_WIN:
        return False
    venv = str(VENV).replace("'", "''")
    r = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "@(Get-Process python,pythonw -ErrorAction SilentlyContinue | "
             f"Where-Object {{ $_.Path -like '{venv}*' }}).Count"])
    return r.stdout.strip() not in ("", "0")


def project_model_names():
    names = set(install_state.load()["ollama_models"])
    try:
        names.add(json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))["llm_model"])
    except (OSError, ValueError, KeyError):
        pass
    return {n if ":" in n else f"{n}:latest" for n in names}


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description="Remove video-translator and what setup installed")
    ap.add_argument("--dry-run", action="store_true", help="only show what would be removed")
    ap.add_argument("--yes", action="store_true", help="take the suggested answers without asking")
    ap.add_argument("--all", action="store_true", help="remove everything listed")
    a = ap.parse_args()

    state = install_state.load()
    has_record = install_state.STATE_FILE.exists()

    def origin(pkg_id):
        """(suggested answer, note) for a program setup may have installed."""
        if state["programs"].get(pkg_id):
            return True, "installed by setup"
        if pkg_id in state["programs"]:
            return a.all, "was on this PC before setup; other programs may use it"
        return a.all, "setup has no record of installing it; other programs may use it"

    def ask(question, default):
        hint = "Y/n" if default else "y/N"
        if a.dry_run:
            print(f"  {'REMOVE' if default else 'keep  '} {question}")
            return default
        if a.yes or a.all:
            print(f"  {question} [{hint}] {'y' if default else 'n'}")
            return default
        while True:
            try:
                ans = input(f"  {question} [{hint}] ").strip().lower()
            except EOFError:
                return default
            if not ans:
                return default
            if ans in ("y", "yes", "n", "no"):
                return ans.startswith("y")

    print("Uninstall video-translator")
    print(f"Project folder: {ROOT}")
    if not has_record:
        print("(No install-state.json: setup on this PC ran before it kept a record, so shared "
              "programs are suggested as 'keep'. Answer y to remove them anyway.)")
    if a.dry_run:
        print("Dry run: nothing is removed. Suggested answers are shown.")
    print()

    actions = []   # run after all questions, in this order

    # 1. desktop shortcut
    lnk = Path(state["shortcut"]) if state["shortcut"] else (desktop_dir() / SHORTCUT_NAME if IS_WIN else None)
    if lnk and lnk.exists():
        if ask(f"Desktop shortcut ({lnk})", True):
            actions.append(("Removing the desktop shortcut", lambda: remove_path(lnk)))

    # 2. speech models
    hub, wdirs = whisper_dirs()
    if wdirs:
        names = ", ".join(d.name.split("--")[-1] for d in wdirs)
        total = sum(size_of(d) for d in wdirs)
        if ask(f"Speech models: {names} ({human(total)}, in {hub})", True):
            def remove_whisper():
                for d in wdirs:
                    remove_path(d)
                    remove_path(hub / ".locks" / d.name)
            actions.append(("Removing the speech models", remove_whisper))

    # 3. Ollama and translation models
    models = ollama_models()
    project_models = project_model_names()
    remove_ollama = False
    if find("ollama") or winget_has("Ollama.Ollama"):
        default, note = origin("Ollama.Ollama")
        remove_ollama = ask(f"Ollama program (local AI runtime; {note})", default)
        if remove_ollama:
            actions.append(("Stopping Ollama", lambda: taskkill("ollama app.exe", "ollama.exe")))
            actions.append(("Uninstalling Ollama", lambda: winget_uninstall("Ollama.Ollama", "Ollama")))
    if remove_ollama and ollama_dir().exists():
        listed = ", ".join(sorted(models)) or "no models"
        target = ollama_dir() if os.environ.get("OLLAMA_MODELS") else ollama_dir().parent
        if ask(f"All Ollama models: {listed} ({human(size_of(target))}, folder {target})", True):
            actions.append(("Removing the Ollama models", lambda: remove_path(target)))
    elif models:
        chosen = []
        for name, size in sorted(models.items()):
            ours = name in project_models or a.all
            note = "used by this app" if ours else "not set up by this app"
            if ask(f"Translation model {name} ({human(size)}, {note})", ours):
                chosen.append(name)
        if chosen:
            def remove_models():
                from translator.llm import Ollama
                try:
                    Ollama().ensure_running()
                except Exception as e:  # noqa: BLE001
                    print(f"  Ollama is not running ({e}); models not removed.")
                    return
                for name in chosen:
                    r = run(["ollama", "rm", name])
                    print(f"  {name}: {'removed' if r.returncode == 0 else (r.stderr or r.stdout).strip()}")
            actions.append(("Removing translation models", remove_models))

    # 4. ffmpeg
    if find("ffmpeg") or winget_has("Gyan.FFmpeg"):
        default, note = origin("Gyan.FFmpeg")
        if winget_has("Gyan.FFmpeg"):
            if ask(f"ffmpeg program (video tool; {note})", default):
                actions.append(("Uninstalling ffmpeg", lambda: winget_uninstall("Gyan.FFmpeg", "ffmpeg")))
        else:
            print("  ffmpeg was not installed with winget here; keeping it.")

    # 5. pip download cache (shared by every Python project on this PC)
    r = run([sys.executable, "-m", "pip", "cache", "dir"])
    pip_cache = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    if pip_cache and pip_cache.is_dir():
        size = size_of(pip_cache)
        if size and ask(f"pip download cache ({human(size)}; shared by all Python projects, "
                        "only saves download time)", a.all):
            actions.append(("Clearing the pip download cache",
                            lambda: run([sys.executable, "-m", "pip", "cache", "purge"])))

    # 6. this project's generated files (.venv, caches, logs, settings)
    existing = [ROOT / p for p in PROJECT_FILES if (ROOT / p).exists()]
    pycache = [p for p in ROOT.rglob("__pycache__") if ".venv" not in p.parts]
    if existing or pycache:
        total = sum(size_of(p) for p in existing + pycache)
        names = ", ".join(p.name for p in existing) + (", __pycache__" if pycache else "")
        if ask(f"App files in the project folder: {names} ({human(total)})", True):
            def remove_project_files():
                while app_running():
                    input("  Video Translator is still running. Close it, then press Enter ...")
                for p in existing + pycache:
                    remove_path(p)
            actions.append(("Removing the app files", remove_project_files))

    # 7. Python (removed by uninstall.bat after this script ends)
    remove_python = False
    if winget_has("Python.Python.3.12"):
        default, note = origin("Python.Python.3.12")
        remove_python = ask(f"Python 3.12 ({note})", default)

    if a.dry_run:
        print("\nDry run finished; nothing was removed.")
        return 0
    if not actions and not remove_python:
        print("\nNothing to remove.")
        return 0

    print()
    for title, fn in actions:
        print(f"=== {title}", flush=True)
        fn()

    print(f"\nDone. Your videos, text files and translations were not touched.\n"
          f"To remove the app completely, delete the folder:\n  {ROOT}")
    return EXIT_REMOVE_PYTHON if remove_python else 0


if __name__ == "__main__":
    sys.exit(main())
