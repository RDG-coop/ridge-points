"""The made-up results file both projects' tests read (contract 6.0, the outside review's P3): written by Ridge
Points' own code on a made-up site, nothing from a real scan. usage: python tools/make_golden.py [out.gpkg]
(default core/tests/data/golden_contract6.gpkg). Ridge's suite copies it and reads it with its own reader."""

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "core" / "src"), str(ROOT / "core" / "tests")]


def make(out: Path) -> Path:
    from fakepdal import FakeRunner
    from sites import ground_scan, state_scan

    from points_core import layout
    from points_core.site import SiteJob

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / "Made-up site"
        f = layout.folders(str(project), "Golden")
        (project / "walks").mkdir(parents=True)
        state, walk = state_scan(project / "airborne.laz"), ground_scan(project / "walks" / "walk.laz")
        job = SiteJob(
            str(state), [str(walk)], out_dir=f["airborne"], name="Golden", runner=FakeRunner(), readme=True,
            cloud_dirs={"state": f["airborne"], "scan": f["ground"]}, categories_dir=str(project),
        )  # fmt: skip
        job.run()
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(job.outputs["gpkg"], out)
    return out


if __name__ == "__main__":
    print(
        make(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "core" / "tests" / "data" / "golden_contract6.gpkg")
    )
