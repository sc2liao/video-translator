"""Detect this PC's hardware and recommend models for it. Standard library only.

Recommendations (translation model runs in Ollama, speech model in faster-whisper):

  NVIDIA GPU memory    translation model     CPU only, RAM        translation model
  >= 22 GB             qwen3:30b             >= 30 GB             qwen3:30b (MoE: fast on CPU)
  >= 11 GB             qwen3:14b             >= 12 GB             qwen3:8b
  >=  6 GB             qwen3:8b              >=  7 GB             qwen3:4b
                                             less                 qwen3:1.7b

  Speech model: large-v3-turbo on an NVIDIA GPU (>= 5 GB, CUDA libraries present);
  on CPU: medium (8+ cores, 16+ GB), small (4+ cores), else base.
"""
import ctypes
import glob
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from .common import NOWIN


def total_ram_gb():
    try:
        if os.name == "nt":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MemoryStatus()
            m.dwLength = ctypes.sizeof(m)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024 ** 3
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout
            return int(out) / 1024 ** 3
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except Exception:
        return 0.0


def physical_cores():
    logical = os.cpu_count() or 1
    try:
        if os.name == "nt":
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            size = ctypes.c_ulong(0)
            k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))  # 0 = RelationProcessorCore
            buf = ctypes.create_string_buffer(size.value)
            if k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(size)):
                count = offset = 0
                while offset < size.value:
                    relation, rec_size = struct.unpack_from("<II", buf, offset)
                    count += relation == 0
                    if rec_size == 0:
                        break
                    offset += rec_size
                if count:
                    return count
        elif sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.physicalcpu"], capture_output=True, text=True).stdout
            return int(out)
        else:
            info = Path("/proc/cpuinfo").read_text()
            pairs = set(re.findall(r"physical id\s*:\s*(\d+)[^\n]*\n(?:[^\n]*\n)*?core id\s*:\s*(\d+)", info))
            if pairs:
                return len(pairs)
    except Exception:
        pass
    return max(1, logical // 2) if logical > 2 else logical


def nvidia_gpus():
    """[(name, memory in GB)] from nvidia-smi; empty if no NVIDIA GPU/driver."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=15, creationflags=NOWIN)
        gpus = []
        for line in r.stdout.strip().splitlines():
            name, mem = (x.strip() for x in line.rsplit(",", 1))
            gpus.append((name, float(mem) / 1024))
        return gpus
    except Exception:
        return []


def cuda_dll_dirs():
    """Folders that may hold the CUDA DLLs faster-whisper needs on Windows."""
    dirs = []
    for base in sys.path:
        if base and base.endswith("site-packages"):
            dirs += glob.glob(os.path.join(base, "nvidia", "*", "bin"))
    if os.environ.get("CUDA_PATH"):
        dirs.append(os.path.join(os.environ["CUDA_PATH"], "bin"))
    return [d for d in dirs if os.path.isdir(d)]


def cuda_libs_present():
    """True if cuBLAS 12 and cuDNN 9 can be found (needed for Whisper on an NVIDIA GPU)."""
    if os.name != "nt":
        return True  # let CTranslate2 decide; it raises a normal error if they are missing
    dirs = cuda_dll_dirs() + os.environ.get("PATH", "").split(os.pathsep)

    def has(name):
        return any(d and os.path.isfile(os.path.join(d, name)) for d in dirs)

    return has("cublas64_12.dll") and (has("cudnn64_9.dll") or has("cudnn_ops64_9.dll"))


def detect():
    gpus = nvidia_gpus()
    name, vram = max(gpus, key=lambda g: g[1]) if gpus else ("", 0.0)
    apple = sys.platform == "darwin" and platform.machine() == "arm64"
    return {
        "ram_gb": round(total_ram_gb(), 1),
        "cores": physical_cores(),
        "threads": os.cpu_count() or 1,
        "gpu": name or ("Apple Silicon" if apple else ""),
        "vram_gb": round(vram, 1),
        "nvidia": bool(gpus),
        "apple_silicon": apple,
        "cuda_libs": bool(gpus) and cuda_libs_present(),
    }


def describe(hw):
    gpu = f"{hw['gpu']} ({hw['vram_gb']:.0f} GB)" if hw["nvidia"] else (hw["gpu"] or "none usable")
    return f"{hw['ram_gb']:.0f} GB RAM, {hw['cores']} CPU cores, GPU: {gpu}"


def recommend(hw=None):
    hw = hw or detect()
    ram, cores = hw["ram_gb"], hw["cores"]
    vram = hw["vram_gb"] if hw["nvidia"] else (ram * 0.7 if hw["apple_silicon"] else 0.0)
    reasons = []

    if vram >= 22:
        llm = "qwen3:30b"
    elif vram >= 11:
        llm = "qwen3:14b"
    elif vram >= 6:
        llm = "qwen3:8b"
    elif ram >= 30:
        llm = "qwen3:30b"
    elif ram >= 12:
        llm = "qwen3:8b"
    elif ram >= 7:
        llm = "qwen3:4b"
    else:
        llm = "qwen3:1.7b"
    if vram >= 6:
        reasons.append(f"Translation model {llm}: fits in {vram:.0f} GB of GPU memory.")
    elif llm == "qwen3:30b":
        reasons.append("Translation model qwen3:30b: plenty of RAM; this mixture-of-experts model "
                       "gives big-model quality at small-model speed on a CPU.")
    else:
        reasons.append(f"Translation model {llm}: runs on the CPU with {ram:.0f} GB RAM "
                       "(a GPU would make it several times faster).")

    if hw["nvidia"] and hw["vram_gb"] >= 5 and hw["cuda_libs"]:
        whisper, device, beam = "large-v3-turbo", "cuda", 5
        reasons.append("Speech model large-v3-turbo on the NVIDIA GPU.")
    else:
        if hw["nvidia"]:
            reasons.append("NVIDIA GPU found, but the CUDA 12 libraries (cuBLAS, cuDNN 9) are not "
                           "installed, so speech recognition uses the CPU. Translation still uses the GPU.")
        device = "cpu"
        if cores >= 8 and ram >= 16:
            whisper, beam = "medium", 5
        elif cores >= 4 and ram >= 8:
            whisper, beam = "small", 5
        else:
            whisper, beam = "base", 1
        reasons.append(f"Speech model {whisper} on the CPU ({cores} cores).")

    return {
        "llm_model": llm,
        "whisper_model": whisper,
        "whisper_device": device,
        "whisper_beam_size": beam,
        "cpu_threads": cores,
        "reasons": reasons,
        "hw": hw,
    }
