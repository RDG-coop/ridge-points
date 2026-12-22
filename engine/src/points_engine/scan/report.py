#!/usr/bin/env python3
"""A one-page report of a project: every stage's key numbers and the pictures to check.

Writes <work>/report.html (self-contained apart from the images, which it links relatively, so
the work folder can be copied or zipped with it). Open it in any browser; on Windows the
Courtyard report is \\\\wsl.localhost\\Ubuntu\\home\\<you>\\data\\courtyard\\derived\\report.html
Usage: python -m points_engine.scan.report --work <work>
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

from .run import CHECKS, SHOW, STAGES

EXTRA_IMAGES = [  # (path relative to work, caption)
    ("checks/vertex_vs_texture_close.jpg", "Mesh: vertex colours (left) vs photo texture (right)"),
    ("checks/texture_v1_v2_close.jpg", "Photo texture: first (left) vs rebuilt (right)"),
    ("checks/splat_AB_compare.jpg", "Splats: photo, run A, run B (held-out views)"),
    ("checks/splat_BC_sky.jpg", "Splats: photo, run B (sky masked), run C (chosen)"),
    ("checks/person_masks_final.jpg", "Person masks (magenta = ignored)"),
    ("checks/machu_picchu_core_oblique.png", "Second front end: Machu Picchu core mesh"),
]

CSS = """
:root{--bg:#fafaf7;--fg:#1d1d1b;--mut:#6b6b66;--line:#e2e1db;--ok:#2f7d4f;--no:#9a9a92}
@media (prefers-color-scheme: dark){:root{--bg:#161615;--fg:#ecebe6;--mut:#a3a29b;
--line:#2c2c2a;--ok:#6cc08b;--no:#77776f}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;margin:0 auto;
max-width:1100px;padding:24px 16px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:28px 0 8px}
.mut{color:var(--mut)} table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{font-weight:600} .ok{color:var(--ok)} .no{color:var(--no)}
code{font-size:13px;word-break:break-word} figure{margin:12px 0}
img{max-width:100%;border:1px solid var(--line)} figcaption{color:var(--mut);font-size:13px}
"""


def fmt(v):
    s = json.dumps(v, default=str)
    return s if len(s) < 160 else s[:157] + "..."


def main():
    ap = argparse.ArgumentParser(description="Project report page")
    ap.add_argument("--work", type=Path, required=True)
    args = ap.parse_args()
    w = args.work
    cfg = json.loads((w / "config.json").read_text()) if (w / "config.json").exists() else {}
    rows = []
    for name, _m, _x, done_file in STAGES:
        mk = w / (done_file or f"{name}/DONE.json")
        if not mk.exists():
            rows.append(f"<tr><td>{name}</td><td class=no>not run</td><td></td></tr>")
            continue
        d = json.loads(mk.read_text())
        secs = d.get("seconds")
        t = f"{secs / 60:.1f} min" if isinstance(secs, (int, float)) else ""
        nums = "<br>".join(f"{html.escape(k)}: <code>{html.escape(fmt(d[k]))}</code>"
                           for k in SHOW.get(name, []) if k in d)
        rows.append(f"<tr><td>{name}</td><td class=ok>done {t}</td><td>{nums}</td></tr>")
    figs = []
    captions = {"align3dep": "3DEP building outlines (blue), our walls at the GNSS placement "
                             "(pink) and fitted (black; green where they lie on an outline)"}
    for name, rel in CHECKS.items():
        if (w / rel).exists():
            figs.append((rel, f"Check: {captions.get(name, name)}"))
    figs += [(rel, cap) for rel, cap in EXTRA_IMAGES if (w / rel).exists()]
    fig_html = "\n".join(f'<figure><img src="{html.escape(r)}" loading="lazy" alt="">'
                         f"<figcaption>{html.escape(c)}</figcaption></figure>" for r, c in figs)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Scan report</title><style>{CSS}</style></head><body>
<h1>Scan report</h1><div class=mut>{html.escape(str(w))}</div>
<h2>Settings</h2><p class=mut><code>{html.escape(json.dumps(cfg))}</code></p>
<h2>Stages</h2><table><tr><th>Stage</th><th>Status</th><th>Key numbers</th></tr>
{''.join(rows)}</table>
<h2>Pictures to check</h2>{fig_html}
<p class=mut>Open the results in Blender with scan/blender/import_scan.py (choose this folder).</p>
</body></html>"""
    (w / "report.html").write_text(page)
    print(f"wrote {w / 'report.html'} ({len(figs)} pictures)")


if __name__ == "__main__":
    main()
