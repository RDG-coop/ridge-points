"""One complete log file per run (Fen, 2026-12-09: "each scan process should print out a full
log file that we could send to you to debug").

`start(folder, name)` copies everything the run prints, and everything its stages print, into
<folder>/logs/<name>_<date-time>.log, after a header that says what ran where: the command,
date, machine (CPU threads, memory), Python and package versions, the code's git commit, and
the project's config.json. The file is plain text, safe to send: it holds no logins (the scan
folder's project_parameters.json is never read into it).
"""
from __future__ import annotations

import io
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

_log = None


class Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)
            st.flush()
        return len(s)

    def flush(self):
        for st in self.streams:
            st.flush()


def versions():
    out = {"python": platform.python_version()}
    for mod in ("numpy", "scipy", "open3d", "kiss_icp", "laspy", "pyproj", "rosbags", "PIL",
                "torch"):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", "?")
        except Exception:
            out[mod] = None
    return out


def machine():
    mem = None
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal"):
                mem = round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    return {"host": platform.node(), "system": platform.platform(), "cpu_threads": os.cpu_count(),
            "memory_gb": mem}


def git_commit():
    root = Path(__file__).resolve().parents[2]
    try:
        c = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "."],
                               capture_output=True, text=True).stdout.strip()
        return c + (" (with uncommitted changes)" if dirty else "")
    except Exception:
        return None


def start(folder: Path, name: str):
    """Start logging this process (and the stages it runs) into folder/logs/. Returns the path."""
    global _log
    logs = Path(folder) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"{name}_{time.strftime('%Y%m%d-%H%M%S')}.log"
    _log = open(path, "a", buffering=1)
    sys.stdout = Tee(sys.__stdout__, _log)
    sys.stderr = Tee(sys.__stderr__, _log)
    cfg = Path(folder) / "config.json"
    header = {"command": " ".join(sys.argv), "started": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
              "folder": str(folder), "machine": machine(), "versions": versions(),
              "code": git_commit(),
              "config": json.loads(cfg.read_text()) if cfg.exists() else None}
    print("=" * 78)
    print("RUN LOG " + json.dumps(header, indent=1))
    print("=" * 78, flush=True)
    return path


_tail: list = []  # the last lines the latest stage printed (for the job record)


def run_logged(cmd, cwd=None):
    """Run a stage; its output goes to the screen and the log (merged stdout/stderr). Returns
    the exit code."""
    _tail.clear()
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1)
    for line in p.stdout:
        sys.stdout.write(line)
        _tail.append(line.rstrip())
        del _tail[:-12]
    return p.wait()


def last_lines() -> str:
    """What the latest stage printed last: usually why it failed."""
    return "\n".join(_tail)


def peak_child_memory_gb():
    """Peak memory of any finished child process, in GB (None where it can't be known)."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(peak / (1024 ** 3 if sys.platform == "darwin" else 1024 ** 2), 1)
