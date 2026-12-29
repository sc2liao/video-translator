"""Minimal Ollama REST client (standard library only)."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from .common import NOWIN, check_cancel


class OllamaError(RuntimeError):
    pass


class ModelMissing(OllamaError):
    def __init__(self, model):
        super().__init__(f"The translation model '{model}' is not downloaded yet. "
                         f"Download it in Settings, or run: ollama pull {model}")
        self.model = model


class Ollama:
    def __init__(self, host="http://localhost:11434", keep_alive="10m", num_ctx=4096):
        self.host = host.rstrip("/")
        self.keep_alive = keep_alive
        self.num_ctx = num_ctx  # same value on every call, or Ollama reloads the model

    def _open(self, path, payload=None, timeout=10):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.host + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            if e.code == 404 and payload and "not found" in detail:
                raise ModelMissing(payload.get("model", "?")) from None
            raise OllamaError(f"Ollama error {e.code}: {detail}") from None
        except (urllib.error.URLError, ConnectionError) as e:
            raise OllamaError(f"Cannot reach Ollama at {self.host} ({getattr(e, 'reason', e)}). "
                              "Start the Ollama app, or run setup.bat.") from None

    def is_running(self):
        try:
            with self._open("/api/version", timeout=2):
                return True
        except (OllamaError, TimeoutError, OSError):
            return False

    def ensure_running(self, wait=30):
        """Start the local Ollama server if it is not running."""
        if self.is_running():
            return
        local = self.host.startswith(("http://localhost", "http://127.0.0.1"))
        exe = shutil.which("ollama")
        if not exe:
            cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
            exe = str(cand) if cand.exists() else None
        if not (local and exe):
            raise OllamaError(f"Ollama is not running at {self.host}. Start the Ollama app.")
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=NOWIN)
        for _ in range(wait):
            time.sleep(1)
            if self.is_running():
                return
        raise OllamaError("Ollama did not start. Open the Ollama app and try again.")

    def list_models(self):
        with self._open("/api/tags", timeout=10) as r:
            return [{"name": m["name"], "size_gb": m.get("size", 0) / 1e9}
                    for m in json.load(r).get("models", [])]

    def has_model(self, model):
        names = {m["name"] for m in self.list_models()}
        return model in names or (":" not in model and f"{model}:latest" in names)

    def chat(self, model, system, user, num_predict=None, timeout=900):
        """One chat request; returns (reply text, stats dict)."""
        options = {"temperature": 0, "num_ctx": self.num_ctx}
        if num_predict:
            options["num_predict"] = int(num_predict)  # stops a model that loops forever
        payload = {
            "model": model, "stream": False, "keep_alive": self.keep_alive,
            "think": False,  # qwen3 etc.: skip long hidden reasoning (very slow on CPU)
            "options": options,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        try:
            r = self._open("/api/chat", payload, timeout=timeout)
        except OllamaError as e:
            if "think" not in str(e):
                raise
            del payload["think"]  # model without a thinking switch
            r = self._open("/api/chat", payload, timeout=timeout)
        with r:
            d = json.load(r)
        text = re.sub(r"<think>.*?</think>", "", d["message"]["content"], flags=re.S).strip()
        stats = {
            "tokens": d.get("eval_count", 0),
            "gen_s": d.get("eval_duration", 0) / 1e9,
            "prompt_tokens": d.get("prompt_eval_count", 0),
            "prompt_s": d.get("prompt_eval_duration", 0) / 1e9,
            "load_s": d.get("load_duration", 0) / 1e9,
        }
        return text, stats

    def preload(self, model):
        """Load the model into memory now, so the first translation does not wait for it."""
        payload = {"model": model, "keep_alive": self.keep_alive, "options": {"num_ctx": self.num_ctx}}
        with self._open("/api/generate", payload, timeout=600) as r:
            r.read()

    def pull(self, model, progress=None, cancel=None):
        """Download a model. progress(fraction or None, status text)."""
        with self._open("/api/pull", {"model": model, "stream": True}, timeout=3600) as r:
            for raw in r:
                check_cancel(cancel)
                if not raw.strip():
                    continue
                d = json.loads(raw)
                if "error" in d:
                    raise OllamaError(d["error"])
                if progress:
                    total, done = d.get("total"), d.get("completed")
                    progress(done / total if total and done else None, d.get("status", ""))
        from . import install_state
        install_state.note_model(model)  # so uninstall.bat removes it too
