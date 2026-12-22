"""The steps of a run and what each was made from (working principle 8): a costly step is done again only when
something it depends on changed: the files it read, its settings, or the code that does it (`code`; until 0.8.8 the
plugin's version, so every new version did everything again).

A step's record goes beside what it made in the working folder. A run that finishes deletes that folder, so a step
whose whole result is its record (trunks, roofs), or a finished file (the labelled clouds), keeps it in
`details/steps/`: a few megabytes that save the next run most of its time (Fen 261221: "smarter reruns").
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
from pathlib import Path

from . import __version__
from .layout import DETAILS

KEPT = f"{DETAILS}/steps"


def file_hash(path) -> str:
    """Hash of a (small) file's bytes."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def file_hash_array(a) -> str:
    """Hash of an array's bytes (for cache keys)."""
    import numpy as np

    return hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()[:16]


@functools.cache
def code(*modules: str, own: tuple = ()) -> str:
    """The fingerprint of the code that does a step: these modules and all of the core they import, and the modules in
    own by themselves; without comments, docstrings or layout. (The version, where the source can't be read.)"""
    top = Path(__file__).parent
    todo, seen = [(top / f"{m}.py", True) for m in modules] + [(top / f"{m}.py", False) for m in own], {}
    try:
        while todo:
            f, follow = todo.pop(0)
            if f in seen:
                continue
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for n in ast.walk(tree):
                if follow and isinstance(n, ast.ImportFrom) and n.level:
                    found = [n.module] if n.module else [a.name for a in n.names]
                    todo += [(top / f"{m}.py", True) for m in found if (top / f"{m}.py").is_file()]
                body = getattr(n, "body", None)
                if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
                    said = body[0].value
                    if isinstance(said, ast.Constant) and isinstance(said.value, str):
                        said.value = ""
            seen[f] = ast.unparse(tree)
    except (OSError, SyntaxError, ValueError):
        return __version__
    text = "\n".join(f"{f.name}\n{c}" for f, c in sorted(seen.items()))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# the code of the steps PDAL does: its pipelines, and what hands them over
PDAL_STEP = ("runner",)


WORDS = {  # the steps worth telling a person about
    "roofs": "the roofs",
    "scan_buildings": "the buildings found from the scan's walls",
    "trunks": "the traced trunks",
    "crowns3d": "the crowns",
    "state_cloud": "the labelled airborne scan",
    "_cloud": "the labelled ground scan",
    "_final": "the final ground scan",
}


def kept_words(reused: list) -> str:
    """The steps that stood from the last run, in words ("" when none that matters)."""
    out = [
        w
        for k, w in WORDS.items()
        if any(n == k or (k[0] == "_" and n.endswith(k) and n[:4] == "scan") for n in reused)
    ]
    return ", ".join(out)


class Steps:
    """What the parts of a run share: self.work (the working folder), self.report, self.cancelled and self.ran."""

    def _stop_if_cancelled(self):
        if self.cancelled():
            self.report.stop("Cancelled. Finished parts are kept and won't be redone next time.")

    def _cached(self, name: str, key: dict, outputs: list, make, finished: bool = False):
        """make()'s result, or the last run's when it was made from the same key and its outputs are still what it
        wrote: (result, whether it was the last run's). finished: the outputs are finished files, which outlast the
        working folder and can be changed outside a run (checked by what is in them, not only their size)."""
        from .lasheader import fingerprint

        folder = self.out_dir / KEPT if finished or not outputs else self.work
        stamp = folder / f"{name}.key.json"
        text = json.dumps(key, sort_keys=True, default=str)

        def looks(path):
            return fingerprint(path) if finished else Path(path).stat().st_size

        if stamp.exists() and all(Path(p).is_file() for p in outputs):
            try:
                rec = json.loads(stamp.read_text())
                if rec.get("key") == text and rec.get("wrote") == [looks(p) for p in outputs]:
                    self.reused.append(name)
                    return rec.get("result"), True
            except (OSError, ValueError, AttributeError) as e:
                self.report.info(f"Redoing {name}: its record couldn't be read ({e}).")
        stamp.unlink(missing_ok=True)  # (stopped part-way: what is there now isn't what it says)
        result = make()
        folder.mkdir(parents=True, exist_ok=True)
        stamp.write_text(
            json.dumps({"key": text, "wrote": [looks(p) for p in outputs], "result": result}, default=str)
        )
        self.ran.append(name)
        return result, False

    def _stamp(self, name: str) -> str:
        """The key a step in the working folder was made from."""
        return json.loads((self.work / f"{name}.key.json").read_text())["key"]

    def _key(self, role: str) -> str:
        return json.loads((self.work / f"{role}_hag.key.json").read_text())["key"]
