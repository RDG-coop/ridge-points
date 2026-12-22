"""The docs check (tools/check_docs.py) passes: one version everywhere, a complete map in AGENTS.md, briefs named
as the contract says, no email address in the docs."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_docs_check_passes():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import check_docs
    finally:
        sys.path.pop(0)
    assert check_docs.problems() == []
