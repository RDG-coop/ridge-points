"""Keep private words out of the repository: a list of them, one per line, in `.git/info/private-names` (git never
commits anything under `.git`, so the list itself is never shared). Without the list the check does nothing.

    python tools/check_private.py --staged        # the files about to be committed (the pre-commit hook)
    python tools/check_private.py --message FILE  # a commit message (the commit-msg hook)
    python tools/check_private.py                 # every tracked file (run with the tests)

Exits 1 and names the file and line of each match (not the word itself, beyond its first two letters)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def words() -> list:
    try:
        git_dir = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return []
    f = (ROOT / git_dir / "info" / "private-names").resolve()
    if not f.is_file():
        return []
    return [w.strip() for w in f.read_text().splitlines() if w.strip() and not w.startswith("#")]


def pattern(ws):
    return re.compile("|".join(re.escape(w) for w in sorted(ws, key=len, reverse=True)), re.IGNORECASE)


def scan(texts, pat) -> list:
    """[(where, line number, a hint)] for each match in [(where, text)]."""
    hits = []
    for where, text in texts:
        for n, line in enumerate(text.splitlines(), start=1):
            m = pat.search(line)
            if m:
                hits.append((where, n, m.group(0)[:2] + "…"))
    return hits


def tracked() -> list:
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    out = []
    for name in names.decode().split("\0"):
        p = ROOT / name
        if name and p.is_file() and not p.is_symlink():
            try:
                out.append((name, p.read_text(encoding="utf-8")))
            except (UnicodeDecodeError, OSError):
                pass
    return out


def staged() -> list:
    names = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    out = []
    for name in names.decode().split("\0"):
        if not name:
            continue
        blob = subprocess.run(["git", "show", f":{name}"], cwd=ROOT, capture_output=True).stdout
        try:
            out.append((name, blob.decode("utf-8")))
        except UnicodeDecodeError:
            pass
        out.append((f"{name} (its name)", name))
    return out


def main(argv) -> int:
    ws = words()
    if not ws:
        return 0
    pat = pattern(ws)
    if "--message" in argv:
        f = Path(argv[argv.index("--message") + 1])
        texts = [("the commit message", f.read_text())]
    elif "--staged" in argv:
        texts = staged()
    else:
        texts = tracked()
    hits = scan(texts, pat)
    for where, n, hint in hits[:40]:
        print(f"private word ({hint}) in {where}, line {n}", file=sys.stderr)
    if hits:
        print(f"{len(hits)} private word(s) found: use the neutral names.", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
