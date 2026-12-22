"""Project settings: one JSON file per work folder, so a project re-runs the same way.

The runner writes <work>/config.json on the first run (from a preset plus any command-line
choices) and reads it on every later run. Edit it to change a setting, then re-run the stage
(--redo <stage>). Presets:
  desktop  - workstation-class machine (24 cores, 28 GB, NVIDIA): full sizes.
  laptop   - Apple Silicon with 16 GB: lighter texture, fewer splat views, smaller splats.
Measured peaks on Courtyard (2026-12-02): mesh 6.9 GB, texture 5.5 GB at 8192 px, colouring
and person masks under 5 GB. Splat training runs in Brush (GPU), not in this process.
"""
from __future__ import annotations

import json
from pathlib import Path

PRESETS = {
    "desktop": {
        "epsg": 3586,
        "lever_arm": None,
        "person_masks": {"models": "resnet50,mobilenet"},
        "mesh": {"depth": 11},
        "texture": {"triangles": 1_000_000, "size": 8192, "stride": 2},
        # sky NOT masked for splats: masking it left the sky undefined and full of streaks
        # (A/B test 2026-12-02); the trim stage removes the sky blobs afterwards
        "splat_dataset": {"views": "center,down", "width": 1200, "height": 1600,
                          "sky_level": 0},
        "splats": {"steps": 30000, "max_resolution": 1600, "max_splats": 3_000_000},
    },
    "laptop": {
        "epsg": 3586,
        "lever_arm": None,
        "person_masks": {"models": "mobilenet"},
        "mesh": {"depth": 11},
        "texture": {"triangles": 600_000, "size": 4096, "stride": 3},
        "splat_dataset": {"views": "center", "width": 960, "height": 1280, "sky_level": 0},
        "splats": {"steps": 20000, "max_resolution": 1280, "max_splats": 1_500_000},
    },
}


def load(work: Path, preset: str = "desktop", overrides: dict | None = None) -> dict:
    """The project's settings: config.json if it exists, else the preset (then saved)."""
    path = work / "config.json"
    if path.exists():
        cfg = json.loads(path.read_text())
    else:
        if preset not in PRESETS:
            raise SystemExit(f"unknown preset '{preset}'; choose from {', '.join(PRESETS)}")
        cfg = {"preset": preset, **json.loads(json.dumps(PRESETS[preset]))}
    for k, v in (overrides or {}).items():
        if v is not None:
            cfg[k] = v
    work.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=1))
    return cfg


def args_for(cfg: dict, section: str) -> list[str]:
    """Command-line arguments for a stage from its config section ({'views': 'center'} ->
    ['--views', 'center'])."""
    out = []
    for k, v in (cfg.get(section) or {}).items():
        out += [f"--{k.replace('_', '-')}", str(v)]
    return out
