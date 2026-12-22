"""What a stage wrote and what it was made from, by content (Fen 261221, the outside review's P6).

When a stage finishes, `note` writes a small record beside its done marker: a fingerprint of the files it wrote, the
fingerprints its inputs had, and the settings it was given. `changed` says which of those are different now. So a
stage made again with the same result makes nothing after it run again, and one given other settings or another
airborne scan is made again, which the markers' times could not tell.

A record counts only while its done marker is the one it was written for: a marker written by hand, by a correction or
by an earlier version has none, and is judged by its time as before (scan/run.py, `stale_inputs`).
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

# in a done marker, but not about what the stage made
NOT_CONTENT = ("seconds", "minutes", "peak_memory_gb", "finished", "started", "host")
# made on the way, only to look at, or taken out of the recording again when needed (jobs.PHOTOS_GONE)
NOT_RESULTS = (".png", ".jpg", ".jpeg", ".log", ".part", ".html")
SETTINGS = "its settings"


def record_path(marker: Path) -> Path:
    return marker.with_name(marker.stem + ".made_from.json")


def record(marker: Path) -> dict | None:
    """The record of a finished stage, or None when there is none for this done marker."""
    try:
        rec = json.loads(record_path(marker).read_text())
        return rec if rec.get("marker") == _marker_stamp(marker) else None
    except (OSError, ValueError, AttributeError):
        return None


def _marker_stamp(marker: Path) -> str:
    return hashlib.blake2b(marker.read_bytes(), digest_size=12).hexdigest()


def print_of(files, root: Path) -> str:
    """One fingerprint of these files: their names and every byte in them."""
    h = hashlib.blake2b(digest_size=16)
    for f in sorted(files):
        h.update(str(f.relative_to(root)).encode() + b"\0")
        with open(f, "rb") as fh:
            h.update(hashlib.file_digest(fh, lambda: hashlib.blake2b(digest_size=16)).digest())
    return h.hexdigest()


def written(marker: Path, since: float) -> str:
    """The fingerprint of what a stage wrote: the files in its folder written since it started (another stage may keep
    its own there), and its done marker without the times in it."""
    root, files = marker.parent, []
    for f in root.rglob("*"):
        if f.is_symlink() or not f.is_file() or f == marker or f.suffix.lower() in NOT_RESULTS:
            continue
        if not f.name.endswith(".made_from.json") and f.stat().st_mtime >= since - 2:
            files.append(f)
    try:
        said = json.loads(marker.read_text())
    except ValueError:
        said = marker.read_text()
    if isinstance(said, dict):
        said = {k: v for k, v in said.items() if k not in NOT_CONTENT}
    text = json.dumps(said, sort_keys=True)
    return hashlib.blake2b((print_of(files, root) + text).encode(), digest_size=16).hexdigest()


def inputs(work: Path, markers: dict, needs: tuple = ()) -> dict:
    """What a stage would read now: {earlier stage: its fingerprint, or None when it has no record; a file or pattern
    that isn't a stage's: the fingerprint of what is there}."""
    out = {}
    for name, marker in markers.items():
        if marker.exists():
            rec = record(marker)
            out[name] = rec["print"] if rec else None
    for pattern in needs:
        files = [f for f in work.glob(pattern) if f.is_file()]
        out[pattern] = print_of(files, work) if files else ""
    return out


def note(marker: Path, since: float, read: dict, settings: list):
    """A stage has finished: write its record."""
    rec = {"marker": _marker_stamp(marker), "print": written(marker, since), "read": read, "settings": settings}
    record_path(marker).write_text(json.dumps(rec, indent=1))


def changed(marker: Path, now: dict, settings: list | None) -> tuple | None:
    """(what changed since this stage was made, what can't be told by content), or None when it has no record.
    settings: what it would be given now (None: not known, so not compared)."""
    rec = record(marker)
    if rec is None:
        return None
    had, new, unsure = rec.get("read") or {}, [], []
    for name, fp in now.items():
        if fp is None or had.get(name) is None:
            unsure.append(name)
        elif had[name] != fp:
            new.append(name)
    if settings is not None and rec.get("settings") != settings:
        new.append(SETTINGS)
    return new, unsure


def code_print(*modules: str) -> str:
    """The fingerprint of the code that does a step: these modules (paths in this package, without .py) and every
    module of the package they import, without comments, docstrings or layout. A new version that leaves a step's code
    alone does not do the step again."""
    top, todo, seen = Path(__file__).parent, [Path(__file__).parent / f"{m}.py" for m in modules], {}
    while todo:
        f = todo.pop()
        if f in seen or not f.is_file():
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level:
                at = f.parents[n.level - 1]
                base = at.joinpath(*(n.module or "").split(".")) if n.module else at
                todo += [base.with_suffix(".py"), *(base / f"{a.name}.py" for a in n.names)]
            body = getattr(n, "body", None)
            if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
                if isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
                    body[0].value.value = ""
        seen[f] = ast.unparse(tree)
    text = "\n".join(f"{f.relative_to(top)}\n{code}" for f, code in sorted(seen.items()))
    return hashlib.blake2b(text.encode(), digest_size=12).hexdigest()
