"""Record of what setup (and the app) installed on this PC, so uninstall.bat removes
only that and keeps programs that were already here before.

Stored in install-state.json in the project folder (per PC, not in git). Standard library only.
"""
import json

from .common import ROOT

STATE_FILE = ROOT / "install-state.json"


def load():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("programs", {})   # winget id -> True if setup installed it, False if it was already there
    data.setdefault("ollama_models", [])
    data.setdefault("shortcut", "")
    return data


def save(data):
    try:
        STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def note_program(winget_id, installed_by_setup):
    """Remember whether a program was installed by setup. Once True it stays True."""
    data = load()
    data["programs"][winget_id] = bool(data["programs"].get(winget_id)) or bool(installed_by_setup)
    save(data)


def note_model(name):
    data = load()
    if name not in data["ollama_models"]:
        data["ollama_models"].append(name)
        save(data)


def note_shortcut(path):
    data = load()
    data["shortcut"] = str(path)
    save(data)
